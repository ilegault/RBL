"""Tests for limit-stop coast math (ADR 0013 decision 3)."""
import pytest

from rbl.hardware.limit_stop import limit_coast_counts


def test_limit_coast_is_v_squared_over_twice_sd():
    assert limit_coast_counts(1800, 256000) == 6.328125
    assert limit_coast_counts(900, 256000) == 1.58203125
    with pytest.raises(ValueError):
        limit_coast_counts(900, 0)
    with pytest.raises(ValueError):
        limit_coast_counts(900, -100)
