"""Unit tests for the pure Galil axis rest tracker (ADR 0013)."""
import pytest

from rbl.hardware.rest_tracker import RestTracker


def test_an_axis_that_just_stopped_is_resting_for_the_pause():
    now = [0.0]
    tracker = RestTracker(2.0, lambda: now[0])

    tracker.observe("A", moving=True, pos=100)
    tracker.observe("B", moving=False, pos=0)

    now[0] = 1.0
    tracker.observe("A", moving=False, pos=250)
    tracker.observe("B", moving=False, pos=0)

    assert tracker.remaining_s("A") == pytest.approx(2.0)
    assert tracker.fraction("A") == pytest.approx(0.0)
    assert tracker.remaining_s("B") == pytest.approx(0.0)

    now[0] = 2.0
    assert tracker.remaining_s("A") == pytest.approx(1.0)
    assert tracker.fraction("A") == pytest.approx(0.5)
    assert tracker.remaining_s("B") == pytest.approx(0.0)

    now[0] = 3.0
    assert tracker.remaining_s("A") == pytest.approx(0.0)
    assert tracker.fraction("A") == pytest.approx(1.0)
    assert tracker.remaining_s("B") == pytest.approx(0.0)


def test_an_axis_seen_at_rest_on_connect_is_not_resting():
    now = [0.0]
    tracker = RestTracker(2.0, lambda: now[0])

    tracker.observe("A", moving=False, pos=500)
    assert tracker.remaining_s("A") == pytest.approx(0.0)
    assert tracker.fraction("A") == pytest.approx(1.0)

    tracker.observe("A", moving=True, pos=600)
    now[0] = 1.0
    tracker.observe("A", moving=False, pos=700)
    assert tracker.remaining_s("A") == pytest.approx(2.0)
    assert tracker.fraction("A") == pytest.approx(0.0)

    tracker.forget()
    assert tracker.remaining_s("A") == pytest.approx(0.0)
    assert tracker.fraction("A") == pytest.approx(1.0)


def test_a_move_finished_between_polls_still_starts_the_pause():
    now = [0.0]
    tracker = RestTracker(2.0, lambda: now[0])

    tracker.observe("A", moving=False, pos=0)
    now[0] = 1.0
    tracker.observe("A", moving=False, pos=500)

    assert tracker.remaining_s("A") == pytest.approx(2.0)
    assert tracker.fraction("A") == pytest.approx(0.0)

    now[0] = 2.0
    assert tracker.remaining_s("A") == pytest.approx(1.0)
    assert tracker.fraction("A") == pytest.approx(0.5)

    now[0] = 3.0
    assert tracker.remaining_s("A") == pytest.approx(0.0)
    assert tracker.fraction("A") == pytest.approx(1.0)
