import base64
import logging
import os
import shutil
import sys

import pytest
from pystac import Collection
from testutils import *

from sar.utils.simple_stac_builder import _cached_http

_log = logging.getLogger(__name__)


def get_tiffs_from_stac_catalog(catalog_path: Path):
    """
    Simple function that recursively searches tiff files in catalog
    """
    import json

    catalog_path = Path(catalog_path)
    assert catalog_path.exists()
    catalog_json = json.loads(catalog_path.read_text())
    tiff_files = []
    links = []
    if "links" in catalog_json:
        links.extend(catalog_json["links"])
    if "assets" in catalog_json:
        links.extend(list(catalog_json["assets"].values()))
    for link in links:
        if "href" in link:  # data link
            href = link["href"]
            if href.startswith("file://"):
                href = href[7:]
            # make absolute, compared to parent json file:
            href = os.path.normpath(os.path.join(catalog_path.parent, href))
            if href.lower().endswith(".tif"):
                tiff_files.append(Path(href))
            if "rel" in link and (link["rel"] == "child" or link["rel"] == "item"):
                child_path = catalog_path.parent / link["href"]
                tiff_files.extend(get_tiffs_from_stac_catalog(child_path))
    return tiff_files


def run_stac_catalog_and_verify(catalog_path: Path, tmp_dir: Path):
    catalog_path = Path(catalog_path)

    with _cached_http():
        # Validate again in case manual changes are made after the catalog was generated.
        validations = Collection.from_file(str(catalog_path)).validate_all()
        assert validations > 0

    tiff_files_input = get_tiffs_from_stac_catalog(catalog_path)
    assert tiff_files_input, "There should be at least one .tif file generated"

    assert_tif_file_is_healthy(tiff_files_input[0])

    process_graph = {
        "process_graph": {
            "loadstac1": {"process_id": "load_stac", "arguments": {"url": str(catalog_path)}, "result": True}
        },
        "parameters": [],
    }
    openeo_result = tmp_dir / ("openeo_result_" + catalog_path.stem)
    openeo_result.mkdir(exist_ok=True)
    return  # local running is broken for the moment
    from openeogeotrellis.deploy.run_graph_locally import run_graph_locally

    run_graph_locally(process_graph, openeo_result)

    tiff_file_results = list(openeo_result.glob("*.tif"))
    assert tiff_file_results, "There should be at least one .tif file generated"
    for file in tiff_file_results:
        assert_tif_file_is_healthy(file)

    # Compare openEO results to raw CWL results pixel based:
    # result = rioxarray.open_rasterio(tiff_files_input[0])
    # expected = rioxarray.open_rasterio(tiff_file_results[0])
    # assert_xarray_equals(result.values, expected.values)


@pytest.mark.parametrize(
    "script",
    [
        "sar_coherence.py",
    ],
)
@pytest.mark.parametrize(
    "input_dict_path",
    [
        "sar/example_inputs/input_dict_2018_vh_new.json",
        # "sar/example_inputs/input_dict_2024_vv_new.json",
        # "sar/example_inputs/input_dict_2018_vh_new_spatial_extent.json",
        # "sar/example_inputs/input_dict_andes_new.json",
        # "sar/example_inputs/input_dict_capetown_new.json",
        # "sar/example_inputs/input_dict_georgia_new.json",
        # "sar/example_inputs/input_dict_japan_new.json", # VV
        # "sar/example_inputs/input_dict_lapaz_new.json",
        # "sar/example_inputs/input_dict_suriname_new.json",
        # "sar/example_inputs/input_dict_suriname2_new.json",
        # "sar/example_inputs/input_dict_togo_new.json",
        # "sar/example_inputs/input_dict_bangladesh_new.json",
        # "sar/example_inputs/input_dict_vancouver_new.json",
        # "sar/example_inputs/input_dict_xepcoh_new.json",
    ],
)
def test_insar_new(script, input_dict_path, auto_title):
    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())
    input_base64_json = base64.b64encode(json.dumps(input_dict).encode("utf8")).decode("ascii")

    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    exec_workflow([sys.executable, repository_root / "sar" / script, input_base64_json], cwd=tmp_dir, max_rss_mib=7000)

    json_files = list(tmp_dir.glob("*collection*.json"))
    assert json_files, "A *collection*.json file generated"

    tiff_files = list(tmp_dir.glob("*.tif"))
    assert tiff_files, "There should be at least one .tif file generated"

    assert_tif_file_is_healthy(tiff_files[0])

    for jf in json_files:
        run_stac_catalog_and_verify(jf, tmp_dir)


# @pytest.mark.skip()
@pytest.mark.parametrize(
    "script",
    [
        "sar_coherence_parallel.py",
        "sar_interferogram.py",
    ],
)
@pytest.mark.parametrize(
    "input_dict_path",
    [
        "sar/example_inputs/input_dict_2024_vv.json"
    ],
)
def test_insar(script, input_dict_path, auto_title):
    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())
    input_base64_json = base64.b64encode(json.dumps(input_dict).encode("utf8")).decode("ascii")

    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)
    exec_workflow([sys.executable, repository_root / "sar" / script, input_base64_json], cwd=tmp_dir, max_rss_mib=7000)

    json_files = list(tmp_dir.glob("*collection*.json"))
    assert json_files, "A *collection*.json file generated"

    tiff_files = list(tmp_dir.glob("*.tif"))
    assert tiff_files, "There should be at least one .tif file generated"

    assert_tif_file_is_healthy(tiff_files[0])

    for jf in json_files:
        run_stac_catalog_and_verify(jf, tmp_dir)


# @pytest.mark.skip()
@pytest.mark.parametrize(
    "input_dict_path",
    [
        # "sar/example_inputs/input_dict_2018_vh_preprocessing.json",
        # "sar/example_inputs/input_dict_belgium_vv_vh_preprocessing.json",
        "sar/example_inputs/input_dict_belgium_vv_master_outside_preprocessing.json",
        # "sar/example_inputs/input_dict_2024_vv_preprocessing.json"
    ],
)
def test_sar_preprocessing(input_dict_path, auto_title):
    script = "sar/sar_slc_preprocessing.py"

    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())
    input_base64_json = base64.b64encode(json.dumps(input_dict).encode("utf8")).decode("ascii")

    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    print(f"{tmp_dir=}")
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)
    exec_workflow([sys.executable, repository_root / script, input_base64_json], cwd=tmp_dir, max_rss_mib=13000)

    json_files = list(tmp_dir.glob("*collection*.json"))
    assert json_files, "A *collection*.json file generated"

    tiff_files = list(tmp_dir.glob("*.tif"))
    assert tiff_files, "There should be at least one .tif file generated"

    for file in tiff_files:
        assert_tif_file_is_healthy(file)
    for jf in json_files:
        run_stac_catalog_and_verify(jf, tmp_dir)


@pytest.mark.parametrize(
    "input_dict_path",
    [
        "sar/example_inputs/input_dict_2018_vh_new.json",
        "sar/example_inputs/input_dict_2018_vh_spatial_extent.json",
        "sar/example_inputs/input_dict_2018_vh_new_datetime.json",
        "sar/example_inputs/input_dict_2018_vh_new_spatial_extent.json",
        "sar/example_inputs/input_dict_2018_vh_new_spatial_extent_no_subswath.json"
    ],
)
def test_insar_get_bursts(input_dict_path, auto_title):
    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)
    exec_proc([sys.executable, repository_root / "sar/get_bursts.py", repo_directory / input_dict_path], cwd=tmp_dir)

    json_files = list(tmp_dir.glob("*insar_pairs_inputs.json"))
    with open(json_files[0], "r") as file:
        j = json.load(file)
        print(f"Amount of pairs found: {len(j['InSAR_pairs'])}")
        assert len(j['InSAR_pairs']) > 0


@pytest.mark.skip(reason="Disabled for performance. Even tough it is only 15seconds, the catalog might be down.")
@pytest.mark.parametrize(
    "input_dict_path",
    sorted(
        str(p.relative_to(repo_directory))
        for p in (repo_directory / "sar/example_inputs").glob("*.json")
        if "error" not in p.name
    ),
)
def test_example_inputs_have_bursts(input_dict_path):
    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())

    if "temporal_extent" in input_dict:
        start_date, end_date = input_dict["temporal_extent"]
    else:
        pairs = input_dict["InSAR_pairs"]
        if isinstance(pairs[0], str):
            pairs = [pairs]
        start_date = min(min(pair) for pair in pairs)
        end_date = max(max(pair) for pair in pairs)

    polarizations = input_dict.get("polarization")
    if not isinstance(polarizations, list):
        polarizations = [polarizations]

    for pol in polarizations:
        bursts = retrieve_bursts_with_id_and_iw(
            start_date,
            end_date,
            pol,
            sbswath=input_dict.get("sub_swath"),
            burst_id=input_dict.get("burst_id"),
            spatial_extent=input_dict.get("spatial_extent"),
        )
        assert len(bursts) > 0, f"No bursts found for {input_dict_path} with polarization={pol}"


def test_insar_get_bursts_error(auto_title, caplog):
    input_dict_path = "sar/example_inputs/input_dict_error.json"
    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)

    with pytest.raises(Exception) as exc_info:
        exec_proc(
            [sys.executable, repository_root / "sar/get_bursts.py", repo_directory / input_dict_path],
            cwd=tmp_dir,
            write_output=False,
        )
    needle = "Is the end time intentionally put in the very beginning of that day?"
    assert any(needle in record.message for record in caplog.records)


def test_insar_get_bursts_crs_error(auto_title, caplog):
    input_dict_path = "sar/example_inputs/input_dict_2018_vh_new_spatial_extent_utm_error.json"
    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)

    with pytest.raises(Exception) as exc_info:
        exec_proc(
            [sys.executable, repository_root / "sar/get_bursts.py", repo_directory / input_dict_path],
            cwd=tmp_dir,
            write_output=False,
        )
    needle = "spatial_extent should be LatLon"
    assert any(needle in record.message for record in caplog.records)


@pytest.mark.parametrize(
    "script",
    [
        "sar_coherence_parallel.py",
        "sar_interferogram.py",
    ],
)
def test_insar_unknown_burst_id_error(script, auto_title, caplog):
    # Parameters from j-26112710445542af9df4a73e54b5d227: burst_id is not in the CDSE catalogue
    input_dict_path = "sar/example_inputs/input_dict_unknown_burst_id_error.json"
    tmp_dir = Path(repository_root / slugify(auto_title).replace("tests_", "tests/tmp_")).absolute()
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(exist_ok=True)

    with pytest.raises(Exception, match="Process returned error status code"):
        exec_proc(
            [sys.executable, repository_root / "sar" / script, repo_directory / input_dict_path],
            cwd=tmp_dir,
            write_output=False,
        )
    needle = "No bursts found in the CDSE catalogue for burst_id=131437"
    assert any(needle in record.message for record in caplog.records)
