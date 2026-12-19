# 212: The leg budget is each axis's true stroke plus 1000

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 211 (`TRUE_STROKES` filled)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 5)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 4), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:**
- `src/rbl/hardware/galil_workers.py`: `AxisHomeRoutine.run` (the `budget = ... FULL_STROKE_LEG_BUDGET_COUNTS` lines), `StrokeTestRoutine.run` (both legs' `move_relative` calls and stall messages that use `STROKE_TEST_MOVE_COUNTS`)
- `src/rbl/config/hardware_config.py`: `FULL_STROKE_LEG_BUDGET_COUNTS`, `LEG_BUDGET_MARGIN_COUNTS`, `STROKE_TEST_MOVE_COUNTS`, `STEPS_PER_MM`
- `src/rbl/config/slit_calibration.py`: `TRUE_STROKES`
- `tests/test_auto_home.py`: `_counts_sent_by_grinding_home`, `test_a_grinding_home_from_an_unknown_start_stops_within_18000_counts`
- `tests/test_stroke_test_routine.py`: `test_stroke_test_fails_on_in_leg_without_reverse_limit`, `test_stroke_legs_move_the_leg_budget`, `test_an_out_leg_that_runs_out_its_budget_is_a_stall`, `test_an_in_leg_that_runs_out_its_budget_is_a_stall`

## What to build

Glossary terms: **Leg budget**, **True stroke** (`CONTEXT.md`).

ADR 0013 set the full-stroke budget at 18,000 counts until true strokes were in config. They are now (ticket 211). A stroke-test leg, and an `HM` from an unknown start, may send the axis's true stroke + 1000 counts before it is a stall. That is 16,700 to 17,489 counts, depending on the axis. An axis without a true stroke keeps 18,000. The `HM` budget after a pre-home move (2000) and in edge-return (out counts + 1000) do not change.

1. **New `src/rbl/hardware/leg_budget.py`** with `leg_budget_counts(axis_letter: str) -> int`:
   - It looks up `slit_calibration.TRUE_STROKES.get(axis_letter)`, through the module attribute at call time, not a name imported at load time.
   - With no entry, it returns `SC.FULL_STROKE_LEG_BUDGET_COUNTS`.
   - Otherwise it returns `round(stroke.mm * SC.STEPS_PER_MM[axis_letter]) + SC.LEG_BUDGET_MARGIN_COUNTS`.

   Reading at call time is a requirement: tests swap the table with `monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {...})`. No Qt imports.
2. **`AxisHomeRoutine.run`:** the not-pre-home-moved branch of `budget` becomes `leg_budget_counts(axis)`.
3. **`StrokeTestRoutine.run`:**
   - Compute `budget = leg_budget_counts(axis)` once per run.
   - Both legs move `budget` (out `+budget`, in `-budget`).
   - Both stall messages say `sent {budget} cts`.
4. **`hardware_config.py`:** delete `STROKE_TEST_MOVE_COUNTS`. `FULL_STROKE_LEG_BUDGET_COUNTS` stays as the fallback; its comment says so.
5. **Existing tests that assert 18,000** stay as tests of the fallback. Rewrite each in place to start with `monkeypatch.setattr(slit_calibration, "TRUE_STROKES", {})`, with the same asserts:
   - `test_a_grinding_home_from_an_unknown_start_stops_within_18000_counts`
   - the four stroke-test tests in **Read first**

## Acceptance criteria

- [x] Test `test_leg_budget_is_true_stroke_plus_margin` in `tests/test_leg_budget.py` (new):
  - with `TRUE_STROKES` swapped for `{"A": TrueStroke(16201 / SC.STEPS_PER_MM["A"], "2026-12-18", (0, 0, 0), (0, 0, 0))}`, `leg_budget_counts("A")` is 17201
  - with the shipped table, A, B, C and D give 17201, 17271, 16700 and 17489
- [x] Test `test_leg_budget_falls_back_without_a_true_stroke` in `tests/test_leg_budget.py`:
  - with `TRUE_STROKES` swapped for `{}`, every axis gives 18000
  - with a table holding only A, B gives 18000
- [x] Test `test_a_stalled_stroke_leg_stops_at_the_axis_budget` in `tests/test_stroke_test_routine.py`. Use the slit simulator with a stall on the out leg, set up as the existing out-leg stall test in that file does, and `TRUE_STROKES` swapped for C at 15700 counts. Then:
  - the out leg's `move_relative` magnitude is 16700
  - the run fails, with a message containing `out leg sent 16700 cts`
- [x] Test `test_a_grinding_home_from_an_unknown_start_stops_at_the_axis_budget` in `tests/test_auto_home.py`. Use `_counts_sent_by_grinding_home(start_at=2000)` with `TRUE_STROKES` swapped for C at 15700 counts. Then:
  - the home fails and is marked stalled
  - C is not zeroed
  - the counts sent are between 16700 and 17100
- [x] Existing tests still pass, including the five rewritten under step 5 (no test: CI's full suite)

**What tests may fake:** `slit_calibration.TRUE_STROKES` (monkeypatched dict). The slit simulator, the routines and `leg_budget_counts` are real.

**Out of scope:**
- The `HM` budget after a pre-home move or in edge-return.
- CONTEXT's **Leg budget** entry (it already describes the expected distance plus 1000).
- Changing `LEG_BUDGET_MARGIN_COUNTS`.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_leg_budget.py tests/test_stroke_test_routine.py tests/test_auto_home.py tests/test_sim_galil_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-19 (done):** Added `leg_budget_counts(axis_letter)` in `src/rbl/hardware/leg_budget.py` (reads `slit_calibration.TRUE_STROKES` at call time and returns `round(stroke.mm * SC.STEPS_PER_MM[axis_letter]) + SC.LEG_BUDGET_MARGIN_COUNTS`, or `SC.FULL_STROKE_LEG_BUDGET_COUNTS` when absent), wired it into `AxisHomeRoutine.run` (not-pre-home-moved branch) and `StrokeTestRoutine.run` (both legs and stall messages) in `src/rbl/hardware/galil_workers.py`, and removed `STROKE_TEST_MOVE_COUNTS` from `src/rbl/config/hardware_config.py`. Proved by `test_leg_budget_is_true_stroke_plus_margin` and `test_leg_budget_falls_back_without_a_true_stroke` (`tests/test_leg_budget.py`), `test_a_stalled_stroke_leg_stops_at_the_axis_budget` (`tests/test_stroke_test_routine.py`), `test_a_grinding_home_from_an_unknown_start_stops_at_the_axis_budget` (`tests/test_auto_home.py`), the five fallback tests rewritten in place with `TRUE_STROKES={}`, and the full CI suite on PR #288.
