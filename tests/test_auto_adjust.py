"""auto_adjust: pure one-shot exposure and white-balance suggestions."""
import numpy as np
import pytest

from rbl.config.capture_config import PREVIEW_WB_MAX
from rbl.hardware.auto_adjust import grey_world_gains, suggest_exposure_us


def test_exposure_suggestion_scales_signal_to_the_target():
    raw = np.empty((100, 100), dtype=np.uint16)
    s = round((0.5 * 65535 - 1000) / 4)
    raw.flat[:100] = 1000
    raw.flat[100:] = 1000 + s
    before = raw.copy()

    suggested = suggest_exposure_us(raw, 16, 10_000, 32, 2_000_000_000)

    assert np.array_equal(raw, before)
    assert abs(suggested - 40_000) / 40_000 <= 0.001


def test_saturated_or_black_scenes_step_and_clamp():
    sat16 = np.zeros((100, 100), dtype=np.uint16)
    sat16.flat[:100] = 65535
    assert suggest_exposure_us(sat16, 16, 10_000, 32, 2_000_000_000) == 2_500

    flat = np.full((100, 100), 1000, dtype=np.uint16)
    assert suggest_exposure_us(flat, 16, 10_000, 32, 2_000_000_000) == 160_000
    assert suggest_exposure_us(flat, 16, 10_000, 32, 50_000) == 50_000

    assert suggest_exposure_us(sat16, 16, 100, 32, 2_000_000_000) == 32

    sat8 = np.zeros((100, 100), dtype=np.uint8)
    sat8.flat[:100] = 255
    assert suggest_exposure_us(sat8, 8, 10_000, 32, 2_000_000_000) == 2_500


_BAYER_SITES = {
    "RG": ((0, 0), ((0, 1), (1, 0)), (1, 1)),
    "BG": ((1, 1), ((0, 1), (1, 0)), (0, 0)),
    "GR": ((0, 1), ((0, 0), (1, 1)), (1, 0)),
    "GB": ((1, 0), ((0, 0), (1, 1)), (0, 1)),
}


def _make_bayer_mosaic(
    pattern: str, red: int, green: int, blue: int, low: int = 100
) -> np.ndarray:
    r_pos, g_positions, b_pos = _BAYER_SITES[pattern]
    mosaic = np.empty((200, 200), dtype=np.uint16)

    def _fill(pos: tuple[int, int], val: int) -> None:
        sub = np.full((100, 100), val, dtype=np.uint16)
        sub.flat[:100] = low
        mosaic[pos[0] :: 2, pos[1] :: 2] = sub

    _fill(r_pos, red)
    for gp in g_positions:
        _fill(gp, green)
    _fill(b_pos, blue)
    return mosaic


@pytest.mark.parametrize("pattern", ["RG", "BG", "GR", "GB"])
def test_grey_world_gains_read_each_bayer_pattern(pattern):
    mosaic = _make_bayer_mosaic(pattern, red=1100, green=2100, blue=4100)
    wb_r, wb_b = grey_world_gains(mosaic, pattern)
    assert wb_r == pytest.approx(2.0, abs=1e-9)
    assert wb_b == pytest.approx(0.5, abs=1e-9)

    swapped = _make_bayer_mosaic(pattern, red=4100, green=2100, blue=1100)
    wb_r_s, wb_b_s = grey_world_gains(swapped, pattern)
    assert wb_r_s == pytest.approx(0.5, abs=1e-9)
    assert wb_b_s == pytest.approx(2.0, abs=1e-9)


def test_grey_world_gains_clamp_and_guard():
    black_red = np.zeros((20, 20), dtype=np.uint16)
    black_red[0::2, 1::2] = 1000
    black_red[1::2, 0::2] = 1000
    black_red[1::2, 1::2] = 1000
    wb_r, wb_b = grey_world_gains(black_red, "RG")
    assert wb_r == 1.0
    assert wb_b == 1.0

    dim_red = _make_bayer_mosaic("RG", red=100, green=1000, blue=1000, low=0)
    wb_r_dim, _ = grey_world_gains(dim_red, "RG")
    assert wb_r_dim == PREVIEW_WB_MAX

    with pytest.raises(ValueError):
        grey_world_gains(dim_red, "XX")
