# 185: Paired runs: A with C and B with D at the same time, alone or from the queue

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 184 (the queue's rows and failed-axis rule; same tab handlers)

**Spec:** `.scratch/edge-return-speedup/spec.md` (user stories 5, 6, 7)
**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (decision 5), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md` (decision 5 stays: Auto-Home is still one axis at a time), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/config/hardware_config.py` (`AXIS_NAMES`, `AXIS_LETTERS`), `src/rbl/gui/motor_tab.py` (`_build_edge_return_box`, `_on_edge_run_clicked`, `_on_edge_return_done`, `_finish_edge_return`, `_any_homing_active`, the `busy_fn` passed to each `AxisControls`, the queue code from 184), `src/rbl/hardware/galil_driver.py` (`GalilController.cmd` and its `lock`: the only coordination two axes need), `src/rbl/services/edge_return_queue.py` (`axes_to_run`), `tests/test_edge_return_tab.py`.

## What to build

Glossary term: **Paired run** (`CONTEXT.md`, Slit motion).

1. `src/rbl/config/hardware_config.py`: `EDGE_RETURN_PAIRS = ("AC", "BD")`, with a comment saying why only these two: neither pair has opposing jaws (X and Y jaws are in separate planes), and each pair has one axis on each half of the stepper driver (A/B and C/D). Nothing else may offer a pair.
2. `MotorTab._build_edge_return_box`: `cbo_edge_axis` keeps its four single items and adds, after them, `A+C — X+ with Y+` (data `"AC"`) and `B+D — X- with Y-` (data `"BD"`), built from `EDGE_RETURN_PAIRS` and `AXIS_NAMES`. `row_label` (from 184) shows a pair as `A+C — X+ with Y+`.
3. A paired run (single or a queue row) starts one `EdgeReturnWorker` per axis, with identical approach speed, out speed, creep mode, cycles and out-counts, both started before either finishes. Both use the tab's one `GalilController`; add no new lock. The tab tracks running workers per axis (replacing the single `_edge_worker`), and everything that today checks `_edge_worker is not None` (`_any_homing_active`, each `AxisControls`' `busy_fn`, the switch-map refusal) treats any running edge-return worker as busy. Both axes' motion controls are disabled until their own worker is done.
4. Each axis finishes on its own: its two summary lines, its CSV (written by the same code as a single run) with `paired_axis` set to the other axis's letter, and its failure line if it failed. One axis failing never cancels the other. The run (or queue row) is finished when every worker in it is done. Cancel cancels every running worker. The console start line for a pair is `# Edge-return test on A+C at <speed> cps, out at <out> cps, <mode> creep`.
5. In the queue, a pair row runs `axes_to_run(row, failed)`: if one of its axes failed earlier, the other runs alone and its CSV's `paired_axis` is blank. An axis that fails in a pair row goes into the failed set like any other.

## Acceptance criteria

- [x] Test `test_only_non_opposing_pairs_are_offered` in `tests/test_edge_return_tab.py`: the data of `cbo_edge_axis`'s items is exactly `A, B, C, D, AC, BD` in that order, and `SC.EDGE_RETURN_PAIRS == ("AC", "BD")`.
- [x] Test `test_a_paired_run_starts_both_axes_with_the_same_settings` in `tests/test_edge_return_tab.py` (fake worker that finishes only when the test tells it to): choosing `A+C` and clicking Run builds two workers, for A and C, with identical speed, `out_speed`, `creep_mode`, cycles and out-counts, both started before either reports done; while they run, `tab.axes["A"]` and `tab.axes["C"]` have motion controls disabled and `btn_auto_home_seq` is disabled.
- [x] Test `test_paired_csvs_name_each_other` in `tests/test_edge_return_tab.py`: after both workers of an A+C run report success, there is one CSV for A whose `paired_axis` column is `C` on every row and one for C whose column is `A`.
- [x] Test `test_one_failed_axis_does_not_stop_its_partner` in `tests/test_edge_return_tab.py`: in a B+D run, B reports failure first; D's worker is not cancelled, the button still reads `Cancel edge-return test` until D reports done, and then both CSVs exist, B's with its message in `run_end_reason` and D's with `completed`. A following queue row for `BD` builds a worker only for D, and D's CSV has a blank `paired_axis`.
- [x] Test `test_cancel_cancels_both_axes_of_a_pair` in `tests/test_edge_return_tab.py`: clicking the button during an A+C run calls `cancel` on both workers.

**What tests may fake:** the edge-return worker (real `done` signature; the fake reports done when the test says so). The tab, its widgets, `edge_return_queue` and the CSV writer are real; CSVs go to `tmp_path`.

**Out of scope:** pairs of opposing jaws (A+B, C+D); running Auto-Home or homing in parallel; the switch map; any change to `EdgeReturnRoutine` or `AxisHomeRoutine`; any automatic comparison of paired and solo runs.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_tab.py tests/test_edge_return_queue.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

Summary (2026-12-03):
- Added `EDGE_RETURN_PAIRS = ("AC", "BD")` in `src/rbl/config/hardware_config.py`.
- Updated `MotorTab` (`src/rbl/gui/motor_tab.py`) to offer `A+C — X+ with Y+` and `B+D — X- with Y-` in `cbo_edge_axis`, track running edge-return workers per axis in `self._edge_workers`, start both axes of a pair with identical settings, write each axis's CSV with `paired_axis` naming its partner (or blank when running solo after a partner failed in a queue), keep the partner running if one axis fails, and cancel all active workers on Cancel.
- Tests in `tests/test_edge_return_tab.py`: `test_only_non_opposing_pairs_are_offered`, `test_a_paired_run_starts_both_axes_with_the_same_settings`, `test_paired_csvs_name_each_other`, `test_one_failed_axis_does_not_stop_its_partner`, `test_cancel_cancels_both_axes_of_a_pair`.
- Bench verification of paired runs and the queue remains covered by ticket 186.
