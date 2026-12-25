from types import SimpleNamespace

import numpy as np
import pytest
from osgeo import gdal, osr

from sar.utils import tiff_to_gtiff


@pytest.mark.parametrize(
    "epsg, transform, output_epsg",
    [(32631, (100, 10, 0, 1000, 0, -10), 32631), (4326, (0, 1, 0, 0, 0, 1), 3857)],
)
def test_split_tiff_bands(tmp_path, monkeypatch, epsg, transform, output_epsg):
    input_path = tmp_path / "source.tif"
    source = gdal.GetDriverByName("GTiff").Create(str(input_path), 400, 100, 2, gdal.GDT_Float32)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    source.SetSpatialRef(srs)
    source.SetGeoTransform(transform)
    data = np.arange(40000, dtype=np.float32).reshape(100, 400)
    source.GetRasterBand(1).WriteArray(data)
    source.GetRasterBand(2).WriteArray(-data)
    source = None

    band_metadata = """
    <Root><Image_Interpretation>
      <Spectral_Band_Info><BAND_INDEX>0</BAND_INDEX><BAND_NAME>i_IW2_VV_mst_09Aug2024</BAND_NAME></Spectral_Band_Info>
      <Spectral_Band_Info><BAND_INDEX>1</BAND_INDEX><BAND_NAME>q_IW2_VV_mst_09Aug2024</BAND_NAME></Spectral_Band_Info>
    </Image_Interpretation></Root>
    """
    tag = SimpleNamespace(tag=65000, values=band_metadata)
    monkeypatch.setattr(tiff_to_gtiff.exifread, "process_file", lambda f: {"Image OwnerName": tag})

    paths = tiff_to_gtiff.tiff_to_gtiff(input_path, str(tmp_path / "<band_name>.tif"), tiff_per_band=True)
    assert paths == [str(tmp_path / "i_VV.tif"), str(tmp_path / "q_VV.tif")]
    for path, name, expected in zip(paths, ["i_VV", "q_VV"], [data, -data]):
        output = gdal.Open(path)
        assert output.RasterCount == 1
        assert output.GetRasterBand(1).GetDescription() == name
        assert int(output.GetSpatialRef().GetAuthorityCode(None)) == output_epsg
        assert output.GetGeoTransform() == transform
        np.testing.assert_array_equal(output.ReadAsArray(), expected)
