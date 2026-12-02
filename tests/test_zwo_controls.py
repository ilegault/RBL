"""
test_zwo_controls.py
Tests for ZwoControls widget and preview_caption (ticket 73).
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider

from rbl.config import paths
from rbl.gui.widgets.zwo_controls import (
    ZwoControls,
    exposure_us_to_slider,
    preview_caption,
    slider_to_exposure_us,
)
from rbl.hardware.camera_source import CameraSource
from rbl.services.capture_client import CaptureClient
from rbl.services.session_recorder import SessionRecorder
from tests.qt_wait import wait_until


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def capture_client(qapp):
    c = CaptureClient()
    yield c
    c.shutdown()


@pytest.fixture
def recorder_and_widget(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    darks_dir = tmp_path / "zwo_darks"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", darks_dir)

    cam = CameraSource()
    capture_client.start("fake")
    assert wait_until(lambda: capture_client.is_ready())
    rec = SessionRecorder(lambda: {"beamline_v": 1.0}, cam, capture=capture_client)
    rec.set_camera_kind("zwo")

    widget = ZwoControls(rec)
    return rec, widget, darks_dir


def test_inputs_disabled_until_open_then_ranged_from_controls(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget

    # Before open, every input must be disabled
    inputs = [
        widget.spin_exposure_ms,
        widget.spin_gain,
        widget.combo_bit_depth,
        widget.spin_roi_x,
        widget.spin_roi_y,
        widget.spin_roi_width,
        widget.spin_roi_height,
        widget.btn_full_sensor,
        widget.spin_keep_one_in_n,
        widget.combo_preview,
        widget.slider_brightness,
        widget.btn_take_darks,
    ]
    for inp in inputs:
        assert not inp.isEnabled(), f"{inp} should be disabled before open"

    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_info"]))

    # After open, they are enabled
    # The ROI button is the one exception (ticket 91): at the full sensor with no
    # Last ROI there is nothing to go back to, so it stays disabled.
    for inp in inputs:
        if inp is widget.btn_full_sensor:
            continue
        assert inp.isEnabled(), f"{inp} should be enabled after open"
    assert not widget.btn_full_sensor.isEnabled()

    gain_max = rec.state()["zwo_info"]["controls"]["Gain"]["max"]
    assert widget.spin_gain.maximum() == gain_max
    assert widget.spin_roi_width.maximum() == 1920


def test_values_shown_come_from_the_reply(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))

    widget.spin_roi_x.setValue(1)
    widget.spin_roi_width.setValue(101)
    widget.spin_roi_x.editingFinished.emit()
    widget.spin_roi_width.editingFinished.emit()

    assert wait_until(lambda: rec.state()["zwo_settings"].get("roi", {}).get("width") == 96)
    assert widget.spin_roi_x.value() == 0
    assert widget.spin_roi_width.value() == 96

    widget.spin_exposure_ms.setValue(5.0)
    widget.spin_exposure_ms.editingFinished.emit()

    assert wait_until(lambda: rec.state()["zwo_settings"].get("exposure_us") == 5000)
    assert rec.state()["zwo_settings"]["exposure_us"] == 5000
    assert widget.spin_exposure_ms.value() == pytest.approx(5.0, abs=1e-3)
    assert f"{widget.spin_exposure_ms.value():.3f}" == "5.000"

    widget.btn_full_sensor.click()
    assert wait_until(lambda: rec.state()["zwo_settings"].get("roi", {}).get("width") == 1920)
    assert widget.spin_roi_x.value() == 0
    assert widget.spin_roi_y.value() == 0
    assert widget.spin_roi_width.value() == 1920
    assert widget.spin_roi_height.value() == 1080


def test_preview_changes_never_touch_the_recording(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    rec.set_zwo_settings(
        roi={"x": 0, "y": 0, "width": 64, "height": 32},
        exposure_us=10000,
    )
    assert wait_until(lambda: rec.state()["zwo_settings"].get("roi", {}).get("width") == 64)

    assert rec.start()
    session_folder = Path(rec.state()["folder"])
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])

    time.sleep(1.0)
    qapp.processEvents()

    # Change preview settings via the widget controls
    linear_idx = widget.combo_preview.findData("linear")
    if linear_idx < 0:
        # fallback to text match
        linear_idx = widget.combo_preview.findText("Linear")
    widget.combo_preview.setCurrentIndex(linear_idx)
    widget.combo_preview.currentIndexChanged.emit(linear_idx)
    widget.slider_brightness.setValue(300)

    time.sleep(1.0)
    qapp.processEvents()

    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()

    zwo_dir = session_folder / "zwo"
    ser_files = list(zwo_dir.glob("segment_*.ser"))
    assert len(ser_files) == 1, f"Expected exactly one segment, got {ser_files}"

    json_files = list(zwo_dir.glob("segment_*.json"))
    assert len(json_files) == 1
    with open(json_files[0], "r", encoding="utf-8") as f:
        meta = json.load(f)
    assert meta["settings"]["roi"]["width"] == 64
    assert meta["settings"]["roi"]["height"] == 32


def test_take_darks_asks_first(recorder_and_widget, qapp):
    rec, widget, darks_dir = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    # confirm_darks returning False
    widget.confirm_darks = lambda: False
    widget.btn_take_darks.click()
    time.sleep(0.5)
    qapp.processEvents()
    assert not list(darks_dir.glob("**/*.fits"))

    # confirm_darks returning True
    widget.confirm_darks = lambda: True
    widget.btn_take_darks.click()
    assert wait_until(lambda: len(list(darks_dir.glob("FAKE0001/dark_*.fits"))) > 0, timeout_s=30.0)

    # During a ZWO run the button is disabled
    assert rec.start()
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    assert not widget.btn_take_darks.isEnabled()
    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()


def test_a_status_message_repaints_the_status_line_by_itself(
        recorder_and_widget, capture_client, qapp):
    """A status message must announce itself with state_changed.

    The status line is only redrawn from state_changed; if the status handler
    stores the message silently the line stays blank until an unrelated event.
    The message is delivered through the client's own signal, synchronously,
    so nothing else can repaint the line in between.
    """
    _rec, widget, _ = recorder_and_widget
    assert widget.lbl_status.text() == ""
    capture_client.status.emit({
        "type": "status", "acquired_fps": 12.5, "frames_written": 7,
        "frames_dropped_camera": 0, "frames_dropped_queue": 0,
        "sensor_temperature_c": 21.0, "bytes_per_hour": 2e9,
        "disk_free_bytes": 50 * 1024**3,
    })
    assert "12.5 fps" in widget.lbl_status.text()


def test_status_line_and_caption(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    assert wait_until(lambda: bool(rec.state()["zwo_status"]))
    txt = widget.lbl_status.text()
    assert "fps" in txt
    assert "written" in txt
    assert "°C" in txt
    assert "GB/h" in txt
    assert "GB free" in txt

    assert preview_caption("auto") == "Display stretch: not intensity"
    assert preview_caption("linear") == "Linear display"


def test_rows_are_packed(recorder_and_widget, qapp):
    from tests.test_recording_panel import _same_row

    rec, widget, _ = recorder_and_widget
    _same_row(
        widget.spin_exposure_ms,
        widget.spin_gain,
        widget.combo_bit_depth,
        widget.spin_keep_one_in_n,
    )
    _same_row(
        widget.spin_roi_x,
        widget.btn_full_sensor,
        widget.btn_take_darks,
    )
    _same_row(
        widget.combo_preview,
        widget.slider_brightness,
    )



def test_roi_button_swaps_and_locks(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    qapp.processEvents()

    # At the full sensor with no Last ROI: "Back to ROI", nothing to go back to.
    assert widget.btn_full_sensor.text() == "Back to ROI"
    assert not widget.btn_full_sensor.isEnabled()

    rec.set_zwo_settings(roi={"x": 64, "y": 32, "width": 640, "height": 480})
    assert wait_until(lambda: rec.state()["zwo_last_roi"] is not None)
    qapp.processEvents()
    assert widget.btn_full_sensor.text() == "Full sensor"
    assert widget.btn_full_sensor.isEnabled()

    assert rec.start()
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    qapp.processEvents()
    assert not widget.btn_full_sensor.isEnabled()
    for spin in (widget.spin_roi_x, widget.spin_roi_y,
                 widget.spin_roi_width, widget.spin_roi_height):
        assert not spin.isEnabled()
    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()


def test_exposure_slider_is_logarithmic_and_round_trips():
    min_us, max_us = 32, 2_000_000_000
    assert slider_to_exposure_us(0, min_us, max_us) == 32
    assert slider_to_exposure_us(1000, min_us, max_us) == 2_000_000_000

    mid_expected = round(math.sqrt(min_us * max_us))
    mid_actual = slider_to_exposure_us(500, min_us, max_us)
    assert abs(mid_actual - mid_expected) / mid_expected <= 0.005

    for p in range(1001):
        exp_us = slider_to_exposure_us(p, min_us, max_us)
        pos = exposure_us_to_slider(exp_us, min_us, max_us)
        assert abs(pos - p) <= 1
        assert slider_to_exposure_us(pos, min_us, max_us) == exp_us

    assert exposure_us_to_slider(slider_to_exposure_us(0, min_us, max_us), min_us, max_us) == 0
    assert (
        exposure_us_to_slider(slider_to_exposure_us(1000, min_us, max_us), min_us, max_us) == 1000
    )

    assert slider_to_exposure_us(-5, min_us, max_us) == min_us
    assert slider_to_exposure_us(1500, min_us, max_us) == max_us
    assert exposure_us_to_slider(1, min_us, max_us) == 0
    assert exposure_us_to_slider(5_000_000_000, min_us, max_us) == 1000


def _slider_handle_center(slider) -> QPoint:
    opt = QStyleOptionSlider()
    slider.initStyleOption(opt)
    rect = slider.style().subControlRect(
        QStyle.ComplexControl.CC_Slider,
        opt,
        QStyle.SubControl.SC_SliderHandle,
        slider,
    )
    return rect.center()


def test_dragging_the_exposure_slider_sends_one_setting_on_release(
    recorder_and_widget, monkeypatch, qapp
):
    rec, widget, _ = recorder_and_widget
    widget.resize(800, 200)
    widget.show()
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_info"]))
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    qapp.processEvents()

    calls = []
    orig_set = rec.set_zwo_settings

    def _wrapped(*args, **kwargs):
        calls.append((args, kwargs))
        return orig_set(*args, **kwargs)

    monkeypatch.setattr(rec, "set_zwo_settings", _wrapped)

    slider = widget.slider_exposure
    initial_ms = widget.spin_exposure_ms.value()
    start = _slider_handle_center(slider)

    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for dx in (20, 40, 60):
        QTest.mouseMove(slider, start + QPoint(dx, 0))
        qapp.processEvents()
        assert len(calls) == 0

    assert widget.spin_exposure_ms.value() != initial_ms
    QTest.mouseRelease(
        slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(60, 0)
    )
    qapp.processEvents()

    exp_ctrl = rec.state()["zwo_info"]["controls"]["Exposure"]
    min_us, max_us = exp_ctrl["min"], exp_ctrl["max"]
    expected_us = slider_to_exposure_us(slider.value(), min_us, max_us)

    assert len(calls) == 1
    assert calls[0][1] == {"exposure_us": expected_us}

    assert wait_until(lambda: rec.state()["zwo_settings"]["exposure_us"] == expected_us)
    qapp.processEvents()
    confirmed = rec.state()["zwo_settings"]["exposure_us"]
    assert slider.value() == exposure_us_to_slider(confirmed, min_us, max_us)


def test_dragging_the_gain_slider_sends_one_setting_on_release(
    recorder_and_widget, monkeypatch, qapp
):
    rec, widget, _ = recorder_and_widget
    widget.resize(800, 200)
    widget.show()
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_info"]))
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    qapp.processEvents()

    calls = []
    orig_set = rec.set_zwo_settings

    def _wrapped(*args, **kwargs):
        calls.append((args, kwargs))
        return orig_set(*args, **kwargs)

    monkeypatch.setattr(rec, "set_zwo_settings", _wrapped)

    slider = widget.slider_gain
    initial_gain = widget.spin_gain.value()
    start = _slider_handle_center(slider)

    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for dx in (15, 30, 45):
        QTest.mouseMove(slider, start + QPoint(dx, 0))
        qapp.processEvents()
        assert len(calls) == 0

    assert widget.spin_gain.value() != initial_gain
    QTest.mouseRelease(
        slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(45, 0)
    )
    qapp.processEvents()

    expected_gain = slider.value()
    assert len(calls) == 1
    assert calls[0][1] == {"gain": expected_gain}

    assert wait_until(lambda: rec.state()["zwo_settings"]["gain"] == expected_gain)
    qapp.processEvents()
    assert widget.spin_gain.value() == expected_gain
    assert slider.value() == expected_gain


def test_mouse_wheel_never_changes_exposure_or_gain(recorder_and_widget, monkeypatch, qapp):
    rec, widget, _ = recorder_and_widget
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    qapp.processEvents()

    calls = []
    orig_set = rec.set_zwo_settings

    def _wrapped(*args, **kwargs):
        calls.append((args, kwargs))
        return orig_set(*args, **kwargs)

    monkeypatch.setattr(rec, "set_zwo_settings", _wrapped)

    before = (
        widget.slider_exposure.value(),
        widget.slider_gain.value(),
        widget.spin_exposure_ms.value(),
        widget.spin_gain.value(),
    )

    for target in (
        widget.slider_exposure,
        widget.slider_gain,
        widget.spin_exposure_ms,
        widget.spin_gain,
    ):
        pos = QPointF(target.rect().center())
        ev = QWheelEvent(
            pos,
            pos,
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(target, ev)
        qapp.processEvents()

    after = (
        widget.slider_exposure.value(),
        widget.slider_gain.value(),
        widget.spin_exposure_ms.value(),
        widget.spin_gain.value(),
    )
    assert after == before
    assert len(calls) == 0


def test_sliders_follow_open_and_confirmed_settings(recorder_and_widget, monkeypatch, qapp):
    rec, widget, _ = recorder_and_widget
    assert not widget.slider_exposure.isEnabled()
    assert not widget.slider_gain.isEnabled()

    calls = []
    orig_set = rec.set_zwo_settings

    def _wrapped(*args, **kwargs):
        calls.append((args, kwargs))
        return orig_set(*args, **kwargs)

    monkeypatch.setattr(rec, "set_zwo_settings", _wrapped)

    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_info"]))
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    qapp.processEvents()

    assert widget.slider_exposure.isEnabled()
    assert widget.slider_gain.isEnabled()

    settings = rec.state()["zwo_settings"]
    exp_ctrl = rec.state()["zwo_info"]["controls"]["Exposure"]
    assert widget.slider_gain.value() == settings["gain"]
    assert widget.slider_exposure.value() == exposure_us_to_slider(
        settings["exposure_us"], exp_ctrl["min"], exp_ctrl["max"]
    )
    assert len(calls) == 0


def test_auto_buttons_follow_open_and_call_the_recorder(recorder_and_widget, qapp):
    rec, widget, _ = recorder_and_widget

    assert not widget.btn_auto_exposure.isEnabled()
    assert not widget.btn_auto_wb.isEnabled()
    assert not widget.btn_reset_colour.isEnabled()

    # Clicking Auto exposure before open is impossible (disabled) and sends nothing.
    QTest.mouseClick(widget.btn_auto_exposure, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert rec.state()["camera_message"] == ""

    previews: list[object] = []
    rec.zwo_preview.connect(lambda *args: previews.append(args))
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_info"]))
    assert wait_until(lambda: bool(previews), 10.0)
    qapp.processEvents()

    assert widget.btn_auto_exposure.isEnabled()
    assert widget.btn_auto_wb.isEnabled()
    assert widget.btn_reset_colour.isEnabled()

    QTest.mouseClick(widget.btn_auto_exposure, Qt.MouseButton.LeftButton)
    assert wait_until(lambda: rec.state()["zwo_settings"].get("exposure_us") == 5000, 10.0)

    QTest.mouseClick(widget.btn_auto_wb, Qt.MouseButton.LeftButton)
    assert wait_until(lambda: rec.state()["camera_message"].startswith("Auto white balance:"), 10.0)

    QTest.mouseClick(widget.btn_reset_colour, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert rec.state()["zwo_settings"]["wb_r"] == 1.0
    assert rec.state()["zwo_settings"]["wb_b"] == 1.0
