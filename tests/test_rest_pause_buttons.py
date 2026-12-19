"""GUI tests for the operator rest pause buttons and grey progress bar (ADR 0013)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication

from rbl.state.beamline import Beamline


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class _FakeGalil:
    """Minimal connected Galil fake for MotorTab and OverviewTab."""

    def __init__(self):
        self.connected = True
        self.moves = []
        self.jogs = []

    def get_position(self, axis):
        return 0

    def move_absolute(self, axis, counts):
        self.moves.append((axis, counts))

    def move_absolute_at(self, axis, counts, speed):
        self.moves.append((axis, counts))

    def jog_start(self, axis, signed_speed):
        self.jogs.append((axis, signed_speed))


class _FakeWorker(QObject):
    """Minimal GalilPollWorker stand-in emitting poll snapshots on state."""

    state = Signal(dict)
    warning = Signal(str)
    error = Signal(str)


def _switches():
    return {"forward_switch": False, "reverse_switch": False, "home_switch": False}


def _poll(moving_a: bool, pos_a: int) -> dict:
    return {
        "A": {"pos": pos_a, "moving": moving_a, "switches": _switches(), "enabled": True},
        "B": {"pos": 0, "moving": False, "switches": _switches(), "enabled": True},
        "C": {"pos": 0, "moving": False, "switches": _switches(), "enabled": True},
        "D": {"pos": 0, "moving": False, "switches": _switches(), "enabled": True},
    }


def _make_beamline(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("rbl.state.motor_control.time.monotonic", lambda: now[0])
    beamline = Beamline()
    beamline.galil = _FakeGalil()
    return beamline, now


def test_motor_tab_move_and_jog_buttons_wait_out_the_rest_pause(qapp, monkeypatch):
    from rbl.gui.motor_tab import MotorTab

    beamline, now = _make_beamline(monkeypatch)
    motors = MotorTab(beamline)
    for panel in motors.axes.values():
        panel.set_enabled(True)
    motors.raw_state_changed.connect(beamline.ingest_motor_poll)
    worker = _FakeWorker()
    motors.wire_poll_worker(worker)

    worker.state.emit(_poll(moving_a=True, pos_a=100))
    now[0] = 1.0
    worker.state.emit(_poll(moving_a=False, pos_a=250))

    panel_a = motors.axes["A"]
    panel_b = motors.axes["B"]
    assert not panel_a.btn_move.isEnabled()
    assert not panel_a.btn_jog_neg.isEnabled()
    assert not panel_a.btn_jog_pos.isEnabled()
    assert panel_a.rest_timer.isActive()
    assert panel_b.btn_move.isEnabled()
    assert panel_b.btn_jog_neg.isEnabled()
    assert panel_b.btn_jog_pos.isEnabled()
    assert not panel_b.rest_timer.isActive()

    now[0] = 3.0
    panel_a.rest_timer.timeout.emit()
    assert panel_a.btn_move.isEnabled()
    assert panel_a.btn_jog_neg.isEnabled()
    assert panel_a.btn_jog_pos.isEnabled()
    assert not panel_a.rest_timer.isActive()


def test_overview_move_button_waits_out_the_rest_pause(qapp, monkeypatch):
    from rbl.gui.overview_tab import OverviewTab

    beamline, now = _make_beamline(monkeypatch)
    overview = OverviewTab(beamline)
    overview.showEvent(QShowEvent())

    beamline.ingest_motor_poll(_poll(moving_a=True, pos_a=100))
    overview.redraw()
    now[0] = 1.0
    beamline.ingest_motor_poll(_poll(moving_a=False, pos_a=250))
    overview.redraw()

    assert not overview.slits["X+"].btn_move.isEnabled()
    assert overview.slits["Y+"].btn_move.isEnabled()
    assert overview.rest_timer.isActive()

    now[0] = 3.0
    overview.rest_timer.timeout.emit()
    assert overview.slits["X+"].btn_move.isEnabled()
    assert not overview.rest_timer.isActive()


def test_the_rest_bar_fills_as_the_pause_runs(qapp, monkeypatch):
    from rbl.gui.motor_tab import MotorTab
    from rbl.gui.overview_tab import OverviewTab
    from rbl.gui.widgets.rest_bar import rest_bar_style

    assert "stop:0.500 #d9d9d9" in rest_bar_style(0.5)

    beamline, now = _make_beamline(monkeypatch)
    motors = MotorTab(beamline)
    for panel in motors.axes.values():
        panel.set_enabled(True)
    motors.raw_state_changed.connect(beamline.ingest_motor_poll)
    worker = _FakeWorker()
    motors.wire_poll_worker(worker)

    overview = OverviewTab(beamline)
    overview.showEvent(QShowEvent())

    panel_a = motors.axes["A"]
    original_motor_style = panel_a.btn_move.styleSheet()
    original_overview_style = overview.slits["X+"].btn_move.styleSheet()

    worker.state.emit(_poll(moving_a=True, pos_a=100))
    now[0] = 1.0
    worker.state.emit(_poll(moving_a=False, pos_a=250))
    overview.redraw()

    now[0] = 2.0
    panel_a.rest_timer.timeout.emit()
    overview.rest_timer.timeout.emit()
    assert "stop:0.500" in panel_a.btn_move.styleSheet()
    assert "stop:0.500" in overview.slits["X+"].btn_move.styleSheet()
    assert original_overview_style in overview.slits["X+"].btn_move.styleSheet()

    now[0] = 3.0
    panel_a.rest_timer.timeout.emit()
    overview.rest_timer.timeout.emit()
    assert "qlineargradient" not in panel_a.btn_move.styleSheet()
    assert original_motor_style in panel_a.btn_move.styleSheet()
    assert "qlineargradient" not in overview.slits["X+"].btn_move.styleSheet()
    assert overview.slits["X+"].btn_move.styleSheet() == original_overview_style


def test_a_rest_pause_ending_does_not_unlock_a_homing_axis(qapp, monkeypatch):
    from rbl.gui.motor_tab import MotorTab

    beamline, now = _make_beamline(monkeypatch)
    motors = MotorTab(beamline)
    for panel in motors.axes.values():
        panel.set_enabled(True)
    motors.raw_state_changed.connect(beamline.ingest_motor_poll)
    worker = _FakeWorker()
    motors.wire_poll_worker(worker)

    worker.state.emit(_poll(moving_a=True, pos_a=100))
    now[0] = 1.0
    worker.state.emit(_poll(moving_a=False, pos_a=250))

    panel_a = motors.axes["A"]
    panel_a.set_motion_controls_enabled(False)
    assert panel_a.btn_stop.isEnabled()

    now[0] = 3.0
    panel_a.rest_timer.timeout.emit()
    assert not panel_a.btn_move.isEnabled()
    assert not panel_a.btn_jog_neg.isEnabled()
    assert not panel_a.btn_jog_pos.isEnabled()
    assert panel_a.btn_stop.isEnabled()
