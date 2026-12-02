"""
auto_adjust.py
Pure one-shot exposure and white-balance calculations from a single raw frame.

WHY THIS EXISTS
---------------
Finding a usable exposure on a new beamline target by typing microseconds into
a number box is slow, and a raw colour Bayer frame looks green without white
balance. These functions compute one-shot choices made by the operator's click,
never continuous: the camera's own continuous auto exposure and auto gain stay
off, and Auto exposure is applied once as an ordinary recorded setting change.
White balance affects only the Preview (ADR 0008 decision 6).

Pure: NumPy arrays and numbers in, numbers out. Never modifies its input. No
Qt, no clock, no I/O.
"""
import numpy as np

from rbl.config.capture_config import (
    AUTO_EXPOSURE_MAX_RATIO,
    AUTO_EXPOSURE_PERCENTILE,
    AUTO_EXPOSURE_SATURATED_FRACTION,
    AUTO_EXPOSURE_SATURATED_STEP,
    AUTO_EXPOSURE_SATURATION_LEVEL,
    AUTO_EXPOSURE_TARGET_FRACTION,
    PREVIEW_AUTO_LOW_PCT,
    PREVIEW_WB_MAX,
    PREVIEW_WB_MIN,
)

# (row, col) offsets within each 2x2 Bayer cell: (R, (G1, G2), B).
_BAYER_SITES: dict[
    str, tuple[tuple[int, int], tuple[tuple[int, int], tuple[int, int]], tuple[int, int]]
] = {
    "RG": ((0, 0), ((0, 1), (1, 0)), (1, 1)),
    "BG": ((1, 1), ((0, 1), (1, 0)), (0, 0)),
    "GR": ((0, 1), ((0, 0), (1, 1)), (1, 0)),
    "GB": ((1, 0), ((0, 0), (1, 1)), (0, 1)),
}


def suggest_exposure_us(
    raw: np.ndarray,
    bit_depth: int,
    exposure_us: int,
    min_us: int,
    max_us: int,
) -> int:
    """Suggest a one-shot exposure in microseconds from ``raw``. Input is untouched."""
    full = float((1 << bit_depth) - 1)
    saturated_fraction = float(np.mean(raw >= AUTO_EXPOSURE_SATURATION_LEVEL * full))
    if saturated_fraction > AUTO_EXPOSURE_SATURATED_FRACTION:
        ratio = AUTO_EXPOSURE_SATURATED_STEP
    else:
        black = float(np.percentile(raw, PREVIEW_AUTO_LOW_PCT))
        signal = float(np.percentile(raw, AUTO_EXPOSURE_PERCENTILE)) - black
        if signal > 0.0:
            ratio = (AUTO_EXPOSURE_TARGET_FRACTION * full - black) / signal
        else:
            ratio = AUTO_EXPOSURE_MAX_RATIO
        ratio = min(max(ratio, 1.0 / AUTO_EXPOSURE_MAX_RATIO), AUTO_EXPOSURE_MAX_RATIO)
    suggested = round(exposure_us * ratio)
    return max(min_us, min(max_us, suggested))


def _clamp_wb(gain: float) -> float:
    return min(max(gain, PREVIEW_WB_MIN), PREVIEW_WB_MAX)


def grey_world_gains(raw: np.ndarray, bayer_pattern: str) -> tuple[float, float]:
    """Compute grey-world (wb_r, wb_b) Preview gains from a 2-D Bayer mosaic."""
    try:
        r_pos, (g1_pos, g2_pos), b_pos = _BAYER_SITES[bayer_pattern]
    except KeyError:
        raise ValueError(f"unknown Bayer pattern {bayer_pattern!r}") from None

    black = float(np.percentile(raw, PREVIEW_AUTO_LOW_PCT))

    def _site_sum_count(pos: tuple[int, int]) -> tuple[float, int]:
        site = np.maximum(raw[pos[0] :: 2, pos[1] :: 2].astype(np.float64) - black, 0.0)
        return float(site.sum()), int(site.size)

    r_sum, r_n = _site_sum_count(r_pos)
    g1_sum, g1_n = _site_sum_count(g1_pos)
    g2_sum, g2_n = _site_sum_count(g2_pos)
    b_sum, b_n = _site_sum_count(b_pos)

    mean_r = r_sum / r_n if r_n > 0 else 0.0
    mean_g = (g1_sum + g2_sum) / (g1_n + g2_n) if (g1_n + g2_n) > 0 else 0.0
    mean_b = b_sum / b_n if b_n > 0 else 0.0

    wb_r = _clamp_wb(mean_g / mean_r) if mean_r > 0.0 else 1.0
    wb_b = _clamp_wb(mean_g / mean_b) if mean_b > 0.0 else 1.0
    return wb_r, wb_b
