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
overwrites a calibration entry on its own.  ``TRUE_STROKES`` holds the
2026-12-18 thimble measurements; ``SLIP_RATES`` still starts empty on purpose:
until slip-rate entries for an axis are pasted here, estimated drift reports
unknown rather than guessing.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class TrueStroke:
    """Measured true stroke of one slit axis from micrometer thimble readings.

    Each reading is the dial position within a turn, in inches
    (division * 0.001), as read at that stop.  Whole turns were read from the
    sleeve, which is marked in mm.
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


# Keyed by Galil axis letter ("A", "B", "C", "D").
TRUE_STROKES: dict[str, TrueStroke] = {
    # 16201 counts (25.71909 mm * 629.92126)
    # 122 counts short of its count stroke (16323): slip on the approach
    "A": TrueStroke(
        mm=25.71909,
        date="2026-12-18",
        reverse_readings_in=(0.0146, 0.0143, 0.0142),
        forward_readings_in=(0.0019, 0.0018, 0.0017),
    ),
    # 16271 counts (25.83021 mm * 629.92126)
    # third forward reading (0.0146) is a probable misreading; B's stroke uses the other two
    "B": TrueStroke(
        mm=25.83021,
        date="2026-12-18",
        reverse_readings_in=(0.0126, 0.0125, 0.0122),
        forward_readings_in=(0.0044, 0.0044, 0.0146),
    ),
    # 15700 counts (24.92375 mm * 629.92126)
    "C": TrueStroke(
        mm=24.92375,
        date="2026-12-18",
        reverse_readings_in=(0.0045, 0.0045, 0.0042),
        forward_readings_in=(0.0232, 0.0231, 0.0231),
    ),
    # 16489 counts (26.17629 mm * 629.92126)
    "D": TrueStroke(
        mm=26.17629,
        date="2026-12-18",
        reverse_readings_in=(0.0070, 0.0069, 0.0069),
        forward_readings_in=(0.0012, 0.0014, 0.0016),
    ),
}

# Keyed by (axis, speed_cps, direction) where direction is "out" or "in".
# Starts empty on purpose.
SLIP_RATES: dict[tuple[str, int, str], SlipRate] = {}
