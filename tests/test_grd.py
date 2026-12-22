import json
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pystac
import pytest

from sar import sar_grd_processing as grd

NAME = json.loads((Path(__file__).parents[1] / "examples/grd.json").read_text())["product_name"]
PRODUCT = {
    "Id": "test-id",
    "S3Path": f"/eodata/Sentinel-1/SAR/IW_GRDH_1S/2025/06/01/{NAME}",
    "ContentDate": {"Start": "2025-06-01T00:00:22Z", "End": "2025-06-01T00:00:47Z"},
    "GeoFootprint": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
}


@pytest.fixture
def safe(tmp_path):
    root = tmp_path / NAME
    (root / "measurement").mkdir(parents=True)
    (root / "measurement/vv.tiff").write_bytes(b"abc")
    (root / "annotation/calibration").mkdir(parents=True)
    (root / "annotation/calibration/noise.xml").write_bytes(b"<noise/>")
    (root / "manifest.safe").write_text(
        '<manifest><byteStream><fileLocation href="./measurement/vv.tiff"/>'
        '<checksum checksumName="MD5">900150983cd24fb0d6963f7d28e17f72</checksum></byteStream>'
        '<byteStream><fileLocation href="./annotation/calibration/noise.xml"/></byteStream></manifest>'
    )
    return root


def test_native_safe(safe, tmp_path, monkeypatch):
    response = Mock()
    response.json.return_value = {"value": [PRODUCT]}
    monkeypatch.setattr(grd.robust_requests_session, "get", Mock(return_value=response))
    output = tmp_path / "results"
    grd.package_safe(grd.find_product(NAME), safe, output)
    collection = pystac.Collection.from_file(str(output / "collection.json"))
    (item,) = collection.get_items()
    assert item.bbox == [0, 0, 1, 1]
    assert item.properties["cdse:product_id"] == PRODUCT["Id"]
    assert item.assets["safe"].href == f"./{safe.stem}.zip"
    with ZipFile(item.assets["safe"].get_absolute_href()) as archive:
        assert archive.getinfo(f"{NAME}/measurement/").is_dir()
        assert {k: archive.read(k) for k in archive.namelist() if not k.endswith("/")} == {
            str(p.relative_to(tmp_path)): p.read_bytes() for p in safe.rglob("*") if p.is_file()
        }


def test_invalid_safe(safe):
    (safe / "annotation/calibration/noise.xml").unlink()
    with pytest.raises(ValueError, match="missing SAFE file"):
        grd.verify_safe(safe)
    (safe / "measurement/vv.tiff").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        grd.verify_safe(safe)


@pytest.mark.parametrize("name", [NAME.replace("GRDH", "SLC_"), "../" + NAME, "x' or true"])
def test_invalid_name(name):
    with pytest.raises(ValueError, match="GRD product name"):
        grd.find_product(name)


def test_invalid_region(safe, tmp_path):
    with pytest.raises(ValueError, match="pixel region"):
        grd.package_safe(PRODUCT, safe, tmp_path / "results", region="1,2,-3,4")


def test_snap_native_pixels(tmp_path, monkeypatch):
    """Opt in with a locally staged example product and SNAP on PATH."""
    import os

    source = os.environ.get("S1_GRD_EXAMPLE_SAFE")
    if not source:
        pytest.skip("Set S1_GRD_EXAMPLE_SAFE to the unpacked examples/grd.json product")
    import numpy as np
    import rasterio

    safe = Path(source)
    assert safe.name == NAME
    monkeypatch.chdir(tmp_path)
    grd.package_safe(PRODUCT, safe, Path("results"), region="10000,5000,256,256")
    with rasterio.open(next((safe / "measurement").glob("*-vv-*.tiff"))) as src:
        expected = src.read(1, window=((5000, 5256), (10000, 10256)))
    with rasterio.open(next(Path("results").glob("*.tif"))) as result:
        actual = result.read(1)
    assert actual.dtype == expected.dtype
    np.testing.assert_array_equal(actual, expected)
