# Native Sentinel-1 GRD for SNAP

Choose one online Sentinel-1 GRD product in CDSE and copy its full name, including
`.SAFE`, into [examples/grd.json](../examples/grd.json). Each job downloads the full
product, including all polarizations. Allow disk space for both the staged product
and its ZIP plus any subset.

The workflow checks manifest references and available MD5 checksums, then packages
the files under their original SAFE directory. The ZIP container is created locally.
The STAC footprint describes the scene. The measurements retain native ground-range
geometry without calibration, noise removal, terrain correction or resampling.

## Run locally

From the repository root, with CDSE S3 credentials in `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`, build the image once and run the tool.

```bash
docker build -f OpenEO_Dockerfile -t ghcr.io/cloudinsar/openeo_insar:grd-local .
cwltool --preserve-environment=AWS_ACCESS_KEY_ID \
        --preserve-environment=AWS_SECRET_ACCESS_KEY \
        cwl/sar_grd_processing.cwl examples/grd.json
```

With the Python package installed and `s5cmd` and SNAP GPT on PATH, you can
also run `python -m sar.sar_grd_processing PRODUCT_NAME.SAFE` in an empty directory.

Open the ZIP in SNAP or unpack it and pass `manifest.safe` to your own GPT graph.
The STAC collection in `results/collection.json` links to the ZIP through the
`safe` asset.

## Optional amplitude window

Add `"region": "10000,5000,256,256"` and `"polarization": "VV"` to the input JSON
to run [the example graph](../snap_graphs/grd_uncalibrated.xml). The four integers
are zero-based pixel column, row, width and height. Choose a polarization present
in the SAFE. The additional `amplitude` asset is a TIFF in radar geometry.

## Run through openEO

For a backend supporting `run_cwl_to_stac`, publish the built image and replace
`grd-local` in the CWL with its published tag. The runner needs CDSE S3 access.
Use the repository's STAC result pattern with an authenticated connection.

```python
import json
from pathlib import Path

from openeo.internal.graph_building import PGNode
from openeo.rest.stac_resource import StacResource

graph = PGNode("run_cwl_to_stac", namespace=None, arguments={
    "cwl": Path("cwl/sar_grd_processing.cwl").read_text(),
    "context": json.loads(Path("examples/grd.json").read_text()),
})
result = StacResource(graph=graph, connection=connection)
job = result.create_job(title="Native Sentinel-1 GRD")
job.start_and_wait()
job.get_results().download_files("grd-results")
```
