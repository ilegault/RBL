"""
stroke_test.py
Data model for the slit stroke test (ADR 0012 decision 7).

WHY THIS EXISTS
---------------
Edge-return tests start and end at the home switch, so a closed-loop round trip
can only measure the difference between out-slip and in-slip.  A stroke test
runs limit-to-limit at 1800 cps between the forward and reverse limits without
homing or redefining zero, recording both stop positions and stop codes each
cycle so each direction's slip can be separated against the thimble true stroke.

SCOPE
-----
Plain frozen dataclass with no Qt and no Galil imports.
"""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class StrokeReading:
    """One cycle of a stroke test: forward and reverse limit stops and stall flag."""

    forward_stop_counts: int
    forward_stop_code: int
    reverse_stop_counts: int | None
    reverse_stop_code: int | None
    stall: bool = field(default=False, compare=False)
    ended_at: datetime | None = field(default=None, compare=False)
