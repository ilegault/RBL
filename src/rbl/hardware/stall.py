"""
stall.py
Pure stall detection for slit-axis stop positions (ADR 0012).

WHY THIS EXISTS
---------------
A stepper stall loses hundreds to tens of thousands of counts in one event,
unlike normal single-digit slip per cycle.  Comparing consecutive stop
positions at the same switch catches a stall the moment it is visible, so
test runs and homing can warn or stop before driving the jaw further.

SCOPE
-----
Pure math on plain integers with no Qt and no Galil imports, so it can be
tested directly and shared by the homing routine, the edge-return and stroke
routines, and the GUI.  Reads STALL_THRESHOLD_COUNTS from
rbl/config/hardware_config.py at call time.
"""
from rbl.config import hardware_config as SC


def is_stall(previous_counts: int, current_counts: int) -> bool:
    """Return True when the stop position jumped by more than the stall threshold."""
    return abs(current_counts - previous_counts) > SC.STALL_THRESHOLD_COUNTS
