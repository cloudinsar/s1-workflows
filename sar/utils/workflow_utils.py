import json
import logging.config
import math
import os
import re
import shlex
import socket
import subprocess
import urllib
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests.adapters
from reretry import retry
from urllib3 import Retry

_log = logging.getLogger(__name__)

# __file__ could have exotic values in Docker:
# __file__ == /src/./OpenEO_insar.py
# __file__ == //./src/OpenEO_insar.py
# So we do a lot of normalization:
repo_directory = Path(os.path.dirname(os.path.normpath(__file__).replace("//", "/"))).parent.parent.absolute()
_log.info("repo_directory: " + str(repo_directory))


urllib_retry = Retry(total=15, backoff_factor=2, status_forcelist=Retry.RETRY_AFTER_STATUS_CODES | {500, 502, 504})
adapter = requests.adapters.HTTPAdapter(max_retries=urllib_retry)
robust_requests_session = requests.Session()
# noinspection HttpUrlsUsage
robust_requests_session.mount("http://", adapter)
robust_requests_session.mount("https://", adapter)


def setup_insar_environment():
    # Could save 120Mb of ram by using python-json-logger instead.
    from openeo_driver.util.logging import (
        LOG_HANDLER_STDERR_JSON,
        LOGGING_CONTEXT_BATCH_JOB,
        get_logging_config,
        setup_logging,
    )

    # Remove any existing handlers configured by default
    logger = logging.getLogger()
    while logger.hasHandlers():
        logger.removeHandler(logger.handlers[0])

    setup_logging(
        get_logging_config(
            root_handlers=[LOG_HANDLER_STDERR_JSON],
            context=LOGGING_CONTEXT_BATCH_JOB,
            root_level=os.environ.get("OPENEO_LOGGING_THRESHOLD", "INFO"),
        ),
        capture_unhandled_exceptions=False,  # not needed anymore, as we have a try catch around everything
    )

    if "AWS_ACCESS_KEY_ID" not in os.environ and os.path.exists(repo_directory / "notebooks/CDSE_SECRET"):
        # same credentials as in the notebooks
        with open(repo_directory / "notebooks/CDSE_SECRET", "r") as cdse_secret_file:
            lines = cdse_secret_file.read().strip().splitlines()
        if len(lines) == 1:
            os.environ["AWS_ACCESS_KEY_ID"] = lines[0].split(":")[0].strip()
            os.environ["AWS_SECRET_ACCESS_KEY"] = lines[0].split(":")[1].strip()
        else:
            os.environ["AWS_ACCESS_KEY_ID"] = lines[0].split(":")[1].strip()
            os.environ["AWS_SECRET_ACCESS_KEY"] = lines[1].split(":")[1].strip()
    if not "AWS_ENDPOINT_URL_S3" in os.environ:
        os.environ["AWS_ENDPOINT_URL_S3"] = "https://eodata.dataspace.copernicus.eu"

    if "AWS_ACCESS_KEY_ID" not in os.environ:
        raise Exception("AWS_ACCESS_KEY_ID should be set in environment")

    # GPT means "Graph Processing Toolkit" in this context
    if subprocess.run(["which", "gpt"]).returncode != 0 and os.path.exists("/usr/local/esa-snap/bin/gpt"):
        _log.info("adding SNAP to PATH")  # needed when running outside of docker
        os.environ["PATH"] = os.environ["PATH"] + ":/usr/local/esa-snap/bin"


def get_cgroup_v2_paths() -> List[Path]:
    """Find the process's cgroup and its ancestors, including a systemd scope on a host."""
    root = Path("/sys/fs/cgroup")
    try:
        cgroup = next(
            (line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::")), ""
        )
    except OSError:
        cgroup = ""
    path = root / cgroup.lstrip("/")
    return [p for p in (path, *path.parents) if p == root or root in p.parents]


def get_container_memory_limit_bytes() -> Optional[int]:
    paths = [path / "memory.max" for path in get_cgroup_v2_paths()]
    paths.append(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
    limits = []
    for path in paths:
        try:
            value = path.read_text().strip()
        except OSError:
            continue
        # cgroup v1 reports a huge number when there is no limit
        if value.isdigit() and int(value) < 2**60:
            limits.append(int(value))
    return min(limits, default=None)


def get_snap_xmx_arguments() -> List[str]:
    """
    gpt.vmoptions in the Docker image defaults to -Xmx10G, which can exceed the pod memory limit.
    Java would then grow past the limit and get OOM-killed (exit code -9).
    Leave headroom for non-heap JVM memory, native libraries and the Python parent process.
    """
    limit = get_container_memory_limit_bytes()
    if limit is None:
        return []
    xmx_mb = int(limit * 0.7 / 1024 / 1024)
    return [f"-J-Xmx{xmx_mb}M"]


snap_extra_arguments = get_snap_xmx_arguments() + [
    "-J-Dsnap.dataio.bigtiff.compression.type=LZW",
    "-J-Dsnap.dataio.bigtiff.tiling.width=512",
    "-J-Dsnap.dataio.bigtiff.tiling.height=512",
    "-J-Dsnap.dataio.bigtiff.compression.quality=1.0",
    "-J-Dsnap.gpf.useFileTileCache=true",
    "-J-Dsnap.parallelism=2",
    "-J-Dsnap.dataio.gdal.creationoptions=COMPRESS=DEFLATE;TILED=TRUE",
    "-J-Dsnap.jai.defaultTileSize=128",
    "-J-Dsnap.jai.tileCacheSize=512",
]

origGetAddrInfo = socket.getaddrinfo

def getAddrInfoWrapper(host, port, family=0, socktype=0, proto=0, flags=0):
    return origGetAddrInfo(host, port, socket.AF_INET, socktype, proto, flags)


# Force ipv4 usege to avoid urllib getting stuck on requests
# replace the original socket.getaddrinfo by our version
socket.getaddrinfo = getAddrInfoWrapper


def date_from_burst(burst_path):
    return Path(burst_path).parent.name.split("_")[2]


def parse_date(date_str: str) -> datetime:
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}$", date_str):
        return datetime.strptime(date_str, "%Y-%m-%d")
    if re.match(r"^\d{4}\d{2}\d{2}$", date_str):
        return datetime.strptime(date_str, "%Y%m%d")
    if re.match(r"^\d{4}-\d{1,2}-\d{1,2}T\d{1,2}:\d{1,2}:\d{1,2}Z$", date_str):
        return datetime.strptime(date_str, "%Y-%m-%dT%H:%M:%SZ")
    try:
        return datetime.strptime(date_str, "%Y%m%dT%H%M%S")
    except ValueError:
        pass
    return datetime.strptime(date_str, "%Y-%m-%dT%H:%M:%S.%fZ")


def union_extents(a: list, b: list) -> list:
    """
    Union of two extents [minx, miny, maxx, maxy].
    """
    assert len(a) == 2
    assert len(b) == 2
    # check if not infinite first
    if not math.isinf(a[0]) and not math.isinf(a[1]):
        assert a[0] <= a[1], "Invalid extent: " + str(a)
    if not math.isinf(b[0]) and not math.isinf(b[1]):
        assert b[0] <= b[1], "Invalid extent: " + str(b)
    return [min(a[0], b[0]), max(a[1], b[1])]


def union_aabbox(a: list, b: list) -> list:
    """
    Union of two axis-aligned bounding boxes (AABBs).
    """
    return [
        min(a[0], b[0]),
        min(a[1], b[1]),
        max(a[2], b[2]),
        max(a[3], b[3]),
    ]


def parse_json_from_output(output_str: str) -> Dict[str, Any]:
    lines = output_str.split("\n")
    parsing_json = False
    json_str = ""
    # reverse order to get last possible json line
    for l in reversed(lines):
        if not parsing_json:
            if l.endswith("}"):
                parsing_json = True
        json_str = l + json_str
        if l.startswith("{"):
            break

    return json.loads(json_str)


def default_serializer(obj):
    """
    Function to handle JSON serialization of objects that cannot be natively serialized
    :param obj: object to seralize
    :return: JSON-compatible representation of object
    """
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError("Type %s not serializable" % type(obj))


def merge_two_dicts(x: dict, y: dict) -> dict:
    z = x.copy()  # start with keys and values of x
    z.update(y)  # modifies z with keys and values of y
    return z


def exec_proc(command, cwd=None, write_output=True, env=None):
    if isinstance(command, str):
        command_to_display = command
        command_list = shlex.split(command)
    else:
        command = list(map(lambda x: str(x), command))
        command_to_display = subprocess.list2cmdline(command)
        command_list = command
    if cwd is None:
        cwd = os.getcwd()
    elif not os.path.exists(cwd):
        raise Exception("cwd does not exist: " + str(cwd))

    if env is None:
        env = {}

    keys_values = env.items()
    # convert all values to strings:
    env = {str(key): str(value) for key, value in keys_values}
    new_env = merge_two_dicts(dict(os.environ), env)

    # print commands that can be pasted in the console
    _log.info(f'> cd {subprocess.list2cmdline([cwd])}')
    for key in env:
        _log.info(key + "=" + str(subprocess.list2cmdline([env[key], ""])[:-3]))
    _log.info("" + command_to_display)

    output = ""
    try:
        process = subprocess.Popen(
            command_list,
            cwd=cwd,
            universal_newlines=True,
            stderr=subprocess.STDOUT,
            stdout=subprocess.PIPE,
            env=new_env,
        )

        with process:
            if process.stdout is None:
                # Just to satisfy the static type checker:
                raise Exception("Process returned with no stdout")
            for line in process.stdout:
                if write_output:
                    _log.info(line)
                output += line
            ret = process.wait()

    except subprocess.CalledProcessError as ex:
        ret = ex.returncode
        output = ex.output
    except KeyboardInterrupt:
        # Allows to still write output
        ret = 1

    if ret != 0:
        if not write_output:
            _log.error(output)
        raise Exception("Process returned error status code: " + str(ret))
    return ret, output

@retry(exceptions=Exception, tries=4, delay=10, backoff=4, logger=_log)
def exec_proc_retried(command, cwd=None, write_output=True, env=None):
    return exec_proc(command, cwd=cwd, write_output=write_output, env=env)


def retrieve_bursts_with_id_and_iw(
        start_date: Optional[str],
        end_date: Optional[str],
        pol: Optional[str] = None,
        burst_id: Optional[int] = None,
        sbswath: Optional[str] = None,
        spatial_extent: Optional[dict] = None,
) -> List[Dict]:
    assert spatial_extent or burst_id, "spatial_extent or burst_id is required"
    if start_date and not "T" in start_date:
        start_date = f"{start_date}T00:00:00.000Z"
    if end_date and not "T" in end_date:
        end_date = f"{end_date}T23:59:59.000Z"
    filters = [
        f"ContentDate/Start ge {start_date}" if start_date else None,
        f"ContentDate/Start le {end_date}" if end_date else None,
        f"PolarisationChannels eq '{pol.upper()}'" if pol else None,
        f"BurstId eq {burst_id}" if burst_id else None,
        f"SwathIdentifier eq '{sbswath.upper()}'" if sbswath else None,
    ]
    if spatial_extent:
        se = spatial_extent
        epsg = 4326
        if "crs" in spatial_extent:
            epsg = int(spatial_extent["crs"].upper().replace("EPSG:", ""))
        wkt = f"SRID={epsg};POLYGON(({se['west']} {se['south']},{se['east']} {se['south']},{se['east']} {se['north']},{se['west']} {se['north']},{se['west']} {se['south']}))"
        print(f"Visualize WKT: https://wktmap.com/?wkt={urllib.parse.quote_plus(wkt)}")
        assert epsg == 4326, "spatial_extent should be LatLon"  # stac catalog would give: "Error during parsing at index <built-in method index of str object"
        filters.append(f"Data.CSC.Intersects(area=geography'{wkt}')")

    filters2 = list(filter(None, filters))
    page_size = 1000
    https_request = "https://catalogue.dataspace.copernicus.eu/odata/v1/Bursts?$filter=" + urllib.parse.quote(
        " and ".join(filters2)) + f"&$top={page_size}"
    print(https_request)
    response = robust_requests_session.get(https_request)
    response.raise_for_status()
    content = response.text

    bursts = json.loads(content)["value"]
    if len(bursts) >= page_size:
        raise Exception("Too many bursts found: " + str(len(bursts)))

    burst_ids = set([burst["BurstId"] for burst in bursts])
    if len(burst_ids) > 1:
        # Select one BurstId:
        lowest_burst_id = min(burst_ids)
        _log.info(f"{burst_ids=}, selecting one with lowest number: {lowest_burst_id}")
        bursts = list(filter(lambda x: x["BurstId"] == lowest_burst_id, bursts))

    return bursts

if __name__ == "__main__":
    # for testing
    setup_insar_environment()
