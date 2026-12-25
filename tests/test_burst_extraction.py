import threading

from sar.utils import burst_extraction


def _burst(date, product):
    return {
        "ParentProductName": product,
        "BeginningDateTime": date,
        "BurstId": 329488,
        "DatatakeID": 142394,
    }


def test_stage_bursts_extracts_concurrently_in_catalogue_order(tmp_path, monkeypatch):
    bursts = [
        _burst("2018-01-28T06:27:13.123456Z", "S1A_product"),
        _burst("2018-02-03T06:26:31.123456Z", "S1B_product"),
    ]
    # Both extractions and orbit staging must be running to pass the barrier.
    barrier = threading.Barrier(3, timeout=5)

    def extract(cmd, **kwargs):
        barrier.wait()
        product = cmd[cmd.index("-n") + 1]
        return 0, f"out_path: {tmp_path / product / 'manifest.safe'}\n"

    def prestage(bursts):
        barrier.wait()

    monkeypatch.setattr(burst_extraction, "exec_proc_retried", extract)
    monkeypatch.setattr(burst_extraction, "prestage_orbit_files", prestage)

    # Duplicate catalogue entries still produce paths in the original order,
    # while the extractor only runs once per unique burst.
    paths = burst_extraction.stage_bursts(bursts + bursts[:1], "VH", "IW2", tmp_path)
    expected = [tmp_path / product / "manifest.safe" for product in ["S1A_product", "S1B_product"]]
    assert paths == expected + expected[:1]


def test_extract_burst_reuses_existing_safe(tmp_path, monkeypatch):
    burst = _burst("2018-01-28T06:27:13.472914Z", "S1A_product")
    manifest = tmp_path / "S1A_SLC_20180128T062713_329488_IW2_VH_142394.SAFE" / "manifest.safe"
    manifest.parent.mkdir()
    manifest.touch()

    def extract(*args, **kwargs):
        raise AssertionError("Existing burst should be reused without calling the extractor")

    monkeypatch.setattr(burst_extraction, "exec_proc_retried", extract)
    monkeypatch.setattr(burst_extraction, "prestage_orbit_files", lambda bursts: None)
    assert burst_extraction.stage_bursts([burst], "VH", "IW2", tmp_path) == [manifest]


def test_extract_burst_falls_back_to_extractor_for_older_catalogue_record(tmp_path, monkeypatch):
    burst = {"ParentProductName": "S1A_product", "BurstId": 329488}
    manifest = tmp_path / "SAFE" / "manifest.safe"
    monkeypatch.setattr(burst_extraction, "exec_proc_retried", lambda *a, **k: (0, f"out_path: {manifest}\n"))
    monkeypatch.setattr(burst_extraction, "prestage_orbit_files", lambda bursts: None)
    assert burst_extraction.stage_bursts([burst], "VH", "IW2", tmp_path) == [manifest]
