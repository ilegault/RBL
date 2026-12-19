"""
leg_budget.py
Per-axis leg budget for slit stroke tests and full-stroke HM homing.

WHY THIS EXISTS
---------------
ADR 0013 limits how far a stroke-test leg or an `HM` from an unknown start may
command before stopping as a stall: each axis's true stroke plus
`LEG_BUDGET_MARGIN_COUNTS` (1000 counts), falling back to
`FULL_STROKE_LEG_BUDGET_COUNTS` (18,000) when `slit_calibration.TRUE_STROKES`
has no entry for that axis.

The lookup reads `slit_calibration.TRUE_STROKES` through the module attribute
at call time (not via an imported dict binding) so tests can monkeypatch
`slit_calibration.TRUE_STROKES` cleanly, and keeps this module pure Python with
no Qt dependency.
"""
from rbl.config import hardware_config as SC
from rbl.config import slit_calibration


def leg_budget_counts(axis_letter: str) -> int:
    """Return the leg budget in counts for `axis_letter` (ADR 0013 decision 4)."""
    stroke = slit_calibration.TRUE_STROKES.get(axis_letter)
    if stroke is None:
        return SC.FULL_STROKE_LEG_BUDGET_COUNTS
    return round(stroke.mm * SC.STEPS_PER_MM[axis_letter]) + SC.LEG_BUDGET_MARGIN_COUNTS
