import sys

from testutils import *


def test_parse_date():
    parse_date("2025-11-26")
    parse_date("20251126")
    parse_date("2025-1-26")
    parse_date("2025-01-1")
    parse_date("2024-08-09T00:00:00Z") # from the datetime picker in the openEO editor


def test_logging():
    setup_insar_environment()
    # print("Test print statement.")
    logging.info("This is an info message.")
    logging.warning("This is a warning message.")
    logging.error("This is an error message.")
    # print("print should log as info")
    # print("Print should not crash on extra arguments", 123, {"key": "value"})
    # print("print should not crash with file redirect", file=sys.stderr)  # not sure if this is enough

def test_exec_proc_retried(fast_sleep):
    # Change the threshold in random_fail.py to do a propper test.
    exec_proc_retried([sys.executable, repository_root / "tests/random_fail.py"])


_BURST_20230111 = {
    "ParentProductName": "S1A_IW_SLC__1SDV_20230111T170832_20230111T170859_046739_059A6C_8895.SAFE",
    "BeginningDateTime": "2023-01-11T17:08:57.382739Z",
    "EndingDateTime": "2023-01-11T17:08:58.282599Z",
}


def test_prestage_orbit_file(tmp_path):
    from sar.utils.orbit_files import prestage_orbit_file

    setup_insar_environment()
    orbit_file = prestage_orbit_file(_BURST_20230111, auxdata_path=tmp_path)
    assert orbit_file == (
        tmp_path
        / "Orbits/Sentinel-1/POEORB/S1A/2023/01/S1A_OPER_AUX_POEORB_OPOD_20230131T080951_V20230110T225942_20230112T005942.EOF"
    )
    assert orbit_file.stat().st_size > 1_000_000
    assert [p.name for p in orbit_file.parent.iterdir()] == [orbit_file.name]


def test_prestage_orbit_file_month_boundary(tmp_path):
    from sar.utils import orbit_files

    burst = dict(
        _BURST_20230111, BeginningDateTime="2023-02-01T00:02:00.000000Z", EndingDateTime="2023-02-01T00:02:01.000000Z"
    )
    product = {"Name": "S1A_OPER_AUX_POEORB_OPOD_X.EOF", "S3Path": "/eodata/x"}
    with (
        mock.patch.object(orbit_files, "find_orbit_product", return_value=product),
        mock.patch.object(orbit_files, "_download_from_s3", side_effect=lambda s3, dest: dest.write_text("orbit")),
    ):
        orbit_files.prestage_orbit_file(burst, auxdata_path=tmp_path)
    for month in ["01", "02"]:
        assert (tmp_path / f"Orbits/Sentinel-1/POEORB/S1A/2023/{month}/S1A_OPER_AUX_POEORB_OPOD_X.EOF").exists()


def test_prestage_orbit_files_failure_is_not_fatal(tmp_path, caplog):
    from sar.utils import orbit_files

    with mock.patch.object(orbit_files, "find_orbit_product", side_effect=ConnectionError("CDSE down")):
        orbit_files.prestage_orbit_files([_BURST_20230111], auxdata_path=tmp_path)
    assert "Could not pre-stage orbit file" in caplog.text
    assert not (tmp_path / "Orbits").exists()


def test_snap_respects_nested_cgroup_memory_limit(monkeypatch):
    from sar.utils import workflow_utils

    files = {
        "/proc/self/cgroup": "0::/example/scope",
        "/sys/fs/cgroup/example/scope/memory.max": "max",
        "/sys/fs/cgroup/example/memory.max": str(7000 * 1024**2),
        "/sys/fs/cgroup/memory.max": "max",
    }

    def read_text(path):
        try:
            return files[str(path)]
        except KeyError:
            raise FileNotFoundError(path)

    monkeypatch.setattr(workflow_utils.Path, "read_text", read_text)
    assert workflow_utils.get_container_memory_limit_bytes() == 7000 * 1024**2
    assert workflow_utils.get_snap_xmx_arguments() == ["-J-Xmx4900M"]


def test_exec_workflow_checks_descendant_memory_budget():
    # Allocate memory in a grandchild, so monitoring only the immediate child would miss it.
    grandchild = "import time; data = bytearray(32 * 1024**2); time.sleep(0.5)"
    child = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {grandchild!r}], check=True)"
    with pytest.raises(AssertionError, match="Workflow peak RSS .* exceeds 32 MiB"):
        exec_workflow([sys.executable, "-c", child], max_rss_mib=32)
