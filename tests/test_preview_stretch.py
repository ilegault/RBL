"""preview_stretch: pure display helpers that never touch their input."""
import numpy as np
import pytest

from rbl.hardware.preview_stretch import (
    debayer_for_display,
    downscale_for_display,
    stretch_preview,
    view_rect_to_sensor_roi,
)


def _mosaic(shape=(16, 16)):
    rng = np.random.default_rng(1)
    return rng.integers(0, 65536, size=shape, dtype=np.uint16)


def test_never_modifies_input():
    cases = [
        lambda a: debayer_for_display(a, "RG"),
        lambda a: downscale_for_display(a, 8),
        lambda a: downscale_for_display(a, 1000),
        lambda a: stretch_preview(a, 16, "auto", 1.0),
        lambda a: stretch_preview(a, 16, "linear", 2.0),
    ]
    for call in cases:
        image = _mosaic()
        before = image.copy()
        out = call(image)
        assert np.array_equal(image, before)
        assert out is not image
        assert not np.shares_memory(out, image)


def test_linear_auto_flat_and_brightness():
    full16 = np.array([[0, 65535]], dtype=np.uint16)
    assert stretch_preview(full16, 16, "linear", 1.0).tolist() == [[0, 255]]
    full8 = np.array([[0, 255]], dtype=np.uint8)
    assert stretch_preview(full8, 8, "linear", 1.0).tolist() == [[0, 255]]
    assert stretch_preview(full8, 8, "linear", 1.0).dtype == np.uint8

    ramp = np.arange(0, 10001, dtype=np.uint16).reshape(1, -1)
    out = stretch_preview(ramp, 16, "auto", 1.0)
    low, high = np.percentile(ramp, [0.5, 99.5])
    assert out[0, int(round(low))] == 0
    assert out[0, int(round(high))] >= 254
    assert out[0, 0] == 0 and out[0, -1] == 255
    assert out.dtype == np.uint8 and out.shape == ramp.shape

    flat = np.full((4, 4), 1234, dtype=np.uint16)
    assert not stretch_preview(flat, 16, "auto", 1.0).any()

    mid = np.full((2, 2), 10000, dtype=np.uint16)
    assert np.array_equal(stretch_preview(mid, 16, "linear", 10.0),
                          stretch_preview(mid, 16, "linear", 4.0))
    assert np.array_equal(stretch_preview(mid, 16, "linear", 0.01),
                          stretch_preview(mid, 16, "linear", 0.25))
    assert stretch_preview(mid, 16, "linear", 4.0)[0, 0] > \
        stretch_preview(mid, 16, "linear", 1.0)[0, 0]


def test_unknown_stretch_mode_raises():
    with pytest.raises(ValueError):
        stretch_preview(_mosaic(), 16, "gamma", 1.0)


def test_downscale_keeps_aspect_and_small_images():
    big = np.zeros((100, 200), dtype=np.uint8)
    assert downscale_for_display(big, 100).shape == (50, 100)
    assert downscale_for_display(big, 200).shape == (100, 200)


_RED_SITE = {"RG": (0, 0), "GR": (0, 1), "GB": (1, 0), "BG": (1, 1)}


@pytest.mark.parametrize("pattern", sorted(_RED_SITE))
def test_debayer_puts_red_in_the_red_channel(pattern):
    row, col = _RED_SITE[pattern]
    mosaic = np.zeros((16, 16), dtype=np.uint16)
    mosaic[row::2, col::2] = 4000
    rgb = debayer_for_display(mosaic, pattern)
    assert rgb.shape == (16, 16, 3) and rgb.dtype == np.uint16
    means = [rgb[..., c].mean() for c in range(3)]
    assert means[0] > 10 * means[1]
    assert means[0] > 10 * means[2]


def test_debayer_unknown_pattern_raises():
    with pytest.raises(ValueError):
        debayer_for_display(np.zeros((4, 4), dtype=np.uint16), "XX")


_FULL = {"x": 0, "y": 0, "width": 1920, "height": 1080}


@pytest.mark.parametrize(
    "view, painted, preview, roi, expected",
    [
        # View rect equal to the painted area -> the whole ROI.
        ((0, 0, 960, 540), (0, 0, 960, 540), (960, 540), _FULL, (0, 0, 1920, 1080)),
        # Letterboxed: painted offset by (100, 50); the view rect is the image's
        # top-left 480 x 270 -> scale 2 to sensor pixels.
        ((100, 50, 480, 270), (100, 50, 960, 540), (960, 540), _FULL, (0, 0, 960, 540)),
        # ROI origin shifts the result.
        ((100, 50, 480, 270), (100, 50, 960, 540), (960, 540),
         {"x": 200, "y": 100, "width": 1920, "height": 1080}, (200, 100, 960, 540)),
        # Preview downscaled relative to the ROI (preview 480 wide, ROI 1920).
        ((0, 0, 480, 270), (0, 0, 960, 540), (480, 270), _FULL, (0, 0, 960, 540)),
        # Half outside painted on the left/top: clipped to the image.
        ((-100, -50, 580, 320), (0, 0, 960, 540), (960, 540), _FULL, (0, 0, 960, 540)),
        # Fully outside painted: zero size at the ROI origin.
        ((2000, 2000, 50, 50), (0, 0, 960, 540), (960, 540),
         {"x": 200, "y": 100, "width": 1920, "height": 1080}, (200, 100, 0, 0)),
    ],
)
def test_view_rect_to_sensor_roi(view, painted, preview, roi, expected):
    assert view_rect_to_sensor_roi(view, painted, preview, roi) == expected


@pytest.mark.parametrize(
    "width, frame_size, max_ratio, expected",
    [
        (800, (1920, 1080), 9 / 16, 450),
        (800, (1000, 1000), 9 / 16, 450),
        (800, (2000, 500), 9 / 16, 200),
        (800, None, 9 / 16, 450),
        (800, (0, 0), 9 / 16, 450),
    ],
)
def test_preview_height_for_width(width, frame_size, max_ratio, expected):
    from rbl.hardware.preview_stretch import preview_height_for_width

    assert preview_height_for_width(width, frame_size, max_ratio) == expected


def test_stretch_preview_white_balances_its_copy_only():
    img = np.full((8, 8, 3), 1000, dtype=np.uint16)
    before = img.copy()

    out_wb = stretch_preview(img, 16, "linear", 1.0, wb_r=2.0, wb_b=0.5)
    assert np.array_equal(img, before)

    r_val = int(out_wb[0, 0, 0])
    g_val = int(out_wb[0, 0, 1])
    b_val = int(out_wb[0, 0, 2])
    assert abs(r_val - 2 * g_val) <= 1
    assert abs(b_val - g_val / 2) <= 1

    out_default = stretch_preview(img, 16, "linear", 1.0)
    assert np.array_equal(out_default[..., 1], out_wb[..., 1])

    img_2d = np.full((8, 8), 1000, dtype=np.uint16)
    assert np.array_equal(
        stretch_preview(img_2d, 16, "linear", 1.0, wb_r=2.0, wb_b=0.5),
        stretch_preview(img_2d, 16, "linear", 1.0),
    )


