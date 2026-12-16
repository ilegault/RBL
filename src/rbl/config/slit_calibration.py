"""
slit_calibration.py
Developer-maintained true strokes and directional slip rates for the slit jaws.

WHY THIS EXISTS
---------------
Steppers on these slits lose steps consistently by axis, speed and direction,
so the controller's commanded position drifts away from where the jaw really
sits.  Measuring that slip requires two offline bench inputs:
  1. True stroke between reverse and forward stops, read on each axis's
     micrometer thimble (three readings at each stop, ADR 0012 decision 5).
  2. Slip rates pasted from ``python -m rbl.hardware.slip_rate`` from
     stroke-test and edge-return CSVs (ADR 0012 decision 4).

Only the developer edits this file.  The application never recomputes or
overwrites a calibration entry on its own.  Both tables start empty on purpose:
until entries for an axis are pasted here, estimated drift reports unknown
rather than guessing.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class TrueStroke:
    """Measured true stroke of one slit axis from micrometer thimble readings.

    Thimble readings are stored in inches, as read on the drive micrometer.
    """

    mm: float
    date: str
    reverse_readings_in: tuple[float, float, float]
    forward_readings_in: tuple[float, float, float]


@dataclass(frozen=True)
class SlipRate:
    """Signed lost-step rate for one (axis, speed_cps, direction) combination.

    Positive ``rate`` means steps sent by the controller that the jaw did not
    move (counts lost per count commanded).
    """

    rate: float
    spread: float
    legs: int
    date: str
    sources: tuple[str, ...]


# Keyed by Galil axis letter ("A", "B", "C", "D"). Starts empty on purpose.
TRUE_STROKES: dict[str, TrueStroke] = {}

# Keyed by (axis, speed_cps, direction) where direction is "out" or "in".
# Starts empty on purpose.
SLIP_RATES: dict[tuple[str, int, str], SlipRate] = {}
