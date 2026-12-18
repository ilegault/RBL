"""CSV writer for the stroke test: one row per cycle with forward/reverse stops."""
import csv
from datetime import datetime

from rbl.config import paths
from rbl.hardware.stroke_test import StrokeReading
from rbl.services.stroke_test_writer import STROKE_CSV_COLUMNS, write_stroke_test_csv


def test_stroke_csv_columns_and_cells(tmp_path):
    assert STROKE_CSV_COLUMNS == [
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
    readings = [
        StrokeReading(
            15063, 2, -73, 3, ended_at=datetime(2026, 12, 16, 11, 0, 5)
        ),
        StrokeReading(
            20063, 2, None, None, stall=True, ended_at=datetime(2026, 12, 16, 11, 0, 20)
        ),
    ]
    path = write_stroke_test_csv(
        "C",
        readings,
        directory=tmp_path,
        now=datetime(2026, 12, 16, 11, 0, 25),
        paired_axis="A",
        run_end_reason="x",
    )
    assert path.name == "stroke_test_C_20261216_110025.csv"

    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 2
    assert list(rows[0].keys()) == STROKE_CSV_COLUMNS

    assert rows[0] == {
        "axis": "C",
        "slit": "Y+",
        "speed_cps": "1800",
        "cycle": "1",
        "forward_stop_counts": "15063",
        "forward_stop_code": "2",
        "reverse_stop_counts": "-73",
        "reverse_stop_code": "3",
        "stall": "0",
        "paired_axis": "A",
        "cycle_end_time": "2026-12-16T11:00:05",
        "run_end_reason": "x",
        "rest_pause_s": "2.0",
        "limit_decel_counts_per_sec2": "256000",
    }
    assert rows[1] == {
        "axis": "C",
        "slit": "Y+",
        "speed_cps": "1800",
        "cycle": "2",
        "forward_stop_counts": "20063",
        "forward_stop_code": "2",
        "reverse_stop_counts": "",
        "reverse_stop_code": "",
        "stall": "1",
        "paired_axis": "A",
        "cycle_end_time": "2026-12-16T11:00:20",
        "run_end_reason": "x",
        "rest_pause_s": "2.0",
        "limit_decel_counts_per_sec2": "256000",
    }


def test_stroke_csv_uses_paths_homing_dir_at_call_time(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "HOMING_DIR", tmp_path)
    path = write_stroke_test_csv(
        "A",
        [StrokeReading(1000, 2, -50, 3)],
        now=datetime(2026, 12, 16, 12, 0, 0),
    )
    assert path.parent == tmp_path
    assert path.name == "stroke_test_A_20261216_120000.csv"


def test_stroke_csv_records_the_rest_pause_and_sd(tmp_path):
    path = write_stroke_test_csv(
        "D",
        [StrokeReading(16638, 2, -70, 3), StrokeReading(16640, 2, -71, 3)],
        directory=tmp_path,
        now=datetime(2026, 12, 18, 16, 0, 0),
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0][-2:] == ["rest_pause_s", "limit_decel_counts_per_sec2"]
    assert len(rows) == 3
    for row in rows[1:]:
        assert row[-2:] == ["2.0", "256000"]
