"""
limit_stop.py
Pure kinematics for a slit axis braking on a limit switch (ADR 0013 decision 3).

WHY THIS EXISTS
---------------
When a limit switch stops a slit axis, the Galil decelerates at `SD`
(`LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2`, 256,000 counts/s^2) rather than `DC`.
From speed `v`, the axis coasts `v^2 / (2 * SD)` counts past the point where
the switch tripped (~6.3 counts at 1800 cps, ~1.6 counts at 900 cps).

ADR 0013 treats that coast as a fixed offset in the uncertainty rather than
scatter. Recording it on every homing-log row lets the developer subtract it
without re-deriving it. Pure math, no Qt, no hardware I/O.
"""


def limit_coast_counts(speed_cps: float, decel_counts_per_sec2: float) -> float:
    """Counts an axis coasts past a limit-switch trip at deceleration `SD`."""
    if decel_counts_per_sec2 <= 0:
        raise ValueError(
            f"decel_counts_per_sec2 must be positive, got {decel_counts_per_sec2}"
        )
    return speed_cps ** 2 / (2 * decel_counts_per_sec2)
