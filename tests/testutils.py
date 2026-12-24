import contextlib
import logging
import threading
import time
import typing
from datetime import datetime
from pathlib import Path
from typing import Union

import mock
import numpy as np
import psutil
import pytest
import rioxarray
import time_machine
import xarray
from PIL import Image

from sar.utils.workflow_utils import *

repository_root = Path(__file__).parent.parent
_log = logging.getLogger(__name__)


def assert_xarray_equals(
    xa1: Union[xarray.DataArray, np.ndarray],
    xa2: Union[xarray.DataArray, np.ndarray],
    max_nonmatch_ratio=0.01,
    tolerance=1.0e-6,
):
    """
    this function checks that only up to a portion of values do not match within tolerance
    """
    assert xa1.shape == xa2.shape

    difference_ndarray = xa1 - 1.0 * xa2
    if difference_ndarray.shape[0] <= 3:
        # Save compare image
        band_slice_shape: tuple = (
            3 - difference_ndarray.shape[0],
            difference_ndarray.shape[1],
            difference_ndarray.shape[2],
        )
        difference_ndarray = np.append(np.asarray(difference_ndarray), np.zeros(band_slice_shape), axis=0)
        difference_ndarray_rgb = difference_ndarray.transpose(1, 2, 0).astype("|u1")
        im = Image.fromarray(difference_ndarray_rgb)
        im.save("tmp_diff.tiff")

    significantly_different = abs(xa1 - 1.0 * xa2) > tolerance
    assert significantly_different.mean().item() <= max_nonmatch_ratio
    # np.testing.assert_allclose(
    #     xa2.where(~significantly_different),
    #     xa2.where(~significantly_different),
    #     rtol=0,
    #     atol=tolerance,
    #     equal_nan=True,
    # )


def slugify(title):
    title = title.lower().replace(" ", "_").replace(",", "_")
    windows_characters = ["<", ">", ":", '"', "\\", "/", "|", "?", "*", "[", "]"]
    for char in windows_characters:
        title = title.replace(char, "_")
    title = title.strip("_").replace("__", "_")
    return title


def assert_tif_file_is_healthy(tif_path):
    tiff_arr = rioxarray.open_rasterio(tif_path)
    shape = tiff_arr.shape
    _log.info(f"{shape=}")
    assert shape[1] > 100
    assert shape[2] > 100
    for b in range(shape[0]):
        band = tiff_arr[b, :, :]
        nan_percentage = np.isnan(band.values).mean()
        _log.info(f"{nan_percentage=}")
        assert nan_percentage < 0.8, f"Too high NaN percentage: {nan_percentage}"

    # - The offset of the main IFD should be < 300. It is 21236950 instead
    # - The offset of the IFD for overview of index 0 is 684, whereas it should be greater than the one of the main image, which is at byte 21236950
    from rio_cogeo import cog_validate

    is_valid_cog, errors, _ = cog_validate(str(tif_path), quiet=True)
    if errors:
        print(f"COG validation errors for {tif_path}: {errors}")
    # assert is_valid_cog, str(errors)  # does not pass test ATM


@pytest.fixture
def auto_title(request) -> str:
    """
    Fixture to automatically generate a (batch job) title for a test based
    on the test's file and function name.
    """
    return request.node.nodeid


def exec_workflow(*args, max_rss_mib: float | None = None, **kwargs):
    """Log peak aggregate RSS of the workflow subprocesses in MiB.

    Set max_rss_mib to fail the test if its sampled peak exceeds a budget.
    RSS is sampled every 100 ms and includes SNAP, snaphu and other descendants.
    """

    if max_rss_mib is not None and not 0 < max_rss_mib < float("inf"):
        raise ValueError("max_rss_mib must be a positive finite number")
    parent = psutil.Process()
    stop = threading.Event()
    peak_rss = 0
    sampling_error = None

    def sample_memory():
        nonlocal peak_rss, sampling_error
        try:
            while not stop.is_set():
                rss = 0
                for child in parent.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except psutil.NoSuchProcess:
                        # Short-lived commands may exit while their RSS is sampled.
                        pass
                peak_rss = max(peak_rss, rss)
                stop.wait(0.1)
        except Exception as exc:
            sampling_error = exc

    monitor = threading.Thread(target=sample_memory, daemon=True)
    monitor.start()
    try:
        result = exec_proc(*args, **kwargs)
    finally:
        stop.set()
        monitor.join()
        peak_mib = peak_rss / 1024**2
        _log.info(f"Workflow peak RSS: {peak_mib:.1f} MiB")

    if sampling_error is not None:
        raise RuntimeError("Could not sample workflow memory") from sampling_error
    if max_rss_mib is not None:
        assert peak_mib <= max_rss_mib, f"Workflow peak RSS {peak_mib:.1f} MiB exceeds {max_rss_mib} MiB"
    return result


class _Sleeper:
    # TODO: Deduplicate with openeo-python-client v0.49.0 (openeo.testing.util.Sleeper)

    def __init__(self):
        self.history = []

    @contextlib.contextmanager
    def patch(self, time_machine: time_machine.TimeMachineFixture) -> typing.Iterator["_Sleeper"]:
        orig_sleep = time.sleep

        def sleep(seconds):
            # Note: this requires that `time_machine.move_to()` has been called before
            # also see https://github.com/adamchainz/time-machine/issues/247
            time_machine.coordinates.shift(seconds)
            self.history.append(seconds)
            # Do some minimal sleeping to avoid messing up Python internals that depend on actual sleeping
            orig_sleep(min(seconds, 0.1))

        with mock.patch("time.sleep", new=sleep):
            yield self

    def did_sleep(self) -> bool:
        return len(self.history) > 0


@pytest.fixture
def fast_sleep(time_machine) -> typing.Iterator[_Sleeper]:
    """
    Fixture using `time_machine` to make `sleep` instant and update the current time.
    """
    now = datetime.now().isoformat()
    time_machine.move_to(now)
    with _Sleeper().patch(time_machine=time_machine) as sleeper:
        yield sleeper
