"""Package an original CDSE GRD product for downstream SNAP processing."""

import argparse
import hashlib
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

import pystac

from sar.utils.workflow_utils import (
    repo_directory,
    robust_requests_session,
    setup_insar_environment,
    snap_extra_arguments,
)


def find_product(name: str) -> dict:
    if not re.fullmatch(r"S1[A-Z]_[A-Z0-9]{2}_GRD[FHM]_1[A-Z0-9]{3}_[A-Z0-9_]+\.SAFE", name):
        raise ValueError("Expected a Sentinel-1 GRD product name ending in .SAFE")
    response = robust_requests_session.get(
        "https://catalogue.dataspace.copernicus.eu/odata/v1/Products",
        params={"$filter": f"Collection/Name eq 'SENTINEL-1' and Name eq '{name}' and Online eq true"},
        timeout=60,
    )
    response.raise_for_status()
    products = response.json()["value"]
    if len(products) != 1:
        raise ValueError(f"Expected one online product for {name}, found {len(products)}")
    product = products[0]
    path = product["S3Path"]
    if not re.fullmatch(r"/eodata/Sentinel-1/SAR/[A-Za-z0-9_/-]+/" + re.escape(name), path):
        raise ValueError(f"Unexpected GRD location: {path}")
    return product


def download_safe(product: dict, safe: Path):
    subprocess.run(
        [
            "s5cmd",
            "--endpoint-url",
            os.environ["AWS_ENDPOINT_URL_S3"],
            "-r",
            "5",
            "cp",
            f"s3:/{product['S3Path']}/*",
            f"{safe}/",
        ],
        check=True,
    )


def verify_safe(safe: Path):
    if not (safe / "manifest.safe").is_file() or not any((safe / "measurement").glob("*.tiff")):
        raise ValueError(f"Missing manifest or measurements in {safe}")
    manifest = ET.parse(safe / "manifest.safe")
    streams = manifest.findall(".//{*}byteStream")
    if not streams:
        raise ValueError("Empty SAFE manifest")
    for stream in streams:
        location = stream.find("{*}fileLocation")
        if location is None:
            raise ValueError("Missing SAFE file location")
        path = (safe / location.attrib["href"]).resolve()
        if not path.is_relative_to(safe.resolve()) or not path.is_file():
            raise ValueError(f"Invalid or missing SAFE file: {path}")
        checksum = stream.find("{*}checksum")
        if checksum is not None and checksum.get("checksumName") == "MD5":
            with path.open("rb") as source:
                digest = hashlib.file_digest(source, "md5").hexdigest()
            if digest != (checksum.text or "").lower():
                raise ValueError(f"Checksum mismatch: {path}")


def package_safe(product: dict, safe: Path, output: Path, region: str | None = None, polarization: str = "VV"):
    if region and not re.fullmatch(r"[0-9]+,[0-9]+,[1-9][0-9]*,[1-9][0-9]*", region):
        raise ValueError("Expected pixel region x,y,width,height")
    verify_safe(safe)
    output.mkdir()
    archive = output / safe.with_suffix(".zip").name
    with ZipFile(archive, "w", compression=ZIP_STORED) as target:
        # SNAP 12 needs explicit directory entries to discover measurements inside the ZIP.
        target.write(safe, safe.name)
        for path in sorted(safe.rglob("*")):
            target.write(path, path.relative_to(safe.parent))

    geometry = product["GeoFootprint"]
    start, end = (datetime.fromisoformat(product["ContentDate"][key]) for key in ("Start", "End"))
    item = pystac.Item(
        id=safe.stem,
        geometry=geometry,
        bbox=pystac.utils.geometry_to_bbox(geometry),
        datetime=start,
        properties={"cdse:product_id": product["Id"]},
        start_datetime=start,
        end_datetime=end,
    )
    collection = pystac.Collection(
        id="sentinel1-grd",
        description="Original Sentinel-1 GRD SAFE in native radar geometry.",
        extent=pystac.Extent.from_items([item]),
        license="other",
    )
    collection.add_link(pystac.Link("license", "https://dataspace.copernicus.eu/terms-and-conditions"))
    collection.add_item(item)
    collection.set_self_href(str((output / "collection.json").resolve()))
    item.set_self_href(str((output / f"{item.id}.json").resolve()))
    item.add_asset("safe", pystac.Asset(str(archive.resolve()), media_type="application/zip", roles=["data"]))
    if region:
        subset = output.resolve() / f"{safe.stem}_{polarization}.tif"
        subprocess.run(
            [
                "gpt",
                str(repo_directory / "snap_graphs/grd_uncalibrated.xml"),
                *snap_extra_arguments,
                f"-Pinput_filename={safe.resolve() / 'manifest.safe'}",
                f"-Poutput_filename={subset}",
                f"-Ppolarization={polarization}",
                f"-Pregion={region}",
            ],
            check=True,
        )
        if not subset.is_file():
            raise RuntimeError("SNAP did not create the requested amplitude subset")
        item.add_asset("amplitude", pystac.Asset(str(subset), media_type=pystac.MediaType.GEOTIFF, roles=["data"]))
    collection.make_all_asset_hrefs_relative()
    collection.save(catalog_type=pystac.CatalogType.SELF_CONTAINED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--region")
    parser.add_argument("--polarization", choices=["VV", "VH", "HH", "HV"], default="VV")
    args = parser.parse_args()
    name = args.name
    product = find_product(name)
    setup_insar_environment()
    with TemporaryDirectory() as work:
        safe = Path(work) / name
        download_safe(product, safe)
        package_safe(product, safe, Path("results"), args.region, args.polarization)


if __name__ == "__main__":
    main()
