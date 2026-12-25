"""Stage the bursts and orbit files needed by a SAR workflow."""

import fcntl
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

from sar.utils.orbit_files import prestage_orbit_files
from sar.utils.workflow_utils import exec_proc_retried, parse_date, repo_directory

_log = logging.getLogger(__name__)


def _burst_name(burst: Dict, polarization: str, subswath: str) -> Optional[str]:
    # The extractor names its SAFE directory using the sensing time and datatake ID.
    # Older catalogue records may lack these fields. Let the extractor determine
    # the directory name from the annotation and manifest in that case.
    try:
        mission = burst["ParentProductName"][:3]
        sensing_time = parse_date(burst["BeginningDateTime"]).strftime("%Y%m%dT%H%M%S")
        return (
            f"{mission}_SLC_{sensing_time}_{int(burst['BurstId']):06d}_"
            f"{subswath.upper()}_{polarization.upper()}_{int(burst['DatatakeID']):06d}.SAFE"
        )
    except (KeyError, TypeError, ValueError):
        return None


def _extract_burst(burst: Dict, polarization: str, subswath: str, output_dir: Path) -> List[Path]:
    name = _burst_name(burst, polarization, subswath)
    lock_name = name or f"{burst['ParentProductName']}_{burst['BurstId']}_{subswath.upper()}_{polarization.upper()}"
    # Concurrent CWL tasks on the same host can request the same burst. The shell
    # extractor publishes its result by moving a directory into the cache.
    with (output_dir / f".{lock_name}.lock").open("a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if name:
            manifest = output_dir / name / "manifest.safe"
            if manifest.is_file():
                _log.info(f"Burst already extracted: {manifest}")
                return [manifest.absolute()]

        cmd = [
            "bash",
            "sentinel1_burst_extractor.sh",
            "-n",
            burst["ParentProductName"],
            "-p",
            polarization.lower(),
            "-s",
            subswath.lower(),
            "-r",
            str(burst["BurstId"]),
            "-o",
            str(output_dir),
        ]
        _, output = exec_proc_retried(cmd, cwd=repo_directory / "utilities", write_output=False)
        needle = "out_path: "
        paths = sorted(Path(line[len(needle) :]).absolute() for line in output.splitlines() if line.startswith(needle))
        if not paths:
            raise Exception("No files found in command output: " + output)
        return paths


def stage_bursts(bursts: List[Dict], polarization: str, subswath: str, output_dir: Path) -> List[Path]:
    """Extract up to two bursts concurrently and overlap orbit file pre-staging."""
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as executor:
        # Avoid extracting duplicate catalogue entries concurrently. Keep the
        # returned paths in catalogue order, irrespective of completion order.
        extractions = {}
        for burst in bursts:
            key = (burst["ParentProductName"], burst["BurstId"])
            if key not in extractions:
                extractions[key] = executor.submit(_extract_burst, burst, polarization, subswath, output_dir)
        prestage_orbit_files(bursts)
        paths = [
            path for burst in bursts for path in extractions[(burst["ParentProductName"], burst["BurstId"])].result()
        ]
    _log.info(f"Staged {len(bursts)} bursts in {time.monotonic() - start:.1f} seconds")
    return paths
