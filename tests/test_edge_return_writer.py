"""CSV writer for the edge-return test: one row per reading, deltas per speed."""
import csv
from datetime import datetime

from rbl.hardware.edge_return import EdgeReturnReading
from rbl.services.edge_return_writer import CSV_COLUMNS, write_edge_return_csv


def test_edge_return_csv_rows(tmp_path):
    path = write_edge_return_csv(
        "C",
        [
            (225, [EdgeReturnReading(95, 100), EdgeReturnReading(97, 102)]),
            (58, [EdgeReturnReading(96, 101)]),
        ],
        directory=tmp_path,
        now=datetime(2026, 11, 17, 9, 5, 7),
    )
    assert path.name == "edge_return_C_20261117_090507.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == (
        "axis,slit,pass_speed_cps,cycle,stop_counts,"
        "stop_delta_from_first_counts,stop_code,edge_counts,edge_delta_from_first_counts,"
        "edge_lo_counts,edge_hi_counts,out_speed_cps,out_counts,"
        "creep_mode,paired_axis,cycle_end_time,run_end_reason,"
        "rest_pause_s,limit_decel_counts_per_sec2"
    )
    assert lines[1:] == [
        "C,Y+,225,1,95,0,,100,0,,,,,sweep,,,,2.0,256000",
        "C,Y+,225,2,97,2,,102,2,,,,,sweep,,,,2.0,256000",
        "C,Y+,58,1,96,0,,101,0,,,,,sweep,,,,2.0,256000",
    ]


def test_edge_return_csv_has_stop_and_edge_columns(tmp_path):
    run_600 = [
        EdgeReturnReading(-9, 6),
        EdgeReturnReading(-17, -2),
        EdgeReturnReading(-16, 0),
    ]
    run_900 = [
        EdgeReturnReading(-12, 5),
        EdgeReturnReading(-12, 6),
        EdgeReturnReading(-11, 5),
    ]
    path = write_edge_return_csv(
        "A",
        [(600, run_600), (900, run_900)],
        directory=tmp_path,
        now=datetime(2026, 11, 23, 12, 0, 0),
    )
    lines = path.read_text(encoding="utf-8").splitlines()
    expected_cols = [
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
    assert CSV_COLUMNS == expected_cols
    assert lines[0].split(",") == expected_cols
    assert lines[1:] == [
        "A,X+,600,1,-9,0,,6,0,,,,,sweep,,,,2.0,256000",
        "A,X+,600,2,-17,-8,,-2,-8,,,,,sweep,,,,2.0,256000",
        "A,X+,600,3,-16,-7,,0,-6,,,,,sweep,,,,2.0,256000",
        "A,X+,900,1,-12,0,,5,0,,,,,sweep,,,,2.0,256000",
        "A,X+,900,2,-12,0,,6,1,,,,,sweep,,,,2.0,256000",
        "A,X+,900,3,-11,1,,5,0,,,,,sweep,,,,2.0,256000",
    ]


def test_edge_return_csv_writes_the_stop_code(tmp_path):
    path = write_edge_return_csv(
        "D",
        [(900, [EdgeReturnReading(-12, 5, stop_code=10), EdgeReturnReading(-12, 5)])],
        directory=tmp_path,
        now=datetime(2026, 12, 16, 10, 0, 0),
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[0]["stop_code"] == "10"
    assert rows[1]["stop_code"] == ""


def test_edge_return_csv_records_how_the_run_was_taken(tmp_path):
    r1 = EdgeReturnReading(
        -3,
        6,
        edge_lo_counts=5,
        edge_hi_counts=6,
        ended_at=datetime(2026, 12, 4, 9, 0, 0),
    )
    r2 = EdgeReturnReading(
        -4,
        7,
        edge_lo_counts=6,
        edge_hi_counts=7,
        ended_at=datetime(2026, 12, 4, 9, 0, 35),
    )
    path = write_edge_return_csv(
        "D",
        [(58, [r1, r2])],
        directory=tmp_path,
        now=datetime(2026, 12, 4, 9, 1, 0),
        out_speed_cps=1800,
        out_counts=2000,
        creep_mode="step",
        paired_axis="",
        run_end_reason="completed",
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0] == [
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
    assert rows[1][9:] == ["5", "6", "1800", "2000", "step", "", "2026-12-04T09:00:00", "completed",
                            "2.0", "256000"]
    assert rows[2][9:] == ["6", "7", "1800", "2000", "step", "", "2026-12-04T09:00:35", "completed",
                            "2.0", "256000"]


def test_edge_return_csv_blanks_the_edge_cells_of_a_stall_row(tmp_path):
    path = write_edge_return_csv(
        "A",
        [(900, [EdgeReturnReading(-12, 6), EdgeReturnReading(-5012, -5012, stall=True)])],
        directory=tmp_path,
        now=datetime(2026, 12, 16, 12, 0, 0),
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[0]["edge_counts"] == "6"
    assert rows[1]["stop_counts"] == "-5012"
    assert rows[1]["stop_delta_from_first_counts"] == "-5000"
    assert rows[1]["edge_counts"] == ""
    assert rows[1]["edge_delta_from_first_counts"] == ""
    assert rows[1]["edge_lo_counts"] == ""
    assert rows[1]["edge_hi_counts"] == ""


def test_edge_return_csv_records_the_rest_pause_and_sd(tmp_path):
    path = write_edge_return_csv(
        "B",
        [(900, [EdgeReturnReading(-12, 5), EdgeReturnReading(-11, 6)])],
        directory=tmp_path,
        now=datetime(2026, 12, 18, 16, 0, 0),
    )
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0][-2:] == ["rest_pause_s", "limit_decel_counts_per_sec2"]
    assert len(rows) == 3
    for row in rows[1:]:
        assert row[-2:] == ["2.0", "256000"]
