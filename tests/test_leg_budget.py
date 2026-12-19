"""Tests for per-axis leg budgets derived from true strokes (ADR 0013 decision 4)."""
from rbl.config import hardware_config as SC
from rbl.config import slit_calibration
from rbl.config.slit_calibration import TrueStroke
from rbl.hardware.leg_budget import leg_budget_counts


def test_leg_budget_is_true_stroke_plus_margin(monkeypatch):
    # Shipped table: A, B, C, D -> true stroke + 1000
    assert [leg_budget_counts(axis) for axis in ("A", "B", "C", "D")] == [
        17201,
        17271,
        16700,
        17489,
    ]

    # Call-time lookup against a monkeypatched table
    monkeypatch.setattr(
        slit_calibration,
        "TRUE_STROKES",
        {
            "A": TrueStroke(
                16201 / SC.STEPS_PER_MM["A"], "2026-12-18", (0, 0, 0), (0, 0, 0)
            )
        },
    )
    assert leg_budget_counts("A") == 17201


def test_leg_budget_falls_back_without_a_true_stroke(monkeypatch):
    monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})
    for axis in SC.AXIS_LETTERS:
        assert leg_budget_counts(axis) == 18000

    monkeypatch.setattr(
        slit_calibration,
        "TRUE_STROKES",
        {
            "A": TrueStroke(
                16201 / SC.STEPS_PER_MM["A"], "2026-12-18", (0, 0, 0), (0, 0, 0)
            )
        },
    )
    assert leg_budget_counts("B") == 18000
