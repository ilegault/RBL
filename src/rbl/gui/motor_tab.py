"""
motor_tab.py
PySide6 widget for the "Stepper Motors" outer tab.

Features:
  - Per-axis jog/move/stop/zero controls.
  - Per-axis slit speed (the Speed box sets Beamline's slit speed for Jog,
    Move, Overview, and Raster Planner) and target position in cps OR mm/s / mm
    (unit toggle).
  - Per-axis Enable (SH) / Disable (MO) buttons; also single-axis and all-axis.
  - Automated homing with HM at 900 cps (ADR 0010, ADR 0012): moves off the
    switch if needed (2000 counts at 1800 cps), then runs one HM pass at
    900 cps and defines zero (DP=0, DE=0) at the stop.
  - Big red EMERGENCY STOP always visible.

HOMING WITH HM (ADR 0010, ADR 0012)
-----------------------------------
Each axis homes with NEC's `HM` sequence:

  - "Home {axis}" on each panel: pre-home move off the switch if needed, then
    one `HM` pass at 900 cps, defining `DP=0` and `DE=0` at the stop. When the
    axis is already zeroed, the stop position is read first as home drift, and
    a stall-size drift shows a warning dialog after logging.
  - "Auto-Home All — In Pairs" (default) / "Auto-Home All — One at a Time":
    homes non-opposing pairs (A with C, then B with D) concurrently, or all four
    sequentially when pairing is unchecked; a failure lets its pair finish and
    stops before the next pair (or stops immediately when sequential), while
    home warnings carry on and show `"Homed ⚠"` (with any stall-size drifts
    collected into one summary warning dialog). (AutoHomeAllWorker.)

  - Every finished home — single-axis or Auto-Home, success or failure —
    appends one row to the homing log CSV (`homing_log_writer.py`) carrying the
    estimated drift and travel snapshot taken before the home moved the axis,
    and logs its path before any warning dialog.
  - ADR 0013: a home whose `HM` ran out its leg budget (`HomeResult.stalled`)
    un-zeroes the axis — single-axis or Auto-Home — because the jaw's position
    is no longer known. On connect, `_SD` (the limit-switch deceleration that
    `startup_sequence` sends) is read back and logged for every axis, with a
    `!` line if it is not `LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2`.

EDGE-RETURN AND STROKE TESTS (TEST QUEUE)
----------------------------------------
"Edge-Return Test — Homing Repeatability" runs EdgeReturnWorker on one axis at
the Approach speed so the operator can tell switch jitter (a few counts) from
lost steps (jumps of about 8 counts) without guessing. "Stroke test" runs
StrokeTestWorker limit-to-limit at 1800 cps to separate out-slip from in-slip.
Neither EVER defines zero (no DP, no mark_zeroed) and the below-home floor does
not apply to them: they are measurements, not homing. Both refuse to start
unless the Galil is connected and nothing is homing, and while one runs it
locks those axes' motion controls, the auto-home button and the test settings.
One CSV per axis for the whole run is written at the end (at least two readings
for edge-return, at least one for stroke test). An operator can also build a
shared Test queue mixing edge-return and stroke runs, or run non-opposing pairs
(A+C or B+D) in parallel; any axis that hits a safety stop is skipped in later
rows of that queue run, while a stall stops the partner, ends the queue,
un-zeroes the stalled axis, and raises a dismissible banner (ADR 0012 decisions
7 and 8).

Any homing run locks its axis's jog/move/zero controls (a second command on a
homing axis is the thing to prevent) but never its Stop, its Home button —
which reads Cancel while running — or the EMERGENCY STOP, which additionally
cancels every run in progress, because an abort that the next pass undoes a
second later is not a stop.

SWITCH MAP
----------
"Switch Map — Where the Switches Change" runs SwitchMapWorker on one axis,
stepping slowly in through the home switch and reverse limit and back out to
measure trip/release positions and hysteresis. It NEVER defines zero. While it
runs it locks that axis's motion controls, the auto-home button, the
edge-return button, and the Approach speed box, and refuses to start alongside
any homing or edge-return run.
"""
import dataclasses
from collections.abc import Sequence
from datetime import datetime

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from rbl.config import hardware_config as SC
from rbl.config import slit_settings_store
from rbl.gui import theme
from rbl.gui.widgets.command_console import HistoryLineEdit, LogPane
from rbl.gui.widgets.inputs import NoScrollComboBox, QuietDoubleSpinBox, unit_row
from rbl.gui.widgets.rest_bar import rest_bar_style
from rbl.hardware.edge_return import analyse_edge_returns, summary_line
from rbl.hardware.estimated_drift import DriftEstimate
from rbl.hardware.galil_driver import GalilController, GalilError
from rbl.hardware.galil_workers import (
    AutoHomeAllWorker,
    EdgeReturnWorker,
    GalilPollWorker,
    HomeResult,
    HomingWorker,
    StrokeTestWorker,
    SwitchMapWorker,
)
from rbl.hardware.stroke_test import StrokeReading
from rbl.hardware.switch_map import SwitchMapRow
from rbl.services.edge_return_queue import (
    EdgeReturnQueueRow,
    StrokeQueueRow,
    TestQueueRow,
    axes_to_run,
    row_label,
    run_stalled,
)
from rbl.services.edge_return_writer import write_edge_return_csv
from rbl.services.homing_log_writer import HomingLogRow, append_homing_log_row
from rbl.services.stroke_test_writer import write_stroke_test_csv
from rbl.services.switch_map_writer import write_switch_map_csv


def dp_axes(command: str) -> str:
    """Return the axis letters defined by a Galil ``DP`` command.

    Supports named form (``DPA=0``, ``DP A=0``, ``DP C=0``) and positional
    form (``DP 0,,5`` -> ``"AC"``, first four slots only). Anything not
    starting with ``DP`` or ``DP`` with no arguments returns ``""``.
    """
    s = command.strip().upper()
    if not s.startswith("DP"):
        return ""
    if len(s) > 2 and s[2].isalpha() and s[2] not in SC.AXIS_LETTERS:
        return ""
    rest = s[2:].strip()
    if not rest:
        return ""
    if "=" in rest:
        found: list[str] = []
        for part in rest.split(","):
            if "=" not in part:
                continue
            lhs = part.split("=", 1)[0].strip()
            for ch in lhs:
                if ch in SC.AXIS_LETTERS and ch not in found:
                    found.append(ch)
        return "".join(found)
    slots = rest.split(",")[:len(SC.AXIS_LETTERS)]
    return "".join(SC.AXIS_LETTERS[i] for i, slot in enumerate(slots) if slot.strip())


def _stall_warnings(result: HomeResult) -> list[str]:
    """Return any stall-size home-drift warnings carried by `result`."""
    return [w for w in result.warnings if "stall size" in w]


def _record_home_result(
    result: HomeResult,
    log_fn,
    drift_snapshot: tuple[DriftEstimate | None, str] = (None, ""),
) -> None:
    """Append one homing-log row for `result` and log the file path."""
    est, travel_since_zero = drift_snapshot
    warning = (
        "; ".join(result.warnings)
        if result.success
        else f"failed: {result.message}"
    )
    path = append_homing_log_row(
        HomingLogRow(
            time=datetime.now(),
            axis=result.axis,
            stop_code=result.stop_code,
            home_drift_counts=result.home_drift_counts,
            estimated_drift_counts=None if est is None else round(est.counts),
            estimated_drift_spread_counts=(
                None if est is None else round(est.spread_counts)
            ),
            travel_since_zero=travel_since_zero,
            warning=warning,
        )
    )
    log_fn(f"# Homing log: {path}")

# ─── Per-axis control groupbox ────────────────────────────────────────────────

class AxisControls(QGroupBox):
    """One self-contained panel for one slit."""

    homing_state_changed = Signal(bool)

    def __init__(self, axis_letter: str, get_galil_fn, log_fn, beamline,
                 parent=None, busy_fn=None):
        super().__init__(f"{SC.AXIS_NAMES[axis_letter]}  (axis {axis_letter})", parent)
        self.axis      = axis_letter
        self.slit      = SC.AXIS_NAMES[axis_letter]
        self.get_galil = get_galil_fn
        self.log       = log_fn
        # Motion is logged and published through Beamline rather than straight
        # to this tab's console, so a move made here also reaches the Overview
        # — and one made there also reaches this panel. See Beamline.move_slit.
        self.beamline  = beamline
        self._busy_fn  = busy_fn
        self._homing_worker: HomingWorker | None = None
        self._homing_in_progress = False
        self._last_home_result: HomeResult | None = None
        self._pending_drift_snapshot: tuple[DriftEstimate | None, str] = (None, "")
        # A status line held by something outside this panel — the all-axes
        # auto-home sequencer, which drives this axis without owning one of
        # this panel's workers. While it is set, the 5 Hz poll must not paint
        # over it with "Idle", which is what update_state would otherwise do
        # between two of the sequencer's commands.
        # WHO OWNS ZEROED: Beamline (_zeroed_axes) is the single owner of zeroed,
        # per axis — turned on by homing, Zero (DP), or a console DP, and
        # cleared on Galil connect and emergency stop (not by limit trips or
        # Motor Off, where the controller/stepper holds its position).
        self._external_status: str | None = None
        self._controls_unlocked = False

        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(2)
        main_layout.setContentsMargins(4, 4, 4, 4)

        # --- Live readouts (always visible) ------------------------------
        status_form = QFormLayout()
        status_form.setSpacing(2)
        self.lbl_pos    = QLabel("— cts  /  — mm")
        self.lbl_status = QLabel("Disconnected")
        self.lbl_status.setStyleSheet("color: #888;")
        self.lbl_info   = QLabel("F:— R:— H:—  |  BL:— FL:—")
        self.lbl_drift  = QLabel("Est. drift: unknown")
        self.lbl_drift.setStyleSheet(theme.status_label(theme.NEUTRAL, bold=False))
        status_form.addRow("Position:", self.lbl_pos)
        status_form.addRow("Status:",   self.lbl_status)
        status_form.addRow("Sw/Lim:",   self.lbl_info)
        status_form.addRow(self.lbl_drift)
        main_layout.addLayout(status_form)

        # --- Full-mode-only controls (hidden in simple mode) -------------
        self._full_widget = QWidget()
        full_form = QFormLayout(self._full_widget)
        full_form.setSpacing(2)
        full_form.setContentsMargins(0, 0, 0, 0)

        # Jog row
        jog_row = QHBoxLayout()
        self.btn_jog_neg = QPushButton("Jog −")
        self.btn_jog_pos = QPushButton("Jog +")
        self.btn_jog_neg.setMinimumHeight(30)
        self.btn_jog_pos.setMinimumHeight(30)
        self.btn_jog_neg.pressed.connect(lambda: self._jog(-1))
        self.btn_jog_neg.released.connect(self._stop)
        self.btn_jog_pos.pressed.connect(lambda: self._jog(+1))
        self.btn_jog_pos.released.connect(self._stop)
        jog_row.addWidget(self.btn_jog_neg)
        jog_row.addWidget(self.btn_jog_pos)
        full_form.addRow("Jog:", jog_row)

        # Slit speed with unit toggle
        speed_row = QHBoxLayout()
        self.spn_speed = QuietDoubleSpinBox()
        self.spn_speed.setMaximumWidth(100)
        self.spn_speed.setToolTip(
            "Speed for Jog and Move on this axis, and for moves to this slit "
            "from the Overview and the Raster Planner. Applies to the next command."
        )
        self.cbo_speed_unit = NoScrollComboBox()
        self.cbo_speed_unit.addItems(["cps", "mm/s"])
        self.cbo_speed_unit.currentIndexChanged.connect(self._on_speed_unit_changed)
        speed_row.addWidget(self.spn_speed, stretch=1)
        speed_row.addWidget(self.cbo_speed_unit)
        full_form.addRow("Slit speed:", speed_row)
        self._set_speed_unit_range("cps")
        self.spn_speed.setValue(self.beamline.slit_speed_cps(self.axis))
        self.spn_speed.valueChanged.connect(self._on_speed_edited)

        # Stop / Zero row
        ctrl_row1 = QHBoxLayout()
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setMinimumHeight(30)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_zero = QPushButton("Zero here")
        self.btn_zero.setMinimumHeight(30)
        self.btn_zero.clicked.connect(self._define_zero)
        ctrl_row1.addWidget(self.btn_stop)
        ctrl_row1.addWidget(self.btn_zero)
        full_form.addRow(ctrl_row1)

        # Enable / Disable per-axis row
        ctrl_row2 = QHBoxLayout()
        self.btn_enable_axis  = QPushButton(f"Enable {axis_letter}")
        self.btn_disable_axis = QPushButton(f"Disable {axis_letter}")
        self.btn_enable_axis.setStyleSheet(
            "QPushButton { background:#1a7000; color:white; font-weight:bold; }"
            "QPushButton:hover { background:#228a00; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_disable_axis.setStyleSheet(
            "QPushButton { background:#8c5800; color:white; }"
            "QPushButton:hover { background:#a06600; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_enable_axis.clicked.connect(self._enable_axis)
        self.btn_disable_axis.clicked.connect(self._disable_axis)
        ctrl_row2.addWidget(self.btn_enable_axis)
        ctrl_row2.addWidget(self.btn_disable_axis)
        full_form.addRow(ctrl_row2)

        main_layout.addWidget(self._full_widget)

        # --- Target move (always visible) --------------------------------
        target_form = QFormLayout()
        target_form.setSpacing(2)
        move_row = QHBoxLayout()
        self.spn_target = QuietDoubleSpinBox()
        self.spn_target.setMaximumWidth(100)
        self.cbo_target_unit = NoScrollComboBox()
        self.cbo_target_unit.addItems(["counts", "mm"])
        self.cbo_target_unit.setCurrentIndex(1)          # default to mm
        self.cbo_target_unit.currentIndexChanged.connect(self._on_target_unit_changed)
        self.btn_move = QPushButton("Move to")
        self.btn_move.setMinimumHeight(30)
        self.btn_move.clicked.connect(self._move_absolute)
        move_row.addWidget(self.spn_target, stretch=1)
        move_row.addWidget(self.cbo_target_unit)
        move_row.addWidget(self.btn_move)
        target_form.addRow("Target:", move_row)
        main_layout.addLayout(target_form)
        self._set_target_unit_range("mm")

        # --- Home button (always visible) --------------------------------
        home_row = QHBoxLayout()
        home_row.setSpacing(4)

        self.btn_home = QPushButton(f"Home {axis_letter}")
        self.btn_home.setStyleSheet(
            "QPushButton { background:#004e8c; color:white; font-weight:bold; }"
            "QPushButton:hover { background:#0063b1; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_home.setToolTip(
            f"Moves the axis off its switch if it is on one "
            f"({SC.PRE_HOME_MOVE_COUNTS} counts at {SC.DEFAULT_SPEED_COUNTS_PER_SEC} cps), "
            f"then homes with one HM pass at {SC.HOMING_SPEED_COUNTS_PER_SEC} cps "
            f"and zeroes at the stop."
        )
        self.btn_home.clicked.connect(lambda: self._start_homing())
        home_row.addWidget(self.btn_home)

        main_layout.addLayout(home_row)

        self._rest_buttons = (self.btn_move, self.btn_jog_neg, self.btn_jog_pos)
        self._rest_base_styles = {btn: btn.styleSheet() for btn in self._rest_buttons}
        self._rest_timer = QTimer(self)
        self._rest_timer.setInterval(50)
        self._rest_timer.timeout.connect(self._on_rest_tick)

        self.set_enabled(False)

    # ---- Unit helpers -------------------------------------------------------

    def _set_speed_unit_range(self, unit: str):
        if unit == "cps":
            self.spn_speed.setDecimals(0)
            self.spn_speed.setRange(float(SC.SLIT_SPEED_MIN_COUNTS_PER_SEC), 100_000.0)
            self.spn_speed.setSingleStep(100.0)
        else:  # mm/s
            max_mms = SC.cps_to_mm_per_sec(self.axis, 100_000)
            self.spn_speed.setDecimals(2)
            self.spn_speed.setRange(0.01, max_mms)
            self.spn_speed.setSingleStep(0.1)

    def _set_target_unit_range(self, unit: str):
        if unit == "counts":
            self.spn_target.setDecimals(0)
            self.spn_target.setRange(-10_000_000.0, 10_000_000.0)
            self.spn_target.setSingleStep(100.0)
        else:  # mm
            max_mm = SC.counts_to_mm(self.axis, 10_000_000)
            self.spn_target.setDecimals(3)
            self.spn_target.setRange(-max_mm, max_mm)
            self.spn_target.setSingleStep(0.1)

    def _on_speed_edited(self, _value):
        self.beamline.set_slit_speed_cps(self.axis, self._speed_in_cps())

    def _on_speed_unit_changed(self, idx: int):
        unit = self.cbo_speed_unit.itemText(idx)
        old  = self.spn_speed.value()
        # Re-expressing the same speed in another unit must not transiently
        # clamp or alter Beamline's slit speed while the range updates.
        self.spn_speed.blockSignals(True)
        try:
            self._set_speed_unit_range(unit)
            if unit == "mm/s":
                # convert old cps value to mm/s
                self.spn_speed.setValue(SC.cps_to_mm_per_sec(self.axis, old))
            else:
                # convert old mm/s value to cps
                self.spn_speed.setValue(float(SC.mm_per_sec_to_cps(self.axis, old)))
        finally:
            self.spn_speed.blockSignals(False)

    def _on_target_unit_changed(self, idx: int):
        unit = self.cbo_target_unit.itemText(idx)
        old  = self.spn_target.value()
        self._set_target_unit_range(unit)
        if unit == "mm":
            # old was counts
            self.spn_target.setValue(SC.counts_to_mm(self.axis, old))
        else:
            # old was mm
            self.spn_target.setValue(float(SC.mm_to_counts(self.axis, old)))

    def _speed_in_cps(self) -> int:
        v    = self.spn_speed.value()
        unit = self.cbo_speed_unit.currentText()
        if unit == "mm/s":
            return SC.mm_per_sec_to_cps(self.axis, v)
        return int(round(v))

    def _target_in_counts(self) -> int:
        v    = self.spn_target.value()
        unit = self.cbo_target_unit.currentText()
        if unit == "mm":
            return SC.mm_to_counts(self.axis, v)
        return int(round(v))

    def set_target_mm(self, mm: float):
        """Show a target commanded from anywhere — here, or the Overview tab.

        Converted into whatever unit this panel is currently displaying, so an
        Overview move made in mm still lands correctly in a box switched to
        counts. Written through sync_value() so it defers rather than
        overwriting a target somebody is part-way through typing.
        """
        if self.cbo_target_unit.currentText() == "counts":
            value = float(SC.mm_to_counts(self.axis, mm))
        else:
            value = float(mm)
        if abs(self.spn_target.value() - value) < 1e-9:
            return
        self.spn_target.sync_value(value)

    # ---- Enable state -------------------------------------------------------

    def set_enabled(self, on: bool):
        self._controls_unlocked = bool(on)
        for w in (self.btn_stop, self.btn_zero, self.spn_target,
                  self.spn_speed, self.btn_enable_axis,
                  self.btn_disable_axis, self.btn_home):
            w.setEnabled(on)
        self._apply_rest()

    @property
    def rest_timer(self) -> QTimer:
        """50 ms timer animating the post-move rest bar while resting."""
        return self._rest_timer

    def _on_rest_tick(self):
        self._apply_rest()

    def _apply_rest(self):
        fraction = self.beamline.rest_fraction(self.axis)
        rested = fraction >= 1.0
        for btn in self._rest_buttons:
            btn.setEnabled(self._controls_unlocked and rested)
            base = self._rest_base_styles[btn]
            style = base if rested else base + rest_bar_style(fraction)
            if btn.styleSheet() != style:
                btn.setStyleSheet(style)
        if rested:
            if self._rest_timer.isActive():
                self._rest_timer.stop()
        elif not self._rest_timer.isActive():
            self._rest_timer.start()

    # ---- GUI -> Galil action handlers ----------------------------------------

    def set_simple_mode(self, simple: bool):
        """Toggle between full and simple (compact) mode."""
        self._full_widget.setVisible(not simple)

        if simple:
            label_font  = QFont()
            label_font.setPointSize(13)
            status_font = QFont()
            status_font.setPointSize(13)
            status_font.setBold(True)
            btn_font    = QFont()
            btn_font.setPointSize(13)
            btn_font.setBold(True)
            spn_font    = QFont()
            spn_font.setPointSize(13)
            btn_h       = 52
            spn_h       = 44
        else:
            label_font  = QFont()
            status_font = QFont()
            btn_font    = QFont()
            spn_font    = QFont()
            btn_h       = 0
            spn_h       = 0

        for lbl in (self.lbl_pos, self.lbl_info, self.lbl_drift):
            lbl.setFont(label_font)
        self.lbl_status.setFont(status_font)

        for btn in (self.btn_move, self.btn_home):
            btn.setFont(btn_font)
            btn.setMinimumHeight(btn_h)

        self.spn_target.setFont(spn_font)
        self.cbo_target_unit.setFont(spn_font)
        self.spn_target.setMinimumHeight(spn_h)
        self.cbo_target_unit.setMinimumHeight(spn_h)


    def _jog(self, direction: int):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        try:
            if direction < 0 and self.beamline.is_zeroed(self.axis):
                # Jog - on a zeroed axis runs to home instead of past it;
                # releasing the button still sends ST through _stop.
                sp = self.beamline.slit_speed_cps(self.axis)
                self.log(f"> SP {self.axis}={sp} ; PA {self.axis}=0 ; BG {self.axis}"
                         f"   (Jog − on a zeroed axis stops at home)")
                self.beamline.move_axis_counts(self.axis, 0)
                return
            speed_cps = self.beamline.slit_speed_cps(self.axis)
            speed = speed_cps * (1 if direction > 0 else -1)
            prefix = "," * "ABCD".index(self.axis)
            self.log(f"> JG {prefix}{speed} ; BG {self.axis}")
            self.beamline.jog_axis(self.axis, direction)
        except (GalilError, ConnectionError) as e:
            self.log(f"! {e}")

    def _stop(self):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        try:
            self.log(f"> ST {self.axis}")
            g.stop(self.axis)
        except (GalilError, ConnectionError) as e:
            self.log(f"! {e}")

    def _move_absolute(self):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        target = self._target_in_counts()
        target_mm = SC.counts_to_mm(self.axis, target)
        refusal = self.beamline.floor_refusal(self.axis, target)
        if refusal is not None:
            self.beamline.log_motor("! " + refusal)
            return
        speed = self.beamline.slit_speed_cps(self.axis)
        # The move goes through Beamline.move_axis_counts so every move
        # carries its slit speed (SP before PA); this panel still owns the
        # counts/mm unit toggle and the soft-limit dialog below, neither of
        # which the Overview has.
        self.beamline.log_motor(
            f"> SP {self.axis}={speed} ; PA {self.axis}={target} ({target_mm:+.3f} mm) ; "
            f"BG {self.axis}   [{self.slit}]")
        self.beamline.note_slit_target(self.slit, target_mm)
        try:
            self.beamline.move_axis_counts(self.axis, target)
        except GalilError as e:
            self.log(f"! {e}")
            if e.code == 22:
                QMessageBox.warning(self, "Soft-limit hit",
                                    f"{self.axis} target {target} cts ({target_mm:+.3f} mm) "
                                    f"is beyond the soft limit.")
        except ConnectionError as e:
            self.log(f"! {e}")

    def _define_zero(self):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        try:
            self.log(f"> DP {self.axis}=0")
            g.define_zero(self.axis)
            self.beamline.mark_zeroed(self.axis)
        except (GalilError, ConnectionError) as e:
            self.log(f"! {e}")

    def _enable_axis(self):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        try:
            self.log(f"> SH {self.axis}")
            g.enable(self.axis)
        except (GalilError, ConnectionError) as e:
            self.log(f"! {e}")

    def _disable_axis(self):
        g = self.get_galil()
        if g is None or not g.connected:
            return
        try:
            self.log(f"> MO {self.axis}")
            g.disable(self.axis)
        except (GalilError, ConnectionError) as e:
            self.log(f"! {e}")

    def homing_active(self) -> bool:
        """Is this axis inside a homing run — its own, or the tab's sequencer?"""
        if self._external_status is not None:
            return True
        return self._homing_worker is not None and self._homing_worker.isRunning()

    def cancel_homing(self):
        """Stop this panel's own homing run, if one is going.

        Cooperative: the routine checks between commands, so this stops the
        NEXT command rather than the motion already underway. That is what
        makes an EMERGENCY STOP stick instead of being undone by the next pass.
        """
        if self._homing_worker is not None and self._homing_worker.isRunning():
            self._homing_worker.cancel()

    def set_motion_controls_enabled(self, on: bool):
        """Everything that could put a SECOND command on this axis.

        Deliberately not the home button: while a run is going it reads
        Cancel, and locking the operator out of their own way to stop it is
        the opposite of safe. Stop stays live for the same reason.
        """
        self._controls_unlocked = bool(on)
        for w in (self.btn_zero, self.spn_target, self.spn_speed,
                  self.btn_enable_axis, self.btn_disable_axis):
            w.setEnabled(on)
        self._apply_rest()

    def _start_homing(self):
        """Start (or cancel) this axis's homing run."""
        g = self.get_galil()
        if g is None or not g.connected:
            return
        if self._homing_worker is not None and self._homing_worker.isRunning():
            self._homing_worker.cancel()
            self._reset_home_buttons()
            return
        if self._external_status is not None:
            return   # the tab's sequencer owns this axis right now
        if self._busy_fn is not None and self._busy_fn():
            return

        self.log(f"# Starting auto-home for axis {self.axis}…")
        self.btn_home.setText("Cancel")
        self.lbl_status.setText("Homing…")
        self.lbl_status.setStyleSheet("color: #c07000; font-weight: bold;")

        # A jog or a Move on this axis mid-run would collide with the routine's
        # own motion. The home button stays live — it is the Cancel.
        self._homing_in_progress = True
        self._last_home_result = None
        self._pending_drift_snapshot = self.beamline.drift_snapshot(self.axis)
        self.homing_state_changed.emit(True)
        self.set_motion_controls_enabled(False)

        self._homing_worker = HomingWorker(
            g, self.axis, self, zeroed=self.beamline.is_zeroed(self.axis),
        )
        self._homing_worker.progress.connect(self.log)
        self._homing_worker.result.connect(self._on_homing_result)
        self._homing_worker.done.connect(self._on_homing_done)
        self._homing_worker.start()

    def _on_homing_result(self, result: HomeResult):
        self._last_home_result = result
        snapshot = self._pending_drift_snapshot
        self._pending_drift_snapshot = (None, "")
        _record_home_result(result, self.log, snapshot)

    def _reset_home_buttons(self):
        self.btn_home.setText(f"Home {self.axis}")

    def _on_homing_done(self, success: bool, msg: str):
        self._reset_home_buttons()
        self._pending_drift_snapshot = (None, "")
        g = self.get_galil()
        # Only hand the controls back if there is still something to command:
        # the link may have dropped underneath the run, which is one of the
        # ways it ends.
        self._homing_in_progress = False
        self.homing_state_changed.emit(False)
        self.set_motion_controls_enabled(bool(g is not None and g.connected))
        if success:
            # Homing ends on DP=0, so this axis is now zeroed on Beamline.
            self.beamline.mark_zeroed(self.axis)
        elif self._last_home_result is not None and self._last_home_result.stalled:
            # ADR 0013: a home whose HM ran out its leg budget leaves the
            # position unknown, so a zero from an earlier home no longer holds.
            self.beamline.clear_zeroed_axis(self.axis)
        self.log(f"{'✓' if success else '✗'} {msg}")
        if not success:
            QMessageBox.warning(self, "Homing failed", msg)
        elif self._last_home_result is not None:
            stall_warnings = _stall_warnings(self._last_home_result)
            if stall_warnings:
                QMessageBox.warning(
                    self, "Large home drift", "\n".join(stall_warnings)
                )

    # ---- Status held from outside -------------------------------------------

    def set_external_status(self, text: str | None, role: str = None):
        """Hold this panel's status line while the tab's sequencer drives it.

        `None` releases it, and the next poll repaints the real state. Without
        this the 5 Hz poll would overwrite "Queued for auto-home" with "Idle"
        200 ms later, and an axis waiting its turn would look identical to one
        nobody intends to touch.
        """
        self._external_status = text
        if text is None:
            return
        self.lbl_status.setText(text)
        self.lbl_status.setStyleSheet(
            theme.status_label(role) if role else "color: #c07000; font-weight: bold;")

    # ---- State update slot --------------------------------------------------

    def update_state(self, axis_state: dict):
        pos = axis_state["pos"]
        self.lbl_pos.setText(f"{pos:,} cts  /  {SC.counts_to_mm(self.axis, pos):+.4f} mm")

        # Don't overwrite "Homing…" while a homing run owns this axis — its
        # own worker, or the tab's all-axes sequencer.
        if not self.homing_active():
            enabled = axis_state.get("enabled", True)
            sw      = axis_state["switches"]
            if axis_state["moving"]:
                self.lbl_status.setText("Moving  [enabled]")
                self.lbl_status.setStyleSheet("color: #c05000; font-weight: bold;")
            elif not enabled:
                self.lbl_status.setText("Disabled")
                self.lbl_status.setStyleSheet(theme.status_label(theme.MUTED))
            elif sw["forward_switch"]:
                self.lbl_status.setText("FWD LIMIT active")
                self.lbl_status.setStyleSheet(theme.status_label(theme.FAULT))
            elif sw["reverse_switch"] or sw["home_switch"]:
                if sw["reverse_switch"] and sw["home_switch"]:
                    label = "HOME + REV LIMIT"
                elif sw["reverse_switch"]:
                    label = "REV LIMIT"
                else:
                    label = "HOME"
                self.lbl_status.setText(label)
                self.lbl_status.setStyleSheet("color: #cc6600; font-weight: bold;")
            else:
                self.lbl_status.setText("Idle  [enabled]")
                self.lbl_status.setStyleSheet(theme.status_label(theme.OK))

        sw = axis_state["switches"]
        def fmt(b): return "●" if b else "○"
        sw_text = (f"F:{fmt(sw['forward_switch'])} "
                   f"R:{fmt(sw['reverse_switch'])} "
                   f"H:{fmt(sw['home_switch'])}")
        current = self.lbl_info.text()
        lim_part = current.split("|", 1)[1].strip() if "|" in current else "BL:— FL:—"
        self.lbl_info.setText(f"{sw_text}  |  {lim_part}")

        drift = self.beamline.estimated_drift(self.axis)
        if drift is None:
            self.lbl_drift.setText("Est. drift: unknown")
            self.lbl_drift.setStyleSheet(theme.status_label(theme.NEUTRAL, bold=False))
        else:
            c = drift.counts
            s = drift.spread_counts
            mm = c / SC.STEPS_PER_MM[self.axis]
            self.lbl_drift.setText(
                f"Est. drift: {round(c):+d} ± {round(s)} cts ({mm:+.3f} mm)"
            )
            threshold_cts = (
                self.beamline.rehome_threshold_mm() * SC.STEPS_PER_MM[self.axis]
            )
            if abs(c) + s > threshold_cts:
                self.lbl_drift.setStyleSheet(theme.status_label(theme.WARN))
            else:
                self.lbl_drift.setStyleSheet(
                    theme.status_label(theme.NEUTRAL, bold=False)
                )

        self._apply_rest()

    def update_soft_limits(self, fl_counts: int, bl_counts: int):
        current = self.lbl_info.text()
        sw_part = current.split("|", 1)[0].strip() if "|" in current else "F:— R:— H:—"
        self.lbl_info.setText(f"{sw_part}  |  BL:{bl_counts:,}   FL:{fl_counts:,}")


# ─── Top-level tab widget ─────────────────────────────────────────────────────

class MotorTab(QWidget):
    """The "Stepper Motors" outer tab."""

    # Raw per-axis poll snapshot (axis letter -> {pos, moving, switches,
    # enabled}, exactly GalilPollWorker.state's shape). Feeds
    # Beamline.ingest_motor_poll, which fills in per-axis zeroed from
    # Beamline's own state (WHO OWNS ZEROED) and publishes MotorState.
    raw_state_changed = Signal(dict)

    # Emitted when the Galil link drops. Feeds Beamline.motors_disconnected.
    motors_disconnected = Signal()

    @property
    def galil(self) -> GalilController:
        return self.beamline.galil

    def __init__(self, beamline, parent=None):
        super().__init__(parent)
        # Beamline owns the GalilController; this tab reaches it through a
        # delegating property (self.galil) so the many existing call sites
        # below don't need touching. MotorTab does not construct or own it.
        self.beamline = beamline
        self.worker = None

        # The all-axes homing worker, while running.
        self._auto_worker: AutoHomeAllWorker | None = None
        self._auto_homing_locked = False
        self._auto_failures: list[str] = []
        self._auto_results: dict[str, HomeResult] = {}
        self._auto_stall_warnings: list[str] = []
        self._auto_drift_snapshots: dict[str, tuple[DriftEstimate | None, str]] = {}

        outer_layout = QHBoxLayout(self)
        outer_layout.setContentsMargins(8, 8, 8, 8)
        outer_layout.setSpacing(8)
        left_layout = QVBoxLayout()
        left_layout.setSpacing(8)

        # ── Connection bar ──────────────────────────────────────────────────
        conn_box = QGroupBox("Galil DMC-4103 Connection")
        conn = QHBoxLayout(conn_box)
        conn.addWidget(QLabel("IP:"))
        self.ip_edit = QLineEdit("192.168.42.1")
        self.ip_edit.setMaximumWidth(140)
        conn.addWidget(self.ip_edit)
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self._toggle_connection)
        conn.addWidget(self.btn_connect)
        self.lbl_conn_status = QLabel("● Disconnected")
        self.lbl_conn_status.setStyleSheet(theme.pill(False))
        conn.addWidget(self.lbl_conn_status)
        self.lbl_model = QLabel("")
        self.lbl_model.setStyleSheet(f"color: {theme.NEUTRAL}; font-style: italic;")
        conn.addWidget(self.lbl_model, stretch=1)
        left_layout.addWidget(conn_box)

        # ── Slit offset notice ──────────────────────────────────────────
        offset_box = QGroupBox("Slit Position Reference — Absolute Distance from Beam Centre")
        offset_outer = QVBoxLayout(offset_box)
        offset_outer.setSpacing(4)

        notice_lbl = QLabel(
            "All position inputs and readouts for each slit are in absolute distance "
            "from the beam centre (mm). When a slit is at the homed / zeroed position "
            "(counts = 0), it physically sits 0.2 mm from centre — giving a 0.4 mm total "
            "gap between opposing slits. The software automatically accounts for this 0.2 mm "
            "hardware offset in every conversion.\n\n"
            "➡  Type the true absolute distance you want, NOT a pre-corrected number. "
            "The 0.2 mm offset is applied for you inside the conversion. "
            "Example: to place a slit 1.5 mm from beam centre, enter 1.5 mm in the Target "
            "box (not 1.3 mm). The software subtracts the 0.2 mm offset internally, moves "
            "the slit so it ends up exactly 1.5 mm from centre, and the Position readout "
            "then shows 1.5 mm. (Under the hood the extra travel past the homed spot is "
            "1.5 − 0.2 = 1.3 mm, but you never type that corrected value yourself.)\n\n"
            "⚠  The 0.2 mm offset is only valid after each axis has been properly zeroed "
            "(homed). Always zero all axes before operating the slits. Failure to do so "
            "will cause all absolute position values to be incorrect."
        )
        notice_lbl.setWordWrap(True)
        notice_lbl.setStyleSheet(
            "color: #333; font-size: 9pt; padding: 2px;"
        )
        offset_outer.addWidget(notice_lbl)
        left_layout.addWidget(offset_box)

        # ── Emergency stop + enable/disable rows ────────────────────────────
        estop_row = QHBoxLayout()
        self.btn_estop = QPushButton("EMERGENCY STOP (AB)")
        self.btn_estop.setMinimumHeight(44)
        self.btn_estop.setStyleSheet(
            "QPushButton { background:#aa0000; color:white; font-size:15px;"
            f" font-weight:bold; border:2px solid {theme.FAULT}; }}"
            f"QPushButton:hover {{ background:{theme.FAULT}; }}"
        )
        self.btn_estop.clicked.connect(self._emergency_stop)
        estop_row.addWidget(self.btn_estop, stretch=3)

        self.btn_enable_all  = QPushButton("Enable All (SH ABCD)")
        self.btn_disable_all = QPushButton("Disable All (MO)")
        self.btn_enable_all.setStyleSheet(
            "QPushButton { background:#1a7000; color:white; font-weight:bold; }"
            "QPushButton:hover { background:#228a00; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_disable_all.setStyleSheet(
            "QPushButton { background:#8c5800; color:white; }"
            "QPushButton:hover { background:#a06600; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_enable_all.clicked.connect(lambda: self._do(lambda g: g.enable("ABCD")))
        self.btn_disable_all.clicked.connect(lambda: self._do(lambda g: g.disable("ABCD")))
        estop_row.addWidget(self.btn_enable_all,  stretch=1)
        estop_row.addWidget(self.btn_disable_all, stretch=1)

        self.btn_simple_mode = QPushButton("Simple Mode")
        self.btn_simple_mode.setCheckable(True)
        self.btn_simple_mode.setMinimumHeight(44)
        self.btn_simple_mode.setStyleSheet(
            "QPushButton { background:#2b2b6e; color:white; font-weight:bold; }"
            "QPushButton:hover { background:#38388a; }"
            "QPushButton:checked { background:#5a5aaa; color:white; font-weight:bold; }"
        )
        self.btn_simple_mode.toggled.connect(self._toggle_simple_mode)
        estop_row.addWidget(self.btn_simple_mode, stretch=1)
        left_layout.addLayout(estop_row)

        # ── Automatic homing (all four axes) ────────────────────────────────
        left_layout.addWidget(self._build_auto_home_box())
        left_layout.addWidget(self._build_edge_return_box())
        left_layout.addWidget(self._build_switch_map_box())

        # ── 4 axis panels in 2×2 grid ────────────────────────────────────────
        grid = QGridLayout()
        grid.setSpacing(6)
        self.axes: dict[str, AxisControls] = {}
        for i, axis in enumerate(SC.AXIS_LETTERS):
            panel = AxisControls(
                axis, lambda: self.galil, self._log_line, beamline, self,
                busy_fn=lambda: (
                    bool(self._edge_workers)
                    or self._edge_queue_running
                    or self._switch_worker is not None
                ),
            )
            panel.homing_state_changed.connect(self._update_approach_speed_enabled)
            self.axes[axis] = panel
            grid.addWidget(panel, i // 2, i % 2)
        left_layout.addLayout(grid, stretch=1)

        # ── Console (right panel — full height) ────────────────────────────
        cons_box = QGroupBox("Command Console")
        cons = QVBoxLayout(cons_box)
        self.console = LogPane()
        cons.addWidget(self.console, stretch=1)
        manual_row = QHBoxLayout()
        self.manual_cmd = HistoryLineEdit()
        self.manual_cmd.setPlaceholderText("Manual DMC command (e.g. MG _RPA, TH, LS)")
        self.manual_cmd.returnPressed.connect(self._send_manual)
        self.btn_send = QPushButton("Send")
        self.btn_send.clicked.connect(self._send_manual)
        manual_row.addWidget(self.manual_cmd, stretch=1)
        manual_row.addWidget(self.btn_send)
        cons.addLayout(manual_row)

        # ── Assemble outer layout (left 2/3 controls, right 1/3 console) ──
        outer_layout.addLayout(left_layout, stretch=2)
        outer_layout.addWidget(cons_box, stretch=1)

        # ── Cross-screen motion (see Beamline.move_slit) ──────────────────
        #
        # A move commanded on the Overview tab reaches the Galil through
        # Beamline, not through this tab, so without these two connections it
        # was invisible here: nothing in the console, and a Target box still
        # showing whatever was in it before. Both screens now render every
        # move, whichever one issued it.
        beamline.motor_logged.connect(self._log_line)
        beamline.slit_target_changed.connect(self._on_slit_target_changed)

        self._set_buttons_connected(False)

    # ---- Automatic homing, all four axes -------------------------------------
    #
    # Bringing the slits up used to be eight deliberate gestures — jog each
    # axis onto its limit, then press its Home button — before any other
    # calibration could start. This button does that whole set from one click.

    _AUTO_HOME_BUTTON_SEQ = "Auto-Home All — One at a Time"
    _AUTO_HOME_BUTTON_PAIRED = "Auto-Home All — In Pairs"
    _AUTO_HOME_STANDING = (
        "Homes all four slits, one at a time, with one HM pass at "
        f"{SC.HOMING_SPEED_COUNTS_PER_SEC} cps per axis, zeroed at the stop. "
        "Stops at the first axis that fails. Start it and work on another tab."
    )
    _AUTO_HOME_STANDING_PAIRED = (
        "Homes all four slits in pairs, A with C then B with D, with one HM "
        f"pass at {SC.HOMING_SPEED_COUNTS_PER_SEC} cps per axis, zeroed at the "
        "stop. A failure lets its pair finish and stops before the next pair. "
        "Start it and work on another tab."
    )
    _AUTO_HOME_TOOLTIP_SEQ = (
        f"Homes A, then B, then C, then D with one HM pass at "
        f"{SC.HOMING_SPEED_COUNTS_PER_SEC} cps each, zeroing at the stop. "
        "Stops at the first axis that fails."
    )
    _AUTO_HOME_TOOLTIP_PAIRED = (
        "Homes A with C, then B with D, with one HM pass at "
        f"{SC.HOMING_SPEED_COUNTS_PER_SEC} cps each, zeroing at the stop. "
        "If an axis fails, its pair finishes and the next pair is not started."
    )

    def _auto_home_button_text(self) -> str:
        return (
            self._AUTO_HOME_BUTTON_PAIRED
            if self.chk_auto_home_paired.isChecked()
            else self._AUTO_HOME_BUTTON_SEQ
        )

    def _apply_auto_home_texts(self) -> None:
        paired = self.chk_auto_home_paired.isChecked()
        self.btn_auto_home_seq.setToolTip(
            self._AUTO_HOME_TOOLTIP_PAIRED if paired else self._AUTO_HOME_TOOLTIP_SEQ
        )
        if not self._auto_worker_running():
            self.btn_auto_home_seq.setText(self._auto_home_button_text())
            self._set_auto_home_note(
                self._AUTO_HOME_STANDING_PAIRED if paired else self._AUTO_HOME_STANDING
            )

    def _on_auto_home_paired_toggled(self, checked: bool) -> None:
        current, _warnings = slit_settings_store.load_settings()
        slit_settings_store.save_settings(
            dataclasses.replace(current, auto_home_paired=checked)
        )
        self._apply_auto_home_texts()

    def _build_auto_home_box(self) -> QGroupBox:
        box = QGroupBox("Automatic Homing — All Four Slits")
        lay = QVBoxLayout(box)
        lay.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(6)

        self.btn_auto_home_seq = QPushButton(self._AUTO_HOME_BUTTON_SEQ)
        self.btn_auto_home_seq.setMinimumHeight(40)
        self.btn_auto_home_seq.setStyleSheet(
            "QPushButton { background:#004e8c; color:white; font-weight:bold;"
            " font-size:14px; }"
            "QPushButton:hover { background:#0063b1; }"
            "QPushButton:disabled { background:#c0c0c0; color:#888; }"
        )
        self.btn_auto_home_seq.clicked.connect(self._start_auto_home)
        row.addWidget(self.btn_auto_home_seq, stretch=1)

        settings, _ = slit_settings_store.load_settings()
        self.beamline.set_rehome_threshold_mm(settings.rehome_threshold_mm)

        lbl_threshold = QLabel("Re-home hint above")
        self.spn_rehome_threshold = QuietDoubleSpinBox()
        self.spn_rehome_threshold.setDecimals(3)
        self.spn_rehome_threshold.setRange(0.001, 5.0)
        self.spn_rehome_threshold.setSingleStep(0.01)
        self.spn_rehome_threshold.setValue(settings.rehome_threshold_mm)
        threshold_tip = (
            "Each axis's estimated drift turns amber above this. "
            "It never blocks anything."
        )
        lbl_threshold.setToolTip(threshold_tip)
        self.spn_rehome_threshold.setToolTip(threshold_tip)
        self.spn_rehome_threshold.valueChanged.connect(
            self._on_rehome_threshold_changed
        )
        row.addWidget(lbl_threshold)
        row.addLayout(unit_row(self.spn_rehome_threshold, "mm"))

        lay.addLayout(row)

        settings, _warnings = slit_settings_store.load_settings()
        self.chk_auto_home_paired = QCheckBox("Home in pairs (A+C, then B+D)")
        self.chk_auto_home_paired.setChecked(settings.auto_home_paired)
        self.chk_auto_home_paired.toggled.connect(self._on_auto_home_paired_toggled)
        lay.addWidget(self.chk_auto_home_paired)

        self.lbl_auto_home = QLabel()
        self.lbl_auto_home.setWordWrap(True)
        self.lbl_auto_home.setStyleSheet(
            theme.status_label(theme.NEUTRAL, bold=False) + "font-size: 12px;")
        lay.addWidget(self.lbl_auto_home)

        self._apply_auto_home_texts()
        return box

    def _on_rehome_threshold_changed(self, value: float) -> None:
        self.beamline.set_rehome_threshold_mm(value)
        current, _ = slit_settings_store.load_settings()
        slit_settings_store.save_settings(
            dataclasses.replace(current, rehome_threshold_mm=float(value))
        )

    _EDGE_NOTE_STANDING = (
        "Moves the axis out and runs HM at the approach speed, cycle after cycle, "
        "recording where it stopped and where the home switch releases on the way "
        "back out. Never sets zero. A spread of a few counts is switch jitter; "
        "jumps of about 8 counts are lost steps."
    )
    _EDGE_NOTE_REFUSED = (
        "Edge-return test needs a connected Galil and no homing in progress."
    )
    _STROKE_NOTE_REFUSED = (
        "Stroke test needs a connected Galil and no homing in progress."
    )

    @staticmethod
    def _populate_test_axis_combo(combo: NoScrollComboBox) -> None:
        for letter in SC.AXIS_NAMES:
            combo.addItem(f"{letter} — {SC.AXIS_NAMES[letter]}", letter)
        for pair in SC.EDGE_RETURN_PAIRS:
            letters = "+".join(pair)
            names = " with ".join(SC.AXIS_NAMES[a] for a in pair)
            combo.addItem(f"{letters} — {names}", pair)

    def _build_edge_return_box(self) -> QGroupBox:
        """The edge-return test, stroke test, and shared test queue."""
        box = QGroupBox("Edge-Return Test — Homing Repeatability")
        lay = QVBoxLayout(box)
        lay.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(6)

        self.cbo_edge_axis = NoScrollComboBox()
        self._populate_test_axis_combo(self.cbo_edge_axis)
        row.addWidget(QLabel("Axis"))
        row.addWidget(self.cbo_edge_axis)

        self.spn_edge_cycles = QuietDoubleSpinBox()
        self.spn_edge_cycles.setDecimals(0)
        self.spn_edge_cycles.setRange(2.0, 100.0)
        self.spn_edge_cycles.setValue(float(SC.EDGE_RETURN_DEFAULT_CYCLES))
        row.addWidget(QLabel("Cycles"))
        row.addWidget(self.spn_edge_cycles)

        self.spn_edge_out = QuietDoubleSpinBox()
        self.spn_edge_out.setDecimals(0)
        self.spn_edge_out.setRange(500.0, 20000.0)
        self.spn_edge_out.setValue(float(SC.EDGE_RETURN_DEFAULT_OUT_COUNTS))
        row.addWidget(QLabel("Out (counts)"))
        row.addWidget(self.spn_edge_out)

        self.cbo_edge_out_speed = NoScrollComboBox()
        self.cbo_edge_out_speed.addItem(
            f"{SC.DEFAULT_SPEED_COUNTS_PER_SEC} cps (pre-home move speed)",
            SC.DEFAULT_SPEED_COUNTS_PER_SEC,
        )
        self.cbo_edge_out_speed.addItem("Approach speed", None)
        self.cbo_edge_out_speed.setCurrentIndex(0)
        self.cbo_edge_out_speed.setToolTip(
            "Speed of the move out before each HM. 1800 cps is what homing's "
            "pre-home move uses; Approach speed repeats runs taken before December 2026."
        )
        row.addWidget(QLabel("Out speed"))
        row.addWidget(self.cbo_edge_out_speed)

        approach_tip = (
            "Speed of the edge-return test: each cycle moves out, runs HM and "
            "steps back out to the release edge at this speed. It does not "
            f"affect homing, which always runs at {SC.HOMING_SPEED_COUNTS_PER_SEC} cps."
        )
        lbl_approach = QLabel("Edge-return approach speed (cps)")
        self.spn_approach_speed = QuietDoubleSpinBox()
        self.spn_approach_speed.setDecimals(0)
        self.spn_approach_speed.setRange(
            float(SC.SLIT_SPEED_MIN_COUNTS_PER_SEC),
            float(SC.HOME_APPROACH_SPEED_MAX_COUNTS_PER_SEC),
        )
        self.spn_approach_speed.setSingleStep(10.0)
        self.spn_approach_speed.setValue(float(self.beamline.home_approach_speed()))
        self.spn_approach_speed.setToolTip(approach_tip)
        lbl_approach.setToolTip(approach_tip)
        self.spn_approach_speed.valueChanged.connect(
            self._on_approach_speed_changed)
        row.addWidget(lbl_approach)
        row.addWidget(self.spn_approach_speed)

        self.btn_edge_run = QPushButton("Run edge-return test")
        self.btn_edge_run.clicked.connect(self._on_edge_run_clicked)
        row.addWidget(self.btn_edge_run, stretch=1)
        lay.addLayout(row)

        stroke_row = QHBoxLayout()
        stroke_row.setSpacing(6)
        self.cbo_stroke_axis = NoScrollComboBox()
        self._populate_test_axis_combo(self.cbo_stroke_axis)
        stroke_row.addWidget(QLabel("Stroke axis"))
        stroke_row.addWidget(self.cbo_stroke_axis)

        self.spn_stroke_cycles = QuietDoubleSpinBox()
        self.spn_stroke_cycles.setDecimals(0)
        self.spn_stroke_cycles.setRange(1.0, 100.0)
        self.spn_stroke_cycles.setValue(float(SC.STROKE_TEST_DEFAULT_CYCLES))
        stroke_row.addWidget(QLabel("Cycles"))
        stroke_row.addWidget(self.spn_stroke_cycles)

        self.btn_stroke_run = QPushButton("Run stroke test")
        self.btn_stroke_run.clicked.connect(self._on_stroke_run_clicked)
        stroke_row.addWidget(self.btn_stroke_run)

        self.btn_stroke_queue_add = QPushButton("Add stroke test to queue")
        self.btn_stroke_queue_add.clicked.connect(self._on_stroke_queue_add)
        stroke_row.addWidget(self.btn_stroke_queue_add, stretch=1)
        lay.addLayout(stroke_row)

        self.lbl_edge_note = QLabel(self._EDGE_NOTE_STANDING)
        self.lbl_edge_note.setWordWrap(True)
        self.lbl_edge_note.setStyleSheet(
            theme.status_label(theme.NEUTRAL, bold=False) + "font-size: 12px;")
        lay.addWidget(self.lbl_edge_note)

        banner_row = QHBoxLayout()
        banner_row.setSpacing(6)
        self.lbl_stall_banner = QLabel()
        self.lbl_stall_banner.setWordWrap(True)
        self.lbl_stall_banner.setStyleSheet(
            f"background:{theme.FAULT}; color:white; font-weight:bold; padding:6px;"
        )
        self.lbl_stall_banner.hide()
        self.btn_stall_dismiss = QPushButton("Dismiss")
        self.btn_stall_dismiss.clicked.connect(self._dismiss_stall_banner)
        self.btn_stall_dismiss.hide()
        banner_row.addWidget(self.lbl_stall_banner, stretch=1)
        banner_row.addWidget(self.btn_stall_dismiss)
        lay.addLayout(banner_row)

        self.lbl_test_queue = QLabel("Test queue")
        lay.addWidget(self.lbl_test_queue)

        self.lst_edge_queue = QListWidget()
        self.lst_edge_queue.setMaximumHeight(110)
        lay.addWidget(self.lst_edge_queue)

        queue_row = QHBoxLayout()
        queue_row.setSpacing(6)
        self.btn_edge_queue_add = QPushButton("Add to queue")
        self.btn_edge_queue_up = QPushButton("Up")
        self.btn_edge_queue_down = QPushButton("Down")
        self.btn_edge_queue_remove = QPushButton("Remove")
        self.btn_edge_queue_clear = QPushButton("Clear")
        self.btn_edge_queue_run = QPushButton("Run queue")
        self.btn_edge_queue_add.clicked.connect(self._on_edge_queue_add)
        self.btn_edge_queue_up.clicked.connect(self._on_edge_queue_up)
        self.btn_edge_queue_down.clicked.connect(self._on_edge_queue_down)
        self.btn_edge_queue_remove.clicked.connect(self._on_edge_queue_remove)
        self.btn_edge_queue_clear.clicked.connect(self._on_edge_queue_clear)
        self.btn_edge_queue_run.clicked.connect(self._on_edge_queue_run_clicked)
        for btn in (
            self.btn_edge_queue_add,
            self.btn_edge_queue_up,
            self.btn_edge_queue_down,
            self.btn_edge_queue_remove,
            self.btn_edge_queue_clear,
        ):
            queue_row.addWidget(btn)
        queue_row.addWidget(self.btn_edge_queue_run, stretch=1)
        lay.addLayout(queue_row)

        self._edge_workers: dict[str, EdgeReturnWorker | StrokeTestWorker] = {}
        self._edge_speed = 0
        self._edge_out_speed = 0
        self._edge_out_counts = 0
        self._edge_paired_with: dict[str, str] = {}
        self._edge_locked_axes: set[str] = set()
        self._edge_run_last_ok = True
        self._edge_run_last_msg = ""
        self._edge_stalled = False
        self._edge_queue: list[TestQueueRow] = []
        self._edge_queue_running = False
        self._edge_queue_cancelled = False
        self._edge_queue_index = 0
        self._edge_queue_failed: set[str] = set()
        self._edge_queue_ran = 0
        self._edge_queue_skipped = 0
        return box

    @property
    def edge_queue(self) -> list[TestQueueRow]:
        """Return a snapshot of the queued test rows in order."""
        return list(self._edge_queue)

    def _set_edge_note(self, text: str, role: str = theme.NEUTRAL):
        self.lbl_edge_note.setText(text)
        self.lbl_edge_note.setStyleSheet(
            theme.status_label(role, bold=False) + "font-size: 12px;")

    def _show_stall_banner(self, axis: str, msg: str) -> None:
        self.lbl_stall_banner.setText(
            f"STALL on axis {axis} [{SC.AXIS_NAMES[axis]}]: {msg} "
            f"The run and the queue were stopped and {axis} is no longer zeroed. "
            "Check the jaw before moving it."
        )
        self.lbl_stall_banner.show()
        self.btn_stall_dismiss.show()

    def _dismiss_stall_banner(self) -> None:
        self.lbl_stall_banner.hide()
        self.btn_stall_dismiss.hide()

    def _any_homing_active(self) -> bool:
        return (self._auto_worker_running()
                or bool(self._edge_workers)
                or self._edge_queue_running
                or self._switch_worker is not None
                or any(p.homing_active() for p in self.axes.values()))

    _SWITCH_NOTE_STANDING = (
        "Steps one axis in through the home switch and the reverse limit, "
        "one count at a time, then back out, and records where each switch "
        "trips and releases. Never sets zero."
    )
    _SWITCH_NOTE_REFUSED = (
        "Switch map needs a connected Galil and no homing or edge-return "
        "test in progress."
    )

    def _build_switch_map_box(self) -> QGroupBox:
        """The switch map: step slowly through home and reverse limit without DP."""
        box = QGroupBox("Switch Map — Where the Switches Change")
        lay = QVBoxLayout(box)
        lay.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(6)

        self.cbo_switch_axis = NoScrollComboBox()
        for letter in SC.AXIS_LETTERS:
            self.cbo_switch_axis.addItem(f"{letter} — {SC.AXIS_NAMES[letter]}", letter)
        row.addWidget(QLabel("Axis"))
        row.addWidget(self.cbo_switch_axis)

        self.btn_switch_run = QPushButton("Run switch map")
        self.btn_switch_run.clicked.connect(self._on_switch_run_clicked)
        row.addWidget(self.btn_switch_run, stretch=1)
        lay.addLayout(row)

        self.lbl_switch_live = QLabel("")
        self.lbl_switch_live.setStyleSheet("font-family: monospace; font-size: 12px;")
        lay.addWidget(self.lbl_switch_live)

        self.lbl_switch_note = QLabel(self._SWITCH_NOTE_STANDING)
        self.lbl_switch_note.setWordWrap(True)
        self.lbl_switch_note.setStyleSheet(
            theme.status_label(theme.NEUTRAL, bold=False) + "font-size: 12px;")
        lay.addWidget(self.lbl_switch_note)

        self._switch_worker = None
        self._switch_axis = ""
        self._switch_locked_axis = ""
        return box

    def _set_switch_note(self, text: str, role: str = theme.NEUTRAL):
        self.lbl_switch_note.setText(text)
        self.lbl_switch_note.setStyleSheet(
            theme.status_label(role, bold=False) + "font-size: 12px;")

    def _on_switch_run_clicked(self):
        if self._switch_worker is not None:
            self._switch_worker.cancel()
            self._set_switch_note("Cancelling after the current step…", theme.WARN)
            return
        if not self.galil.connected or self._any_homing_active():
            self._set_switch_note(self._SWITCH_NOTE_REFUSED, theme.WARN)
            return
        axis = self.cbo_switch_axis.currentData()
        self._switch_axis = axis
        self._switch_locked_axis = axis
        self.axes[axis].set_motion_controls_enabled(False)
        self.btn_auto_home_seq.setEnabled(False)
        self.btn_edge_run.setEnabled(False)
        self.btn_stroke_run.setEnabled(False)
        self.btn_edge_queue_run.setEnabled(False)
        self.btn_switch_run.setText("Cancel switch map")
        self.lbl_switch_live.setText("")
        self._set_switch_note(f"Switch map running on axis {axis}…", theme.WARN)
        self._log_line(f"# Switch map on {axis}")
        worker = SwitchMapWorker(self.galil, axis, self)
        self._switch_worker = worker
        self._update_approach_speed_enabled()
        worker.progress.connect(self._log_line)
        worker.row.connect(self._on_switch_row)
        worker.done.connect(self._on_switch_done)
        worker.start()

    def _on_switch_row(self, row: SwitchMapRow):
        f = "●" if row.forward else "○"
        r = "●" if row.reverse else "○"
        h = "●" if row.home else "○"
        self.lbl_switch_live.setText(
            f"step {row.step} — {row.position_counts} cts — F{f} R{r} H{h}"
        )

    def _on_switch_done(self, ok: bool, msg: str, rows: list):
        rows = list(rows)
        if not ok:
            self._log_line("✗ " + msg)
        if rows:
            path = write_switch_map_csv(self._switch_axis, rows)
            self._log_line(f"# Switch map CSV: {path}")
        self._switch_worker = None
        axis = self._switch_locked_axis
        if axis:
            self.axes[axis].set_motion_controls_enabled(True)
        self._switch_locked_axis = ""
        self.btn_auto_home_seq.setEnabled(self.galil.connected)
        self.btn_edge_run.setEnabled(True)
        self.btn_stroke_run.setEnabled(True)
        self.btn_edge_queue_run.setEnabled(True)
        self._update_approach_speed_enabled()
        self.btn_switch_run.setText("Run switch map")
        self._set_switch_note(msg, theme.FAULT if not ok else theme.NEUTRAL)

    def _set_edge_settings_enabled(self, enabled: bool):
        self.cbo_edge_axis.setEnabled(enabled)
        self.spn_edge_cycles.setEnabled(enabled)
        self.spn_edge_out.setEnabled(enabled)
        self.cbo_edge_out_speed.setEnabled(enabled)
        self.cbo_stroke_axis.setEnabled(enabled)
        self.spn_stroke_cycles.setEnabled(enabled)
        if enabled:
            self._update_approach_speed_enabled()
        else:
            self.spn_approach_speed.setEnabled(False)

    def _set_edge_queue_buttons_enabled(self, enabled: bool):
        self.btn_edge_queue_add.setEnabled(enabled)
        self.btn_stroke_queue_add.setEnabled(enabled)
        self.btn_edge_queue_up.setEnabled(enabled)
        self.btn_edge_queue_down.setEnabled(enabled)
        self.btn_edge_queue_remove.setEnabled(enabled)
        self.btn_edge_queue_clear.setEnabled(enabled)

    def _begin_test_run(self, axes: str, note_text: str, start_line: str) -> None:
        self._edge_run_last_ok = True
        self._edge_run_last_msg = ""
        self._edge_stalled = False
        self._edge_paired_with = (
            {a: (axes[1] if a == axes[0] else axes[0]) for a in axes}
            if len(axes) == 2
            else {axes: ""}
        )
        self._edge_locked_axes = set(axes)
        for axis in axes:
            self.axes[axis].set_motion_controls_enabled(False)
        self.btn_auto_home_seq.setEnabled(False)
        self._set_edge_settings_enabled(False)
        self._set_edge_note(note_text, theme.WARN)
        self._log_line(start_line)

    def _start_edge_return_run(
        self,
        axes: str,
        speed: int,
        out_speed_choice: int | None,
        cycles: int,
        out_counts: int,
    ):
        out_speed_used = speed if out_speed_choice is None else out_speed_choice
        self._edge_speed = speed
        self._edge_out_speed = out_speed_used
        self._edge_out_counts = out_counts
        axes_display = "+".join(axes)
        note_target = f"axis {axes}" if len(axes) == 1 else f"axes {axes_display}"
        self._begin_test_run(
            axes,
            f"Edge-return test running on {note_target}…",
            f"# Edge-return test on {axes_display} at {speed} cps, "
            f"out at {out_speed_used} cps, sweep creep",
        )
        # Register every worker before starting any of them so a synchronous
        # fake or fast completion on one axis never sees _edge_workers empty
        # before its partner is registered.
        workers = []
        for axis in axes:
            worker = EdgeReturnWorker(
                self.galil, axis, speed, cycles, out_counts, self,
                out_speed=out_speed_choice,
            )
            self._edge_workers[axis] = worker
            worker.progress.connect(self._log_line)
            worker.done.connect(
                lambda ok, msg, readings, a=axis: self._on_edge_return_done(
                    a, ok, msg, readings,
                )
            )
            workers.append(worker)
        for worker in workers:
            worker.start()

    def _start_stroke_run(self, axes: str, cycles: int) -> None:
        axes_display = "+".join(axes)
        note_target = f"axis {axes}" if len(axes) == 1 else f"axes {axes_display}"
        self._begin_test_run(
            axes,
            f"Stroke test running on {note_target}…",
            f"# Stroke test on {axes_display} at "
            f"{SC.STROKE_TEST_SPEED_COUNTS_PER_SEC} cps, {cycles} cycles",
        )
        workers = []
        for axis in axes:
            worker = StrokeTestWorker(self.galil, axis, cycles, self)
            self._edge_workers[axis] = worker
            worker.progress.connect(self._log_line)
            worker.done.connect(
                lambda ok, msg, readings, a=axis: self._on_stroke_done(
                    a, ok, msg, readings,
                )
            )
            workers.append(worker)
        for worker in workers:
            worker.start()

    def _on_edge_run_clicked(self):
        if self._edge_workers:
            for worker in list(self._edge_workers.values()):
                worker.cancel()
            self._set_edge_note("Cancelling after the current cycle…", theme.WARN)
            return
        if not self.galil.connected or self._any_homing_active():
            self._set_edge_note(self._EDGE_NOTE_REFUSED, theme.WARN)
            return
        axis = self.cbo_edge_axis.currentData()
        speed = self.beamline.home_approach_speed()
        out_speed_choice = self.cbo_edge_out_speed.currentData()
        out_counts = int(round(self.spn_edge_out.value()))
        cycles = int(round(self.spn_edge_cycles.value()))
        self.btn_edge_run.setText("Cancel edge-return test")
        self.btn_stroke_run.setEnabled(False)
        self.btn_edge_queue_run.setEnabled(False)
        self._start_edge_return_run(
            axis, speed, out_speed_choice, cycles, out_counts,
        )

    def _on_stroke_run_clicked(self):
        if self._edge_workers:
            for worker in list(self._edge_workers.values()):
                worker.cancel()
            self._set_edge_note("Cancelling after the current cycle…", theme.WARN)
            return
        if not self.galil.connected or self._any_homing_active():
            self._set_edge_note(self._STROKE_NOTE_REFUSED, theme.WARN)
            return
        axis = self.cbo_stroke_axis.currentData()
        cycles = int(round(self.spn_stroke_cycles.value()))
        self.btn_stroke_run.setText("Cancel stroke test")
        self.btn_edge_run.setEnabled(False)
        self.btn_edge_queue_run.setEnabled(False)
        self._start_stroke_run(axis, cycles)

    def _on_edge_queue_add(self):
        row = EdgeReturnQueueRow(
            axes=self.cbo_edge_axis.currentData(),
            approach_speed=int(round(self.spn_approach_speed.value())),
            out_speed=self.cbo_edge_out_speed.currentData(),
            cycles=int(round(self.spn_edge_cycles.value())),
            out_counts=int(round(self.spn_edge_out.value())),
        )
        self._edge_queue.append(row)
        self.lst_edge_queue.addItem(row_label(row))
        self.lst_edge_queue.setCurrentRow(len(self._edge_queue) - 1)

    def _on_stroke_queue_add(self):
        row = StrokeQueueRow(
            axes=self.cbo_stroke_axis.currentData(),
            cycles=int(round(self.spn_stroke_cycles.value())),
        )
        self._edge_queue.append(row)
        self.lst_edge_queue.addItem(row_label(row))
        self.lst_edge_queue.setCurrentRow(len(self._edge_queue) - 1)

    def _on_edge_queue_up(self):
        idx = self.lst_edge_queue.currentRow()
        if idx <= 0 or idx >= len(self._edge_queue):
            return
        self._edge_queue[idx - 1], self._edge_queue[idx] = (
            self._edge_queue[idx], self._edge_queue[idx - 1]
        )
        item = self.lst_edge_queue.takeItem(idx)
        self.lst_edge_queue.insertItem(idx - 1, item)
        self.lst_edge_queue.setCurrentRow(idx - 1)

    def _on_edge_queue_down(self):
        idx = self.lst_edge_queue.currentRow()
        if idx < 0 or idx >= len(self._edge_queue) - 1:
            return
        self._edge_queue[idx + 1], self._edge_queue[idx] = (
            self._edge_queue[idx], self._edge_queue[idx + 1]
        )
        item = self.lst_edge_queue.takeItem(idx)
        self.lst_edge_queue.insertItem(idx + 1, item)
        self.lst_edge_queue.setCurrentRow(idx + 1)

    def _on_edge_queue_remove(self):
        idx = self.lst_edge_queue.currentRow()
        if idx < 0 or idx >= len(self._edge_queue):
            return
        self._edge_queue.pop(idx)
        self.lst_edge_queue.takeItem(idx)

    def _on_edge_queue_clear(self):
        self._edge_queue.clear()
        self.lst_edge_queue.clear()

    def _on_edge_queue_run_clicked(self):
        if self._edge_queue_running:
            self._edge_queue_cancelled = True
            for worker in list(self._edge_workers.values()):
                worker.cancel()
            self._set_edge_note("Cancelling queue after the current cycle…", theme.WARN)
            return
        if not self.galil.connected or self._any_homing_active() or not self._edge_queue:
            self._set_edge_note(self._EDGE_NOTE_REFUSED, theme.WARN)
            return
        self._edge_queue_running = True
        self._edge_queue_cancelled = False
        self._edge_stalled = False
        self._edge_queue_index = 0
        self._edge_queue_failed = set()
        self._edge_queue_ran = 0
        self._edge_queue_skipped = 0
        self._set_edge_queue_buttons_enabled(False)
        self.btn_edge_queue_run.setText("Cancel queue")
        self.btn_edge_run.setEnabled(False)
        self.btn_stroke_run.setEnabled(False)
        self._set_edge_settings_enabled(False)
        self.btn_auto_home_seq.setEnabled(False)
        self._advance_edge_queue()

    def _advance_edge_queue(self):
        total = len(self._edge_queue)
        while self._edge_queue_index < total:
            row_num = self._edge_queue_index + 1
            row = self._edge_queue[self._edge_queue_index]
            self._edge_queue_index += 1
            axes = axes_to_run(row, self._edge_queue_failed)
            if not axes:
                self._edge_queue_skipped += 1
                self._log_line(
                    f"# Queue row {row_num}/{total} skipped: axis {row.axes} stopped earlier"
                )
                continue
            self._edge_queue_ran += 1
            self._log_line(f"# Queue row {row_num}/{total}: {row_label(row)}")
            if isinstance(row, StrokeQueueRow):
                self._start_stroke_run(axes, row.cycles)
            else:
                self._start_edge_return_run(
                    axes,
                    row.approach_speed,
                    row.out_speed,
                    row.cycles,
                    row.out_counts,
                )
            return
        self._finish_edge_queue(cancelled=False, last_ok=True, last_msg="")

    def _finish_edge_queue(
        self,
        cancelled: bool,
        last_ok: bool,
        last_msg: str,
        stalled: bool = False,
    ):
        self._edge_queue_running = False
        self._edge_workers.clear()
        for axis in list(self._edge_locked_axes):
            self.axes[axis].set_motion_controls_enabled(True)
        self._edge_locked_axes.clear()
        self._set_edge_queue_buttons_enabled(True)
        self.btn_edge_queue_run.setText("Run queue")
        self.btn_edge_run.setEnabled(True)
        self.btn_edge_run.setText("Run edge-return test")
        self.btn_stroke_run.setEnabled(True)
        self.btn_stroke_run.setText("Run stroke test")
        self.btn_auto_home_seq.setEnabled(self.galil.connected)
        self._set_edge_settings_enabled(True)
        if stalled:
            not_started = len(self._edge_queue) - self._edge_queue_index
            self._log_line(
                f"# Queue stopped by a stall: {self._edge_queue_ran} ran, "
                f"{not_started} not started"
            )
            self._set_edge_note(last_msg, theme.FAULT)
        else:
            verb = "cancelled" if cancelled else "finished"
            self._log_line(
                f"# Queue {verb}: {self._edge_queue_ran} ran, {self._edge_queue_skipped} skipped"
            )
            if cancelled:
                self._set_edge_note(last_msg or "Queue cancelled.", theme.WARN)
            elif not last_ok:
                self._set_edge_note(last_msg, theme.FAULT)
            else:
                self._set_edge_note(self._EDGE_NOTE_STANDING, theme.NEUTRAL)

    def _on_edge_return_done(self, axis: str, ok: bool, msg: str, readings: list):
        readings = list(readings)
        stalled = run_stalled(readings)
        if not stalled:
            if ok:
                self._log_line(summary_line(
                    analyse_edge_returns([r.stop_counts for r in readings]),
                    axis,
                    self._edge_speed,
                    "stop",
                ))
                self._log_line(summary_line(
                    analyse_edge_returns([r.edge_counts for r in readings]),
                    axis,
                    self._edge_speed,
                    "edge",
                ))
            else:
                self._log_line("✗ " + msg)
        if len(readings) >= 2:
            path = write_edge_return_csv(
                axis,
                [(self._edge_speed, readings)],
                out_speed_cps=self._edge_out_speed,
                out_counts=self._edge_out_counts,
                creep_mode="sweep",
                paired_axis=self._edge_paired_with.get(axis, ""),
                run_end_reason="completed" if (ok and not stalled) else msg,
            )
            self._log_line(f"# Edge-return CSV: {path}")
        self._finish_axis_run(axis, ok, msg, readings)

    def _on_stroke_done(
        self, axis: str, ok: bool, msg: str, readings: list[StrokeReading],
    ) -> None:
        readings = list(readings)
        stalled = run_stalled(readings)
        if not stalled:
            if ok:
                fwd = [r.forward_stop_counts for r in readings]
                rev = [
                    r.reverse_stop_counts for r in readings
                    if r.reverse_stop_counts is not None
                ]
                if fwd and rev:
                    slit = SC.AXIS_NAMES[axis]
                    self._log_line(
                        f"{axis} [{slit}] stroke test: {len(readings)} cycles, "
                        f"forward stops {min(fwd)}..{max(fwd)} cts, "
                        f"reverse stops {min(rev)}..{max(rev)} cts"
                    )
            else:
                self._log_line("✗ " + msg)
        if readings:
            path = write_stroke_test_csv(
                axis,
                readings,
                paired_axis=self._edge_paired_with.get(axis, ""),
                run_end_reason="completed" if (ok and not stalled) else msg,
            )
            self._log_line(f"# Stroke test CSV: {path}")
        self._finish_axis_run(axis, ok, msg, readings)

    def _finish_axis_run(
        self, axis: str, ok: bool, msg: str, readings: Sequence[object],
    ) -> None:
        stalled = run_stalled(readings)
        if stalled:
            self._log_line(f"✗ STALL {msg}")
            self.beamline.clear_zeroed_axis(axis)
            for other_axis, worker in list(self._edge_workers.items()):
                if other_axis == axis:
                    continue
                worker.cancel()
                try:
                    self.galil.stop(other_axis)
                except (GalilError, ConnectionError) as e:
                    self._log_line(f"! {e}")
                self._log_line(f"# Stopped {other_axis}: its partner {axis} stalled")
            self._edge_stalled = True
            self._show_stall_banner(axis, msg)
            self._edge_run_last_ok = False
            self._edge_run_last_msg = msg
        elif not ok:
            self._edge_run_last_ok = False
            if not self._edge_stalled:
                self._edge_run_last_msg = msg
        self._edge_workers.pop(axis, None)
        if axis in self._edge_locked_axes:
            self.axes[axis].set_motion_controls_enabled(True)
            self._edge_locked_axes.discard(axis)
        if self._edge_queue_running:
            if not ok and not self._edge_queue_cancelled and (stalled or not self._edge_stalled):
                self._edge_queue_failed.add(axis)
            if self._edge_workers:
                return
            if self._edge_stalled:
                self._finish_edge_queue(
                    cancelled=False,
                    last_ok=False,
                    last_msg=self._edge_run_last_msg,
                    stalled=True,
                )
            elif self._edge_queue_cancelled:
                self._finish_edge_queue(
                    cancelled=True,
                    last_ok=self._edge_run_last_ok,
                    last_msg=self._edge_run_last_msg,
                )
            else:
                self._advance_edge_queue()
            return
        if self._edge_workers:
            return
        self._finish_edge_return(self._edge_run_last_ok, self._edge_run_last_msg)

    def _finish_edge_return(self, ok: bool, msg: str):
        self._edge_workers.clear()
        for axis in list(self._edge_locked_axes):
            self.axes[axis].set_motion_controls_enabled(True)
        self._edge_locked_axes.clear()
        self.btn_auto_home_seq.setEnabled(self.galil.connected)
        self._set_edge_settings_enabled(True)
        self.btn_edge_queue_run.setEnabled(True)
        self.btn_edge_run.setEnabled(True)
        self.btn_edge_run.setText("Run edge-return test")
        self.btn_stroke_run.setEnabled(True)
        self.btn_stroke_run.setText("Run stroke test")
        self._set_edge_note(msg if not ok else self._EDGE_NOTE_STANDING,
                            theme.FAULT if not ok else theme.NEUTRAL)

    def _set_auto_home_note(self, text: str, role: str = theme.NEUTRAL):
        self.lbl_auto_home.setText(text)
        self.lbl_auto_home.setStyleSheet(
            theme.status_label(role, bold=False) + "font-size: 12px;")

    def _confirm_auto_home(self, title: str, body: str) -> bool:
        """One overridable confirmation for auto-home.

        Homing drives every slit into its limit switch, so it is not something
        to start by brushing a button — but it is also the routine an operator
        runs at the top of every session, so it gets one Yes/No, not a form.
        Its own method so tests can drive both answers without a live dialog.
        """
        return QMessageBox.question(
            self, title, body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        ) == QMessageBox.StandardButton.Yes

    def _start_auto_home(self):
        """Home all four slits in pairs (A+C, then B+D) or one at a time."""
        if self._auto_worker is not None and self._auto_worker.isRunning():
            self._auto_worker.cancel()
            self._set_auto_home_note("Cancelling after the current step…",
                                     theme.WARN)
            return
        if not self.galil.connected or self._any_homing_active():
            return
        paired = self.chk_auto_home_paired.isChecked()
        if paired:
            confirm_body = (
                "Each axis will be moved off its switch if needed, homed with "
                f"one HM pass at {SC.HOMING_SPEED_COUNTS_PER_SEC} cps, and zeroed "
                "at the stop — A with C at the same time, then B with D.\n\n"
                "Two jaws that cannot meet move at a time. Make sure the slits are "
                "clear to travel.\n\nStart?"
            )
        else:
            confirm_body = (
                "Each axis will be moved off its switch if needed, homed with "
                f"one HM pass at {SC.HOMING_SPEED_COUNTS_PER_SEC} cps, and zeroed "
                "at the stop — A, then B, then C, then D.\n\n"
                "Only one axis moves at a time. Make sure the slits are clear "
                "to travel.\n\nStart?"
            )
        if not self._confirm_auto_home("Auto-home all four slits", confirm_body):
            return

        self._auto_failures.clear()
        self._auto_results.clear()
        self._auto_stall_warnings.clear()
        self._auto_drift_snapshots = {
            a: self.beamline.drift_snapshot(a) for a in SC.AXIS_LETTERS
        }
        self._lock_axes_for_auto_home(True, "Queued for auto-home")
        self.btn_auto_home_seq.setText("Cancel Auto-Home")
        if paired:
            self._set_auto_home_note(
                "Auto-homing all four axes in pairs (A+C, then B+D)…",
                theme.WARN,
            )
            self._log_line("# Auto-home ALL — paired (A+C, then B+D).")
        else:
            self._set_auto_home_note(
                "Auto-homing all four axes, one at a time…",
                theme.WARN,
            )
            self._log_line("# Auto-home ALL — sequential, one command at a time.")

        zeroed_axes = frozenset(
            a for a in SC.AXIS_LETTERS if self.beamline.is_zeroed(a)
        )
        self._auto_worker = AutoHomeAllWorker(
            self.galil,
            SC.AXIS_LETTERS,
            self,
            zeroed_axes=zeroed_axes,
            paired=paired,
        )
        self._auto_worker.progress.connect(self._log_line)
        self._auto_worker.axis_started.connect(self._on_auto_axis_started)
        self._auto_worker.axis_result.connect(self._on_auto_axis_result)
        self._auto_worker.axis_finished.connect(self._on_auto_axis_finished)
        self._auto_worker.done.connect(self._on_auto_home_done)
        self._auto_worker.start()

    def _on_auto_axis_started(self, axis: str):
        panel = self.axes.get(axis)
        if panel is not None:
            panel.set_external_status("Auto-homing…")
        self._set_auto_home_note(
            f"Auto-homing axis {axis} [{SC.AXIS_NAMES.get(axis, axis)}]…",
            theme.WARN)

    def _on_auto_axis_result(self, axis: str, result: HomeResult):
        self._auto_results[axis] = result
        self._auto_stall_warnings.extend(_stall_warnings(result))
        snapshot = self._auto_drift_snapshots.pop(axis, (None, ""))
        _record_home_result(result, self._log_line, snapshot)

    def _on_auto_axis_finished(self, axis: str, ok: bool, msg: str):
        if not ok:
            # ADR 0013: a stalled home leaves the position unknown -> not zeroed.
            result = self._auto_results.get(axis)
            if result is not None and result.stalled:
                self.beamline.clear_zeroed_axis(axis)
            self._auto_failures.append(msg)
        panel = self.axes.get(axis)
        if panel is None:
            return
        if ok:
            # The routine ends on DP=0, so this axis is now zeroed on Beamline.
            self.beamline.mark_zeroed(axis)
            result = self._auto_results.get(axis)
            if result is not None and result.warnings:
                panel.set_external_status("Homed ⚠", theme.WARN)
            else:
                panel.set_external_status("Homed ✓", theme.OK)
        else:
            panel.set_external_status("Home FAILED", theme.FAULT)

    def _on_auto_home_done(self, ok: bool, summary: str):
        self._auto_drift_snapshots.clear()
        self._lock_axes_for_auto_home(False)
        self.btn_auto_home_seq.setText(self._auto_home_button_text())
        self._log_line(f"{'✓' if ok else '✗'} {summary}")
        self._set_auto_home_note(summary, theme.OK if ok else theme.FAULT)
        if not ok:
            body = (
                summary + "\n\n" + "\n".join(self._auto_failures)
                if self._auto_failures
                else summary
            )
            QMessageBox.warning(self, "Auto-home did not complete", body)
        if self._auto_stall_warnings:
            QMessageBox.warning(
                self,
                "Auto-home: large home drift",
                "\n".join(self._auto_stall_warnings),
            )

    def _on_approach_speed_changed(self, value: float):
        self.beamline.set_home_approach_speed(int(round(value)))

    def _update_approach_speed_enabled(self, _active=None):
        enabled = (
            not self._auto_homing_locked
            and not self._edge_workers
            and not self._edge_queue_running
            and self._switch_worker is None
            and not any(p._homing_in_progress for p in self.axes.values())
        )
        self.spn_approach_speed.setEnabled(enabled)

    def _lock_axes_for_auto_home(self, locked: bool, status: str = None):
        """Take the per-axis controls out of reach while the sequencer runs.

        A jog or a Move issued mid-sequence would put a second command on an
        axis the sequencer believes it has to itself. EMERGENCY STOP stays
        live — it is the one control that must never be locked out — and so
        does the Cancel on the button that started this.
        """
        self._auto_homing_locked = locked
        self._update_approach_speed_enabled()
        self.chk_auto_home_paired.setEnabled(not locked)
        for panel in self.axes.values():
            panel.set_enabled(not locked and self.galil.connected)
            panel.set_external_status(status if locked else None)

    def _auto_worker_running(self) -> bool:
        return self._auto_worker is not None and self._auto_worker.isRunning()

    def _on_slit_target_changed(self, slit: str, mm: float):
        """Some screen commanded *slit* to *mm* — show it on that axis panel."""
        axis_letter = self.beamline.axis_letter_for(slit)
        panel = self.axes.get(axis_letter)
        if panel is not None:
            panel.set_target_mm(mm)

    # ---- Connection lifecycle ------------------------------------------------

    def _toggle_connection(self):
        if self.galil.connected:
            self._do_disconnect()
        else:
            self._do_connect()

    def connect_if_needed(self) -> tuple:
        """Connect the Galil if it is not already up.  (status, detail).

        Used by the Overview tab's Connect All.  Deliberately routed
        through the SAME _do_connect() the button uses - a second
        connection path would be a second startup sequence to keep in step
        with this one.
        """
        if self.galil.connected:
            return "already", "Galil already connected"
        self._do_connect()
        if self.galil.connected:
            return "connected", f"Galil on {self.ip_edit.text().strip()}"
        return "failed", "Galil did not connect (see the tab's log)"

    def _do_connect(self):
        ip = self.ip_edit.text().strip()
        try:
            self._log_line(f"# Connecting to {ip}:23 …")
            self.galil.connect(ip)
            self._log_line("# Connected.")
            try:
                model = self.galil.model_info()
                # TH returns multi-line; collapse to one horizontal line for the label
                model_oneline = "  ·  ".join(
                    ln.strip() for ln in model.splitlines() if ln.strip()
                )
                self.lbl_model.setText(model_oneline)
                self._log_line(f"> TH\n< {model}")
            except Exception as e:
                self._log_line(f"! TH failed: {e}")
            self._log_line("# Startup: CN, MT, YA, KS, LC, AC/DC, SP, SH ABCD …")
            self.galil.startup_sequence(
                axes="ABCD",
                speed=SC.DEFAULT_SPEED_COUNTS_PER_SEC,
                accel=SC.DEFAULT_ACCEL_COUNTS_PER_SEC2,
            )
            self.beamline.clear_zeroed()
            for axis, panel in self.axes.items():
                try:
                    lim = self.galil.get_soft_limits(axis)
                    panel.update_soft_limits(lim["forward_counts"], lim["back_counts"])
                except Exception as e:
                    self._log_line(f"! Soft limits for {axis}: {e}")
            for axis in SC.AXIS_LETTERS:
                try:
                    v = self.galil.get_home_velocity(axis)
                    self._log_line(
                        f"# {axis} _HV = {v} cps (HM second-stage speed; read only)"
                    )
                except Exception as e:
                    self._log_line(f"! _HV for {axis}: {e}")
            for axis in SC.AXIS_LETTERS:
                try:
                    v = self.galil.get_limit_decel(axis)
                    self._log_line(
                        f"# {axis} _SD = {v} cts/s^2 (limit-switch deceleration)"
                    )
                    if v != SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2:
                        self._log_line(
                            f"! {axis} _SD is {v}, expected "
                            f"{SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2}"
                        )
                except Exception as e:
                    self._log_line(f"! _SD for {axis}: {e}")
            self.worker = GalilPollWorker(self.galil, period_s=0.2)
            self.wire_poll_worker(self.worker)
            self.worker.start()
            self._set_buttons_connected(True)
        except Exception as e:
            self._log_line(f"! Connect failed: {e}")
            QMessageBox.critical(self, "Galil connection failed", str(e))

    def _do_disconnect(self):
        # A homing run outlives the socket it was talking to: dropping the link
        # under one leaves it raising ConnectionError on every poll until it
        # gives up. Tell it to stop before taking the socket away.
        self._cancel_all_homing()
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(2000)
            self.worker = None
        self.galil.disconnect()
        self._set_buttons_connected(False)
        self.lbl_model.setText("")
        self._log_line("# Disconnected.")
        self.motors_disconnected.emit()

    def _set_buttons_connected(self, on: bool):
        self.btn_connect.setText("Disconnect" if on else "Connect")
        self.lbl_conn_status.setText("● Connected" if on else "● Disconnected")
        self.lbl_conn_status.setStyleSheet(theme.pill(on))
        self.btn_estop.setEnabled(on)
        self.btn_enable_all.setEnabled(on)
        self.btn_disable_all.setEnabled(on)
        self.btn_send.setEnabled(on)
        self.manual_cmd.setEnabled(on)
        self.btn_auto_home_seq.setEnabled(on)
        for panel in self.axes.values():
            panel.set_enabled(on)

    # ---- Action helpers -------------------------------------------------------

    def _do(self, fn):
        if not self.galil.connected:
            return
        try:
            fn(self.galil)
        except Exception as e:
            self._log_line(f"! {e}")

    def _toggle_simple_mode(self, simple: bool):
        for panel in self.axes.values():
            panel.set_simple_mode(simple)
        self.btn_simple_mode.setText("Full Mode" if simple else "Simple Mode")

    def _emergency_stop(self):
        # Cancel FIRST, and unconditionally. An abort with a homing run still
        # going is not a stop — the worker's next pass would begin the motion
        # again a second later, and the operator would be watching a slit they
        # just E-stopped start moving on its own.
        self._cancel_all_homing()
        if not self.galil.connected:
            return
        self._log_line("> AB  (EMERGENCY STOP)")
        self.beamline.emergency_stop()

    def _cancel_all_homing(self):
        """Tell every homing run in progress to stop — sequencer and panels.

        Cancellation is cooperative: each routine checks between commands, so
        this does not itself stop motion. It is what stops the NEXT command,
        and it is why the abort above is worth anything.
        """
        if self._auto_worker is not None and self._auto_worker.isRunning():
            self._auto_worker.cancel()
        if self._edge_queue_running:
            self._edge_queue_cancelled = True
        for worker in list(self._edge_workers.values()):
            worker.cancel()
        if self._switch_worker is not None:
            self._switch_worker.cancel()
        for panel in self.axes.values():
            panel.cancel_homing()

    def _send_manual(self):
        cmd = self.manual_cmd.text().strip().upper()
        if not cmd or not self.galil.connected:
            return
        self.manual_cmd.add_to_history(cmd)
        try:
            resp = self.galil.cmd(cmd)
            self._log_line(f"> {cmd}\n< {resp if resp else ':'}")
            for axis in dp_axes(cmd):
                self.beamline.mark_zeroed(axis)
        except (GalilError, ConnectionError) as e:
            self._log_line(f"! {e}")
        self.manual_cmd.clear()

    # ---- Slots ---------------------------------------------------------------

    def _on_state(self, snapshot: dict):
        self.raw_state_changed.emit(snapshot)
        for axis, axis_state in snapshot.items():
            self.axes[axis].update_state(axis_state)

    def wire_poll_worker(self, worker: GalilPollWorker) -> None:
        worker.state.connect(self._on_state)
        worker.warning.connect(self._on_poll_warning)
        worker.error.connect(self._on_poll_error)

    def _on_poll_warning(self, msg: str):
        self._log_line("! " + msg)

    def _on_poll_error(self, msg: str):
        self._log_line(f"! Poll thread error: {msg}")
        self._do_disconnect()

    def _log_line(self, line: str):
        self.console.log(line)

    # ---- Owner-callable cleanup ----------------------------------------------

    def abort_and_close(self):
        """Called by MainWindow.closeEvent."""
        try:
            if self.galil.connected:
                self.galil.abort()
        except Exception:
            pass
        self._do_disconnect()          # cancels every homing run on the way
        self._wait_for_homing_threads()

    def _wait_for_homing_threads(self, timeout_ms: int = 3000):
        """Let the cancelled homing runs unwind before the widgets go away.

        A QThread still running when its object is destroyed takes the process
        with it. The cancel has already gone in — this is the join, and it is
        bounded so a wedged socket read cannot hang the close.
        """
        threads = ([self._auto_worker]
                   + [p._homing_worker for p in self.axes.values()])
        for thread in threads:
            if thread is not None and thread.isRunning():
                thread.wait(timeout_ms)
