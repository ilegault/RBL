# 202: The homing log carries the estimated drift and travel from before each home

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 190 (the homing log), 201 (`Beamline.estimated_drift`, `drift_travel`)

**Spec:** `.scratch/slit-home-drift/spec.md` (user story 9; Implementation Decisions: "Homing log")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 3 and 6), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/services/homing_log_writer.py` (`HomingLogRow`), `src/rbl/hardware/estimated_drift.py` (`format_travel`), `src/rbl/state/motor_control.py` (`estimated_drift`, `drift_travel`, `is_zeroed`, and how a home's own motion makes the estimate unknown), `src/rbl/gui/motor_tab.py` (`AxisControls._start_homing` and its result handler, `MotorTab._start_auto_home` and its `axis_result` handler), `tests/test_auto_home.py` (ticket 190's homing-log tests).

## What to build

Glossary terms: **Home drift**, **Estimated drift** (`CONTEXT.md`).

Each homing log row lets the developer compare measured drift (home drift) with predicted drift (estimated drift). The prediction must be the one from **before** the home moved the axis. The home's own motion makes the live estimate unknown (ticket 201, step 3), and success then resets it to zero, so reading it when the result arrives is always wrong.

1. `Beamline.drift_snapshot(axis) -> tuple[DriftEstimate | None, str]` returns `(self.estimated_drift(axis), format_travel(self.drift_travel(axis)) if self.is_zeroed(axis) else "")`.
2. `AxisControls._start_homing` takes `self.beamline.drift_snapshot(self.axis)` before it starts the worker and keeps it until that home's result. `MotorTab._start_auto_home` takes a snapshot of every axis it will home before it starts the worker.
3. The homing log row for that home fills in `estimated_drift_counts = round(est.counts)`, `estimated_drift_spread_counts = round(est.spread_counts)` (both `None` when the estimate is `None`) and `travel_since_zero` from the snapshot.

## Acceptance criteria

- [x] Test `test_homing_log_row_carries_the_estimate_from_before_the_home` in `tests/test_auto_home.py` (`paths.HOMING_DIR` is `tmp_path`; the panel's `HomingWorker` a fake that emits `result` then `done` when told; `tab.beamline.drift_snapshot` **not** faked): A is zeroed, and its estimate is built by feeding the real accumulator (rates `("A", 1800, "out"): SlipRate(0.00104, 0.00022, ...)` and `("A", 1800, "in"): SlipRate(-0.0005, 0.0001, ...)`, moves of +10000 then -4000 at 1800 through `move_axis_counts` and polls) so it reads `DriftEstimate(approx(12.4), approx(2.6))` with travel `{(1800, "out"): 10000, (1800, "in"): 4000}`. A home starts. Then, before the result, a poll moves A (making the live estimate unknown). Then the result arrives. The row's cells are `estimated_drift_counts` `"12"`, `estimated_drift_spread_counts` `"3"` and `travel_since_zero` `"1800 out 10000; 1800 in 4000"`.
- [x] Test `test_homing_log_row_is_blank_for_an_axis_that_was_not_zeroed` in `tests/test_auto_home.py`: a home of an axis that was not zeroed writes empty estimate, spread and travel cells.
- [x] Test `test_auto_home_log_rows_use_estimates_taken_at_the_start` in `tests/test_auto_home.py` (the tab's auto-home worker driven by hand): with A zeroed and estimated at 12.4 when Auto-Home starts, and A's live estimate changed before A's `axis_result` arrives, A's row still holds `"12"`.

**What tests may fake:** the homing workers (real signal signatures), the Galil (MagicMock), `slit_calibration.SLIP_RATES` (monkeypatched dict), `paths.HOMING_DIR`. `Beamline`, `EstimatedDrift`, the writer and the CSV on disk are real.

**Out of scope:** changing the homing log columns; comparing measured and estimated drift in the app (the developer does that from the CSV).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_auto_home.py tests/test_homing_log_writer.py tests/test_estimated_drift_wiring.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments
### 2-26-12-16 - developer - the escalation was a pre-existing CI flake that also hits master, with the run IDs above
### 2026-12-16 — Done
- **Built:**
  - `Beamline.drift_snapshot(axis_letter)` (`src/rbl/state/motor_control.py`) returning `(self.estimated_drift(axis_letter), format_travel(self.drift_travel(axis_letter)) if self.is_zeroed(axis_letter) else "")`.
  - `AxisControls._start_homing` and `MotorTab._start_auto_home` (`src/rbl/gui/motor_tab.py`) capture pre-home drift snapshot(s) before starting the homing worker and pass them into `_record_home_result` so `HomingLogRow` records `estimated_drift_counts`, `estimated_drift_spread_counts`, and `travel_since_zero` from before the home moved the axis.
- **Verification:**
  - Criterion 1 proved by `tests/test_auto_home.py::TestHomeButton::test_homing_log_row_carries_the_estimate_from_before_the_home`.
  - Criterion 2 proved by `tests/test_auto_home.py::TestHomeButton::test_homing_log_row_is_blank_for_an_axis_that_was_not_zeroed`.
  - Criterion 3 proved by `tests/test_auto_home.py::TestMotorTabAutoHome::test_auto_home_log_rows_use_estimates_taken_at_the_start`.
  - Additional unit coverage in `tests/test_estimated_drift_wiring.py::test_drift_snapshot_returns_estimate_and_formatted_travel_when_zeroed`.
  - PR #280 CI (`lint`, `test (3.14)`) passed on commit `c83af07` (run `49929197412`).

### 2026-12-16 — Blocked on unrelated CI failure after `done` commit (`3d9c94b`)
- After ticking the criteria and pushing `202: done` (`3d9c94b`, which only modified this ticket file), CI `lint` passed, while `test (3.14)` failed twice in a row (run `49929928553`, original and rerun) in an unrelated test file (`tests/test_faraday_cup_tab.py`), which passes locally (`13 passed`).
- Quoted from `gh run view 49929928553 --log-failed`:
  ```
  Fatal Python error: Aborted
  Current thread 0x00000ff0 (most recent call first):
    File "D:\a\RBL\RBL\tests\test_faraday_cup_tab.py", line 83 in tab_after_connect_failure
    File "D:\a\RBL\RBL\tests\test_faraday_cup_tab.py", line 153 in test_successful_connect_clears_failure_reason
  FAILED tests/test_faraday_cup_tab.py::TestFaradayCupTabRendersCurrent::test_successful_connect_clears_failure_reason - worker 'gw0' crashed while running 'tests/test_faraday_cup_tab.py::TestFaradayCupTabRendersCurrent::test_successful_connect_clears_failure_reason'
  ```
- **What we concluded / changed:** All ticket 202 implementation and tests (`c83af07`) are complete and passed all local gate checks (`ruff`, `check_tests_first.py`, `type_gate.py`, 62 tests in `test_auto_home.py`, `test_homing_log_writer.py`, `test_estimated_drift_wiring.py`) as well as CI run `49929197412`. Because the failure is a Qt/Python 3.14 worker abort in `tests/test_faraday_cup_tab.py` unrelated to ticket 202's diff, no code changes were made to work around it (`AGENTS.md`: "A red check you did not cause is not yours to fix silently").
- **Human decision needed:** Decide whether to re-run CI / investigate the `tests/test_faraday_cup_tab.py` worker abort separately, then set status back to `done` and mark PR #280 ready for review/merge.
