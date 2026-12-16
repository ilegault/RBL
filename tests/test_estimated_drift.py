"""Pure-math tests for slit calibration config and the estimated-drift accumulator."""
from dataclasses import FrozenInstanceError

import pytest

from rbl.config import slit_calibration
from rbl.config.slit_calibration import SlipRate, TrueStroke
from rbl.hardware.estimated_drift import DriftEstimate, EstimatedDrift, format_travel

_RATES_A = {
    ("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "2026-12-20", ("s.csv",)),
    ("A", 1800, "in"): SlipRate(-0.0005, 0.0001, 20, "2026-12-20", ("s.csv",)),
}


def test_estimated_drift_is_unknown_until_the_first_reset():
    d = EstimatedDrift("A", {})
    assert d.estimate() is None

    d.reset()
    assert d.estimate() == DriftEstimate(0.0, 0.0)

    d.invalidate()
    assert d.estimate() is None


def test_estimated_drift_sums_signed_counts_times_rate():
    d = EstimatedDrift("A", _RATES_A)
    d.reset()
    d.feed(10000, 1800)
    d.feed(-4000, 1800)

    est = d.estimate()
    assert est is not None
    assert est.counts == pytest.approx(12.0)
    assert est.spread_counts == pytest.approx(2.4)


def test_a_move_at_another_speed_or_without_a_rate_makes_it_unknown():
    d = EstimatedDrift("A", _RATES_A)
    d.reset()
    d.feed(500, 900)
    assert d.estimate() is None

    d.feed(1000, 1800)
    assert d.estimate() is None

    d.reset()
    assert d.estimate() == DriftEstimate(0.0, 0.0)

    b = EstimatedDrift("B", _RATES_A)
    b.reset()
    b.feed(100, 1800)
    assert b.estimate() is None


def test_travel_is_bucketed_and_formatted():
    d = EstimatedDrift("A", _RATES_A)
    d.reset()
    d.feed(10000, 1800)
    d.feed(-4000, 1800)
    d.feed(500, 900)

    assert format_travel(d.travel()) == "1800 out 10000; 1800 in 4000; 900 out 500"

    d.reset()
    assert format_travel(d.travel()) == ""


def test_slit_calibration_tables_start_empty():
    assert slit_calibration.TRUE_STROKES == {}
    assert slit_calibration.SLIP_RATES == {}

    rate = SlipRate(0.001, 0.0002, 20, "2026-12-20", ("s.csv",))
    with pytest.raises(FrozenInstanceError):
        rate.rate = 0.0  # type: ignore[misc]

    stroke = TrueStroke(
        mm=25.4,
        date="2026-12-20",
        reverse_readings_in=(0.100, 0.100, 0.100),
        forward_readings_in=(1.100, 1.100, 1.100),
    )
    with pytest.raises(FrozenInstanceError):
        stroke.mm = 0.0  # type: ignore[misc]


def test_zero_count_feed_does_nothing_and_invalidate_keeps_travel():
    d = EstimatedDrift("A", _RATES_A)
    d.reset()
    d.feed(0, 900)
    assert d.estimate() == DriftEstimate(0.0, 0.0)
    assert d.travel() == {}

    d.feed(1000, 1800)
    d.invalidate()
    assert d.estimate() is None
    assert d.travel() == {(1800, "out"): 1000}

    travel_copy = d.travel()
    travel_copy[(1800, "out")] = 999999
    assert d.travel() == {(1800, "out"): 1000}


def test_format_travel_sorts_by_speed_desc_then_out_before_in():
    travel = {
        (900, "in"): 300,
        (1800, "in"): 4000,
        (900, "out"): 500,
        (1800, "out"): 10000,
    }
    assert format_travel(travel) == "1800 out 10000; 1800 in 4000; 900 out 500; 900 in 300"
