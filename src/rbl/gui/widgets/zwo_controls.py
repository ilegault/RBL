"""
zwo_controls.py
Reusable ZWO camera settings, preview adjustments, and status widget.

WHY THIS EXISTS
---------------
The Overview tab's recording panel and the Camera tab must show identical
controls and status for the ZWO scientific camera (ticket 73, spec D11).
Duplicating these widgets across both panels would risk drift in ranges,
snapping rules, and signal handling.

This widget owns no hardware or camera state; it is a pure view of the
SessionRecorder. All displayed values come from the snapped settings
confirmed by the Capture Process (`state()["zwo_settings"]`), never from
what was typed.

Repacked into three compact rows plus status line (ticket 89): row 1 exposure,
gain, bit depth, keep 1 in N; row 2 ROI, Full sensor, Take Darks; row 3 Preview
stretch and brightness.

Exposure and gain each have a no-scroll slider beside their number box
(ticket 162). Tracking is off on both sliders so dragging updates only the
number box and sends one setting on release, because every exposure or gain
change starts a new Segment (ADR 0008). Mouse-wheel events are ignored by
NoScrollSlider so scrolling the tab cannot alter a setpoint.

Row 3 also holds one-shot Auto exposure, Auto white balance and Reset colour
buttons (ticket 165). Auto exposure measures the current frame once and
applies one exposure through the normal recorded setting path (never
continuous auto exposure). Auto white balance and Reset colour adjust the
Preview white balance only; the Master Recording, photos and Dark Frames
stay raw.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rbl.config.capture_config import (
    CAPTURE_DARK_FRAMES_DEFAULT,
    CAPTURE_KEEP_ONE_IN_N_DEFAULT,
    CAPTURE_KEEP_ONE_IN_N_MAX,
    PREVIEW_BRIGHTNESS_DEFAULT,
    PREVIEW_BRIGHTNESS_MAX,
    PREVIEW_BRIGHTNESS_MIN,
    ZWO_EXPOSURE_SLIDER_STEPS,
    ZWO_EXPOSURE_US_DEFAULT,
    ZWO_GAIN_DEFAULT,
)
from rbl.gui.widgets.inputs import (
    NoScrollComboBox,
    NoScrollSlider,
    NoScrollSpinBox,
    QuietDoubleSpinBox,
)

if TYPE_CHECKING:
    from rbl.services.session_recorder import SessionRecorder


def preview_caption(mode: str) -> str:
    """Return the display caption for the given preview stretch mode.

    The preview is for operator observation only and does not represent
    scientific intensity measurements.
    """
    if mode == "auto":
        return "Display stretch: not intensity"
    return "Linear display"


def slider_to_exposure_us(pos: int, min_us: int, max_us: int) -> int:
    """Map an integer slider position in [0, ZWO_EXPOSURE_SLIDER_STEPS] to exposure in us.

    Logarithmic over [max(min_us, 1), max_us] so both microsecond and second
    exposures have usable resolution.
    """
    if max_us <= min_us:
        return min_us
    steps = ZWO_EXPOSURE_SLIDER_STEPS
    clamped_pos = max(0, min(steps, pos))
    lo = math.log(max(min_us, 1))
    hi = math.log(max_us)
    us = round(math.exp(lo + clamped_pos / steps * (hi - lo)))
    return max(min_us, min(max_us, us))


def exposure_us_to_slider(exposure_us: int, min_us: int, max_us: int) -> int:
    """Inverse of slider_to_exposure_us: map exposure in us to [0, ZWO_EXPOSURE_SLIDER_STEPS]."""
    if max_us <= min_us:
        return 0
    steps = ZWO_EXPOSURE_SLIDER_STEPS
    lo = math.log(max(min_us, 1))
    hi = math.log(max_us)
    clamped_us = max(max(min_us, 1), min(max_us, exposure_us))
    pos = round((math.log(clamped_us) - lo) / (hi - lo) * steps)
    return max(0, min(steps, pos))


class ZwoControls(QWidget):
    """Widget displaying ZWO camera settings, preview sliders, and status."""

    def __init__(self, recorder: SessionRecorder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recorder = recorder
        self._exposure_min_us = 1
        self._exposure_max_us = 1

        self._build_ui()
        self._connect_signals()
        self._render()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        # Row 1: Exposure, Gain, Bit depth, Keep 1 in N
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        row1.addWidget(QLabel("Exposure:"))
        self.spin_exposure_ms = QuietDoubleSpinBox(self)
        self.spin_exposure_ms.setDecimals(3)
        self.spin_exposure_ms.setRange(0.001, 100_000.0)
        self.spin_exposure_ms.setValue(ZWO_EXPOSURE_US_DEFAULT / 1000.0)
        row1.addWidget(self.spin_exposure_ms)
        row1.addWidget(QLabel("ms"))

        self.slider_exposure = NoScrollSlider(Qt.Orientation.Horizontal, self)
        self.slider_exposure.setRange(0, ZWO_EXPOSURE_SLIDER_STEPS)
        self.slider_exposure.setTracking(False)
        row1.addWidget(self.slider_exposure, stretch=1)

        row1.addWidget(QLabel("Gain:"))
        self.spin_gain = NoScrollSpinBox(self)
        self.spin_gain.setRange(0, 1000)
        self.spin_gain.setValue(ZWO_GAIN_DEFAULT)
        row1.addWidget(self.spin_gain)

        self.slider_gain = NoScrollSlider(Qt.Orientation.Horizontal, self)
        self.slider_gain.setRange(0, 1000)
        self.slider_gain.setTracking(False)
        row1.addWidget(self.slider_gain, stretch=1)

        row1.addWidget(QLabel("Bit depth:"))
        self.combo_bit_depth = NoScrollComboBox(self)
        self.combo_bit_depth.addItem("RAW16 (default)", 16)
        self.combo_bit_depth.addItem("RAW8", 8)
        row1.addWidget(self.combo_bit_depth)

        row1.addWidget(QLabel("Keep 1 in N:"))
        self.spin_keep_one_in_n = NoScrollSpinBox(self)
        self.spin_keep_one_in_n.setRange(1, CAPTURE_KEEP_ONE_IN_N_MAX)
        self.spin_keep_one_in_n.setValue(CAPTURE_KEEP_ONE_IN_N_DEFAULT)
        row1.addWidget(self.spin_keep_one_in_n)
        row1.addStretch(1)
        lay.addLayout(row1)

        # Row 2: ROI controls, Full sensor, Take Darks
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        row2.addWidget(QLabel("ROI:"))
        self.spin_roi_x = NoScrollSpinBox(self)
        self.spin_roi_x.setRange(0, 10000)
        row2.addWidget(self.spin_roi_x)

        self.spin_roi_y = NoScrollSpinBox(self)
        self.spin_roi_y.setRange(0, 10000)
        row2.addWidget(self.spin_roi_y)

        self.spin_roi_width = NoScrollSpinBox(self)
        self.spin_roi_width.setRange(0, 10000)
        row2.addWidget(self.spin_roi_width)

        self.spin_roi_height = NoScrollSpinBox(self)
        self.spin_roi_height.setRange(0, 10000)
        row2.addWidget(self.spin_roi_height)

        self.btn_full_sensor = QPushButton("Full sensor", self)
        row2.addWidget(self.btn_full_sensor)

        self.btn_take_darks = QPushButton("Take Darks", self)
        row2.addWidget(self.btn_take_darks)
        row2.addStretch(1)
        lay.addLayout(row2)

        # Row 3: Preview stretch & Brightness
        row3 = QHBoxLayout()
        row3.setSpacing(4)
        row3.addWidget(QLabel("Preview:"))
        self.combo_preview = NoScrollComboBox(self)
        self.combo_preview.addItem("Auto stretch", "auto")
        self.combo_preview.addItem("Linear", "linear")
        row3.addWidget(self.combo_preview)

        row3.addWidget(QLabel("Brightness:"))
        self.slider_brightness = NoScrollSlider(Qt.Orientation.Horizontal, self)
        self.slider_brightness.setRange(
            int(PREVIEW_BRIGHTNESS_MIN * 100),
            int(PREVIEW_BRIGHTNESS_MAX * 100),
        )
        self.slider_brightness.setValue(int(PREVIEW_BRIGHTNESS_DEFAULT * 100))
        row3.addWidget(self.slider_brightness, stretch=1)

        self.btn_auto_exposure = QPushButton("Auto exposure", self)
        self.btn_auto_exposure.setToolTip(
            "Measures the current frame once and sets one exposure; "
            "starts a new segment if recording."
        )
        row3.addWidget(self.btn_auto_exposure)

        self.btn_auto_wb = QPushButton("Auto white balance", self)
        self.btn_auto_wb.setToolTip("Preview only; recorded data stays raw.")
        row3.addWidget(self.btn_auto_wb)

        self.btn_reset_colour = QPushButton("Reset colour", self)
        self.btn_reset_colour.setToolTip("Return Preview white balance to 1.0.")
        row3.addWidget(self.btn_reset_colour)
        lay.addLayout(row3)

        # Status line
        self.lbl_status = QLabel("", self)
        lay.addWidget(self.lbl_status)

    def _connect_signals(self) -> None:
        self.spin_exposure_ms.editingFinished.connect(self._on_exposure_edited)
        self.slider_exposure.sliderMoved.connect(self._on_exposure_slider_moved)
        self.slider_exposure.valueChanged.connect(self._on_exposure_slider_changed)
        self.spin_gain.valueChanged.connect(self._on_gain_changed)
        self.slider_gain.sliderMoved.connect(self._on_gain_slider_moved)
        self.slider_gain.valueChanged.connect(self._on_gain_slider_changed)
        self.combo_bit_depth.currentIndexChanged.connect(self._on_bit_depth_changed)
        self.spin_keep_one_in_n.valueChanged.connect(self._on_keep_one_in_n_changed)

        for spn in (self.spin_roi_x, self.spin_roi_y, self.spin_roi_width, self.spin_roi_height):
            spn.editingFinished.connect(self._on_roi_edited)

        self.btn_full_sensor.clicked.connect(self._on_full_sensor_clicked)

        self.combo_preview.currentIndexChanged.connect(self._on_preview_changed)
        self.slider_brightness.valueChanged.connect(self._on_preview_changed)
        self.btn_auto_exposure.clicked.connect(self._on_auto_exposure_clicked)
        self.btn_auto_wb.clicked.connect(self._on_auto_wb_clicked)
        self.btn_reset_colour.clicked.connect(self._on_reset_colour_clicked)

        self.btn_take_darks.clicked.connect(self._on_take_darks_clicked)

        self._recorder.state_changed.connect(self._render)
        self._recorder.settings_changed.connect(self._render)

    # ---- User write handlers ------------------------------------------------

    def _on_exposure_edited(self) -> None:
        ms = self.spin_exposure_ms.value()
        self._recorder.set_zwo_settings(exposure_us=round(ms * 1000))

    def _on_exposure_slider_moved(self, pos: int) -> None:
        us = slider_to_exposure_us(pos, self._exposure_min_us, self._exposure_max_us)
        self.spin_exposure_ms.blockSignals(True)
        try:
            self.spin_exposure_ms.setValue(us / 1000.0)
        finally:
            self.spin_exposure_ms.blockSignals(False)

    def _on_exposure_slider_changed(self, pos: int) -> None:
        us = slider_to_exposure_us(pos, self._exposure_min_us, self._exposure_max_us)
        self._recorder.set_zwo_settings(exposure_us=us)

    def _on_gain_changed(self, value: int) -> None:
        self._recorder.set_zwo_settings(gain=value)

    def _on_gain_slider_moved(self, pos: int) -> None:
        self.spin_gain.blockSignals(True)
        try:
            self.spin_gain.setValue(pos)
        finally:
            self.spin_gain.blockSignals(False)

    def _on_gain_slider_changed(self, pos: int) -> None:
        self._recorder.set_zwo_settings(gain=pos)

    def _on_bit_depth_changed(self, idx: int) -> None:
        depth = self.combo_bit_depth.currentData()
        if depth is not None:
            self._recorder.set_zwo_settings(bit_depth=int(depth))

    def _on_keep_one_in_n_changed(self, value: int) -> None:
        self._recorder.set_zwo_settings(keep_one_in_n=value)

    def _on_roi_edited(self) -> None:
        roi = {
            "x": self.spin_roi_x.value(),
            "y": self.spin_roi_y.value(),
            "width": self.spin_roi_width.value(),
            "height": self.spin_roi_height.value(),
        }
        self._recorder.set_zwo_settings(roi=roi)

    def _on_full_sensor_clicked(self) -> None:
        self._recorder.swap_zwo_roi()

    def _on_preview_changed(self, *args: Any) -> None:
        mode = self.combo_preview.currentData() or "auto"
        brightness = self.slider_brightness.value() / 100.0
        self._recorder.set_zwo_preview(mode, brightness)

    def _on_auto_exposure_clicked(self) -> None:
        self._recorder.auto_zwo_exposure()

    def _on_auto_wb_clicked(self) -> None:
        self._recorder.auto_zwo_white_balance()

    def _on_reset_colour_clicked(self) -> None:
        self._recorder.reset_zwo_white_balance()

    def confirm_darks(self) -> bool:
        """Ask operator to cap lens before taking dark frames.

        Returns True if confirmed, False otherwise.
        """
        answer = QMessageBox.question(
            self,
            "Dark Frames",
            "Cap the lens before taking Dark Frames.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_take_darks_clicked(self) -> None:
        if self.confirm_darks():
            self._recorder.take_darks(CAPTURE_DARK_FRAMES_DEFAULT)

    # ---- Render state -------------------------------------------------------

    def _render(self) -> None:
        """Render widget state from recorder.state()."""
        state = self._recorder.state()
        zwo_open = state.get("zwo_open", False)
        zwo_recording = state.get("zwo_recording", False)
        info = state.get("zwo_info", {})
        settings = state.get("zwo_settings", {})
        status = state.get("zwo_status", {})

        # Enablement of inputs
        inputs = [
            self.spin_exposure_ms,
            self.slider_exposure,
            self.spin_gain,
            self.slider_gain,
            self.combo_bit_depth,
            self.spin_roi_x,
            self.spin_roi_y,
            self.spin_roi_width,
            self.spin_roi_height,
            self.btn_full_sensor,
            self.spin_keep_one_in_n,
            self.combo_preview,
            self.slider_brightness,
            self.btn_auto_exposure,
            self.btn_auto_wb,
            self.btn_reset_colour,
        ]
        for inp in inputs:
            inp.setEnabled(zwo_open)

        self.btn_take_darks.setEnabled(zwo_open and not zwo_recording)

        # ROI is locked while ZWO video records (the recorder refuses too).
        sw = info.get("sensor_width", 0)
        sh = info.get("sensor_height", 0)
        roi = settings.get("roi")
        at_full = (not roi) or (
            isinstance(roi, dict)
            and (roi.get("x"), roi.get("y"), roi.get("width"), roi.get("height"))
            == (0, 0, sw, sh))
        last_roi = state.get("zwo_last_roi")
        self.btn_full_sensor.setText("Back to ROI" if at_full else "Full sensor")
        self.btn_full_sensor.setEnabled(
            zwo_open and not zwo_recording and not (at_full and last_roi is None))
        for spn in (self.spin_roi_x, self.spin_roi_y, self.spin_roi_width, self.spin_roi_height):
            spn.setEnabled(zwo_open and not zwo_recording)

        # Control ranges and display values with signals blocked
        controls = info.get("controls", {})
        for w in inputs:
            w.blockSignals(True)
        try:
            if "Exposure" in controls:
                exp_ctrl = controls["Exposure"]
                self._exposure_min_us = exp_ctrl["min"]
                self._exposure_max_us = exp_ctrl["max"]
                self.spin_exposure_ms.setRange(
                    exp_ctrl["min"] / 1000.0, exp_ctrl["max"] / 1000.0
                )

            if "Gain" in controls:
                gain_ctrl = controls["Gain"]
                self.spin_gain.setRange(gain_ctrl["min"], gain_ctrl["max"])
                self.slider_gain.setRange(gain_ctrl["min"], gain_ctrl["max"])

            sw = info.get("sensor_width", 0)
            sh = info.get("sensor_height", 0)
            if sw > 0:
                self.spin_roi_x.setRange(0, sw)
                self.spin_roi_width.setRange(0, sw)
            if sh > 0:
                self.spin_roi_y.setRange(0, sh)
                self.spin_roi_height.setRange(0, sh)

            if "exposure_us" in settings:
                self.spin_exposure_ms.setValue(settings["exposure_us"] / 1000.0)
                self.slider_exposure.setValue(
                    exposure_us_to_slider(
                        settings["exposure_us"],
                        self._exposure_min_us,
                        self._exposure_max_us,
                    )
                )

            if "gain" in settings:
                self.spin_gain.setValue(settings["gain"])
                self.slider_gain.setValue(settings["gain"])

            if "bit_depth" in settings:
                idx = self.combo_bit_depth.findData(settings["bit_depth"])
                if idx >= 0:
                    self.combo_bit_depth.setCurrentIndex(idx)

            if "roi" in settings and settings["roi"]:
                r = settings["roi"]
                if isinstance(r, dict):
                    self.spin_roi_x.setValue(r.get("x", 0))
                    self.spin_roi_y.setValue(r.get("y", 0))
                    self.spin_roi_width.setValue(r.get("width", 0))
                    self.spin_roi_height.setValue(r.get("height", 0))
                elif isinstance(r, (tuple, list)) and len(r) == 4:
                    self.spin_roi_x.setValue(r[0])
                    self.spin_roi_y.setValue(r[1])
                    self.spin_roi_width.setValue(r[2])
                    self.spin_roi_height.setValue(r[3])

            if "keep_one_in_n" in settings:
                self.spin_keep_one_in_n.setValue(settings["keep_one_in_n"])

            if "preview_mode" in settings:
                idx = self.combo_preview.findData(settings["preview_mode"])
                if idx >= 0:
                    self.combo_preview.setCurrentIndex(idx)

            if "brightness" in settings:
                self.slider_brightness.setValue(round(settings["brightness"] * 100))
        finally:
            for w in inputs:
                w.blockSignals(False)

        # Status line
        if status and "acquired_fps" in status:
            acquired_fps = status.get("acquired_fps", 0.0)
            frames_written = status.get("frames_written", 0)
            dropped = status.get("frames_dropped_camera", 0) + status.get("frames_dropped_queue", 0)
            temp_c = status.get("sensor_temperature_c", 0.0)
            bytes_per_hour = status.get("bytes_per_hour", 0.0)
            disk_free_bytes = status.get("disk_free_bytes", 0)

            self.lbl_status.setText(
                f"{acquired_fps:.1f} fps · {frames_written} written · {dropped} dropped · "
                f"{temp_c:.1f} °C · ≈{bytes_per_hour / 1e9:.1f} GB/h · "
                f"{disk_free_bytes / 1024**3:.0f} GB free"
            )
        else:
            self.lbl_status.setText("")
