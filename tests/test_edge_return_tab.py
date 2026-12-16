"""The Edge-Return Test box on the Stepper Motors tab.

The worker is faked (it is hardware-bound); Beamline, MotorTab, the analysis
and the CSV writer are real.
"""
import csv
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QPushButton

from rbl.config import paths
from rbl.hardware.edge_return import (
    EdgeReturnReading,
    analyse_edge_returns,
    summary_line,
)
from rbl.hardware.stroke_test import StrokeReading


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _fake_worker(results):
    """Fake EdgeReturnWorker; results[i] is the done() payload of construction i."""
    made = []

    class Fake:
        def __init__(
            self, galil, axis, speed, cycles, out_counts,
            parent=None, out_speed=None, creep_mode="step",
        ):
            self.axis, self.speed, self.out_speed = axis, speed, out_speed
            self.cycles, self.out_counts = cycles, out_counts
            self.creep_mode = creep_mode
            self.index = len(made)
            made.append(self)
            self.callbacks = []
            self.progress = MagicMock()
            self.cancelled = False

            class _Sig:
                def connect(_s, fn):
                    self.callbacks.append(fn)
            self.done = _Sig()

        def cancel(self):
            self.cancelled = True

        def isRunning(self):
            return False

        def start(self):
            for fn in self.callbacks:
                fn(*results[self.index])

    return Fake, made


@pytest.fixture
def tab(qapp, monkeypatch, tmp_path):
    from rbl.gui.motor_tab import MotorTab
    from rbl.state.beamline import Beamline

    monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
    beamline = Beamline()
    beamline.galil = MagicMock(connected=True)
    beamline.set_home_approach_speed(40)
    t = MotorTab(beamline)
    return t


def _console(tab):
    return tab.console.toPlainText()


def _choose_axis(tab, letter):
    label = {"A": "A — X+", "B": "B — X-", "C": "C — Y+", "D": "D — Y-"}[letter]
    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findText(label))


def _readings(*edges: int) -> list[EdgeReturnReading]:
    return [EdgeReturnReading(e - 10, e) for e in edges]


def test_edge_return_runs_once_at_the_approach_speed(tab, monkeypatch, tmp_path):
    fake, made = _fake_worker([(True, "ok", _readings(1000, 1001, 1000))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")
    tab.btn_edge_run.click()
    assert len(made) == 1
    assert made[0].axis == "B"
    assert made[0].speed == 40
    assert "B [X-] @ 40 cps, stop:" in _console(tab)
    assert "B [X-] @ 40 cps, edge:" in _console(tab)
    files = list(tmp_path.glob("edge_return_B_*.csv"))
    assert len(files) == 1
    assert len(files[0].read_text(encoding="utf-8").splitlines()) - 1 == 3


def test_edge_return_writes_one_csv_for_the_whole_run(tab, monkeypatch, tmp_path):
    fake, _ = _fake_worker([(True, "ok", _readings(1000, 1001, 1000))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")
    tab.btn_edge_run.click()
    files = list(tmp_path.glob("edge_return_B_*.csv"))
    assert len(files) == 1
    assert len(files[0].read_text(encoding="utf-8").splitlines()) - 1 == 3
    assert "# Edge-return CSV:" in _console(tab)


def test_a_failed_speed_ends_the_edge_return_run(tab, monkeypatch):
    msg = "B: home switch did not release within 400 counts — check the sensor"
    fake, made = _fake_worker([(False, msg, _readings(1000, 1001))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")
    tab.btn_edge_run.click()
    assert len(made) == 1
    assert "✗ " + msg in _console(tab)
    assert tab.btn_edge_run.text() == "Run edge-return test"
    assert tab.axes["B"].btn_move.isEnabled()
    assert tab.spn_approach_speed.isEnabled()
    assert tab.btn_auto_home_seq.isEnabled()


def test_edge_return_refuses_while_homing(tab, monkeypatch):
    fake, made = _fake_worker([(True, "ok", _readings(1, 2))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    tab.axes["A"].set_external_status("Auto-homing…")
    tab.btn_edge_run.click()
    assert made == []
    assert tab.lbl_edge_note.text() == (
        "Edge-return test needs a connected Galil and no homing in progress.")


def test_edge_return_refuses_without_a_galil(tab, monkeypatch):
    fake, made = _fake_worker([(True, "ok", _readings(1, 2))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    tab.galil.connected = False
    tab.btn_edge_run.click()
    assert made == []
    assert "needs a connected Galil" in tab.lbl_edge_note.text()


def test_edge_return_never_defines_zero(tab, monkeypatch):
    fake, _ = _fake_worker([(True, "ok", _readings(1000, 1001, 1000))])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    tab.btn_edge_run.click()
    assert not tab.galil.define_zero.called
    assert not tab.galil.define_zero_multi.called


def test_edge_return_logs_a_stop_line_and_an_edge_line(tab, monkeypatch):
    readings = [
        EdgeReturnReading(1000, 1020),
        EdgeReturnReading(1001, 1025),
        EdgeReturnReading(1000, 1020),
    ]
    fake, _ = _fake_worker([(True, "ok", readings)])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")
    tab.btn_edge_run.click()
    stop_line = summary_line(analyse_edge_returns([1000, 1001, 1000]), "B", 40, "stop")
    edge_line = summary_line(analyse_edge_returns([1020, 1025, 1020]), "B", 40, "edge")
    lines = _console(tab).splitlines()
    stop_idx = next((i for i, line in enumerate(lines) if stop_line in line), None)
    edge_idx = next((i for i, line in enumerate(lines) if edge_line in line), None)
    assert stop_idx is not None
    assert edge_idx is not None
    assert stop_idx < edge_idx
    assert "B [X-] @ 40 cps: " not in _console(tab)


def test_approach_speed_box_sits_in_the_edge_return_box(tab):
    w = tab.spn_approach_speed.parentWidget()
    while w is not None and not isinstance(w, QGroupBox):
        w = w.parentWidget()
    assert w is not None
    assert w.title() == "Edge-Return Test — Homing Repeatability"
    assert "does not affect homing" in tab.spn_approach_speed.toolTip()
    assert tab.lbl_edge_note.text() == (
        "Moves the axis out and runs HM at the approach speed, cycle after cycle, "
        "recording where it stopped and where the home switch releases on the way "
        "back out. Never sets zero. A spread of a few counts is switch jitter; "
        "jumps of about 8 counts are lost steps."
    )


def test_out_speed_choice_reaches_the_worker_and_the_csv(tab, monkeypatch, tmp_path):
    msg = "B: home switch did not release within 400 counts — check the sensor"
    fake, made = _fake_worker([
        (True, "ok", _readings(1000, 1001)),
        (False, msg, _readings(1000, 1001)),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")

    assert tab.cbo_edge_out_speed.currentIndex() == 0
    tab.btn_edge_run.click()
    assert made[0].out_speed == 1800
    assert "out at 1800 cps" in _console(tab)
    csv_files = sorted(tmp_path.glob("edge_return_B_*.csv"))
    assert len(csv_files) == 1
    with open(csv_files[0], newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["out_speed_cps"] for r in rows] == ["1800", "1800"]
    assert [r["run_end_reason"] for r in rows] == ["completed", "completed"]

    tab.cbo_edge_out_speed.setCurrentIndex(1)
    tab.btn_edge_run.click()
    assert made[1].out_speed is None
    csv_files_after = sorted(tmp_path.glob("edge_return_B_*.csv"))
    new_csv = csv_files_after[-1]
    if new_csv == csv_files[0]:
        # Same-second filename collision is possible in fast tests; check the file written
        pass
    with open(new_csv, newline="", encoding="utf-8") as f:
        rows2 = list(csv.DictReader(f))
    assert [r["out_speed_cps"] for r in rows2] == ["40", "40"]
    assert [r["run_end_reason"] for r in rows2] == [msg, msg]


def test_creep_choice_reaches_the_worker_and_the_csv(tab, monkeypatch, tmp_path):
    fake, made = _fake_worker([
        (True, "ok", _readings(1000, 1001)),
        (True, "ok", _readings(1000, 1001)),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)
    _choose_axis(tab, "B")

    assert tab.cbo_edge_creep.currentIndex() == 0
    tab.btn_edge_run.click()
    assert made[0].creep_mode == "sweep"
    start_lines = [
        line for line in _console(tab).splitlines()
        if "# Edge-return test on B" in line
    ]
    assert start_lines[-1].endswith("sweep creep")
    csv_files = sorted(tmp_path.glob("edge_return_B_*.csv"))
    assert len(csv_files) == 1
    with open(csv_files[0], newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["creep_mode"] for r in rows] == ["sweep", "sweep"]

    tab.cbo_edge_creep.setCurrentIndex(1)
    tab.btn_edge_run.click()
    assert made[1].creep_mode == "step"
    start_lines2 = [
        line for line in _console(tab).splitlines()
        if "# Edge-return test on B" in line
    ]
    assert start_lines2[-1].endswith("step creep")
    new_csv = sorted(tmp_path.glob("edge_return_B_*.csv"))[-1]
    with open(new_csv, newline="", encoding="utf-8") as f:
        rows2 = list(csv.DictReader(f))
    assert [r["creep_mode"] for r in rows2] == ["step", "step"]


def test_queue_runs_rows_in_order_with_their_own_settings(tab, monkeypatch, tmp_path):
    from rbl.services.edge_return_queue import row_label

    fake, made = _fake_worker([
        (True, "ok", _readings(1000, 1001)),
        (True, "ok", _readings(2000, 2001)),
        (True, "ok", _readings(3000, 3001)),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    # Row 1: A, 58 cps, out 1800, sweep, 4 cycles, 1500 counts
    _choose_axis(tab, "A")
    tab.spn_approach_speed.setValue(58)
    tab.cbo_edge_out_speed.setCurrentIndex(0)
    tab.cbo_edge_creep.setCurrentIndex(0)
    tab.spn_edge_cycles.setValue(4)
    tab.spn_edge_out.setValue(1500)
    tab.btn_edge_queue_add.click()

    # Row 2: B, 500 cps, out at approach (None), step, 6 cycles, 2000 counts
    _choose_axis(tab, "B")
    tab.spn_approach_speed.setValue(500)
    tab.cbo_edge_out_speed.setCurrentIndex(1)
    tab.cbo_edge_creep.setCurrentIndex(1)
    tab.spn_edge_cycles.setValue(6)
    tab.spn_edge_out.setValue(2000)
    tab.btn_edge_queue_add.click()

    # Row 3: C, 900 cps, out 1800, sweep, 8 cycles, 2500 counts
    _choose_axis(tab, "C")
    tab.spn_approach_speed.setValue(900)
    tab.cbo_edge_out_speed.setCurrentIndex(0)
    tab.cbo_edge_creep.setCurrentIndex(0)
    tab.spn_edge_cycles.setValue(8)
    tab.spn_edge_out.setValue(2500)
    tab.btn_edge_queue_add.click()

    expected_labels = [row_label(r) for r in tab.edge_queue]
    tab.btn_edge_queue_run.click()

    assert [(w.axis, w.speed, w.out_speed, w.creep_mode, w.cycles, w.out_counts) for w in made] == [
        ("A", 58, 1800, "sweep", 4, 1500),
        ("B", 500, None, "step", 6, 2000),
        ("C", 900, 1800, "sweep", 8, 2500),
    ]

    for axis, expected_out, expected_creep in [
        ("A", "1800", "sweep"),
        ("B", "500", "step"),
        ("C", "1800", "sweep"),
    ]:
        files = sorted(tmp_path.glob(f"edge_return_{axis}_*.csv"))
        assert len(files) == 1
        with open(files[0], newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert [r["out_speed_cps"] for r in rows] == [expected_out, expected_out]
        assert [r["creep_mode"] for r in rows] == [expected_creep, expected_creep]

    console_text = _console(tab)
    lines = console_text.splitlines()
    row_indices = [
        next(
            i for i, line in enumerate(lines)
            if f"# Queue row {n}/3: {expected_labels[n - 1]}" in line
        )
        for n in (1, 2, 3)
    ]
    assert row_indices == sorted(row_indices)
    assert "# Queue finished: 3 ran, 0 skipped" in console_text


def test_queue_rows_can_be_reordered_removed_and_cleared(tab):
    from rbl.services.edge_return_queue import row_label

    for letter in ("A", "B", "C"):
        _choose_axis(tab, letter)
        tab.btn_edge_queue_add.click()

    # Select C (index 2) and move it up once -> A, C, B (C now at index 1)
    tab.lst_edge_queue.setCurrentRow(2)
    tab.btn_edge_queue_up.click()
    assert [r.axes for r in tab.edge_queue] == ["A", "C", "B"]
    assert tab.lst_edge_queue.currentRow() == 1

    # Remove the selected row (C) -> A, B
    tab.btn_edge_queue_remove.click()
    assert [r.axes for r in tab.edge_queue] == ["A", "B"]
    assert [
        tab.lst_edge_queue.item(i).text() for i in range(tab.lst_edge_queue.count())
    ] == [row_label(r) for r in tab.edge_queue]

    tab.btn_edge_queue_clear.click()
    assert tab.edge_queue == []
    assert tab.lst_edge_queue.count() == 0


def test_a_failed_axis_is_skipped_for_the_rest_of_the_queue(tab, monkeypatch, tmp_path):
    fail_msg = "B: home switch did not release within 400 counts — check the sensor"
    fake, made = _fake_worker([
        (False, fail_msg, _readings(1000, 1001)),
        (True, "ok", _readings(2000, 2001)),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    for letter in ("B", "D", "B"):
        _choose_axis(tab, letter)
        tab.btn_edge_queue_add.click()

    tab.btn_edge_queue_run.click()

    assert [w.axis for w in made] == ["B", "D"]
    assert "# Queue row 3/3 skipped: axis B stopped earlier" in _console(tab)
    assert "# Queue finished: 2 ran, 1 skipped" in _console(tab)

    b_csv = sorted(tmp_path.glob("edge_return_B_*.csv"))[-1]
    with open(b_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["run_end_reason"] for r in rows] == [fail_msg, fail_msg]


def test_cancel_stops_the_queue_after_the_current_run(tab, monkeypatch):
    made = []

    class DeferredFake:
        def __init__(
            self, galil, axis, speed, cycles, out_counts,
            parent=None, out_speed=None, creep_mode="step",
        ):
            self.axis = axis
            self.callbacks = []
            self.progress = MagicMock()
            self.cancelled = False
            made.append(self)

            class _Sig:
                def connect(_s, fn):
                    self.callbacks.append(fn)
            self.done = _Sig()

        def cancel(self):
            self.cancelled = True

        def isRunning(self):
            return False

        def start(self):
            pass

        def finish(self, ok, msg, readings):
            for fn in self.callbacks:
                fn(ok, msg, readings)

    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", DeferredFake)

    for letter in ("A", "B"):
        _choose_axis(tab, letter)
        tab.btn_edge_queue_add.click()

    tab.btn_edge_queue_run.click()
    assert len(made) == 1
    assert tab.btn_edge_queue_run.text() == "Cancel queue"
    assert not tab.axes["A"].btn_move.isEnabled()
    assert not tab.btn_edge_queue_add.isEnabled()

    # Click Cancel queue during row 1
    tab.btn_edge_queue_run.click()
    assert made[0].cancelled is True

    # Row 1 finishes
    made[0].finish(False, "A: cancelled", _readings(1000, 1001))
    assert len(made) == 1
    assert "# Queue cancelled:" in _console(tab)
    assert tab.btn_edge_queue_run.text() == "Run queue"
    assert tab.btn_edge_queue_add.isEnabled()
    assert tab.btn_edge_queue_up.isEnabled()
    assert tab.btn_edge_queue_down.isEnabled()
    assert tab.btn_edge_queue_remove.isEnabled()
    assert tab.btn_edge_queue_clear.isEnabled()
    assert tab.axes["A"].btn_move.isEnabled()


def _deferred_fake_worker():
    """Fake EdgeReturnWorker that starts on start() and finishes only when told."""
    made = []

    class DeferredFake:
        def __init__(
            self, galil, axis, speed, cycles, out_counts,
            parent=None, out_speed=None, creep_mode="step",
        ):
            self.galil = galil
            self.axis = axis
            self.speed = speed
            self.out_speed = out_speed
            self.creep_mode = creep_mode
            self.cycles = cycles
            self.out_counts = out_counts
            self.callbacks = []
            self.progress = MagicMock()
            self.cancelled = False
            self.started = False
            self.running = False
            made.append(self)

            class _Sig:
                def connect(_s, fn):
                    self.callbacks.append(fn)
            self.done = _Sig()

        def cancel(self):
            self.cancelled = True

        def isRunning(self):
            return self.running

        def start(self):
            self.started = True
            self.running = True

        def finish(self, ok, msg, readings):
            self.running = False
            for fn in self.callbacks:
                fn(ok, msg, readings)

    return DeferredFake, made


def test_only_non_opposing_pairs_are_offered(tab):
    from rbl.config import hardware_config as SC

    assert SC.EDGE_RETURN_PAIRS == ("AC", "BD")
    items = [
        tab.cbo_edge_axis.itemData(i)
        for i in range(tab.cbo_edge_axis.count())
    ]
    assert items == ["A", "B", "C", "D", "AC", "BD"]


def test_a_paired_run_starts_both_axes_with_the_same_settings(tab, monkeypatch):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    idx = tab.cbo_edge_axis.findData("AC")
    assert idx >= 0
    tab.cbo_edge_axis.setCurrentIndex(idx)
    tab.spn_approach_speed.setValue(58)
    tab.cbo_edge_out_speed.setCurrentIndex(0)
    tab.cbo_edge_creep.setCurrentIndex(0)
    tab.spn_edge_cycles.setValue(4)
    tab.spn_edge_out.setValue(1500)

    tab.btn_edge_run.click()

    assert len(made) == 2
    assert [w.axis for w in made] == ["A", "C"]
    assert all(w.started for w in made)
    assert made[0].speed == made[1].speed == 58
    assert made[0].out_speed == made[1].out_speed == 1800
    assert made[0].creep_mode == made[1].creep_mode == "sweep"
    assert made[0].cycles == made[1].cycles == 4
    assert made[0].out_counts == made[1].out_counts == 1500
    assert not tab.axes["A"].btn_move.isEnabled()
    assert not tab.axes["C"].btn_move.isEnabled()
    assert not tab.btn_auto_home_seq.isEnabled()

    made[0].finish(True, "ok", _readings(1000, 1001))
    assert tab.axes["A"].btn_move.isEnabled()
    assert not tab.axes["C"].btn_move.isEnabled()

    made[1].finish(True, "ok", _readings(2000, 2001))
    assert tab.axes["C"].btn_move.isEnabled()
    assert tab.btn_auto_home_seq.isEnabled()


def test_paired_csvs_name_each_other(tab, monkeypatch, tmp_path):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("AC"))
    tab.btn_edge_run.click()
    assert len(made) == 2

    made[0].finish(True, "ok", _readings(1000, 1001))
    made[1].finish(True, "ok", _readings(2000, 2001))

    a_files = sorted(tmp_path.glob("edge_return_A_*.csv"))
    c_files = sorted(tmp_path.glob("edge_return_C_*.csv"))
    assert len(a_files) == 1
    assert len(c_files) == 1
    with open(a_files[0], newline="", encoding="utf-8") as f:
        a_rows = list(csv.DictReader(f))
    with open(c_files[0], newline="", encoding="utf-8") as f:
        c_rows = list(csv.DictReader(f))
    assert [r["paired_axis"] for r in a_rows] == ["C", "C"]
    assert [r["paired_axis"] for r in c_rows] == ["A", "A"]


def test_one_failed_axis_does_not_stop_its_partner(tab, monkeypatch, tmp_path):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("BD"))
    tab.btn_edge_run.click()
    assert [w.axis for w in made] == ["B", "D"]
    w_b, w_d = made[0], made[1]

    fail_msg = "B: home switch did not release within 400 counts — check the sensor"
    w_b.finish(False, fail_msg, _readings(1000, 1001))
    assert w_d.cancelled is False
    assert tab.btn_edge_run.text() == "Cancel edge-return test"

    w_d.finish(True, "ok", _readings(2000, 2001))
    assert tab.btn_edge_run.text() == "Run edge-return test"

    b_csv = sorted(tmp_path.glob("edge_return_B_*.csv"))[-1]
    d_csv = sorted(tmp_path.glob("edge_return_D_*.csv"))[-1]
    with open(b_csv, newline="", encoding="utf-8") as f:
        b_rows = list(csv.DictReader(f))
    with open(d_csv, newline="", encoding="utf-8") as f:
        d_rows = list(csv.DictReader(f))
    assert [r["run_end_reason"] for r in b_rows] == [fail_msg, fail_msg]
    assert [r["run_end_reason"] for r in d_rows] == ["completed", "completed"]

    # Now queue two BD rows: row 1 fails on B, row 2 must run only D with blank paired_axis.
    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("BD"))
    tab.btn_edge_queue_add.click()
    tab.btn_edge_queue_add.click()
    tab.btn_edge_queue_run.click()

    assert [w.axis for w in made[2:4]] == ["B", "D"]
    made[2].finish(False, fail_msg, _readings(1000, 1001))
    assert made[3].cancelled is False
    made[3].finish(True, "ok", _readings(2000, 2001))

    # Row 2 starts only D
    assert len(made) == 5
    assert made[4].axis == "D"
    made[4].finish(True, "ok", _readings(3000, 3001))

    d_csv_solo = sorted(tmp_path.glob("edge_return_D_*.csv"))[-1]
    with open(d_csv_solo, newline="", encoding="utf-8") as f:
        d_solo_rows = list(csv.DictReader(f))
    assert [r["paired_axis"] for r in d_solo_rows] == ["", ""]


def test_cancel_cancels_both_axes_of_a_pair(tab, monkeypatch):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("AC"))
    tab.btn_edge_run.click()
    assert len(made) == 2

    tab.btn_edge_run.click()
    assert made[0].cancelled is True
    assert made[1].cancelled is True


def test_a_stall_stops_the_partner_and_the_queue(tab, monkeypatch):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("AC"))
    tab.btn_edge_queue_add.click()
    _choose_axis(tab, "B")
    tab.btn_edge_queue_add.click()

    tab.btn_edge_queue_run.click()
    assert [w.axis for w in made] == ["A", "C"]
    w_a, w_c = made[0], made[1]

    stall_msg = "A: stall on cycle 2/10 — stop at 4000 cts"
    w_a.finish(False, stall_msg, [
        EdgeReturnReading(1000, 1020),
        EdgeReturnReading(4000, 4000, stall=True),
    ])
    assert w_c.cancelled is True
    tab.galil.stop.assert_called_with("C")
    assert f"✗ STALL {stall_msg}" in _console(tab)
    assert "# Stopped C: its partner A stalled" in _console(tab)

    w_c.finish(False, "C: cancelled", [EdgeReturnReading(2000, 2020)])
    assert len(made) == 2
    assert "# Queue stopped by a stall: 1 ran, 1 not started" in _console(tab)
    assert tab.btn_edge_queue_run.text() == "Run queue"
    assert tab.btn_edge_queue_add.isEnabled()
    assert tab.btn_edge_run.isEnabled()


def test_a_stall_unzeroes_only_the_stalled_axis(tab, monkeypatch):
    fake, made = _deferred_fake_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    tab.beamline.mark_zeroed("A")
    tab.beamline.mark_zeroed("C")

    tab.cbo_edge_axis.setCurrentIndex(tab.cbo_edge_axis.findData("AC"))
    tab.btn_edge_run.click()
    assert [w.axis for w in made] == ["A", "C"]

    made[0].finish(False, "A: stall on cycle 2/10", [
        EdgeReturnReading(1000, 1020),
        EdgeReturnReading(5000, 5000, stall=True),
    ])
    assert tab.beamline.is_zeroed("A") is False
    assert tab.beamline.is_zeroed("C") is True

    made[1].finish(False, "C: cancelled", [EdgeReturnReading(2000, 2020)])
    assert tab.beamline.is_zeroed("A") is False
    assert tab.beamline.is_zeroed("C") is True


def test_the_stall_banner_stays_until_dismissed(tab, monkeypatch):
    stall_msg_b = "B: stall on cycle 2/10 — stop at 4000 cts"
    stall_msg_d = "D: stall on cycle 2/10 — stop at 5000 cts"
    fake, _ = _fake_worker([
        (False, stall_msg_b, [
            EdgeReturnReading(1000, 1020),
            EdgeReturnReading(4000, 4000, stall=True),
        ]),
        (True, "ok", _readings(1000, 1001)),
        (False, stall_msg_d, [
            EdgeReturnReading(1000, 1020),
            EdgeReturnReading(5000, 5000, stall=True),
        ]),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    assert not tab.lbl_stall_banner.isVisibleTo(tab)
    assert not tab.btn_stall_dismiss.isVisibleTo(tab)

    _choose_axis(tab, "B")
    tab.btn_edge_run.click()

    assert tab.lbl_stall_banner.isVisibleTo(tab)
    assert tab.btn_stall_dismiss.isVisibleTo(tab)
    assert tab.lbl_stall_banner.text().startswith("STALL on axis B [X-]:")
    assert tab.btn_edge_run.isEnabled()

    tab.btn_edge_run.click()
    assert tab.lbl_stall_banner.isVisibleTo(tab)
    assert tab.btn_stall_dismiss.isVisibleTo(tab)

    _choose_axis(tab, "D")
    tab.btn_edge_run.click()
    assert tab.lbl_stall_banner.isVisibleTo(tab)
    assert tab.lbl_stall_banner.text().startswith("STALL on axis D [Y-]:")

    tab.btn_stall_dismiss.click()
    assert not tab.lbl_stall_banner.isVisibleTo(tab)
    assert not tab.btn_stall_dismiss.isVisibleTo(tab)


def test_a_stalled_run_writes_its_csv_with_the_stall_reason(tab, monkeypatch, tmp_path):
    stall_msg = (
        "B: stall on cycle 2/10 — stop at 4000 cts, "
        "+3000 cts from the cycle before (over 1000) — run stopped"
    )
    fake, _ = _fake_worker([
        (False, stall_msg, [
            EdgeReturnReading(1000, 1020),
            EdgeReturnReading(4000, 4000, stall=True),
        ]),
    ])
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", fake)

    _choose_axis(tab, "B")
    tab.btn_edge_run.click()

    csv_files = sorted(tmp_path.glob("edge_return_B_*.csv"))
    assert len(csv_files) == 1
    with open(csv_files[0], newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[-1]["run_end_reason"] == stall_msg


def _deferred_fake_stroke_worker():
    """Fake StrokeTestWorker that starts on start() and finishes only when told."""
    made = []

    class DeferredFake:
        def __init__(self, galil, axis, cycles=10, parent=None):
            self.galil = galil
            self.axis = axis
            self.cycles = cycles
            self.callbacks = []
            self.progress = MagicMock()
            self.cancelled = False
            self.started = False
            self.running = False
            made.append(self)

            class _Sig:
                def connect(_s, fn):
                    self.callbacks.append(fn)

            self.done = _Sig()

        def cancel(self):
            self.cancelled = True

        def isRunning(self):
            return self.running

        def start(self):
            self.started = True
            self.running = True

        def finish(self, ok, msg, readings):
            self.running = False
            for fn in self.callbacks:
                fn(ok, msg, readings)

    return DeferredFake, made


def _stroke_readings(*pairs: tuple[int, int]) -> list[StrokeReading]:
    return [StrokeReading(fwd, 2, rev, 3) for fwd, rev in pairs]


def test_a_paired_stroke_run_starts_both_axes_and_names_each_other(tab, monkeypatch, tmp_path):
    fake, made = _deferred_fake_stroke_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.StrokeTestWorker", fake)

    idx = tab.cbo_stroke_axis.findData("AC")
    assert idx >= 0
    tab.cbo_stroke_axis.setCurrentIndex(idx)
    tab.spn_stroke_cycles.setValue(4)

    tab.btn_stroke_run.click()

    assert len(made) == 2
    assert [w.axis for w in made] == ["A", "C"]
    assert all(w.cycles == 4 for w in made)
    assert all(w.started for w in made)
    assert tab.btn_stroke_run.text() == "Cancel stroke test"
    assert not tab.btn_edge_run.isEnabled()
    assert not tab.btn_edge_queue_run.isEnabled()
    assert not tab.btn_auto_home_seq.isEnabled()
    assert "# Stroke test on A+C at 1800 cps, 4 cycles" in _console(tab)

    made[0].finish(True, "ok", _stroke_readings((10000, -5), (10002, -4)))
    assert tab.axes["A"].btn_move.isEnabled()
    assert not tab.axes["C"].btn_move.isEnabled()

    made[1].finish(True, "ok", _stroke_readings((9500, -3), (9503, -2)))
    assert tab.axes["C"].btn_move.isEnabled()
    assert tab.btn_stroke_run.text() == "Run stroke test"
    assert tab.btn_edge_run.isEnabled()
    assert tab.btn_edge_queue_run.isEnabled()
    assert tab.btn_auto_home_seq.isEnabled()

    a_files = sorted(tmp_path.glob("stroke_test_A_*.csv"))
    c_files = sorted(tmp_path.glob("stroke_test_C_*.csv"))
    assert len(a_files) == 1
    assert len(c_files) == 1
    with open(a_files[0], newline="", encoding="utf-8") as f:
        a_rows = list(csv.DictReader(f))
    with open(c_files[0], newline="", encoding="utf-8") as f:
        c_rows = list(csv.DictReader(f))
    assert [r["paired_axis"] for r in a_rows] == ["C", "C"]
    assert [r["paired_axis"] for r in c_rows] == ["A", "A"]
    assert [r["run_end_reason"] for r in a_rows] == ["completed", "completed"]
    assert (
        "A [X+] stroke test: 2 cycles, forward stops 10000..10002 cts, "
        "reverse stops -5..-4 cts"
    ) in _console(tab)
    assert "# Stroke test CSV:" in _console(tab)


def test_the_test_queue_runs_edge_and_stroke_rows_in_order(tab, monkeypatch, tmp_path):
    edge_fake, edge_made = _deferred_fake_worker()
    stroke_fake, stroke_made = _deferred_fake_stroke_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", edge_fake)
    monkeypatch.setattr("rbl.gui.motor_tab.StrokeTestWorker", stroke_fake)

    _choose_axis(tab, "A")
    tab.btn_edge_queue_add.click()

    tab.cbo_stroke_axis.setCurrentIndex(tab.cbo_stroke_axis.findData("C"))
    tab.spn_stroke_cycles.setValue(3)
    tab.btn_stroke_queue_add.click()

    tab.btn_edge_queue_run.click()

    assert len(edge_made) == 1
    assert edge_made[0].axis == "A"
    assert stroke_made == []
    assert not tab.btn_stroke_run.isEnabled()
    assert not tab.btn_stroke_queue_add.isEnabled()

    edge_made[0].finish(True, "ok", _readings(1000, 1001))
    assert len(stroke_made) == 1
    assert stroke_made[0].axis == "C"
    assert stroke_made[0].cycles == 3

    stroke_made[0].finish(True, "ok", _stroke_readings((9800, -1), (9802, -1)))
    assert "# Queue finished: 2 ran, 0 skipped" in _console(tab)
    assert tab.btn_stroke_run.isEnabled()
    assert tab.btn_stroke_queue_add.isEnabled()
    assert len(list(tmp_path.glob("edge_return_A_*.csv"))) == 1
    assert len(list(tmp_path.glob("stroke_test_C_*.csv"))) == 1


def test_a_stroke_stall_stops_the_queue(tab, monkeypatch, tmp_path):
    edge_fake, edge_made = _deferred_fake_worker()
    stroke_fake, stroke_made = _deferred_fake_stroke_worker()
    monkeypatch.setattr("rbl.gui.motor_tab.EdgeReturnWorker", edge_fake)
    monkeypatch.setattr("rbl.gui.motor_tab.StrokeTestWorker", stroke_fake)

    tab.beamline.mark_zeroed("B")
    tab.beamline.mark_zeroed("D")

    tab.cbo_stroke_axis.setCurrentIndex(tab.cbo_stroke_axis.findData("BD"))
    tab.spn_stroke_cycles.setValue(5)
    tab.btn_stroke_queue_add.click()

    _choose_axis(tab, "A")
    tab.btn_edge_queue_add.click()

    tab.btn_edge_queue_run.click()
    assert [w.axis for w in stroke_made] == ["B", "D"]
    w_b, w_d = stroke_made[0], stroke_made[1]

    stall_msg = "B: stall on cycle 2/5 — forward stop at 12000 cts"
    w_b.finish(False, stall_msg, [
        StrokeReading(10000, 2, -2, 3),
        StrokeReading(12000, 2, None, None, stall=True),
    ])
    assert w_d.cancelled is True
    tab.galil.stop.assert_called_with("D")
    assert tab.beamline.is_zeroed("B") is False
    assert tab.beamline.is_zeroed("D") is True
    assert tab.lbl_stall_banner.isVisibleTo(tab)

    w_d.finish(False, "D: cancelled", [StrokeReading(9500, 2, -1, 3)])
    assert edge_made == []
    assert "# Queue stopped by a stall: 1 ran, 1 not started" in _console(tab)
    assert tab.beamline.is_zeroed("B") is False
    assert tab.lbl_stall_banner.isVisibleTo(tab)


def test_the_queue_is_labelled_test_queue(tab):
    assert tab.lbl_test_queue.text() == "Test queue"
    for widget in (
        *tab.findChildren(QLabel),
        *tab.findChildren(QPushButton),
        *tab.findChildren(QGroupBox),
    ):
        if isinstance(widget, QGroupBox):
            assert "Edge-return queue" not in widget.title()
        else:
            assert "Edge-return queue" not in widget.text()
