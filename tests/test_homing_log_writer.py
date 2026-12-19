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
        "rest_pause_s",
        "limit_decel_counts_per_sec2",
        "limit_coast_counts",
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
    assert rows[1] == [
        "2026-12-16T09:30:05", "B", "3", "", "", "", "", "x", "2.0", "256000", "1.6",
    ]


def test_homing_log_rows_record_the_rest_pause_and_sd(tmp_path):
    path = append_homing_log_row(
        HomingLogRow(time=datetime(2026, 12, 18, 16, 0, 0), axis="A",
                     stop_code=10, home_drift_counts=3),
        directory=tmp_path,
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0][-3:] == [
        "rest_pause_s",
        "limit_decel_counts_per_sec2",
        "limit_coast_counts",
    ]
    assert rows[1][-3:] == ["2.0", "256000", "1.6"]


def test_homing_log_rows_record_the_limit_coast(tmp_path):
    path = append_homing_log_row(
        HomingLogRow(
            time=datetime(2026, 12, 19, 10, 0, 0),
            axis="A",
            stop_code=3,
            home_drift_counts=1,
        ),
        directory=tmp_path,
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0][-3:] == [
        "rest_pause_s",
        "limit_decel_counts_per_sec2",
        "limit_coast_counts",
    ]
    assert rows[1][-3:] == ["2.0", "256000", "1.6"]


def test_an_old_header_is_upgraded_in_place_and_old_rows_kept(tmp_path):
    old_header = HOMING_LOG_COLUMNS[:8]
    assert old_header[-1] == "warning"
    path = tmp_path / HOMING_LOG_FILENAME
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(old_header)
        w.writerow(["2026-12-17T09:00:00", "C", "3", "-4", "", "", "", "old"])

    append_homing_log_row(
        HomingLogRow(time=datetime(2026, 12, 18, 16, 0, 0), axis="B",
                     stop_code=10, home_drift_counts=2, warning="new"),
        directory=tmp_path,
    )

    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f))
    assert header == HOMING_LOG_COLUMNS
    assert len(rows) == 2
    assert rows[0]["axis"] == "C"
    assert rows[0]["home_drift_counts"] == "-4"
    assert rows[0]["warning"] == "old"
    assert rows[0]["rest_pause_s"] == ""
    assert rows[0]["limit_decel_counts_per_sec2"] == ""
    assert rows[0]["limit_coast_counts"] == ""
    assert rows[1]["axis"] == "B"
    assert rows[1]["warning"] == "new"
    assert rows[1]["rest_pause_s"] == "2.0"
    assert rows[1]["limit_decel_counts_per_sec2"] == "256000"
    assert rows[1]["limit_coast_counts"] == "1.6"


def test_an_old_header_gains_the_coast_column_with_empty_cells(tmp_path):
    old_header = HOMING_LOG_COLUMNS[:10]
    assert old_header[-1] == "limit_decel_counts_per_sec2"
    path = tmp_path / HOMING_LOG_FILENAME
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(old_header)
        w.writerow([
            "2026-12-18T16:00:00",
            "C",
            "3",
            "-4",
            "",
            "",
            "",
            "old",
            "2.0",
            "256000",
        ])

    append_homing_log_row(
        HomingLogRow(
            time=datetime(2026, 12, 19, 10, 0, 0),
            axis="B",
            stop_code=10,
            home_drift_counts=2,
            warning="new",
        ),
        directory=tmp_path,
    )

    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f))
    assert header == HOMING_LOG_COLUMNS
    assert len(rows) == 2
    assert rows[0]["limit_coast_counts"] == ""
    assert rows[0]["limit_decel_counts_per_sec2"] == "256000"
    assert rows[1]["limit_coast_counts"] == "1.6"
