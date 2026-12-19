"""
edge_return_writer.py
CSV for one edge-return test (homing repeatability) on one axis.

WHY THIS EXISTS
---------------
The test's console summary is the quick answer; the CSV is the record the
operator keeps when deciding whether a slit is losing steps or its home switch
is merely jittery.  It holds every reading, with the delta from that speed's
first reading, so the three pass speeds can be compared afterwards.  The file
is written once, at the end of the run, and is flushed and closed before the
path is returned, so a caller can open it immediately.  The directory is read
from rbl.config.paths at call time so tests can redirect it.

The last two columns, `rest_pause_s` and `limit_decel_counts_per_sec2`, record
the regime the run ran under (ADR 0013): the rest pause before every motion
command and the limit-switch deceleration `SD`. Runs from before ADR 0013 have
no such columns, so the two regimes stay separable.
"""
import csv
from datetime import datetime
from pathlib import Path

from rbl.config import hardware_config as SC
from rbl.config import paths
from rbl.hardware.edge_return import EdgeReturnReading

CSV_COLUMNS = [
    "axis",
    "slit",
    "pass_speed_cps",
    "cycle",
    "stop_counts",
    "stop_delta_from_first_counts",
    "stop_code",
    "edge_counts",
    "edge_delta_from_first_counts",
    "edge_lo_counts",
    "edge_hi_counts",
    "out_speed_cps",
    "out_counts",
    "creep_mode",
    "paired_axis",
    "cycle_end_time",
    "run_end_reason",
    "rest_pause_s",
    "limit_decel_counts_per_sec2",
]


def write_edge_return_csv(
    axis_letter: str,
    runs: list[tuple[int, list[EdgeReturnReading]]],
    directory: Path | None = None,
    now: datetime | None = None,
    *,
    out_speed_cps: int | None = None,
    out_counts: int | None = None,
    creep_mode: str = "sweep",
    paired_axis: str = "",
    run_end_reason: str = "",
) -> Path:
    """Write one row per reading; `runs` is [(pass_speed_cps, [EdgeReturnReading, ...]), ...]."""
    directory = Path(paths.HOMING_DIR if directory is None else directory)
    now = now or datetime.now()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"edge_return_{axis_letter}_{now:%Y%m%d_%H%M%S}.csv"
    slit = SC.AXIS_NAMES[axis_letter]
    out_speed_cell = "" if out_speed_cps is None else out_speed_cps
    out_counts_cell = "" if out_counts is None else out_counts
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for speed, readings in runs:
            if not readings:
                continue
            first = readings[0]
            for i, reading in enumerate(readings):
                ended_at = (
                    ""
                    if reading.ended_at is None
                    else reading.ended_at.isoformat(timespec="seconds")
                )
                if reading.stall:
                    edge_cells: list[int | str] = ["", "", "", ""]
                else:
                    edge_cells = [
                        reading.edge_counts,
                        reading.edge_counts - first.edge_counts,
                        "" if reading.edge_lo_counts is None else reading.edge_lo_counts,
                        "" if reading.edge_hi_counts is None else reading.edge_hi_counts,
                    ]
                w.writerow([
                    axis_letter,
                    slit,
                    speed,
                    i + 1,
                    reading.stop_counts,
                    reading.stop_counts - first.stop_counts,
                    "" if reading.stop_code is None else reading.stop_code,
                    *edge_cells,
                    out_speed_cell,
                    out_counts_cell,
                    creep_mode,
                    paired_axis,
                    ended_at,
                    run_end_reason,
                    SC.REST_PAUSE_S,
                    SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2,
                ])
    return path
