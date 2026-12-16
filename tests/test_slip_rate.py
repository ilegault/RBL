"""Pure-math and CLI tests for offline slit slip-rate analysis."""
import csv
from datetime import date
from math import sqrt
from pathlib import Path

import pytest

from rbl.config import hardware_config as SC
from rbl.config.slit_calibration import SlipRate, TrueStroke
from rbl.hardware.slip_rate import (
    edge_return_in_rates_900,
    format_entry,
    main,
    rate_entry,
    stroke_leg_rates,
)
from rbl.services.edge_return_writer import CSV_COLUMNS as EDGE_CSV_COLUMNS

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
]


def _stroke_row(
    cycle: int,
    forward: int | str,
    reverse: int | str,
    stall: int,
    axis: str = "A",
) -> dict[str, str]:
    return {
        "axis": axis,
        "slit": SC.AXIS_NAMES[axis],
        "speed_cps": "1800",
        "cycle": str(cycle),
        "forward_stop_counts": str(forward),
        "forward_stop_code": "2",
        "reverse_stop_counts": str(reverse),
        "reverse_stop_code": "3",
        "stall": str(stall),
        "paired_axis": "",
        "cycle_end_time": "2026-12-20T12:00:00",
        "run_end_reason": "completed" if stall == 0 else "stall",
    }


def _edge_row(
    cycle: int,
    stop: int,
    edge: int | str,
    *,
    pass_speed: int = 900,
    out_speed: int = 1800,
    out_counts: int = 2000,
    axis: str = "A",
) -> dict[str, str]:
    return {
        "axis": axis,
        "slit": SC.AXIS_NAMES[axis],
        "pass_speed_cps": str(pass_speed),
        "cycle": str(cycle),
        "stop_counts": str(stop),
        "stop_delta_from_first_counts": "0",
        "stop_code": "3",
        "edge_counts": str(edge),
        "edge_delta_from_first_counts": "0",
        "edge_lo_counts": "" if edge == "" else str(int(edge) - 1),
        "edge_hi_counts": "" if edge == "" else str(edge),
        "out_speed_cps": str(out_speed),
        "out_counts": str(out_counts),
        "creep_mode": "step",
        "paired_axis": "",
        "cycle_end_time": "2026-12-20T12:00:00",
        "run_end_reason": "completed",
    }


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_stroke_legs_give_signed_rates_and_skip_stalls():
    rows = [
        _stroke_row(1, 12600, 0, 0),
        _stroke_row(2, 12613, 1, 0),
        _stroke_row(3, 12614, 2, 0),
        _stroke_row(4, 17614, "", 1),
    ]
    out_rates, in_rates = stroke_leg_rates(rows, 12600.0)

    assert out_rates == pytest.approx([13 / 12600, 13 / 12600])
    assert in_rates == pytest.approx([0.0, 12 / 12600, 12 / 12600])

    entry = rate_entry(in_rates, "2026-12-20", ("stroke.csv",))
    assert entry is not None
    assert entry.rate == pytest.approx(8 / 12600)
    assert entry.spread == pytest.approx((12 / 12600) / sqrt(3))
    assert entry.legs == 3


def test_edge_return_in_rate_at_900():
    base_rows = [
        _edge_row(1, -12, 6),
        _edge_row(2, -15, 4),
        _edge_row(3, -17, 3),
    ]
    rates = edge_return_in_rates_900(base_rows, 0.001)
    assert rates == pytest.approx([5 / 2021, 4 / 2021])

    with_stall_and_600 = [
        *base_rows,
        _edge_row(4, -5017, 2),
        _edge_row(1, -10, 5, pass_speed=600),
        _edge_row(2, -20, 4, pass_speed=600),
    ]
    assert edge_return_in_rates_900(with_stall_and_600, 0.001) == pytest.approx(
        [5 / 2021, 4 / 2021]
    )


def test_rate_entry_needs_two_legs():
    assert rate_entry([0.001], "2026-12-20", ("a.csv",)) is None
    assert rate_entry([], "2026-12-20", ("a.csv",)) is None

    formatted = format_entry(
        ("A", 1800, "out"),
        SlipRate(0.0010317460317, 0.0, 2, "2026-12-20", ("s.csv",)),
    )
    expected = (
        '    ("A", 1800, "out"): SlipRate(rate=0.0010317460, '
        'spread=0.0000000000, legs=2, date="2026-12-20", sources=(\'s.csv\',)),'
    )
    assert formatted == expected


def test_main_prints_config_entries_for_real_csv_files(tmp_path, capsys):
    stroke_rows = [
        _stroke_row(1, 12600, 0, 0),
        _stroke_row(2, 12613, 1, 0),
        _stroke_row(3, 12614, 2, 0),
        _stroke_row(4, 17614, "", 1),
    ]
    edge_rows = [
        _edge_row(1, -12, 6),
        _edge_row(2, -15, 4),
        _edge_row(3, -17, 3),
        _edge_row(4, -5017, 2),
        _edge_row(1, -10, 5, pass_speed=600),
        _edge_row(2, -20, 4, pass_speed=600),
    ]

    stroke_path = _write_csv(
        tmp_path / "stroke_test_A_x.csv", STROKE_CSV_COLUMNS, stroke_rows
    )
    edge_path = _write_csv(
        tmp_path / "edge_return_A_y.csv", EDGE_CSV_COLUMNS, edge_rows
    )
    other_path = _write_csv(
        tmp_path / "unrelated.csv",
        ["col_a", "col_b"],
        [{"col_a": "1", "col_b": "2"}],
    )

    rc = main(
        [str(stroke_path), str(edge_path), str(other_path)],
        true_strokes={
            "A": TrueStroke(
                12600 / SC.STEPS_PER_MM["A"],
                "2026-12-20",
                (0.0, 0.0, 0.0),
                (0.0, 0.0, 0.0),
            )
        },
        slip_rates={},
        today=date(2026, 12, 20),
    )
    assert rc == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4
    assert lines[0] == "# skipped unrelated.csv: not a stroke-test or edge-return CSV"
    assert lines[1].startswith('    ("A", 1800, "out"): SlipRate(')
    assert "sources=('stroke_test_A_x.csv',)" in lines[1]
    assert lines[2].startswith('    ("A", 1800, "in"): SlipRate(')
    assert "sources=('stroke_test_A_x.csv',)" in lines[2]

    expected_900_entry = rate_entry(
        edge_return_in_rates_900(edge_rows, 13 / 12600),
        "2026-12-20",
        ("edge_return_A_y.csv",),
    )
    assert expected_900_entry is not None
    assert lines[3] == format_entry(("A", 900, "in"), expected_900_entry)


def test_main_says_why_a_rate_is_missing(tmp_path, capsys):
    stroke_rows = [
        _stroke_row(1, 12600, 0, 0),
        _stroke_row(2, 12613, 1, 0),
        _stroke_row(3, 12614, 2, 0),
    ]
    stroke_path = _write_csv(
        tmp_path / "stroke_test_A_x.csv", STROKE_CSV_COLUMNS, stroke_rows
    )

    rc = main(
        [str(stroke_path)],
        true_strokes={},
        slip_rates={},
        today=date(2026, 12, 20),
    )
    assert rc == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "# A: no true stroke in slit_calibration.TRUE_STROKES — 1800 rates skipped",
        "# A 900 in: no out rate at 1800 — skipped",
    ]


def test_main_uses_date_flag_and_existing_slip_rate_for_900(tmp_path, capsys):
    edge_rows = [
        _edge_row(1, -12, 6),
        _edge_row(2, -15, 4),
        _edge_row(3, -17, 3),
    ]
    edge_path = _write_csv(
        tmp_path / "edge_return_A_y.csv", EDGE_CSV_COLUMNS, edge_rows
    )

    rc = main(
        ["--date", "2026-12-21", str(edge_path)],
        true_strokes={},
        slip_rates={
            ("A", 1800, "out"): SlipRate(0.001, 0.0, 4, "2026-12-20", ("old.csv",))
        },
        today=date(2026, 12, 20),
    )
    assert rc == 0

    lines = capsys.readouterr().out.splitlines()
    expected_900_entry = rate_entry(
        edge_return_in_rates_900(edge_rows, 0.001),
        "2026-12-21",
        ("edge_return_A_y.csv",),
    )
    assert expected_900_entry is not None
    assert lines == [
        "# A 1800 out: fewer than 2 legs",
        "# A 1800 in: fewer than 2 legs",
        format_entry(("A", 900, "in"), expected_900_entry),
    ]
