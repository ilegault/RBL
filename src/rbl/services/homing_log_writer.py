"""
homing_log_writer.py
Append-only CSV log of every finished slit home across weeks of use.

WHY THIS EXISTS
---------------
Edge-return tests write one CSV per test run; real homing runs happen once per
axis across sessions, and weeks of home drift only become plottable when every
finished home lands in one continuous file. This module only appends one row
per home to `homing_log.csv` (never overwrites or rotates), writing the header
only when the file is new or empty. The directory is read from
`rbl.config.paths` at call time so tests can redirect it, and there are no Qt
imports so pure writers and tests stay independent of the GUI.
"""
import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rbl.config import paths

HOMING_LOG_FILENAME = "homing_log.csv"

HOMING_LOG_COLUMNS = [
    "time",
    "axis",
    "stop_code",
    "home_drift_counts",
    "estimated_drift_counts",
    "estimated_drift_spread_counts",
    "travel_since_zero",
    "warning",
]


@dataclass(frozen=True)
class HomingLogRow:
    """One finished home's record for `homing_log.csv` (ADR 0012)."""

    time: datetime
    axis: str
    stop_code: int | None
    home_drift_counts: int | None
    estimated_drift_counts: int | None = None
    estimated_drift_spread_counts: int | None = None
    travel_since_zero: str = ""
    warning: str = ""


def append_homing_log_row(row: HomingLogRow, directory: Path | None = None) -> Path:
    """Append one row to `<directory or paths.HOMING_DIR>/homing_log.csv`."""
    target_dir = Path(paths.HOMING_DIR if directory is None else directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / HOMING_LOG_FILENAME
    write_header = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(HOMING_LOG_COLUMNS)
        w.writerow([
            row.time.isoformat(timespec="seconds"),
            row.axis,
            "" if row.stop_code is None else row.stop_code,
            "" if row.home_drift_counts is None else row.home_drift_counts,
            "" if row.estimated_drift_counts is None else row.estimated_drift_counts,
            (
                ""
                if row.estimated_drift_spread_counts is None
                else row.estimated_drift_spread_counts
            ),
            row.travel_since_zero,
            row.warning,
        ])
    return path
