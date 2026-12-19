"""
stroke_test_writer.py
CSV for one stroke test (limit-to-limit slip measurement) on one axis.

WHY THIS EXISTS
---------------
Each stroke cycle records where the forward limit and reverse limit stopped the
jaw at 1800 cps without redefining zero.  Ticket 200's slip-rate analysis reads
these columns by exact name to separate out-slip from in-slip against the
thimble true stroke, excluding any cycle marked as a stall.  Like
edge_return_writer.py, the file is written once, flushed and closed before its
path is returned, and `paths.HOMING_DIR` is read at call time so tests can
redirect it.

The last two columns, `rest_pause_s` and `limit_decel_counts_per_sec2`, record
the regime the run ran under (ADR 0013): the rest pause before each leg and the
limit-switch deceleration `SD` that ends it. Slip rates from before and after
ADR 0013 are not the same experiment, and these columns keep them apart.
"""
import csv
from datetime import datetime
from pathlib import Path

from rbl.config import hardware_config as SC
from rbl.config import paths
from rbl.hardware.stroke_test import StrokeReading

STROKE_CSV_COLUMNS = [
    "axis",
    "slit",
    "speed_cps",
    "cycle",
    "forward_stop_counts",
    "forward_stop_code",
    "reverse_stop_counts",
    "reverse_stop_code",
    "stall",
    "paired_axis",
    "cycle_end_time",
    "run_end_reason",
    "rest_pause_s",
    "limit_decel_counts_per_sec2",
]


def write_stroke_test_csv(
    axis_letter: str,
    readings: list[StrokeReading],
    directory: Path | None = None,
    now: datetime | None = None,
    *,
    speed_cps: int = SC.STROKE_TEST_SPEED_COUNTS_PER_SEC,
    paired_axis: str = "",
    run_end_reason: str = "",
) -> Path:
    """Write one row per stroke cycle and return the written CSV path."""
    directory = Path(paths.HOMING_DIR if directory is None else directory)
    now = now or datetime.now()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"stroke_test_{axis_letter}_{now:%Y%m%d_%H%M%S}.csv"
    slit = SC.AXIS_NAMES[axis_letter]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(STROKE_CSV_COLUMNS)
        for i, reading in enumerate(readings):
            ended_at = (
                ""
                if reading.ended_at is None
                else reading.ended_at.isoformat(timespec="seconds")
            )
            w.writerow([
                axis_letter,
                slit,
                speed_cps,
                i + 1,
                reading.forward_stop_counts,
                reading.forward_stop_code,
                "" if reading.reverse_stop_counts is None else reading.reverse_stop_counts,
                "" if reading.reverse_stop_code is None else reading.reverse_stop_code,
                "1" if reading.stall else "0",
                paired_axis,
                ended_at,
                run_end_reason,
                SC.REST_PAUSE_S,
                SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2,
            ])
    return path
