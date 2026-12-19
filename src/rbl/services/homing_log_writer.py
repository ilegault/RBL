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

The last three columns, `rest_pause_s`, `limit_decel_counts_per_sec2`, and
`limit_coast_counts`, record the regime each home ran under (ADR 0013). Because
the log is one continuous file across weeks, a file started before those
columns existed has a shorter header; the first append after the upgrade rewrites
it once with the new header and pads every existing row with empty cells, never
dropping or reordering a row, so old homes read as "regime not recorded" rather
than misaligned columns.
"""
import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rbl.config import hardware_config as SC
from rbl.config import paths
from rbl.hardware.limit_stop import limit_coast_counts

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
    "rest_pause_s",
    "limit_decel_counts_per_sec2",
    "limit_coast_counts",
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
    _upgrade_old_header(path)
    write_header = not path.exists() or path.stat().st_size == 0
    coast = limit_coast_counts(
        SC.HOMING_SPEED_COUNTS_PER_SEC,
        SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2,
    )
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
            SC.REST_PAUSE_S,
            SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2,
            f"{coast:.1f}",
        ])
    return path


def _upgrade_old_header(path: Path) -> None:
    """Rewrite a log whose header is a strict prefix of HOMING_LOG_COLUMNS.

    Every existing row is kept in order and padded with "" for the columns it
    predates. A header that is not a prefix is left alone: that file is not one
    this module wrote, and guessing at it could lose data.
    """
    if not path.exists() or path.stat().st_size == 0:
        return
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        return
    header = rows[0]
    if header == HOMING_LOG_COLUMNS or header != HOMING_LOG_COLUMNS[: len(header)]:
        return
    width = len(HOMING_LOG_COLUMNS)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HOMING_LOG_COLUMNS)
        for r in rows[1:]:
            w.writerow(r + [""] * (width - len(r)))
