"""Tests for Beamline estimated-drift wiring (ticket 201)."""
from unittest.mock import MagicMock

import pytest

from rbl.config import hardware_config as SC
from rbl.config import slit_calibration
from rbl.config.slit_calibration import SlipRate
from rbl.hardware.estimated_drift import DriftEstimate
from rbl.state.beamline import Beamline


def _poll_snapshot(pos_by_axis: dict[str, int], moving_by_axis: dict[str, bool] | None = None):
    sw = {"forward_switch": False, "reverse_switch": False, "home_switch": False}
    moving_map = moving_by_axis or {}
    return {
        axis: {
            "pos": pos,
            "moving": moving_map.get(axis, False),
            "switches": sw,
            "enabled": True,
        }
        for axis, pos in pos_by_axis.items()
    }


def test_estimated_drift_is_fed_from_commanded_positions(monkeypatch):
    monkeypatch.setattr(
        slit_calibration,
        "SLIP_RATES",
        {("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "d", ("s",))},
    )
    beamline = Beamline()
    galil = MagicMock(connected=True)
    galil.get_position.return_value = 0
    beamline.galil = galil

    beamline.mark_zeroed("A")
    assert beamline.move_axis_counts("A", 10000) is True

    beamline.ingest_motor_poll(_poll_snapshot({"A": 5000}, {"A": True}))
    beamline.ingest_motor_poll(_poll_snapshot({"A": 6000}, {"A": False}))

    assert beamline.estimated_drift("A") == DriftEstimate(
        pytest.approx(6.0), pytest.approx(1.2)
    )
    assert beamline.drift_travel("A") == {(1800, "out"): 6000}


def test_an_unexplained_position_change_makes_the_estimate_unknown():
    beamline = Beamline()
    beamline.mark_zeroed("A")
    beamline.ingest_motor_poll(_poll_snapshot({"A": 0}))
    assert beamline.estimated_drift("A") == DriftEstimate(0.0, 0.0)

    beamline.ingest_motor_poll(_poll_snapshot({"A": 500}))
    assert beamline.estimated_drift("A") is None

    beamline.mark_zeroed("A")
    assert beamline.estimated_drift("A") == DriftEstimate(0.0, 0.0)


def test_estimated_drift_is_unknown_on_an_axis_that_is_not_zeroed():
    beamline = Beamline()
    for axis in SC.AXIS_LETTERS:
        assert beamline.estimated_drift(axis) is None

    beamline.mark_zeroed("B")
    assert beamline.estimated_drift("B") == DriftEstimate(0.0, 0.0)

    beamline.clear_zeroed()
    assert beamline.estimated_drift("B") is None


def test_pending_motion_waits_to_start_and_completes_on_new_motion(monkeypatch):
    monkeypatch.setattr(
        slit_calibration,
        "SLIP_RATES",
        {("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "d", ("s",))},
    )
    beamline = Beamline()
    galil = MagicMock(connected=True)
    galil.get_position.side_effect = [0, 4000]
    beamline.galil = galil

    beamline.mark_zeroed("A")
    beamline.move_axis_counts("A", 5000)

    # First poll arrives before motion starts: still pending at 0.
    beamline.ingest_motor_poll(_poll_snapshot({"A": 0}, {"A": False}))
    assert beamline.estimated_drift("A") == DriftEstimate(0.0, 0.0)

    # Second move starts at pos=4000 before another poll arrives: completes first move.
    beamline.move_axis_counts("A", 8000)
    assert beamline.estimated_drift("A") == DriftEstimate(
        pytest.approx(4.0), pytest.approx(0.8)
    )

    beamline.ingest_motor_poll(_poll_snapshot({"A": 8000}, {"A": False}))
    assert beamline.estimated_drift("A") == DriftEstimate(
        pytest.approx(8.0), pytest.approx(1.6)
    )
    assert beamline.drift_travel("A") == {(1800, "out"): 8000}


def test_drift_snapshot_returns_estimate_and_formatted_travel_when_zeroed(monkeypatch):
    monkeypatch.setattr(
        slit_calibration,
        "SLIP_RATES",
        {("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "d", ("s",))},
    )
    beamline = Beamline()
    galil = MagicMock(connected=True)
    galil.get_position.return_value = 0
    beamline.galil = galil

    assert beamline.drift_snapshot("A") == (None, "")

    beamline.mark_zeroed("A")
    beamline.move_axis_counts("A", 5000)
    beamline.ingest_motor_poll(_poll_snapshot({"A": 5000}, {"A": False}))

    est, travel = beamline.drift_snapshot("A")
    assert est == DriftEstimate(pytest.approx(5.0), pytest.approx(1.0))
    assert travel == "1800 out 5000"

    # Unexplained motion invalidates the estimate while keeping recorded travel.
    beamline.ingest_motor_poll(_poll_snapshot({"A": 6000}, {"A": False}))
    assert beamline.drift_snapshot("A") == (None, "1800 out 5000")

    # Clearing zeroed drops both estimate and travel from the snapshot.
    beamline.clear_zeroed_axis("A")
    assert beamline.drift_snapshot("A") == (None, "")
