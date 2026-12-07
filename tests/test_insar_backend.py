import json
import logging
import re

import rioxarray
from openeo.internal.graph_building import PGNode
from openeo.rest.stac_resource import StacResource
from testutils import *

#
# This test file is executed manually for the moment.
# It is serves as a scratchpad for testing purposes.
#

_log = logging.getLogger(__name__)
local_openEO = False


def get_connection():
    import openeo

    # url = "https://openeo.stag.eu-nl.openeo-int.v1.dataspace.copernicus.eu/"  # OTC
    # url = "https://openeo-staging.dataspace.copernicus.eu/"
    url = "https://openeo.dataspace.copernicus.eu"
    # url = "http://127.0.0.1:8080"
    basic_connection = openeo.connect(url)
    if "//127.0.0.1" in basic_connection.root_url:
        # Start local openEO by running:
        #    minikube start
        #    local.py
        # https://github.com/Open-EO/openeo-geopyspark-driver/blob/master/docs/calrissian-cwl.md#kubernetes-setup
        return basic_connection.authenticate_basic("openeo", "openeo")
    else:
        return basic_connection.authenticate_oidc()

cwl_prefix = "https://raw.githubusercontent.com/cloudinsar/s1-workflows/refs/heads/main/"

@pytest.mark.skip(reason="TODO: Log into openEO backend")
@pytest.mark.parametrize(
    "cwl_path",
    [
        "cwl/sar_coherence.cwl",
    ],
)
@pytest.mark.parametrize(
    "input_dict_path",
    [
        # "sar/example_inputs/input_dict_2018_vh_new.json",
        # "sar/example_inputs/input_dict_whole_2023_new.json",
        "sar/example_inputs/input_dict_2024_vv_new.json",
        # "sar/example_inputs/input_dict_xepcoh_new.json",
    ],
)
def test_georeferenced_new_sar(cwl_path, input_dict_path, auto_title):
    import openeo
    now = datetime.now()
    tmp_dir = Path(repository_root / slugify(auto_title + "_" + str(now)).replace("tests_", "tests/tmp_")).absolute()
    tmp_dir.mkdir(exist_ok=True)

    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())
    cwl = Path(repository_root / cwl_path).read_text()
    # stac_resource = StacResource(graph=PGNode("run_cwl_to_stac", namespace=None, arguments={
    #     "cwl": cwl,
    #     # "cwl_url": "https://raw.githubusercontent.com/cloudinsar/s1-workflows/refs/heads/main/" + cwl_path,
    #     "context": input_dict,
    # }), connection=get_connection())
    datacube = get_connection().datacube_from_process(
        "run_udf",
        data=None,
        udf=cwl,
        runtime="EOAP-CWL",
        context=input_dict,
    )

    if local_openEO:
        datacube = datacube.save_result(format="NetCDF")
        # datacube.download(tmp_dir / "result.nc")
        from openeogeotrellis.deploy.run_graph_locally import run_graph_locally
        datacube.print_json(file=tmp_dir / "process_graph.json", indent=2)

        run_graph_locally(tmp_dir / "process_graph.json", tmp_dir)
    else:
        stac_resource = datacube.save_result(format="GTiff")  #, options={"overviews": "OFF"})
        # stac_resource = stac_resource.export_workspace(
        #     workspace="insar-results-workspace",
        #     merge=f"{auto_title}_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}",
        # )
        job = stac_resource.create_job(title=auto_title)
        job.start_and_wait()
        job.get_results().download_files(tmp_dir)

        tif_paths = list(tmp_dir.glob("*.tif"))
        for tif_path in tif_paths:
            assert_tif_file_is_healthy(tif_path)


@pytest.mark.skip(reason="TODO: Log into openEO backend")
@pytest.mark.parametrize(
    "cwl_path",
    [
        "cwl/sar_interferogram.cwl",
    ],
)
@pytest.mark.parametrize(
    "input_dict_path",
    [
        # "sar/example_inputs/input_dict_whole_2023.json",
        # "sar/example_inputs/input_dict_2024_vv.json",
        # "sar/example_inputs/input_dict_2023.json",
        "sar/example_inputs/input_dict_2018_vh.json",
        # "sar/example_inputs/input_dict_salluit_2019_vv.json",  # Got OOM-killed
    ],
)
def test_georeferenced_sar(cwl_path, input_dict_path, auto_title):
    now = datetime.now()
    tmp_dir = Path(repository_root / slugify(auto_title + "_" + str(now)).replace("tests_", "tests/tmp_")).absolute()
    tmp_dir.mkdir(exist_ok=True)
    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())
    cwl = Path(repository_root / cwl_path).read_text()
    datacube = get_connection().datacube_from_process(
        "run_udf",
        data=None,
        udf=cwl,
        runtime="EOAP-CWL",
        context=input_dict,
    )

    if local_openEO:
        stac_resource = datacube.save_result(format="NetCDF")
        stac_resource.download(tmp_dir / "result.nc")
    else:
        stac_resource = datacube.save_result(format="GTiff") #, options={"overviews": "OFF"})
        # stac_resource = stac_resource.export_workspace(
        #     workspace="insar-results-workspace",
        #     merge=f"{auto_title}_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}",
        # )
        job = stac_resource.create_job(title=auto_title)
        job.start_and_wait()
        job.get_results().download_files(tmp_dir)

        tif_paths = list(tmp_dir.glob("*.tif"))
        for tif_path in tif_paths:
            assert_tif_file_is_healthy(tif_path)


@pytest.mark.skip(reason="TODO: Log into openEO backend")
@pytest.mark.parametrize(
    "input_dict_path",
    [
        "sar/example_inputs/input_dict_2018_vh_preprocessing.json",
        # "sar/example_inputs/input_dict_belgium_vv_vh_preprocessing.json",
        # "sar/example_inputs/input_dict_2024_vv_preprocessing.json",
    ],
)
def test_sar_preprocessing(input_dict_path, auto_title):
    input_dict = json.loads(Path(repo_directory / input_dict_path).read_text())

    now = datetime.now()
    tmp_dir = Path(repository_root / slugify(auto_title + "_" + str(now)).replace("tests_", "tests/tmp_")).absolute()
    tmp_dir.mkdir(exist_ok=True)
    cwl_path = "cwl/sar_slc_preprocessing.cwl"
    cwl = Path(repository_root / cwl_path).read_text()
    stac_resource = StacResource(graph=PGNode("run_cwl_to_stac", namespace=None, arguments={
        "cwl": cwl,
        "context": input_dict,
    }), connection=get_connection())
    # stac_resource = get_connection().datacube_from_process(
    #     "run_udf",
    #     data=None,
    #     udf=cwl,
    #     runtime="EOAP-CWL",
    #     context=input_dict,
    # )

    if local_openEO:
        # stac_resource.download(tmp_dir / "result.nc")
        # Run in the same process, so that we can check the output directly:
        from openeogeotrellis.deploy.run_graph_locally import run_graph_locally
        stac_resource.print_json(file=tmp_dir / "process_graph.json", indent=2)

        run_graph_locally(tmp_dir / "process_graph.json", tmp_dir)
    else:
        # stac_resource = stac_resource.export_workspace(
        #     workspace="insar-results-workspace",
        #     merge=f"{auto_title}_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}",
        # )
        job = stac_resource.create_job(
            title=auto_title,
            job_options={
                # "image-name": "python38-dev",
                "python-memory": "4000m",  # did also work with 3G
            },
        )
        job.start_and_wait()
        job.get_results().download_files(tmp_dir)

        tif_paths = list(tmp_dir.glob("*.tif"))
        for tif_path in tif_paths:
            assert_tif_file_is_healthy(tif_path)

        # The STAC root is only reported in the job logs: "result '<key>': generate_public_url()='...' generate_presigned_url()='...'"
        url = None
        for log in job.logs():
            match = re.search(
                r"result '[^']*collection\.json': .*?generate_presigned_url\(\)='([^']+)'", log["message"]
            )
            if match:
                url = match.group(1)
        assert url, "No collection.json result URL found in job logs"
        datacube_load = get_connection().load_stac(url)
        job = datacube_load.create_job(title=auto_title + " datacube_load")
        job.start_and_wait()
        job.get_results().download_files(tmp_dir)


@pytest.mark.skip(reason="TODO: Run against openEO backend to get result?")
def test_compare_raw_with_result():
    expect_result = Path(
        repository_root
        / "tests/tmp_test_insar.py_test_sar_preprocessing_input_dict0/S1_2images_slv_20180203T062631.tif"
    )
    actual_result = Path(
        repository_root
        / "tests/tmp_test_insar.py_test_sar_preprocessing_input_dict0/openeo_result_S1_2images_collection_slaves/openEO_2018-02-03Z.tif"
    )
    assert actual_result.exists()
    result = rioxarray.open_rasterio(actual_result)
    # keep only first 2 bands:
    result = result.isel(band=slice(0, 2))
    result = result.values

    assert expect_result.exists()
    expected = rioxarray.open_rasterio(expect_result)
    expected = expected.values
    assert_xarray_equals(result, expected)
