# 208: Retire Step creep - edge-return finds the release edge by sweep only

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Deletes tests:** tests/test_edge_return_tab.py::test_creep_choice_reaches_the_worker_and_the_csv

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 2)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 6), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:**
- `src/rbl/hardware/galil_workers.py`: module docstring (the lines naming `creep_to_release`), `AxisHomeRoutine.creep_to_release`, `sweep_to_release`, `EdgeReturnRoutine.__init__` and `run`, `EdgeReturnWorker.__init__`
- `src/rbl/gui/motor_tab.py`: `cbo_edge_creep` and its label row, `_edge_creep_mode`, `_start_edge_return_run`, `_on_edge_run_clicked`, the queue-row builder that reads `cbo_edge_creep`
- `src/rbl/services/edge_return_queue.py`: `TestQueueRow`, `row_label`
- `src/rbl/services/edge_return_writer.py`: the `creep_mode` parameter
- `tests/sim_slit.py`: `SimGalil.__init__`, `sample_home_sweep`
- `tests/test_edge_return_tab.py`: `_fake_worker`

## What to build

Glossary term: **Edge-return test** (`CONTEXT.md`).

The edge-return test has one way to find the release edge: the sweep. The Step creep option, its code path and its combo box are removed. The CSV keeps its `creep_mode` column and always writes `sweep`, so files written before and after this change still line up. Old CSVs that say `step` stay readable (the slip-rate analysis reads them).

1. **`galil_workers.py`:**
   - Delete `AxisHomeRoutine.creep_to_release`.
   - Remove the `creep_mode` parameter and attribute from `EdgeReturnRoutine` and `EdgeReturnWorker`. `run()` always calls `home.sweep_to_release(self.approach_speed)`.
   - The success message always ends `, sweep`.
   - Update the module docstring so it no longer names `creep_to_release` or Step creep.
2. **`hardware_config.py`:** delete `HOME_CREEP_STEP_COUNTS`. Keep `HOME_CREEP_MAX_COUNTS`; `sweep_to_release` still uses it.
3. **`motor_tab.py`:**
   - Remove `cbo_edge_creep`, its label and row, its enable handling, and `_edge_creep_mode`.
   - The worker is built without `creep_mode`.
   - The CSV writer call passes `creep_mode="sweep"`.
   - The console start line keeps its current text, ending `sweep creep`.
4. **`edge_return_queue.py`:** remove `creep_mode` from `TestQueueRow`, and remove `"{row.creep_mode} · "` from `row_label`.
5. **`edge_return_writer.py`:** the `creep_mode` parameter's default becomes `"sweep"`. The parameter and the column stay.
6. **`tests/sim_slit.py`:** `SimGalil`'s `sweep_counts_per_sample` default becomes `1`, so routine tests that never chose a creep mode still see a release edge.
7. **Existing tests:**
   - Rewrite in place, keeping at least as many asserts:
     - every test in `tests/test_edge_return_routine.py` that passes `creep_mode` (the sweep tests, `test_a_stalled_cycle_moves_nothing_after_its_stop`, `test_every_edge_return_motion_starts_after_a_rest_pause`)
     - every test that asserted a Step-creep move
     - `_fake_worker` and the queue-row tests in `tests/test_edge_return_tab.py`
   - Do not delete any test other than the one on the **Deletes tests:** line.
   - `tests/test_edge_return_writer.py` and `tests/test_slip_rate.py` keep their `"step"` rows: they model old files.

## Acceptance criteria

- [x] Test `test_edge_return_only_sweeps_to_the_release_edge` in `tests/test_edge_return_routine.py`: `EdgeReturnRoutine(SimGalil(trip_at=-3, release_at=6), "A", 58, cycles=2, out_counts=2000).run()` with the default sim:
  - returns ok
  - the sim's calls include `sample_home_sweep`
  - no `move_relative` of `("A", 1)` follows any `home` call
  - `hasattr(AxisHomeRoutine, "creep_to_release")` is `False`
  - passing `creep_mode="sweep"` raises `TypeError`
- [x] Test `test_edge_return_has_no_creep_choice_and_writes_sweep` in `tests/test_edge_return_tab.py`, with the worker faked as `_fake_worker` does and `paths.HOMING_DIR` at `tmp_path`:
  - the tab has no `cbo_edge_creep` attribute
  - a run on B builds its worker without a `creep_mode` keyword
  - the console start line ends `sweep creep`
  - the CSV's `creep_mode` cell is `sweep` on every row
- [x] Test `test_a_queue_row_label_has_no_creep_mode` in `tests/test_edge_return_tab.py`: `row_label` of a `TestQueueRow` built without `creep_mode` contains neither `sweep` nor `step`, and still shows the cycles and out counts.
- [x] Existing tests still pass, including those rewritten under step 7 (no test: CI's full suite)

**What tests may fake:** the edge-return worker in tab tests (real signal signatures), `paths.HOMING_DIR`. The routine, `SimGalil`, the writer and the CSV on disk are real.

**Out of scope:**
- The switch map (ticket 209).
- Changing the sweep itself, the CSV's other columns, or how old `step` CSVs are analysed.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_routine.py tests/test_edge_return_tab.py tests/test_edge_return_writer.py tests/test_slip_rate.py tests/test_auto_home.py tests/test_sim_galil_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-19:** Retired Step creep so the edge-return test finds the release edge by sweep only.
  - Built: removed `AxisHomeRoutine.creep_to_release`, `HOME_CREEP_STEP_COUNTS`, `cbo_edge_creep`, `_edge_creep_mode`, and `creep_mode` from `EdgeReturnRoutine`, `EdgeReturnWorker`, and `EdgeReturnQueueRow`; kept the `creep_mode` parameter and column on `write_edge_return_csv` with default `"sweep"`, passed `creep_mode="sweep"` from `MotorTab`, and defaulted `SimSlit`/`SimGalil` `sweep_counts_per_sample=1`. Deleted `tests/test_edge_return_tab.py::test_creep_choice_reaches_the_worker_and_the_csv` and rewrote affected tests in place.
  - Proving tests: `tests/test_edge_return_routine.py::test_edge_return_only_sweeps_to_the_release_edge` (criterion 1), `tests/test_edge_return_tab.py::test_edge_return_has_no_creep_choice_and_writes_sweep` (criterion 2), `tests/test_edge_return_tab.py::test_a_queue_row_label_has_no_creep_mode` (criterion 3), and PR #286 CI full suite (`lint` and `test (3.14)` green, criterion 4).
