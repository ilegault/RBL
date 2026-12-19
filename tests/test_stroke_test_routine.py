"""Stroke test routine and worker: limit-to-limit repeatability at 1800 cps."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication

from rbl.config import hardware_config as SC
from rbl.config import slit_calibration
from rbl.config.slit_calibration import TrueStroke
from rbl.hardware import galil_workers
from rbl.hardware.galil_workers import StrokeTestRoutine, StrokeTestWorker
from rbl.hardware.stroke_test import StrokeReading
from tests.sim_slit import SimGalil


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(galil_workers.time, "sleep", lambda *a, **k: None)


def _realistic_sim(**extra) -> SimGalil:
    kwargs = dict(
        axes="C",
        start_at=0,
        trip_at=-3,
        release_at=6,
        reverse_trip_at=-10,
        reverse_release_at=-2,
        forward_trip_at=15000,
        decel_counts_per_sec2=25600,
    )
    kwargs.update(extra)
    return SimGalil(**kwargs)


def test_stroke_test_records_both_stops_each_cycle():
    sim = _realistic_sim()
    progress_lines: list[str] = []

    ok, msg, readings = StrokeTestRoutine(
        sim, "C", 3, progress=progress_lines.append
    ).run()

    assert ok is True, msg
    assert msg == "C: 3 stroke cycles at 1800 cps"
    assert readings == [
        StrokeReading(15063, 2, -73, 3),
        StrokeReading(15063, 2, -73, 3),
        StrokeReading(15063, 2, -73, 3),
    ]
    speeds = [args[1] for name, args in sim.calls if name == "set_speed"]
    assert speeds
    assert all(s == 1800 for s in speeds)
    assert not any(
        name in ("home", "define_zero", "define_encoder_zero")
        for name, _ in sim.calls
    )
    assert sim.slits["C"].zeroed_at == []
    assert "C: cycle 1/3 — forward stop 15063 cts, reverse stop -73 cts" in progress_lines


def test_stroke_test_fails_on_a_soft_limit_stop():
    sim = _realistic_sim(forward_soft_limit=12000)

    ok, msg, readings = StrokeTestRoutine(sim, "C", 3).run()

    assert ok is False
    assert readings == []
    assert (
        msg
        == "C: out leg of cycle 1 came to rest at 12063 cts without the forward limit "
        "(stop code 2) — check the soft limit FL"
    )


def test_stroke_test_stops_on_a_stall():
    sim = _realistic_sim(slip_on_move={3: 5000})

    ok, msg, readings = StrokeTestRoutine(sim, "C", 5).run()

    assert ok is False
    assert len(readings) == 2
    assert readings[1].stall is True
    assert readings[1].reverse_stop_counts is None
    assert readings[1].reverse_stop_code is None
    assert readings[1].forward_stop_counts == readings[0].forward_stop_counts + 5000
    assert "stall on cycle 2/5" in msg
    assert "forward stop" in msg
    assert f"over {SC.STALL_THRESHOLD_COUNTS}" in msg
    move_calls = [c for c in sim.calls if c[0] == "move_relative"]
    assert len(move_calls) == 3


def test_stroke_test_refuses_to_start_on_forward_limit():
    sim = _realistic_sim(start_at=15000)

    ok, msg, readings = StrokeTestRoutine(sim, "C", 3).run()

    assert ok is False
    assert msg == "C: on the forward limit — move it off before a stroke test"
    assert readings == []
    assert not any(c[0] == "move_relative" for c in sim.calls)


def test_stroke_test_stops_on_a_reverse_stall():
    sim = _realistic_sim(slip_on_move={4: 3000})

    ok, msg, readings = StrokeTestRoutine(sim, "C", 5).run()

    assert ok is False
    assert len(readings) == 2
    assert readings[1].stall is True
    assert readings[1].forward_stop_counts == 15063
    assert readings[1].reverse_stop_counts == readings[0].reverse_stop_counts - 3000
    assert readings[1].reverse_stop_code == 3
    assert "reverse" in msg
    assert "stall on cycle 2/5" in msg
    move_calls = [c for c in sim.calls if c[0] == "move_relative"]
    assert len(move_calls) == 4


def test_stroke_test_cancel_and_worker_done(qapp):
    sim = _realistic_sim()
    cycles_seen = 0

    def on_progress(text: str) -> None:
        nonlocal cycles_seen
        if "forward stop" in text:
            cycles_seen += 1

    ok, msg, readings = StrokeTestRoutine(
        sim, "C", 3, progress=on_progress, cancelled=lambda: cycles_seen >= 1
    ).run()

    assert ok is False
    assert msg == "C: stroke test cancelled after 1 cycles"
    assert len(readings) == 1

    sim2 = _realistic_sim()
    times = iter([datetime(2026, 12, 16, 10, 0, 1), datetime(2026, 12, 16, 10, 0, 2)])
    ok2, _, timed_readings = StrokeTestRoutine(
        sim2, "C", 2, clock=lambda: next(times)
    ).run()
    assert ok2 is True
    assert timed_readings[0].ended_at == datetime(2026, 12, 16, 10, 0, 1)
    assert timed_readings[1].ended_at == datetime(2026, 12, 16, 10, 0, 2)

    worker = StrokeTestWorker(_realistic_sim(), "C", cycles=2)
    emissions = []
    worker.done.connect(lambda ok_w, msg_w, r_w: emissions.append((ok_w, msg_w, r_w)))
    worker.run()
    assert len(emissions) == 1
    assert emissions[0][0] is True
    assert len(emissions[0][2]) == 2


def test_stroke_test_fails_on_in_leg_without_reverse_limit(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    sim = _realistic_sim(reverse_trip_at=-200000, reverse_release_at=-199992)

    ok, msg, readings = StrokeTestRoutine(sim, "C", 2).run()

    # ADR 0013 decision 4: an in leg that ends at its commanded end (stop code 1)
    # without the reverse limit has run out its leg budget — a stall, recorded
    # as a stall reading, not a bare "came to rest" failure.
    assert ok is False
    assert len(readings) == 1
    assert readings[0].stall is True
    assert (readings[0].reverse_stop_counts, readings[0].reverse_stop_code) == (-2937, 1)
    assert msg == (
        "C: stall on cycle 1/2 — in leg sent 18000 cts without reaching the reverse "
        "limit — run stopped"
    )


# ─── ADR 0013: rest pause and leg budget ─────────────────────────────────────


def _record_sleeps(monkeypatch, sim: SimGalil) -> None:
    monkeypatch.setattr(
        galil_workers.time, "sleep", lambda s: sim.calls.append(("sleep", (s,)))
    )


def test_every_stroke_leg_starts_after_a_rest_pause(monkeypatch):
    from tests.sim_slit import rest_before_each_motion

    sim = _realistic_sim()
    _record_sleeps(monkeypatch, sim)

    ok, msg, readings = StrokeTestRoutine(sim, "C", 2).run()

    assert ok is True, msg
    rests = rest_before_each_motion(sim.calls)
    moves = [c for c in sim.calls if c[0] == "move_relative"]
    assert len(moves) == 4
    assert len(rests) == len(moves)
    assert all(r >= SC.REST_PAUSE_S - 1e-9 for r in rests), rests


def test_stroke_legs_move_the_leg_budget(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    sim = _realistic_sim()

    ok, msg, _ = StrokeTestRoutine(sim, "C", 2).run()

    assert ok is True, msg
    magnitudes = [abs(args[1]) for name, args in sim.calls if name == "move_relative"]
    assert magnitudes
    assert all(m == SC.FULL_STROKE_LEG_BUDGET_COUNTS for m in magnitudes)


def test_an_out_leg_that_runs_out_its_budget_is_a_stall(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    sim = _realistic_sim(stall_on_move={3: 20000})

    ok, msg, readings = StrokeTestRoutine(sim, "C", 3).run()

    assert ok is False
    assert len(readings) == 2
    assert readings[0].stall is False
    assert readings[1].stall is True
    assert readings[1].reverse_stop_counts is None
    assert readings[1].reverse_stop_code is None
    assert readings[1].forward_stop_code == 1
    assert "out leg sent 18000 cts" in msg
    assert "stall on cycle 2/3" in msg
    assert sum(1 for c in sim.calls if c[0] == "move_relative") == 3


def test_a_stalled_stroke_leg_stops_at_the_axis_budget(monkeypatch):
    monkeypatch.setattr(
        slit_calibration,
        "TRUE_STROKES",
        {
            "C": TrueStroke(
                15700 / SC.STEPS_PER_MM["C"], "2026-12-18", (0, 0, 0), (0, 0, 0)
            )
        },
    )
    sim = _realistic_sim(stall_on_move={3: 20000})

    ok, msg, readings = StrokeTestRoutine(sim, "C", 3).run()

    out_magnitudes = [
        args[1] for name, args in sim.calls if name == "move_relative" and args[1] > 0
    ]
    assert out_magnitudes == [16700, 16700]
    assert ok is False
    assert len(readings) == 2
    assert readings[1].stall is True
    assert "out leg sent 16700 cts" in msg


def test_an_in_leg_that_runs_out_its_budget_is_a_stall(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    sim = _realistic_sim(stall_on_move={2: 20000})

    ok, msg, readings = StrokeTestRoutine(sim, "C", 3).run()

    assert ok is False
    assert len(readings) == 1
    assert readings[0].stall is True
    assert readings[0].reverse_stop_code == 1
    assert "in leg sent 18000 cts" in msg
    assert sum(1 for c in sim.calls if c[0] == "move_relative") == 2


def test_a_cancel_during_the_rest_pause_sends_no_move(monkeypatch):
    sim = _realistic_sim()
    _record_sleeps(monkeypatch, sim)

    def cancelled() -> bool:
        return any(c[0] == "sleep" for c in sim.calls)

    ok, msg, readings = StrokeTestRoutine(sim, "C", 2, cancelled=cancelled).run()

    assert ok is False
    assert msg == "C: stroke test cancelled after 0 cycles"
    assert readings == []
    assert not any(c[0] == "move_relative" for c in sim.calls)
