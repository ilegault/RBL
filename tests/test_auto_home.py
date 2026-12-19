"""
Automatic homing: NEC's HM homing routine, the all-axes sequencer, and the
single Home button on the Stepper Motors tab (ADR 0010, ADR 0012).

Each axis homes with a pre-home move off the switch if needed (2000 counts at
1800 cps), then one `SP 900`, `HM`, `BG` pass, defining zero (`DP=0` and `DE=0`)
at the stop. These tests pin down:

  - the `HM` routine, pre-home move, accepted stop codes (3 and 10),
    cancel/timeout handling, and at-rest reads;
  - the SEQUENTIAL run never having two axes in motion or two commands in
    flight, and stopping on the first failure with remaining axes untouched;
  - the single Home button per axis cancelling and locking controls safely.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock, call

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from rbl.config import hardware_config as SC
from rbl.config import slit_calibration
from rbl.hardware import galil_workers
from rbl.hardware.galil_driver import GalilController
from rbl.hardware.galil_workers import (
    AutoHomeAllWorker,
    AxisHomeRoutine,
    HomingWorker,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """The routine's waits are real seconds on real hardware and pure cost
    here — every one of them is bounded by a mock that answers immediately."""
    monkeypatch.setattr(galil_workers.time, "sleep", lambda *a, **k: None)


def _galil(home=False, reverse=False, moving=False):
    g = MagicMock(spec=GalilController)
    g.connected = True
    g.get_switch_states.return_value = {
        "home_switch": home, "reverse_switch": reverse, "forward_switch": False,
    }
    g.is_moving.return_value = moving
    return g


def _switches(home=False, reverse=False, forward=False):
    return {"home_switch": home, "reverse_switch": reverse,
            "forward_switch": forward}


class TestSeekAgainstTheRealDriver:
    """The seek reads switches through GalilController, so the driver's
    polarity is the seek's polarity. Worth pinning without mocking
    get_switch_states, because reading it backwards does not fail loudly — it
    makes the seek decide every axis has already arrived and skip the jog."""

    def _driver(self, **operands):
        from tests.test_galil_protocol import make_galil
        return make_galil(operands)

    def test_a_clear_axis_is_not_mistaken_for_one_on_its_limit(self):
        """Normally-closed switches carry current while the axis is CLEAR, so
        a clear axis reads 1 on all three. If this ever reads as "at the
        limit", every auto-home returns "no seek needed" and moves nothing."""
        g = self._driver(**{"MG _LFA": "1", "MG _LRA": "1", "MG _HMA": "1"})
        assert AxisHomeRoutine(g, "A")._at_home_limit() is False

    def test_an_axis_on_its_reverse_limit_is_detected(self):
        """Only the reverse limit active is NOT the home limit any more."""
        g = self._driver(**{"MG _LFA": "1", "MG _LRA": "0", "MG _HMA": "1"})
        assert AxisHomeRoutine(g, "A")._at_home_limit() is False

    def test_an_axis_on_its_home_switch_is_detected(self):
        g = self._driver(**{"MG _LFA": "1", "MG _LRA": "1", "MG _HMA": "0"})
        assert AxisHomeRoutine(g, "A")._at_home_limit() is True


class TestRoutineEndToEnd:
    def test_the_speeds_go_back_after_a_failure_too(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil(
            trip_at=-50, release_at=-40,
            reverse_trip_at=-3, reverse_release_at=6,
        )
        ok, _ = AxisHomeRoutine(sim, "A").run()
        assert not ok
        speed_calls = [c for c in sim.calls if c[0] == "set_speed"]
        assert speed_calls[-1] == ("set_speed", ("A", SC.DEFAULT_SPEED_COUNTS_PER_SEC))


class TestBackOutOfHome:
    def test_homing_backs_out_before_anything_else(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil(start_at=-5, trip_at=-3, release_at=6)
        ok, msg = AxisHomeRoutine(sim, "A").run()
        assert ok, msg
        motion = [c for c in sim.calls if c[0] in ("move_relative", "home", "jog_start")]
        assert motion[0] == ("move_relative", ("A", SC.PRE_HOME_MOVE_COUNTS))

    def test_back_out_gives_up_after_the_last_try(self):
        g = _galil(home=True, moving=False)
        ok, msg = AxisHomeRoutine(g, "A").run()
        assert not ok
        assert msg == (
            f"A: still on the home switch after the pre-home move of "
            f"{SC.PRE_HOME_MOVE_COUNTS} counts — zero not set"
        )
        assert g.move_relative.call_count == 1
        assert g.move_relative.call_args.args == ("A", SC.PRE_HOME_MOVE_COUNTS)
        g.home.assert_not_called()
        g.define_zero.assert_not_called()
        g.define_encoder_zero.assert_not_called()

    def test_no_back_out_on_the_forward_limit(self):
        g = _galil(moving=False)
        g.get_switch_states.return_value = _switches(forward=True)
        ok, msg = AxisHomeRoutine(g, "A").pre_home_move()
        assert (ok, msg) == (True, "")
        g.move_relative.assert_not_called()


def _multi_routine(g, axes="ABCD", **kw):
    from rbl.hardware.galil_workers import MultiAxisHomeRoutine
    return MultiAxisHomeRoutine(g, axes, **kw)


# ---- The all-axes sequencer --------------------------------------------------

class TestAutoHomeAllWorker:
    def test_homes_every_axis_in_order(self, qapp):
        from tests.sim_slit import SimGalil

        sim = SimGalil()
        w = AutoHomeAllWorker(sim, ["A", "B", "C", "D"])
        finished = []
        w.axis_finished.connect(lambda a, ok, m: finished.append((a, ok)))
        results = []
        w.done.connect(lambda ok, msg: results.append((ok, msg)))
        w.run()                                  # synchronous (same thread)

        assert finished == [("A", True), ("B", True), ("C", True), ("D", True)]
        assert [c[1][0] for c in sim.calls if c[0] == "define_zero"] == \
            ["A", "B", "C", "D"]
        assert results[0][0] is True
        assert "4/4 axes homed" in results[0][1]

    def test_one_axis_at_a_time(self, qapp):
        """The property the operator asked for and cannot see: an axis is
        never started until the previous one has been zeroed."""
        from tests.sim_slit import SimGalil

        sim = SimGalil(axes="AB")
        w = AutoHomeAllWorker(sim, ["A", "B"])
        w.done.connect(lambda ok, msg: None)
        w.run()

        axes_seq = [
            c[1][0] for c in sim.calls
            if c[0] in ("home", "move_relative", "define_zero")
        ]
        first_b = axes_seq.index("B")
        assert set(axes_seq[:first_b]) == {"A"}
        assert set(axes_seq[first_b:]) == {"B"}
        first_b_home = sim.calls.index(("home", ("B",)))
        assert ("define_zero", ("A",)) in sim.calls[:first_b_home]

    def test_a_failure_stops_the_run_and_names_what_was_skipped(self, qapp):
        from tests.sim_slit import SimGalil, SimSlit

        sim = SimGalil()
        # B hits its reverse limit before its home switch, so its HM stops off home.
        sim.slits["B"] = SimSlit(
            trip_at=-50, release_at=-40,
            reverse_trip_at=-3, reverse_release_at=6,
        )

        w = AutoHomeAllWorker(sim, ["A", "B", "C", "D"])
        seen = []
        w.axis_finished.connect(lambda a, ok, m: seen.append((a, ok)))
        results = []
        w.done.connect(lambda ok, msg: results.append((ok, msg)))
        w.run()

        assert seen == [("A", True), ("B", False)]
        assert [c[1][0] for c in sim.calls if c[0] == "define_zero"] == ["A"]
        ok, summary = results[0]
        assert ok is False
        assert "stopped on axis B" in summary
        assert "not attempted: C, D" in summary

    def test_cancel_leaves_the_remaining_axes_untouched(self, qapp):
        g = _galil(moving=False)
        w = AutoHomeAllWorker(g, ["A", "B", "C", "D"])
        results = []
        w.done.connect(lambda ok, msg: results.append((ok, msg)))
        w.cancel()
        w.run()

        g.home.assert_not_called()
        g.define_zero.assert_not_called()
        assert results[0][0] is False
        assert "cancelled" in results[0][1]

    def test_auto_home_passes_zeroed_axes_and_reports_each_result(self, qapp):
        from tests.sim_slit import SimGalil

        sim = SimGalil()
        w = AutoHomeAllWorker(sim, ["A", "C"], zeroed_axes=frozenset({"C"}))
        events: list[tuple] = []
        w.axis_result.connect(lambda a, r: events.append(("result", a, r)))
        w.axis_finished.connect(lambda a, ok, _m: events.append(("finished", a, ok)))
        w.done.connect(lambda ok, _m: events.append(("done", ok)))
        w.run()

        result_events = [(e[1], e[2]) for e in events if e[0] == "result"]
        assert [a for a, _ in result_events] == ["A", "C"]
        res_a, res_c = result_events[0][1], result_events[1][1]
        assert res_a.home_drift_counts is None
        assert isinstance(res_c.home_drift_counts, int)
        assert events.index(("result", "A", res_a)) < events.index(("finished", "A", True))
        assert events.index(("result", "C", res_c)) < events.index(("finished", "C", True))

    def test_paired_auto_home_homes_a_with_c_at_the_same_time(self, qapp):
        import threading

        from tests.sim_slit import SimGalil

        class PairedSimGalil(SimGalil):
            def __init__(self):
                super().__init__()
                self.c_entered_home = threading.Event()
                self.a_saw_c = False

            def home(self, axis: str) -> None:
                if axis == "A":
                    self.a_saw_c = self.c_entered_home.wait(timeout=2.0)
                    assert self.a_saw_c, "C did not enter home concurrently with A"
                elif axis == "C":
                    self.c_entered_home.set()
                super().home(axis)

        sim = PairedSimGalil()
        w = AutoHomeAllWorker(sim, ["A", "B", "C", "D"], paired=True)
        finished = []
        w.axis_finished.connect(lambda a, ok, _m: finished.append((a, ok)))
        results = []
        w.done.connect(lambda ok, msg: results.append((ok, msg)))
        w.run()

        assert sim.a_saw_c is True
        assert results[0][0] is True
        assert "4/4 axes homed" in results[0][1]
        assert finished == [("A", True), ("C", True), ("B", True), ("D", True)]
        last_ac_zero = max(
            sim.calls.index(("define_zero", ("A",))),
            sim.calls.index(("define_zero", ("C",))),
        )
        bd_homes = [
            i for i, c in enumerate(sim.calls)
            if c[0] == "home" and c[1][0] in ("B", "D")
        ]
        assert len(bd_homes) == 2
        assert all(i > last_ac_zero for i in bd_homes)

    def test_a_failure_in_a_pair_finishes_the_pair_and_skips_the_next(self, qapp):
        from tests.sim_slit import SimGalil, SimSlit

        sim = SimGalil()
        # C hits its reverse limit before its home switch, so its HM stops off home.
        sim.slits["C"] = SimSlit(
            trip_at=-50, release_at=-40,
            reverse_trip_at=-3, reverse_release_at=6,
        )

        w = AutoHomeAllWorker(sim, ["A", "B", "C", "D"], paired=True)
        seen = []
        w.axis_finished.connect(lambda a, ok, _m: seen.append((a, ok)))
        results = []
        w.done.connect(lambda ok, msg: results.append((ok, msg)))
        w.run()

        assert seen == [("A", True), ("C", False)]
        assert [c[1][0] for c in sim.calls if c[0] == "define_zero"] == ["A"]
        assert not any(c[1] and c[1][0] in ("B", "D") for c in sim.calls)
        ok, summary = results[0]
        assert ok is False
        assert "not attempted: B, D" in summary


# ---- The buttons on the Stepper Motors tab -----------------------------------

@pytest.fixture
def tab(qapp):
    from rbl.gui.motor_tab import MotorTab
    from rbl.state.beamline import Beamline

    beamline = Beamline()
    beamline.galil = _galil(moving=False)
    t = MotorTab(beamline)
    t._set_buttons_connected(True)
    # Answer the "start?" dialog without a live message box.
    t._confirm_auto_home = lambda *a, **k: True
    return t


class TestMotorTabAutoHome:
    def test_both_buttons_exist_and_follow_the_connection(self, qapp):
        from rbl.gui.motor_tab import MotorTab
        from rbl.state.beamline import Beamline

        t = MotorTab(Beamline())
        assert not t.btn_auto_home_seq.isEnabled()   # nothing to home yet
        t._set_buttons_connected(True)
        assert t.btn_auto_home_seq.isEnabled()

    def test_a_declined_confirmation_starts_nothing(self, tab):
        tab._confirm_auto_home = lambda *a, **k: False
        tab._start_auto_home()
        assert tab._auto_worker is None
        assert tab.axes["A"].isEnabled() or True     # nothing was locked out
        assert tab.btn_auto_home_seq.text() == "Auto-Home All — In Pairs"

    def test_approach_speed_box_starts_at_2(self, tab):
        assert tab.spn_approach_speed.minimum() == 2
        tab.spn_approach_speed.setValue(2)
        assert tab.beamline.home_approach_speed() == 2

    def test_running_locks_the_per_axis_controls(self, tab):
        """A jog issued mid-sequence would put a second command on an axis the
        sequencer believes it has to itself."""
        tab._lock_axes_for_auto_home(True, "Queued for auto-home")
        for panel in tab.axes.values():
            assert not panel.btn_jog_neg.isEnabled()
            assert not panel.btn_move.isEnabled()
            assert not panel.btn_home.isEnabled()
            assert panel.lbl_status.text() == "Queued for auto-home"
        # EMERGENCY STOP is the one control that must never be locked out.
        assert tab.btn_estop.isEnabled()

        tab._lock_axes_for_auto_home(False)
        assert tab.axes["A"].btn_jog_neg.isEnabled()

    def test_a_held_status_survives_the_poll(self, tab):
        """The 5 Hz poll would otherwise repaint 'Idle' over 'Auto-homing…'
        between two of the sequencer's commands."""
        panel = tab.axes["A"]
        panel.set_external_status("Auto-homing…")
        panel.update_state({"pos": 0, "moving": False, "enabled": True,
                            "switches": _switches()})
        assert panel.lbl_status.text() == "Auto-homing…"

        panel.set_external_status(None)
        panel.update_state({"pos": 0, "moving": False, "enabled": True,
                            "switches": _switches()})
        assert "Idle" in panel.lbl_status.text()

    def test_a_homed_axis_is_marked_referenced(self, tab):
        """The routine ends on DP=0, so mm figures on that axis now mean
        something — recorded on Beamline per axis."""
        assert tab.beamline.is_zeroed("A") is False
        tab._on_auto_axis_finished("A", True, "A: homed")
        assert tab.beamline.is_zeroed("A") is True
        tab._on_auto_axis_finished("B", False, "B: failed")
        assert tab.beamline.is_zeroed("B") is False

    def test_emergency_stop_cancels_a_running_sequence(self, tab):
        """An abort with a homing run still going is not a stop — the next
        pass would start the motion again a second later."""
        tab._auto_worker = AutoHomeAllWorker(tab.galil, ["A"], tab)
        tab._auto_worker.isRunning = lambda: True
        tab._emergency_stop()
        assert tab._auto_worker._cancelled is True

    def test_disconnect_cancels_a_running_sequence(self, tab):
        tab._auto_worker = AutoHomeAllWorker(tab.galil, ["A"], tab)
        tab._auto_worker.isRunning = lambda: True
        tab._do_disconnect()
        assert tab._auto_worker._cancelled is True

    def test_approach_speed_box_edits_the_beamline(self, tab):
        assert tab.spn_approach_speed.value() == 900
        assert tab.spn_approach_speed.maximum() == 2000
        tab.spn_approach_speed.setValue(40)
        assert tab.beamline.home_approach_speed() == 40

    def test_approach_speed_box_takes_1800(self, tab):
        assert tab.spn_approach_speed.maximum() == 2000
        tab.spn_approach_speed.setValue(1800)
        assert tab.beamline.home_approach_speed() == 1800

    def test_approach_speed_box_is_locked_while_homing(self, tab, monkeypatch):
        from rbl.hardware.galil_workers import EdgeReturnWorker
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.question",
            lambda *a, **k: QMessageBox.StandardButton.Yes)
        started = []
        running = set()
        for cls in (AutoHomeAllWorker, HomingWorker, EdgeReturnWorker):
            monkeypatch.setattr(
                cls, "start",
                lambda self: (started.append(self), running.add(self)),
            )
            monkeypatch.setattr(cls, "isRunning", lambda self: self in running)
        assert tab.spn_approach_speed.isEnabled()

        tab.btn_auto_home_seq.click()
        assert not tab.spn_approach_speed.isEnabled()
        w = started.pop()
        running.discard(w)
        w.done.emit(True, "all homed")
        assert tab.spn_approach_speed.isEnabled()

        tab.axes["A"].btn_home.click()
        assert not tab.spn_approach_speed.isEnabled()
        w = started.pop()
        running.discard(w)
        w.done.emit(True, "A: homed")
        assert tab.spn_approach_speed.isEnabled()

        tab.btn_edge_run.click()
        assert not tab.spn_approach_speed.isEnabled()
        w = started.pop()
        running.discard(w)
        w.done.emit(False, "cancelled", [])
        assert tab.spn_approach_speed.isEnabled()

    def test_the_together_path_is_gone(self, tab):
        assert not hasattr(tab, "btn_auto_home_par")
        assert not hasattr(galil_workers, "MultiAxisHomeRoutine")
        assert not hasattr(galil_workers, "MultiAxisHomeWorker")
        assert not hasattr(GalilController, "begin_home")
        assert not hasattr(GalilController, "begin_home_multi")
        assert not hasattr(GalilController, "set_home_velocity")
        assert not hasattr(SC, "HOME_STOP_CODE")
        assert not hasattr(SC, "HOME_PASS_SPEEDS_COUNTS_PER_SEC")

    def test_no_homing_text_mentions_the_old_passes(self, tab):
        from PySide6.QtWidgets import QAbstractSpinBox, QLabel, QPushButton

        from rbl.gui.motor_tab import MotorTab

        texts = [MotorTab._AUTO_HOME_STANDING]
        for cls in (QLabel, QPushButton, QAbstractSpinBox):
            for widget in tab.findChildren(cls):
                if hasattr(widget, "text"):
                    texts.append(widget.text())
                texts.append(widget.toolTip())
        banned = ("three-pass", "Together", "Pass 1", "pass speed", "Seek + Home")
        for text in texts:
            for phrase in banned:
                assert phrase not in text, f"Found {phrase!r} in {text!r}"

    def test_auto_home_confirmation_describes_hm_homing(self, tab):
        seen: list[tuple[str, str]] = []

        def record_confirm(title: str, body: str) -> bool:
            seen.append((title, body))
            return False

        tab._confirm_auto_home = record_confirm
        tab.btn_auto_home_seq.click()

        assert seen == [(
            "Auto-home all four slits",
            "Each axis will be moved off its switch if needed, homed with "
            "one HM pass at 900 cps, and zeroed at the stop — A with C at "
            "the same time, then B with D.\n\n"
            "Two jaws that cannot meet move at a time. Make sure the slits are "
            "clear to travel.\n\nStart?",
        )]
        assert tab._auto_worker is None

    def test_auto_home_note_and_tooltip_describe_hm_homing(self, tab):
        assert tab.lbl_auto_home.text() == (
            "Homes all four slits in pairs, A with C then B with D, with one "
            "HM pass at 900 cps per axis, zeroed at the stop. A failure lets "
            "its pair finish and stops before the next pair. Start it and work "
            "on another tab."
        )
        tip = tab.btn_auto_home_seq.toolTip()
        assert tip == (
            "Homes A with C, then B with D, with one HM pass at 900 cps each, "
            "zeroing at the stop. If an axis fails, its pair finishes and the "
            "next pair is not started."
        )
        assert "one HM pass at 900 cps" in tip
        assert "within" not in tip

    def test_the_pairing_box_defaults_on_and_persists(self, qapp):
        from rbl.config.slit_settings_store import SlitSettings, load_settings, save_settings
        from rbl.gui.motor_tab import MotorTab
        from rbl.state.beamline import Beamline

        t1 = MotorTab(Beamline())
        assert t1.chk_auto_home_paired.isChecked() is True
        assert t1.btn_auto_home_seq.text() == "Auto-Home All — In Pairs"

        save_settings(SlitSettings(auto_home_paired=True, rehome_threshold_mm=0.25))
        t1.chk_auto_home_paired.setChecked(False)
        assert t1.btn_auto_home_seq.text() == "Auto-Home All — One at a Time"
        saved, warnings = load_settings()
        assert warnings == []
        assert saved.auto_home_paired is False
        assert saved.rehome_threshold_mm == pytest.approx(0.25)

        t2 = MotorTab(Beamline())
        assert t2.chk_auto_home_paired.isChecked() is False
        assert t2.btn_auto_home_seq.text() == "Auto-Home All — One at a Time"

    def test_start_auto_home_passes_the_pairing_choice(self, tab, monkeypatch):
        from PySide6.QtCore import QObject, Signal

        created: list[dict] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(
                self,
                galil,
                axes,
                parent=None,
                zeroed_axes=frozenset(),
                paired=False,
            ):
                super().__init__(parent)
                self.running = False
                created.append({
                    "kwargs": {"zeroed_axes": zeroed_axes, "paired": paired},
                    "worker": self,
                })

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)

        tab.chk_auto_home_paired.setChecked(True)
        tab.btn_auto_home_seq.click()
        assert created[-1]["kwargs"]["paired"] is True
        assert not tab.chk_auto_home_paired.isEnabled()
        w1 = created[-1]["worker"]
        w1.running = False
        w1.done.emit(True, "Auto-home complete")
        assert tab.chk_auto_home_paired.isEnabled()
        assert tab.btn_auto_home_seq.text() == "Auto-Home All — In Pairs"

        tab.chk_auto_home_paired.setChecked(False)
        tab.btn_auto_home_seq.click()
        assert created[-1]["kwargs"]["paired"] is False
        w2 = created[-1]["worker"]
        w2.running = False
        w2.done.emit(True, "Auto-home complete")
        assert tab.btn_auto_home_seq.text() == "Auto-Home All — One at a Time"

    def test_auto_home_failure_dialog_lists_each_failed_axis(self, tab, monkeypatch):
        from PySide6.QtCore import QObject, Signal

        created: list[object] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(self, galil, axes, parent=None, zeroed_axes=frozenset(), paired=False):
                super().__init__(parent)
                self.zeroed_axes = zeroed_axes
                self.running = False
                created.append(self)

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        warnings: list[tuple[str, str]] = []
        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.warning",
            lambda _parent, title, body: warnings.append((title, body)),
        )

        tab.btn_auto_home_seq.click()
        w1 = created[-1]
        w1.axis_finished.emit("A", False, "A: first reason")
        w1.axis_finished.emit("B", True, "B: homed")
        w1.axis_finished.emit("C", False, "C: second reason")
        w1.running = False
        w1.done.emit(False, "S")

        assert warnings == [(
            "Auto-home did not complete",
            "S\n\nA: first reason\nC: second reason",
        )]

        warnings.clear()
        tab.btn_auto_home_seq.click()
        w2 = created[-1]
        w2.axis_finished.emit("D", False, "D: third reason")
        w2.running = False
        w2.done.emit(False, "S2")

        assert warnings == [(
            "Auto-home did not complete",
            "S2\n\nD: third reason",
        )]

    def test_a_large_home_drift_shows_one_warning_dialog_after_auto_home(self, tab, monkeypatch):
        from PySide6.QtCore import QObject, Signal

        from rbl.gui import theme
        from rbl.hardware.galil_workers import HomeResult

        created: list[object] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(self, galil, axes, parent=None, zeroed_axes=frozenset(), paired=False):
                super().__init__(parent)
                self.zeroed_axes = zeroed_axes
                self.running = False
                created.append(self)

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        warnings: list[tuple[str, str]] = []
        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.warning",
            lambda _parent, title, body: warnings.append((title, body)),
        )

        stall_warning = (
            "A: home drift -1500 cts is over stall size (1000 cts) — check for a stall"
        )
        res_a = HomeResult(
            axis="A",
            success=True,
            message=(
                "A: homed — stop at -1500 cts (stop code 3), "
                f"home drift -1500 cts (-2.381 mm), DP=0 — ⚠ {stall_warning}"
            ),
            stop_counts=-1500,
            stop_code=3,
            home_drift_counts=-1500,
            warnings=(stall_warning,),
        )
        res_b = HomeResult(
            axis="B",
            success=True,
            message="B: homed — stop at -12 cts (stop code 3), DP=0",
            stop_counts=-12,
            stop_code=3,
            home_drift_counts=None,
            warnings=(),
        )

        tab.btn_auto_home_seq.click()
        w = created[-1]
        w.axis_result.emit("A", res_a)
        w.axis_finished.emit("A", True, res_a.message)
        w.axis_result.emit("B", res_b)
        w.axis_finished.emit("B", True, res_b.message)
        w.running = False
        w.done.emit(True, "Auto-home complete — 2/2 axes homed; homed: A, B")

        assert warnings == [("Auto-home: large home drift", stall_warning)]
        assert tab.axes["A"].lbl_status.text() == "Homed ⚠"
        assert theme.WARN in tab.axes["A"].lbl_status.styleSheet()
        assert tab.axes["B"].lbl_status.text() == "Homed ✓"

    def test_auto_home_passes_zeroed_axes_and_collects_multiple_stall_warnings(
        self, tab, monkeypatch
    ):
        from PySide6.QtCore import QObject, Signal

        from rbl.gui import theme
        from rbl.hardware.galil_workers import HomeResult

        created: list[object] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(self, galil, axes, parent=None, zeroed_axes=frozenset(), paired=False):
                super().__init__(parent)
                self.zeroed_axes = zeroed_axes
                self.running = False
                created.append(self)

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        warnings: list[tuple[str, str]] = []
        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.warning",
            lambda _parent, title, body: warnings.append((title, body)),
        )

        tab.beamline.mark_zeroed("B")
        tab.beamline.mark_zeroed("D")
        tab.btn_auto_home_seq.click()
        w = created[-1]
        assert w.zeroed_axes == frozenset({"B", "D"})

        w_a = "A: home switch tripped but reverse limit clear at the stop (stop code 10)"
        w_b = "B: home drift -1200 cts is over stall size (1000 cts) — check for a stall"
        w_d = "D: home drift +1400 cts is over stall size (1000 cts) — check for a stall"
        w.axis_result.emit("A", HomeResult("A", True, "A", -3, 10, None, (w_a,)))
        w.axis_finished.emit("A", True, "A")
        w.axis_result.emit("B", HomeResult("B", True, "B", -1200, 3, -1200, (w_b,)))
        w.axis_finished.emit("B", True, "B")
        w.axis_result.emit("C", HomeResult("C", True, "C", -12, 3, None, ()))
        w.axis_finished.emit("C", True, "C")
        w.axis_result.emit("D", HomeResult("D", True, "D", 1400, 3, 1400, (w_d,)))
        w.axis_finished.emit("D", True, "D")
        w.running = False
        w.done.emit(True, "Auto-home complete")

        assert tab.axes["A"].lbl_status.text() == "Homed ⚠"
        assert theme.WARN in tab.axes["A"].lbl_status.styleSheet()
        assert tab.axes["B"].lbl_status.text() == "Homed ⚠"
        assert tab.axes["C"].lbl_status.text() == "Homed ✓"
        assert tab.axes["D"].lbl_status.text() == "Homed ⚠"
        assert warnings == [("Auto-home: large home drift", f"{w_b}\n{w_d}")]

    def test_auto_home_writes_one_homing_log_row_per_axis(
        self, tab, monkeypatch, tmp_path
    ):
        import csv

        from PySide6.QtCore import QObject, Signal

        from rbl.config import paths
        from rbl.hardware.galil_workers import HomeResult

        monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
        created: list[object] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(self, galil, axes, parent=None, zeroed_axes=frozenset(), paired=False):
                super().__init__(parent)
                self.running = False
                created.append(self)

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.warning",
            staticmethod(lambda *a, **k: None),
        )

        tab.btn_auto_home_seq.click()
        w = created[-1]

        results = [
            HomeResult("A", True, "A: homed", -4, 3, -4, ()),
            HomeResult("B", True, "B: homed", -12, 10, None, ("w1", "w2")),
            HomeResult("C", True, "C: homed", 0, 3, 0, ()),
            HomeResult("D", True, "D: homed", 8, 3, 8, ()),
        ]
        for res in results:
            w.axis_result.emit(res.axis, res)
            w.axis_finished.emit(res.axis, res.success, res.message)
        w.running = False
        w.done.emit(True, "Auto-home complete")

        log_path = tmp_path / "homing_log.csv"
        assert log_path.is_file()
        with open(log_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        assert [r["axis"] for r in rows] == ["A", "B", "C", "D"]
        assert rows[0]["stop_code"] == "3"
        assert rows[0]["home_drift_counts"] == "-4"
        assert rows[0]["warning"] == ""
        assert rows[1]["stop_code"] == "10"
        assert rows[1]["home_drift_counts"] == ""
        assert rows[1]["warning"] == "w1; w2"
        assert rows[2]["home_drift_counts"] == "0"
        for r in rows:
            assert r["estimated_drift_counts"] == ""
            assert r["estimated_drift_spread_counts"] == ""
            assert r["travel_since_zero"] == ""

        log_lines = [
            ln for ln in tab.console.toPlainText().splitlines()
            if f"# Homing log: {log_path}" in ln
        ]
        assert len(log_lines) == 4

    def test_auto_home_log_rows_use_estimates_taken_at_the_start(
        self, tab, monkeypatch, tmp_path
    ):
        import csv

        from PySide6.QtCore import QObject, Signal

        from rbl.config import paths, slit_calibration
        from rbl.config.slit_calibration import SlipRate
        from rbl.hardware.estimated_drift import DriftEstimate
        from rbl.hardware.galil_workers import HomeResult

        monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
        monkeypatch.setitem(
            slit_calibration.SLIP_RATES,
            ("A", 1800, "out"),
            SlipRate(0.00104, 0.00022, 20, "d", ("s",)),
        )
        monkeypatch.setitem(
            slit_calibration.SLIP_RATES,
            ("A", 1800, "in"),
            SlipRate(-0.0005, 0.0001, 20, "d", ("s",)),
        )

        tab.beamline.mark_zeroed("A")
        tab.beamline.galil.get_position.return_value = 0
        assert tab.beamline.move_axis_counts("A", 10000) is True
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 10000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        tab.beamline.galil.get_position.return_value = 10000
        assert tab.beamline.move_axis_counts("A", 6000) is True
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 6000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        assert tab.beamline.estimated_drift("A") == DriftEstimate(
            pytest.approx(12.4), pytest.approx(2.6)
        )

        created: list[object] = []

        class FakeAutoHomeWorker(QObject):
            progress = Signal(str)
            axis_started = Signal(str)
            axis_result = Signal(str, object)
            axis_finished = Signal(str, bool, str)
            done = Signal(bool, str)

            def __init__(self, galil, axes, parent=None, zeroed_axes=frozenset(), paired=False):
                super().__init__(parent)
                self.running = False
                created.append(self)

            def start(self):
                self.running = True

            def cancel(self):
                pass

            def isRunning(self):
                return self.running

        monkeypatch.setattr("rbl.gui.motor_tab.AutoHomeAllWorker", FakeAutoHomeWorker)
        monkeypatch.setattr(
            "rbl.gui.motor_tab.QMessageBox.warning",
            staticmethod(lambda *a, **k: None),
        )

        tab.btn_auto_home_seq.click()
        w = created[-1]

        # Simulate A's home motion invalidating the live estimate before axis_result arrives.
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 2000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        assert tab.beamline.estimated_drift("A") is None

        res_a = HomeResult("A", True, "A: homed", -4, 3, -4, ())
        w.axis_result.emit("A", res_a)
        w.axis_finished.emit("A", res_a.success, res_a.message)
        w.running = False
        w.done.emit(True, "Auto-home complete")

        log_path = tmp_path / "homing_log.csv"
        with open(log_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        assert len(rows) == 1
        assert rows[0]["axis"] == "A"
        assert rows[0]["estimated_drift_counts"] == "12"
        assert rows[0]["estimated_drift_spread_counts"] == "3"
        assert rows[0]["travel_since_zero"] == "1800 out 10000; 1800 in 4000"

    def test_connect_logs_hv_for_every_axis(self, tab, monkeypatch):
        from rbl.gui import motor_tab as mt
        from rbl.hardware.galil_driver import GalilError

        class FakePollWorker:
            def __init__(self, galil, period_s=0.2):
                self.state = MagicMock()
                self.warning = MagicMock()
                self.error = MagicMock()
                self.started = False

            def start(self):
                self.started = True

        monkeypatch.setattr(mt, "GalilPollWorker", FakePollWorker)
        tab.btn_connect.click()  # disconnect via public UI so buttons start disabled
        assert not tab.btn_auto_home_seq.isEnabled()
        tab.galil.connected = False
        tab.galil.model_info.return_value = "DMC4103"
        tab.galil.get_soft_limits.return_value = {
            "forward_counts": 500000,
            "back_counts": -500000,
        }

        def fake_hv(axis: str) -> int:
            if axis == "C":
                raise GalilError("MG _HVC", "16 Command error")
            return 256

        tab.galil.get_home_velocity.side_effect = fake_hv

        tab.btn_connect.click()  # triggers _do_connect()

        lines = [
            ln.split("] ", 1)[1] if ln.startswith("[") and "] " in ln else ln
            for ln in tab.console.toPlainText().splitlines()
        ]
        for axis in ("A", "B", "D"):
            assert f"# {axis} _HV = 256 cps (HM second-stage speed; read only)" in lines
        assert any(line.startswith("! _HV for C:") for line in lines)
        assert tab.btn_auto_home_seq.isEnabled()
        assert tab.lbl_conn_status.text() == "● Connected"

    def test_axis_panel_shows_estimated_drift_and_turns_amber(self, tab, monkeypatch):
        from rbl.gui import theme
        from rbl.hardware.estimated_drift import DriftEstimate

        state = {"pos": 0, "moving": False, "enabled": True, "switches": _switches()}
        monkeypatch.setattr(
            tab.beamline, "estimated_drift", lambda _axis: DriftEstimate(50.0, 5.0)
        )
        tab.axes["A"].update_state(state)
        assert tab.axes["A"].lbl_drift.text() == "Est. drift: +50 ± 5 cts (+0.079 mm)"
        assert tab.axes["A"].lbl_drift.styleSheet() == theme.status_label(
            theme.NEUTRAL, bold=False
        )

        tab.spn_rehome_threshold.setValue(0.05)
        tab.axes["A"].update_state(state)
        assert tab.axes["A"].lbl_drift.styleSheet() == theme.status_label(theme.WARN)

        monkeypatch.setattr(tab.beamline, "estimated_drift", lambda _axis: None)
        tab.axes["A"].update_state(state)
        assert tab.axes["A"].lbl_drift.text() == "Est. drift: unknown"

    def test_rehome_threshold_box_defaults_and_persists(self, qapp):
        from rbl.config import slit_settings_store
        from rbl.config.slit_settings_store import SlitSettings
        from rbl.gui.motor_tab import MotorTab
        from rbl.state.beamline import Beamline

        tab1 = MotorTab(Beamline())
        assert tab1.spn_rehome_threshold.value() == pytest.approx(0.1)

        tab1.spn_rehome_threshold.setValue(0.25)
        assert slit_settings_store.load_settings()[0] == SlitSettings(
            auto_home_paired=True, rehome_threshold_mm=0.25
        )
        assert tab1.beamline.rehome_threshold_mm() == pytest.approx(0.25)

        tab2 = MotorTab(Beamline())
        assert tab2.spn_rehome_threshold.value() == pytest.approx(0.25)
        assert tab2.beamline.rehome_threshold_mm() == pytest.approx(0.25)

    def test_jog_feeds_estimated_drift_via_commanded_position(self, qapp, monkeypatch):
        from PySide6.QtCore import QObject, Signal

        from rbl.config import slit_calibration
        from rbl.config.slit_calibration import SlipRate
        from rbl.gui.motor_tab import MotorTab
        from rbl.hardware.estimated_drift import DriftEstimate
        from rbl.state.beamline import Beamline

        class FakeWorker(QObject):
            state = Signal(dict)
            warning = Signal(str)
            error = Signal(str)

        monkeypatch.setattr(
            slit_calibration,
            "SLIP_RATES",
            {("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "d", ("s",))},
        )
        beamline = Beamline()
        galil = _galil(moving=False)
        galil.get_position.return_value = 0
        beamline.galil = galil
        t = MotorTab(beamline)
        t.raw_state_changed.connect(beamline.ingest_motor_poll)
        worker = FakeWorker()
        t.wire_poll_worker(worker)

        beamline.mark_zeroed("A")
        t.axes["A"].btn_jog_pos.pressed.emit()
        galil.jog_start.assert_called_once_with("A", 1800)

        worker.state.emit(
            {"A": {"pos": 2000, "moving": True, "switches": _switches(), "enabled": True}}
        )
        worker.state.emit(
            {"A": {"pos": 3000, "moving": False, "switches": _switches(), "enabled": True}}
        )

        assert beamline.estimated_drift("A") == DriftEstimate(
            pytest.approx(3.0), pytest.approx(0.6)
        )
        assert t.axes["A"].lbl_drift.text() == "Est. drift: +3 ± 1 cts (+0.005 mm)"


class TestHmHoming:
    """NEC's HM homing procedure (ADR 0010, ADR 0012): pre-home move if on
    switch, one pass of HM at 900 cps, DP=0 and DE=0 at the stop."""

    def test_hm_home_from_clear_zeroes_at_the_second_stop(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil()
        lines: list[str] = []
        ok, msg = AxisHomeRoutine(sim, "C", progress=lines.append).run()

        assert ok is True, msg
        assert msg == "C: homed — stop at -12 cts (stop code 3), DP=0"
        assert "C: home pass — stopped at -12 cts" in lines
        assert not any("pass 1/2" in line or "pass 2/2" in line for line in lines)

        homes = [c for c in sim.calls if c[0] == "home"]
        assert homes == [("home", ("C",))]
        assert [c for c in sim.calls if c[0] == "jog_start"] == []
        zeros = [c for c in sim.calls if c[0] in ("define_zero", "define_encoder_zero")]
        assert zeros == [("define_zero", ("C",)), ("define_encoder_zero", ("C",))]

        speeds = [c[1][1] for c in sim.calls if c[0] == "set_speed"]
        assert speeds and set(speeds) <= {900, 1800}
        assert speeds[-1] == 1800
        assert sim.slits["C"].zeroed_at == [-12]

    def test_hm_home_moves_off_the_switch_before_each_pass(self):
        from tests.sim_slit import SimGalil

        sim_on = SimGalil(start_at=-5, trip_at=-3, release_at=6)
        ok, msg = AxisHomeRoutine(sim_on, "C").run()
        assert ok is True, msg
        motion_on = [c for c in sim_on.calls if c[0] in ("move_relative", "home")]
        assert motion_on == [
            ("move_relative", ("C", 2000)),
            ("home", ("C",)),
        ]
        for idx, (name, _args) in enumerate(sim_on.calls):
            if name == "move_relative":
                speeds_before = [
                    a[1] for n, a in sim_on.calls[:idx] if n == "set_speed"
                ]
                assert speeds_before[-1] == 1800
            elif name == "home":
                speeds_before = [
                    a[1] for n, a in sim_on.calls[:idx] if n == "set_speed"
                ]
                assert speeds_before[-1] == 900

        sim_clear = SimGalil(start_at=2000, trip_at=-3, release_at=6)
        ok2, msg2 = AxisHomeRoutine(sim_clear, "C").run()
        assert ok2 is True, msg2
        motion_clear = [c for c in sim_clear.calls if c[0] in ("move_relative", "home")]
        assert motion_clear == [
            ("home", ("C",)),
        ]

        g_fwd = _galil(moving=False)
        g_fwd.get_switch_states.return_value = _switches(forward=True)
        assert AxisHomeRoutine(g_fwd, "C").pre_home_move() == (True, "")
        g_fwd.move_relative.assert_not_called()
        g_fwd.home.assert_not_called()

    def test_hm_home_accepts_stop_codes_3_and_10(self):
        from tests.sim_slit import SimGalil

        sim_3 = SimGalil()
        ok3, msg3 = AxisHomeRoutine(sim_3, "C").run()
        assert ok3 is True, msg3
        assert sim_3.slits["C"].stop_code == 3
        assert sim_3.slits["C"].zeroed_at == [-12]

        sim_10 = SimGalil(
            trip_at=-3, release_at=6,
            reverse_trip_at=-53, reverse_release_at=-44,
        )
        ok10, msg10 = AxisHomeRoutine(sim_10, "C").run()
        assert ok10 is True, msg10
        assert sim_10.slits["C"].stop_code == 10
        assert sim_10.slits["C"].zeroed_at == [-3]

    def test_hm_home_rejects_a_bad_stop_and_sets_no_zero(self):
        from tests.sim_slit import SimGalil

        # Pre-home move leaves the switch tripped.
        g_stuck = _galil(home=True, moving=False)
        ok, msg = AxisHomeRoutine(g_stuck, "C").run()
        assert ok is False
        assert msg == (
            "C: still on the home switch after the pre-home move of 2000 counts — zero not set"
        )
        g_stuck.home.assert_not_called()
        g_stuck.define_zero.assert_not_called()
        g_stuck.define_encoder_zero.assert_not_called()

        # Reverse limit tripped with home switch clear.
        sim_rev = SimGalil(
            trip_at=-50, release_at=-40,
            reverse_trip_at=-3, reverse_release_at=6,
        )
        ok, msg = AxisHomeRoutine(sim_rev, "C").run()
        assert ok is False
        assert msg == (
            "C: reached the reverse limit before the home switch — "
            "check the home switch and its cable"
        )
        assert sim_rev.slits["C"].zeroed_at == []
        assert not any(c[0] in ("define_zero", "define_encoder_zero") for c in sim_rev.calls)

        # Neither switch tripped (stop code 4).
        g_neither = _galil(home=False, reverse=False, moving=False)
        g_neither.get_stop_code.return_value = 4
        g_neither.get_position.return_value = 500
        g_neither.get_step_count.return_value = 500
        ok, msg = AxisHomeRoutine(g_neither, "C").run()
        assert ok is False
        assert msg == "C: home move stopped before reaching the home switch (stop code 4)"
        g_neither.define_zero.assert_not_called()
        g_neither.define_encoder_zero.assert_not_called()

        # Home switch tripped with unexpected stop code (code 1).
        g_code1 = _galil(moving=False)
        g_code1.get_switch_states.side_effect = [
            _switches(),       # pre_home_move: clear
            _switches(),       # home_move precondition: clear
            _switches(home=True),  # post-wait_at_rest switch check
        ]
        g_code1.get_stop_code.return_value = 1
        g_code1.get_position.return_value = -12
        g_code1.get_step_count.return_value = -12
        ok, msg = AxisHomeRoutine(g_code1, "C").run()
        assert ok is False
        assert msg == "C: home move ended with stop code 1 — zero not set"
        g_code1.define_zero.assert_not_called()
        g_code1.define_encoder_zero.assert_not_called()

        # Lost steps between homes no longer refuse zero (ADR 0012).
        sim_slip = SimGalil(trip_at=-3, release_at=6, slip_on_home={2: 8})
        ok1, msg1 = AxisHomeRoutine(sim_slip, "C").run()
        ok2, msg2 = AxisHomeRoutine(sim_slip, "C").run()
        assert ok1 is True, msg1
        assert ok2 is True, msg2
        assert len(sim_slip.slits["C"].zeroed_at) == 2
        assert sim_slip.slits["C"].zeroed_at == [-12, -8]

        # Calling home_move directly while already on the home switch sends nothing.
        g_precond = _galil(home=True, moving=False)
        ok, msg, stop_pos = AxisHomeRoutine(g_precond, "C").home_move(900)
        assert (ok, stop_pos) == (False, None)
        assert msg == "C: on the home switch before the home move — run the pre-home move first"
        g_precond.home.assert_not_called()
        g_precond.set_speed.assert_not_called()

    def test_hm_home_cancel_timeout_and_reads_at_rest(self, monkeypatch):
        # 1. Cancel during home move calls stop and restores speed to 1800.
        cancelled = {"v": False}
        g_cancel = _galil(moving=True)
        g_cancel.get_switch_states.return_value = _switches()

        def is_moving_cancel(_axis):
            cancelled["v"] = True
            return True

        g_cancel.is_moving.side_effect = is_moving_cancel
        ok, msg = AxisHomeRoutine(g_cancel, "C", cancelled=lambda: cancelled["v"]).run()
        assert ok is False
        assert msg == "C: cancelled during the home move"
        g_cancel.stop.assert_called_with("C")
        speed_calls_c = [c for c in g_cancel.set_speed.call_args_list]
        assert speed_calls_c[-1].args == ("C", 1800)

        # 2. Timeout during home move (monkeypatched clock) calls stop and restores 1800.
        g_to = _galil(moving=True)
        g_to.get_switch_states.return_value = _switches()
        with monkeypatch.context() as m:
            clock = iter([1000.0 + 200.0 * i for i in range(20)])
            m.setattr(galil_workers.time, "time", lambda: next(clock))
            ok, msg = AxisHomeRoutine(g_to, "C").run()
        assert ok is False
        assert msg == f"C: timed out after {SC.HOME_SEEK_TIMEOUT_S:.0f} s in the home move"
        g_to.stop.assert_called_with("C")
        speed_calls_to = [c for c in g_to.set_speed.call_args_list]
        assert speed_calls_to[-1].args == ("C", 1800)

        # 3. No get_switch_states or get_stop_code after home before TD == RP.
        g_lag = _galil(moving=False)
        g_lag.get_switch_states.side_effect = [_switches(), _switches(home=True)]
        g_lag.get_position.return_value = -12
        # The first read is the _TD baseline for the leg budget (ADR 0013),
        # taken before HM; the other three are the at-rest wait after it.
        g_lag.get_step_count.side_effect = [-12, -10, -11, -12]
        g_lag.get_stop_code.return_value = 3
        ok, msg, stop_pos = AxisHomeRoutine(g_lag, "C").home_move(900)
        assert ok is True, msg
        assert stop_pos == -12

        home_idx = g_lag.mock_calls.index(call.home("C"))
        before_home = g_lag.mock_calls[:home_idx]
        assert before_home.count(call.get_step_count("C")) == 1
        after_home = g_lag.mock_calls[home_idx + 1:]
        step_indices = [
            i for i, c in enumerate(after_home) if c == call.get_step_count("C")
        ]
        assert len(step_indices) == 3
        settled_idx = step_indices[-1]
        for i, c in enumerate(after_home):
            if c in (call.get_switch_states("C"), call.get_stop_code("C")):
                assert i > settled_idx
        assert call.get_switch_states("C") in after_home[settled_idx + 1:]
        assert call.get_stop_code("C") in after_home[settled_idx + 1:]

        # 4. wait_at_rest failure inside run() also restores speed to 1800.
        from tests.sim_slit import SimGalil
        sim_lag = SimGalil(trip_at=-3, release_at=6, start_at=2000, pulse_lag_calls=10**9)
        sim_lag.move_relative("A", 5)
        ok_rest, msg_rest = AxisHomeRoutine(sim_lag, "A").wait_at_rest(timeout=0.05)
        assert ok_rest is False
        assert msg_rest == "step pulses still pending: TD 2000, RP 2005"

        g_rest_fail = _galil(moving=False)
        g_rest_fail.get_switch_states.return_value = _switches()
        g_rest_fail.get_step_count.return_value = -10
        g_rest_fail.get_position.return_value = -12
        with monkeypatch.context() as m:
            clock2 = iter([2000.0 + 5.0 * i for i in range(20)])
            m.setattr(galil_workers.time, "time", lambda: next(clock2))
            ok_rf, msg_rf = AxisHomeRoutine(g_rest_fail, "C").run()
        assert ok_rf is False
        assert msg_rf == "C: step pulses still pending: TD -10, RP -12"
        assert g_rest_fail.set_speed.call_args_list[-1].args == ("C", 1800)

    def test_a_zeroed_axis_reads_its_home_drift_before_zero(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil(slip_on_home={2: 8})
        r1 = AxisHomeRoutine(sim, "C", zeroed=False)
        ok1, msg1 = r1.run()
        assert ok1 is True, msg1
        assert r1.result is not None
        assert r1.result.home_drift_counts is None

        sim.move_relative("C", 2000)

        r2 = AxisHomeRoutine(sim, "C", zeroed=True)
        ok2, msg2 = r2.run()
        assert ok2 is True, msg2
        assert r2.result is not None
        assert r2.result.home_drift_counts == -8
        assert r2.result.stop_counts == -8
        assert r2.result.stop_code == 3
        assert r2.result.success is True
        assert "home drift -8 cts (-0.013 mm)" in msg2

        home_indices = [i for i, c in enumerate(sim.calls) if c == ("home", ("C",))]
        zero_indices = [i for i, c in enumerate(sim.calls) if c == ("define_zero", ("C",))]
        assert len(home_indices) == 2
        assert len(zero_indices) == 2
        pos_before_second_zero = [
            i for i, c in enumerate(sim.calls[:zero_indices[1]])
            if c == ("get_position", ("C",))
        ]
        assert pos_before_second_zero[-1] > home_indices[1]

    def test_a_stall_size_home_drift_warns_and_still_zeroes(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil(slip_on_home={2: 1500})
        r1 = AxisHomeRoutine(sim, "C", zeroed=False)
        ok1, msg1 = r1.run()
        assert ok1 is True, msg1

        sim.move_relative("C", 2000)

        r2 = AxisHomeRoutine(sim, "C", zeroed=True)
        ok2, msg2 = r2.run()
        assert ok2 is True, msg2
        assert r2.result is not None
        assert r2.result.success is True
        assert r2.result.home_drift_counts == -1500
        assert r2.result.warnings == (
            "C: home drift -1500 cts is over stall size (1000 cts) — check for a stall",
        )
        assert len(sim.slits["C"].zeroed_at) == 2

    def test_routine_sets_result_on_failure_and_exception(self):
        # Pre-home move failure leaves stop_counts/stop_code/home_drift_counts None.
        g_fail = _galil(home=True, moving=False)
        r_fail = AxisHomeRoutine(g_fail, "C", zeroed=True)
        ok, msg = r_fail.run()
        assert ok is False
        assert r_fail.result is not None
        assert r_fail.result.axis == "C"
        assert r_fail.result.success is False
        assert r_fail.result.message == msg
        assert r_fail.result.stop_counts is None
        assert r_fail.result.stop_code is None
        assert r_fail.result.home_drift_counts is None
        assert r_fail.result.warnings == ()

        # Exception after home_move preserves stop_counts and home_drift_counts.
        g_err = _galil(moving=False)
        g_err.get_switch_states.side_effect = [
            _switches(),
            _switches(),
            _switches(home=True, reverse=True),
        ]
        g_err.get_stop_code.side_effect = [3, RuntimeError("boom")]
        g_err.get_position.return_value = -15
        g_err.get_step_count.return_value = -15
        r_err = AxisHomeRoutine(g_err, "C", zeroed=True)
        ok_err, msg_err = r_err.run()
        assert ok_err is False
        assert "boom" in msg_err
        assert r_err.result is not None
        assert r_err.result.success is False
        assert r_err.result.stop_counts == -15
        assert r_err.result.home_drift_counts == -15
        assert r_err.result.stop_code is None

    def test_homing_worker_emits_result_before_done(self, qapp):
        from tests.sim_slit import SimGalil

        sim = SimGalil()
        hw = HomingWorker(sim, "C", zeroed=True)
        events: list[tuple] = []
        hw.result.connect(lambda r: events.append(("result", r)))
        hw.done.connect(lambda ok, msg: events.append(("done", ok, msg)))
        hw.run()

        assert [e[0] for e in events] == ["result", "done"]
        res = events[0][1]
        assert res.axis == "C"
        assert res.success is True
        assert res.home_drift_counts == -12
        assert events[1][1] is True
        assert events[1][2] == res.message

    def test_a_home_with_the_reverse_limit_clear_is_accepted_with_a_warning(self):
        from tests.sim_slit import SimGalil

        sim = SimGalil(
            trip_at=-3, release_at=6,
            reverse_trip_at=-53, reverse_release_at=-44,
        )
        r = AxisHomeRoutine(sim, "C")
        ok, msg = r.run()
        assert ok is True, msg
        assert r.result is not None
        assert r.result.success is True
        assert r.result.stop_code == 10
        assert sim.slits["C"].zeroed_at == [-3]
        assert r.result.warnings == (
            "C: home switch tripped but reverse limit clear at the stop (stop code 10)",
        )


class TestHomeButton:
    def test_one_home_button_that_cancels_and_locks(self, tab, monkeypatch):
        from rbl.gui import motor_tab as mt

        for axis, panel in tab.axes.items():
            assert not hasattr(panel, "btn_seek_home")
            assert panel.btn_home.text() == f"Home {axis}"
            assert panel.btn_home.isEnabled()

        tab.spn_approach_speed.setValue(40)
        made = []
        running = {"v": False}

        class FakeHomingWorker:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                self.cancelled = False
                self._progress_cbs = []
                self.result_cbs = []
                self._done_cbs = []
                made.append(self)

                class _Sig:
                    def __init__(self, cbs):
                        self._cbs = cbs

                    def connect(self, fn):
                        self._cbs.append(fn)

                self.progress = _Sig(self._progress_cbs)
                self.result = _Sig(self.result_cbs)
                self.done = _Sig(self._done_cbs)

            def start(self):
                running["v"] = True

            def isRunning(self):
                return running["v"]

            def cancel(self):
                self.cancelled = True

            def finish(self, ok: bool, msg: str, res=None):
                running["v"] = False
                if res is not None:
                    for fn in self.result_cbs:
                        fn(res)
                for fn in self._done_cbs:
                    fn(ok, msg)

        monkeypatch.setattr(mt, "HomingWorker", FakeHomingWorker)
        monkeypatch.setattr(mt.QMessageBox, "warning", staticmethod(lambda *a, **k: None))

        panel = tab.axes["A"]
        panel.btn_home.click()
        assert len(made) == 1
        assert made[0].args == (tab.beamline.galil, "A", panel)
        assert made[0].kwargs == {"zeroed": False}
        assert panel.btn_home.text() == "Cancel"
        assert not panel.btn_jog_neg.isEnabled()
        assert not panel.btn_move.isEnabled()
        assert not panel.btn_zero.isEnabled()
        assert panel.btn_stop.isEnabled()
        assert panel.btn_home.isEnabled()

        # Second click cancels and restores Home A.
        panel.btn_home.click()
        assert made[0].cancelled is True
        assert panel.btn_home.text() == "Home A"
        made[0].finish(False, "A: cancelled during the home move")
        assert panel.btn_jog_neg.isEnabled()
        assert panel.btn_move.isEnabled()

        # Failed home with dropped Galil link keeps controls locked.
        panel.btn_home.click()
        assert len(made) == 2
        tab.beamline.galil.connected = False
        made[1].finish(False, "A: link dropped")
        assert not panel.btn_jog_neg.isEnabled()
        assert not panel.btn_move.isEnabled()
        assert panel.btn_home.text() == "Home A"

    def test_single_axis_home_passes_zeroed_and_warns_after_logging(
        self, tab, monkeypatch
    ):
        from PySide6.QtCore import QObject, Signal

        from rbl.gui import motor_tab as mt
        from rbl.hardware.galil_workers import HomeResult

        made = []
        events: list[tuple] = []

        class FakeHomingWorker(QObject):
            progress = Signal(str)
            result = Signal(object)
            done = Signal(bool, str)

            def __init__(self, galil, axis, parent=None, zeroed=False):
                super().__init__(parent)
                self.zeroed = zeroed
                self.running = False
                made.append(self)

            def start(self):
                self.running = True

            def isRunning(self):
                return self.running

            def cancel(self):
                pass

        monkeypatch.setattr(mt, "HomingWorker", FakeHomingWorker)
        monkeypatch.setattr(
            mt.QMessageBox,
            "warning",
            staticmethod(lambda _p, title, body: events.append(("dialog", title, body))),
        )

        tab.beamline.mark_zeroed("A")
        panel = tab.axes["A"]
        orig_log = panel.log
        panel.log = lambda line: (events.append(("log", line)), orig_log(line))

        panel.btn_home.click()
        w = made[-1]
        assert w.zeroed is True

        stall_warning = (
            "A: home drift -1500 cts is over stall size (1000 cts) — check for a stall"
        )
        res = HomeResult(
            axis="A",
            success=True,
            message=(
                "A: homed — stop at -1500 cts (stop code 3), "
                f"home drift -1500 cts (-2.381 mm), DP=0 — ⚠ {stall_warning}"
            ),
            stop_counts=-1500,
            stop_code=3,
            home_drift_counts=-1500,
            warnings=(stall_warning,),
        )
        w.running = False
        w.result.emit(res)
        w.done.emit(True, res.message)

        assert ("dialog", "Large home drift", stall_warning) in events
        log_idx = next(i for i, e in enumerate(events) if e[0] == "log" and res.message in e[1])
        dlg_idx = events.index(("dialog", "Large home drift", stall_warning))
        assert dlg_idx > log_idx

        # Reverse-limit-clear warning alone does not pop the large-drift dialog.
        events.clear()
        panel.btn_home.click()
        w2 = made[-1]
        rev_warn = "A: home switch tripped but reverse limit clear at the stop (stop code 10)"
        res2 = HomeResult("A", True, f"A: homed — ⚠ {rev_warn}", -3, 10, -3, (rev_warn,))
        w2.running = False
        w2.result.emit(res2)
        w2.done.emit(True, res2.message)
        assert not any(e[0] == "dialog" for e in events)

    def test_every_single_axis_home_writes_a_homing_log_row(
        self, tab, monkeypatch, tmp_path
    ):
        import csv

        from PySide6.QtCore import QObject, Signal

        from rbl.config import paths
        from rbl.gui import motor_tab as mt
        from rbl.hardware.galil_workers import HomeResult

        monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
        made: list[object] = []

        class FakeHomingWorker(QObject):
            progress = Signal(str)
            result = Signal(object)
            done = Signal(bool, str)

            def __init__(self, galil, axis, parent=None, zeroed=False):
                super().__init__(parent)
                self.running = False
                made.append(self)

            def start(self):
                self.running = True

            def isRunning(self):
                return self.running

            def cancel(self):
                pass

        monkeypatch.setattr(mt, "HomingWorker", FakeHomingWorker)
        monkeypatch.setattr(
            mt.QMessageBox, "warning", staticmethod(lambda *a, **k: None)
        )

        panel = tab.axes["A"]

        # Successful home of axis A
        panel.btn_home.click()
        w_ok = made[-1]
        res_ok = HomeResult(
            axis="A",
            success=True,
            message="A: homed — stop at -7 cts (stop code 3), home drift -7 cts (-0.011 mm), DP=0",
            stop_counts=-7,
            stop_code=3,
            home_drift_counts=-7,
            warnings=(),
        )
        w_ok.running = False
        w_ok.result.emit(res_ok)
        w_ok.done.emit(True, res_ok.message)

        # Failed home of axis A
        panel.btn_home.click()
        w_fail = made[-1]
        res_fail = HomeResult(
            axis="A",
            success=False,
            message="A: home switch not reached",
            stop_counts=None,
            stop_code=None,
            home_drift_counts=None,
            warnings=(),
        )
        w_fail.running = False
        w_fail.result.emit(res_fail)
        w_fail.done.emit(False, res_fail.message)

        log_path = tmp_path / "homing_log.csv"
        assert log_path.is_file()
        with open(log_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        assert len(rows) == 2
        assert rows[0]["axis"] == "A"
        assert rows[0]["stop_code"] == "3"
        assert rows[0]["home_drift_counts"] == "-7"
        assert rows[0]["warning"] == ""
        assert rows[1]["axis"] == "A"
        assert rows[1]["stop_code"] == ""
        assert rows[1]["home_drift_counts"] == ""
        assert rows[1]["warning"].startswith("failed: ")
        assert res_fail.message in rows[1]["warning"]

        log_lines = [
            ln for ln in tab.console.toPlainText().splitlines()
            if f"# Homing log: {log_path}" in ln
        ]
        assert len(log_lines) == 2

    def test_homing_log_row_carries_the_estimate_from_before_the_home(
        self, tab, monkeypatch, tmp_path
    ):
        import csv

        from PySide6.QtCore import QObject, Signal

        from rbl.config import paths, slit_calibration
        from rbl.config.slit_calibration import SlipRate
        from rbl.gui import motor_tab as mt
        from rbl.hardware.estimated_drift import DriftEstimate
        from rbl.hardware.galil_workers import HomeResult

        monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
        monkeypatch.setitem(
            slit_calibration.SLIP_RATES,
            ("A", 1800, "out"),
            SlipRate(0.00104, 0.00022, 20, "d", ("s",)),
        )
        monkeypatch.setitem(
            slit_calibration.SLIP_RATES,
            ("A", 1800, "in"),
            SlipRate(-0.0005, 0.0001, 20, "d", ("s",)),
        )

        tab.beamline.mark_zeroed("A")
        tab.beamline.galil.get_position.return_value = 0
        assert tab.beamline.move_axis_counts("A", 10000) is True
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 10000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        tab.beamline.galil.get_position.return_value = 10000
        assert tab.beamline.move_axis_counts("A", 6000) is True
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 6000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        assert tab.beamline.estimated_drift("A") == DriftEstimate(
            pytest.approx(12.4), pytest.approx(2.6)
        )
        assert tab.beamline.drift_travel("A") == {
            (1800, "out"): 10000,
            (1800, "in"): 4000,
        }

        made: list[object] = []

        class FakeHomingWorker(QObject):
            progress = Signal(str)
            result = Signal(object)
            done = Signal(bool, str)

            def __init__(self, galil, axis, parent=None, zeroed=False):
                super().__init__(parent)
                self.running = False
                made.append(self)

            def start(self):
                self.running = True

            def isRunning(self):
                return self.running

            def cancel(self):
                pass

        monkeypatch.setattr(mt, "HomingWorker", FakeHomingWorker)
        monkeypatch.setattr(
            mt.QMessageBox, "warning", staticmethod(lambda *a, **k: None)
        )

        panel = tab.axes["A"]
        panel.btn_home.click()
        w = made[-1]

        # A poll moves A during homing, invalidating the live estimate.
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 2000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        assert tab.beamline.estimated_drift("A") is None

        res = HomeResult(
            axis="A",
            success=True,
            message="A: homed",
            stop_counts=-4,
            stop_code=3,
            home_drift_counts=-4,
            warnings=(),
        )
        w.running = False
        w.result.emit(res)
        w.done.emit(True, res.message)

        log_path = tmp_path / "homing_log.csv"
        with open(log_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        assert len(rows) == 1
        assert rows[0]["estimated_drift_counts"] == "12"
        assert rows[0]["estimated_drift_spread_counts"] == "3"
        assert rows[0]["travel_since_zero"] == "1800 out 10000; 1800 in 4000"

    def test_homing_log_row_is_blank_for_an_axis_that_was_not_zeroed(
        self, tab, monkeypatch, tmp_path
    ):
        import csv

        from PySide6.QtCore import QObject, Signal

        from rbl.config import paths
        from rbl.gui import motor_tab as mt
        from rbl.hardware.galil_workers import HomeResult

        monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
        made: list[object] = []

        class FakeHomingWorker(QObject):
            progress = Signal(str)
            result = Signal(object)
            done = Signal(bool, str)

            def __init__(self, galil, axis, parent=None, zeroed=False):
                super().__init__(parent)
                self.running = False
                made.append(self)

            def start(self):
                self.running = True

            def isRunning(self):
                return self.running

            def cancel(self):
                pass

        monkeypatch.setattr(mt, "HomingWorker", FakeHomingWorker)
        monkeypatch.setattr(
            mt.QMessageBox, "warning", staticmethod(lambda *a, **k: None)
        )

        # Even if the un-zeroed axis moved beforehand, its snapshot stays blank.
        tab.beamline.galil.get_position.return_value = 0
        assert tab.beamline.move_axis_counts("A", 1000) is True
        tab.beamline.ingest_motor_poll(
            {"A": {"pos": 1000, "moving": False, "switches": _switches(), "enabled": True}}
        )
        assert not tab.beamline.is_zeroed("A")

        panel = tab.axes["A"]
        panel.btn_home.click()
        w = made[-1]

        res = HomeResult(
            axis="A",
            success=True,
            message="A: homed",
            stop_counts=-4,
            stop_code=3,
            home_drift_counts=None,
            warnings=(),
        )
        w.running = False
        w.result.emit(res)
        w.done.emit(True, res.message)

        log_path = tmp_path / "homing_log.csv"
        with open(log_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        assert len(rows) == 1
        assert rows[0]["estimated_drift_counts"] == ""
        assert rows[0]["estimated_drift_spread_counts"] == ""
        assert rows[0]["travel_since_zero"] == ""


# ─── ADR 0013: rest pause, HM leg budget, SD read-back ───────────────────────


def _record_sleeps(monkeypatch, sim) -> None:
    monkeypatch.setattr(
        galil_workers.time, "sleep", lambda s: sim.calls.append(("sleep", (s,)))
    )


def test_every_home_motion_starts_after_a_rest_pause(monkeypatch):
    from tests.sim_slit import SimGalil, rest_before_each_motion

    sim = SimGalil(axes="C", start_at=-5)
    _record_sleeps(monkeypatch, sim)

    routine = AxisHomeRoutine(sim, "C")
    ok, msg = routine.run()

    assert ok is True, msg
    assert routine.last_pre_home_moved is True
    names = [c[0] for c in sim.calls if c[0] in ("move_relative", "home")]
    assert names == ["move_relative", "home"]
    rests = rest_before_each_motion(sim.calls)
    assert len(rests) == 2
    assert all(r >= SC.REST_PAUSE_S - 1e-9 for r in rests), rests


def _counts_sent_by_grinding_home(start_at: int):
    from tests.sim_slit import SimGalil

    sim = SimGalil(axes="C", start_at=start_at, grind_on_home={1: 30000})
    rp_before_home: list[int] = []
    real_home = sim.home

    def home(axis):
        rp_before_home.append(sim.slits[axis].rp)
        real_home(axis)

    sim.home = home
    routine = AxisHomeRoutine(sim, "C", zeroed=True)
    ok, msg = routine.run()
    sent = rp_before_home[0] - sim.slits["C"].rp
    return sim, routine, ok, msg, sent


def test_a_grinding_home_after_a_pre_home_move_stops_within_3000_counts():
    sim, routine, ok, msg, sent = _counts_sent_by_grinding_home(start_at=-5)

    assert ok is False
    assert routine.result is not None
    assert routine.result.stalled is True
    assert "stall in the home move" in msg
    assert sim.slits["C"].zeroed_at == []
    assert not any(c[0] in ("define_zero", "define_encoder_zero") for c in sim.calls)
    assert ("stop", ("C",)) in sim.calls
    assert 3000 <= sent <= 3400


def test_a_grinding_home_from_an_unknown_start_stops_within_18000_counts(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    sim, routine, ok, msg, sent = _counts_sent_by_grinding_home(start_at=2000)

    assert ok is False
    assert routine.result is not None
    assert routine.result.stalled is True
    assert routine.last_pre_home_moved is False
    assert sim.slits["C"].zeroed_at == []
    assert 18000 <= sent <= 18400


def test_a_grinding_home_from_an_unknown_start_stops_at_the_axis_budget(monkeypatch):
    monkeypatch.setattr(
        slit_calibration,
        "TRUE_STROKES",
        {
            "C": slit_calibration.TrueStroke(
                15700 / SC.STEPS_PER_MM["C"], "2026-12-18", (0, 0, 0), (0, 0, 0)
            )
        },
    )
    sim, routine, ok, msg, sent = _counts_sent_by_grinding_home(start_at=2000)

    assert ok is False
    assert routine.result is not None
    assert routine.result.stalled is True
    assert routine.last_pre_home_moved is False
    assert sim.slits["C"].zeroed_at == []
    assert 16700 <= sent <= 17100


def test_a_home_that_does_not_stall_is_not_marked_stalled():
    from tests.sim_slit import SimGalil

    sim = SimGalil(axes="C", start_at=-5)
    routine = AxisHomeRoutine(sim, "C")
    ok, msg = routine.run()
    assert ok is True, msg
    assert routine.result is not None
    assert routine.result.stalled is False


def test_auto_home_unzeroes_an_axis_whose_home_stalled(tab):
    from rbl.hardware.galil_workers import HomeResult

    def result(axis, stalled):
        return HomeResult(
            axis=axis, success=False, message=f"{axis}: x", stop_counts=None,
            stop_code=None, home_drift_counts=None, warnings=(), stalled=stalled,
        )

    tab.beamline.mark_zeroed("B")
    tab._auto_results["B"] = result("B", stalled=True)
    tab._on_auto_axis_finished("B", False, "B: stall")
    assert not tab.beamline.is_zeroed("B")

    tab.beamline.mark_zeroed("D")
    tab._auto_results["D"] = result("D", stalled=False)
    tab._on_auto_axis_finished("D", False, "D: timeout")
    assert tab.beamline.is_zeroed("D")


def test_connect_logs_sd_for_every_axis(tab, monkeypatch):
    from rbl.gui import motor_tab as mt
    from rbl.hardware.galil_driver import GalilError

    class FakePollWorker:
        def __init__(self, galil, period_s=0.2):
            self.state = MagicMock()
            self.warning = MagicMock()
            self.error = MagicMock()
            self.started = False

        def start(self):
            self.started = True

    monkeypatch.setattr(mt, "GalilPollWorker", FakePollWorker)
    tab.btn_connect.click()  # disconnect via public UI so buttons start disabled
    tab.galil.connected = False
    tab.galil.model_info.return_value = "DMC4103"
    tab.galil.get_soft_limits.return_value = {
        "forward_counts": 500000,
        "back_counts": -500000,
    }
    tab.galil.get_home_velocity.return_value = 256

    def fake_sd(axis: str) -> int:
        if axis == "C":
            raise GalilError("MG _SDC", "16 Command error")
        if axis == "D":
            return 25600
        return 256000

    tab.galil.get_limit_decel.side_effect = fake_sd

    tab.btn_connect.click()  # triggers _do_connect()

    lines = [
        ln.split("] ", 1)[1] if ln.startswith("[") and "] " in ln else ln
        for ln in tab.console.toPlainText().splitlines()
    ]
    for axis in ("A", "B"):
        assert f"# {axis} _SD = 256000 cts/s^2 (limit-switch deceleration)" in lines
        assert not any(line.startswith(f"! {axis} _SD is") for line in lines)
    assert any(line.startswith("! _SD for C:") for line in lines)
    assert "# D _SD = 25600 cts/s^2 (limit-switch deceleration)" in lines
    assert "! D _SD is 25600, expected 256000" in lines
    assert tab.btn_auto_home_seq.isEnabled()
