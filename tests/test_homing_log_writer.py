"""Append-only CSV writer for the homing log: one row per finished home."""
import csv
from datetime import datetime

from rbl.services.homing_log_writer import (
    HOMING_LOG_COLUMNS,
    HOMING_LOG_FILENAME,
    HomingLogRow,
    append_homing_log_row,
)


def test_homing_log_appends_rows_across_calls(tmp_path):
    first = HomingLogRow(
        time=datetime(2026, 12, 16, 9, 0, 0),
        axis="A",
        stop_code=3,
        home_drift_counts=-5,
        warning="",
    )
    second = HomingLogRow(
        time=datetime(2026, 12, 16, 9, 15, 0),
        axis="C",
        stop_code=10,
        home_drift_counts=12,
        warning="C: home switch tripped but reverse limit clear",
    )

    p1 = append_homing_log_row(first, directory=tmp_path)
    p2 = append_homing_log_row(second, directory=tmp_path)

    expected_path = tmp_path / HOMING_LOG_FILENAME
    assert HOMING_LOG_FILENAME == "homing_log.csv"
    assert p1 == expected_path
    assert p2 == expected_path

    with open(expected_path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))

    assert len(rows) == 3
    assert rows[0] == HOMING_LOG_COLUMNS
    assert rows[0] == [
        "time",
        "axis",
        "stop_code",
        "home_drift_counts",
        "estimated_drift_counts",
        "estimated_drift_spread_counts",
        "travel_since_zero",
        "warning",
    ]
    assert rows[1][1] == "A"
    assert rows[1][3] == "-5"
    assert rows[2][1] == "C"
    assert rows[2][3] == "12"


def test_homing_log_row_cells(tmp_path):
    row = HomingLogRow(
        time=datetime(2026, 12, 16, 9, 30, 5),
        axis="B",
        stop_code=3,
        home_drift_counts=None,
        warning="x",
    )

    path = append_homing_log_row(row, directory=tmp_path)

    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))

    assert len(rows) == 2
    assert rows[0] == HOMING_LOG_COLUMNS
    assert rows[1] == ["2026-12-16T09:30:05", "B", "3", "", "", "", "", "x"]
