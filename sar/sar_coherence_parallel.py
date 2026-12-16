#!/usr/bin/env python3
import base64
import os
import shutil
import subprocess
import sys

from sar.utils import simple_stac_builder, tiff_to_gtiff
from sar.utils.orbit_files import prestage_orbit_files
from sar.utils.workflow_utils import *

setup_insar_environment()

_log = logging.getLogger(__name__)

start_time = datetime.now()

if len(sys.argv) > 1:
    arg = sys.argv[1]
    if os.path.isfile(arg):
        input_dict = json.loads(Path(arg).read_text())
    else:
        input_dict = json.loads(base64.b64decode(arg.encode("utf8")).decode("utf8"))
else:
    _log.info("Using debug arguments!")
    input_dict = json.loads((repo_directory / "sar/example_inputs/input_dict_2018_vh.json").read_text())

default_dict = {
    "polarization": "vv",
    "sub_swath": "IW3",
    "coherence_window_rg": 10,
    "coherence_window_az": 2,
}
input_dict = {k: v for k, v in input_dict.items() if v is not None}
input_dict = {**default_dict, **input_dict}  # merge with defaults
_log.info(f"{input_dict=}")
if isinstance(input_dict["InSAR_pairs"][0], str):
    _log.info("Single pair detected in InSAR_pairs, converting to list of pairs.")
    input_dict["InSAR_pairs"] = [input_dict["InSAR_pairs"]]
start_date = min([min(pair) for pair in input_dict["InSAR_pairs"]])
end_date = max([max(pair) for pair in input_dict["InSAR_pairs"]])

primary_dates = [pair[0] for pair in input_dict["InSAR_pairs"]]
primary_dates_duplicates = set([d for d in primary_dates if primary_dates.count(d) > 1])
if primary_dates_duplicates:
    raise ValueError(
        f"Duplicate primary date(s) found in InSAR_pairs: {primary_dates_duplicates}. "
        "You can load multiple primary dates over multiple processes if needed."
    )


result_folder = Path.cwd().absolute()
# result_folder = repo_directory / "output"
# result_folder.mkdir(exist_ok=True)
tmp_insar = Path("/tmp/insar")
tmp_insar.mkdir(parents=True, exist_ok=True)

bursts = retrieve_bursts_with_id_and_iw(
    start_date,
    end_date,
    input_dict.get("polarization"),
    sbswath=input_dict.get("sub_swath"),
    burst_id=input_dict.get("burst_id"),
    spatial_extent=input_dict.get("spatial_extent"),
)
if len(bursts) == 0:
    raise ValueError(
        f"No bursts found in the CDSE catalogue for burst_id={input_dict.get('burst_id')}, sub_swath={input_dict.get('sub_swath')}"
    )

flattened_pairs = set()
for pair in input_dict["InSAR_pairs"]:
    for date in pair:
        flattened_pairs.add(parse_date(date).date())
burst_paths = []
used_bursts = []
for burst in bursts:
    begin = parse_date(burst["BeginningDateTime"]).date()
    end = parse_date(burst["EndingDateTime"]).date()
    if begin not in flattened_pairs and end not in flattened_pairs:
        _log.info(f"Skipping burst {burst['BurstId']} ({begin} - {end})")
        continue
    used_bursts.append(burst)
    cmd = [
        "bash",
        "sentinel1_burst_extractor.sh",
        "-n", burst["ParentProductName"],
        "-p", input_dict["polarization"].lower(),
        "-s", str(input_dict["sub_swath"].lower()),
        "-r", str(burst["BurstId"]),
        "-o", str(tmp_insar),
    ]
    _, output = exec_proc_retried(cmd, cwd=repo_directory / "utilities", write_output=False)
    # get paths from stdout:
    needle = "out_path: "
    bursts_from_output = sorted(
        [Path(line[len(needle):]).absolute() for line in output.split("\n") if line.startswith(needle)]
    )
    burst_paths.extend(bursts_from_output)
    _log.info("seconds since start: " + str((datetime.now() - start_time).seconds))

    if len(bursts_from_output) == 0:
        raise Exception("No files found in command output: " + str(output))

_log.info(f"{burst_paths=!r}")

# Avoid depending on step.esa.int for orbit files. Best-effort, SNAP still tries step.esa.int when this fails.
prestage_orbit_files(used_bursts)

asset_paths = []

for pair in input_dict["InSAR_pairs"]:
    prm_filename = next(filter(lambda x: pair[0].replace("-", "") in str(x), burst_paths), None)
    sec_filename = next(filter(lambda x: pair[1].replace("-", "") in str(x), burst_paths), None)
    missing_dates = [d for d, f in zip(pair, [prm_filename, sec_filename]) if f is None]
    if missing_dates:
        raise ValueError(f"No burst found for date(s) {missing_dates} of InSAR pair {pair}")

    # Write SNAP output to local disk first. The result_folder can be an s3fs mount (Calrissian),
    # where SNAP's random-access writes are slow and can fail with "No space left on device".
    output_filename_tmp = (
        f"{tmp_insar}/tmp_S1_coh_2images_{date_from_burst(prm_filename)}_{date_from_burst(sec_filename)}.tif"
    )
    output_filename = Path(
        f"{result_folder}/S1_coh_2images_{date_from_burst(prm_filename)}_{date_from_burst(sec_filename)}.tif"
    )
    asset_paths.append(output_filename)

    if not os.path.exists(output_filename):
        gpt_cmd = [
            "gpt",
            str(repo_directory / "snap_graphs/coh_2images_GeoTiff.xml"),
            f"-Pprm_filename={prm_filename}",
            f"-Psec_filename={sec_filename}",
            f"-PcohWinRg={input_dict['coherence_window_rg']}",
            f"-PcohWinAz={input_dict['coherence_window_az']}",
            f"-Ppolarisation={input_dict['polarization'].upper()}",
            f"-Poutput_filename={output_filename_tmp}",
        ] + snap_extra_arguments
        exec_proc_retried(gpt_cmd, write_output=False)

        tiff_to_gtiff.tiff_to_gtiff(output_filename_tmp)
        # Copy to a temporary name first, so a partial file is never mistaken for a finished result
        output_filename_partial = output_filename.with_name(output_filename.name + ".partial")
        shutil.copyfile(output_filename_tmp, output_filename_partial)
        output_filename_partial.rename(output_filename)

    # Free local disk before the next pair
    if os.path.exists(output_filename_tmp):
        os.remove(output_filename_tmp)

# slow when running outside Docker, because the whole home directory is scanned.
simple_stac_builder.generate_catalog(
    result_folder,
    files=asset_paths,
    collection_filename="collection.json",
)

_log.info("seconds since start: " + str((datetime.now() - start_time).seconds))

# CWL Will find the result files in CD

files = list(result_folder.glob("*2images*"))
for file in files:
    # Docker often runs as root, this makes it easier to work with the files as a standard user:
    subprocess.call(["chmod", "777", str(file)])

_log.info("Files in target dir: " + str(files))
