"""
Pre-stage Sentinel-1 orbit files from the Copernicus Data Space Ecosystem (CDSE) into SNAP's local auxdata folder.

SNAP's Apply-Orbit-File ("Auto Download") first looks in
<auxdata>/Orbits/Sentinel-1/<POEORB|RESORB>/<S1X>/<YYYY>/<MM>/ and only downloads from step.esa.int when nothing
matches. step.esa.int is a single point of failure (e.g. the maintenance on 2026-12-15:
https://forum.step.esa.int/t/step-server-maintenance-on-december-15-2026/46409 ),
so we fetch the same files from CDSE S3 beforehand.

This is best-effort: when pre-staging fails, SNAP still falls back to its own download from step.esa.int.
"""

import logging
import os
import pwd
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import requests.adapters

from sar.utils.workflow_utils import urllib_retry

_log = logging.getLogger(__name__)

# The orbit state vectors in the annotation start before the burst sensing time (~90s observed).
# SNAP checks the first state vector time against the orbit file validity, so keep a margin.
_TIME_MARGIN = timedelta(minutes=10)

# Like robust_requests_session, but with fewer retries: this is a best-effort step that should not delay processing.
_session = requests.Session()
_session.mount("https://", requests.adapters.HTTPAdapter(max_retries=urllib_retry.new(total=3)))

def get_snap_auxdata_path() -> Path:
    """
    Same location as SNAP's SystemUtils.getAuxDataPath() with default settings.
    Java derives user.home from the passwd entry, not from $HOME (which CWL overrides), so we do the same.
    """
    if os.environ.get("SNAP_AUXDATA_PATH"):
        return Path(os.environ["SNAP_AUXDATA_PATH"])
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".snap" / "auxdata"


def _parse_utc(date_str: str) -> datetime:
    return datetime.fromisoformat(date_str.replace("Z", "+00:00")).replace(tzinfo=None)


def _odata_time(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def find_orbit_product(mission: str, orbit_type: str, start: datetime, end: datetime) -> Optional[Dict]:
    """Find the most recent CDSE orbit product of orbit_type ("POEORB"/"RESORB") covering [start, end]."""
    odata_filter = (
        "Collection/Name eq 'SENTINEL-1'"
        " and Attributes/OData.CSC.StringAttribute/any(a:a/Name eq 'productType'"
        f" and a/OData.CSC.StringAttribute/Value eq 'AUX_{orbit_type}')"
        f" and startswith(Name,'{mission}_')"
        f" and ContentDate/Start lt {_odata_time(start)}"
        f" and ContentDate/End gt {_odata_time(end)}"
    )
    response = _session.get(
        "https://catalogue.dataspace.copernicus.eu/odata/v1/Products",
        params={"$filter": odata_filter, "$orderby": "PublicationDate desc", "$top": "1"},
        timeout=60,
    )
    response.raise_for_status()
    products = response.json()["value"]
    return products[0] if products else None


def _download_from_s3(s3_path: str, dest_file: Path):
    # Download to a name SNAP does not pick up (it only accepts *.EOF and *.ZIP), then rename atomically.
    with tempfile.TemporaryDirectory(dir=dest_file.parent) as tmp_dir:
        tmp_file = Path(tmp_dir) / (dest_file.name + ".part")
        proc = subprocess.run(
            [
                "s5cmd",
                "--endpoint-url",
                os.environ.get("AWS_ENDPOINT_URL_S3", "https://eodata.dataspace.copernicus.eu"),
                "-r",
                "5",
                "cp",
                f"s3:/{s3_path}",
                str(tmp_file),
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"s5cmd failed with code {proc.returncode}: {proc.stdout} {proc.stderr}")
        tmp_file.rename(dest_file)


def prestage_orbit_file(burst: Dict, auxdata_path: Optional[Path] = None) -> Optional[Path]:
    """
    Make sure an orbit file covering the burst is in SNAP's local orbit folder.
    Returns the orbit file path, or None when no orbit file was found on CDSE.
    """
    auxdata_path = auxdata_path or get_snap_auxdata_path()
    mission = burst["ParentProductName"][:3]  # e.g. "S1A"
    start = _parse_utc(burst["BeginningDateTime"]) - _TIME_MARGIN
    end = _parse_utc(burst["EndingDateTime"]) + _TIME_MARGIN

    for orbit_type in ["POEORB", "RESORB"]:
        product = find_orbit_product(mission, orbit_type, start, end)
        if not product:
            continue
        # SNAP looks in the folder of the month of the first state vector time. Near a month boundary, that can
        # differ from the burst month, so place the file in both.
        months = sorted({(t.year, t.month) for t in [start, _parse_utc(burst["BeginningDateTime"])]})
        dest_files = [
            auxdata_path / "Orbits" / "Sentinel-1" / orbit_type / mission / f"{year}" / f"{month:02d}" / product["Name"]
            for year, month in months
        ]
        for dest_file in dest_files:
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            if dest_file.exists():
                _log.info(f"Orbit file already present: {dest_file}")
            elif dest_file is dest_files[0]:
                _log.info(f"Downloading orbit file {product['S3Path']} to {dest_file}")
                _download_from_s3(product["S3Path"], dest_file)
            else:
                shutil.copyfile(dest_files[0], dest_file)
        return dest_files[0]
    return None


def prestage_orbit_files(bursts: List[Dict], auxdata_path: Optional[Path] = None) -> None:
    """Best-effort: on failure, SNAP falls back to downloading the orbit file from step.esa.int itself."""
    for burst in bursts:
        product_name = burst.get("ParentProductName")
        try:
            if prestage_orbit_file(burst, auxdata_path) is None:
                _log.warning(f"No orbit file found on CDSE for {product_name}. SNAP will try step.esa.int.")
        except Exception as e:
            _log.warning(
                f"Could not pre-stage orbit file for {product_name}: {e!r}. SNAP will try step.esa.int.",
                exc_info=True,
            )
