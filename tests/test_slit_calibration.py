"""Tests for developer-maintained slit calibration tables."""
from dataclasses import FrozenInstanceError

import pytest

from rbl.config import hardware_config as SC
from rbl.config.slit_calibration import SLIP_RATES, TRUE_STROKES, SlipRate


def test_true_strokes_hold_the_12_18_thimble_readings():
    assert set(TRUE_STROKES) == {"A", "B", "C", "D"}
    for axis in ("A", "B", "C", "D"):
        assert TRUE_STROKES[axis].date == "2026-12-18"

    expected_counts = {"A": 16201, "B": 16271, "C": 15700, "D": 16489}
    for axis, counts in expected_counts.items():
        assert round(TRUE_STROKES[axis].mm * SC.STEPS_PER_MM[axis]) == counts

    assert TRUE_STROKES["B"].forward_readings_in == (0.0044, 0.0044, 0.0146)
    assert SLIP_RATES == {}

    with pytest.raises(FrozenInstanceError):
        TRUE_STROKES["A"].mm = 0.0  # type: ignore[misc]

    rate = SlipRate(0.001, 0.0002, 20, "2026-12-20", ("s.csv",))
    with pytest.raises(FrozenInstanceError):
        rate.rate = 0.0  # type: ignore[misc]
