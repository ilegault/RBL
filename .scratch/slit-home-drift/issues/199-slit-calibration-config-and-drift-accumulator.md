# 199: Slit calibration config and the estimated-drift accumulator

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 28, 33, 34, 35, 36; Implementation Decisions: "True strokes and slip rates in config", "Estimated drift")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 4, 5, 6), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/edge_return.py` (a pure module in `hardware/`: no Qt, no Galil, thresholds from config), `src/rbl/config/hardware_config.py` (`DEFAULT_SPEED_COUNTS_PER_SEC`, `STEPS_PER_MM`), `CONTEXT.md` (Slip rate, Estimated drift, True stroke, Thimble).

## What to build

Glossary terms: **Slip rate**, **Estimated drift**, **True stroke**, **Thimble** (`CONTEXT.md`).

This ticket adds pure code only. Tickets 200 (analysis) and 201 (display) build on it.

**Sign convention, binding everywhere in this effort:** counts are signed (out positive, in negative). A slip rate is positive when the jaw lost steps (counts sent that it did not move). Estimated drift is the commanded position minus where the jaw really is, so `drift += counts_sent * rate` for every move, in either direction. This makes a home's measured home drift directly comparable with the estimate (ADR 0012 decision 6).

1. New `src/rbl/config/slit_calibration.py`. The docstring says only the developer edits it, that entries are pasted from `python -m rbl.hardware.slip_rate` (ticket 200) and the thimble procedure (ADR 0012 decision 5), and that both tables start empty on purpose.
   - frozen dataclass `TrueStroke(mm: float, date: str, reverse_readings_in: tuple[float, float, float], forward_readings_in: tuple[float, float, float])`: thimble readings in inches, as read.
   - frozen dataclass `SlipRate(rate: float, spread: float, legs: int, date: str, sources: tuple[str, ...])`
   - `TRUE_STROKES: dict[str, TrueStroke] = {}` (keyed by axis letter) and `SLIP_RATES: dict[tuple[str, int, str], SlipRate] = {}` (keyed `(axis, speed_cps, "out" | "in")`).
2. New `src/rbl/hardware/estimated_drift.py`, pure:
   - frozen dataclass `DriftEstimate(counts: float, spread_counts: float)`
   - class `EstimatedDrift(axis: str, rates: Mapping[tuple[str, int, str], SlipRate])`. It starts **unknown**, because an axis that has never been zeroed has no zero to drift from. That covers app start, reconnect and after a stall. Methods:
     - `reset()`: known, drift 0, spread 0, travel cleared. Called at every home and every zero.
     - `invalidate()`: unknown until the next `reset()`; travel is kept.
     - `feed(counts_sent: int, speed_cps: int)`: 0 does nothing. Direction is `"out"` if positive else `"in"`. Always add `abs(counts_sent)` to `travel[(speed_cps, direction)]`. If known and `speed_cps != SC.DEFAULT_SPEED_COUNTS_PER_SEC`, it becomes unknown (any motion at a speed other than 1800 that is not a home). If known and `(axis, speed_cps, direction)` has no rate, it becomes unknown. Otherwise `drift += counts_sent * rate.rate` and `spread += abs(counts_sent) * rate.spread` (spreads add linearly).
     - `estimate() -> DriftEstimate | None` (`None` means unknown)
     - `travel() -> dict[tuple[int, str], int]` (a copy)
   - `def format_travel(travel: Mapping[tuple[int, str], int]) -> str`: entries `f"{speed} {direction} {counts}"` joined by `"; "`, sorted by speed descending then `"out"` before `"in"`; empty gives `""`.

## Acceptance criteria

- [x] Test `test_estimated_drift_is_unknown_until_the_first_reset` in `tests/test_estimated_drift.py` (new file): a new `EstimatedDrift("A", {})` gives `estimate() is None`. After `reset()` it is `DriftEstimate(0.0, 0.0)`. After `invalidate()` it is `None` again.
- [x] Test `test_estimated_drift_sums_signed_counts_times_rate` in `tests/test_estimated_drift.py`: with rates `("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "2026-12-20", ("s.csv",))` and `("A", 1800, "in"): SlipRate(-0.0005, 0.0001, 20, "2026-12-20", ("s.csv",))`, after `reset()`, `feed(10000, 1800)`, `feed(-4000, 1800)`, the estimate is `counts == approx(12.0)` and `spread_counts == approx(2.4)`.
- [x] Test `test_a_move_at_another_speed_or_without_a_rate_makes_it_unknown` in `tests/test_estimated_drift.py`: with the same rates, after `reset()`, `feed(500, 900)` gives `None`, and a later `feed(1000, 1800)` keeps it `None` until `reset()`. For axis `"B"` (no rates), `reset()` then `feed(100, 1800)` gives `None`.
- [x] Test `test_travel_is_bucketed_and_formatted` in `tests/test_estimated_drift.py`: after `reset()`, `feed(10000, 1800)`, `feed(-4000, 1800)`, `feed(500, 900)`, `format_travel(d.travel())` is `"1800 out 10000; 1800 in 4000; 900 out 500"`. After `reset()` it is `""`.
- [x] Test `test_slit_calibration_tables_start_empty` in `tests/test_estimated_drift.py`: `slit_calibration.TRUE_STROKES == {}` and `slit_calibration.SLIP_RATES == {}`, and `SlipRate` and `TrueStroke` are frozen (assigning a field raises `FrozenInstanceError`).

**What tests may fake:** nothing. Pure code only.

**Out of scope:** computing rates (ticket 200); any widget or `Beamline` wiring (ticket 201); the homing log (ticket 202); filling either table (bench ticket 203 and 205).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_estimated_drift.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16 (done):** Built `src/rbl/config/slit_calibration.py` (`TrueStroke`, `SlipRate`, empty `TRUE_STROKES` and `SLIP_RATES`) and `src/rbl/hardware/estimated_drift.py` (`DriftEstimate`, `EstimatedDrift`, `format_travel`), with pure tests in `tests/test_estimated_drift.py` (PR #270).
  - Criterion 1 proved by `test_estimated_drift_is_unknown_until_the_first_reset`
  - Criterion 2 proved by `test_estimated_drift_sums_signed_counts_times_rate`
  - Criterion 3 proved by `test_a_move_at_another_speed_or_without_a_rate_makes_it_unknown`
  - Criterion 4 proved by `test_travel_is_bucketed_and_formatted`
  - Criterion 5 proved by `test_slit_calibration_tables_start_empty`
  - Additional edge cases covered by `test_zero_count_feed_does_nothing_and_invalidate_keeps_travel` and `test_format_travel_sorts_by_speed_desc_then_out_before_in`.
