"""Pure-math tests for stall detection (ticket 187). No fakes needed."""
from rbl.config import hardware_config as SC
from rbl.hardware.stall import is_stall


def test_a_jump_over_the_threshold_is_a_stall():
    assert is_stall(0, 1001) is True
    assert is_stall(5000, 3999) is True
    assert is_stall(-12, -1013) is True


def test_a_jump_at_or_under_the_threshold_is_not_a_stall():
    assert is_stall(0, 1000) is False
    assert is_stall(0, -1000) is False
    assert is_stall(-12, -20) is False
    assert is_stall(7, 7) is False


def test_stall_threshold_is_1000_counts_and_read_at_call_time(monkeypatch):
    assert SC.STALL_THRESHOLD_COUNTS == 1000
    monkeypatch.setattr(SC, "STALL_THRESHOLD_COUNTS", 10)
    assert is_stall(0, 11) is True
    assert is_stall(0, 10) is False
