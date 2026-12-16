# 198: Stroke runs on the Stepper Motors tab and in the test queue

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 196 (stall handling in the tab, `run_stalled`), 197 (`StrokeTestWorker`, `StrokeReading`, `write_stroke_test_csv`)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 18, 19, 21; Implementation Decisions: "Test queue")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 7 and 8; amends ADR 0011), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (pairs: only `AC` and `BD`), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/services/edge_return_queue.py` (`EdgeReturnQueueRow`, `row_label`, `axes_to_run`, `run_stalled`), `src/rbl/gui/motor_tab.py` (`_build_edge_return_box`, `_start_edge_return_run`, `_on_edge_run_clicked`, `_on_edge_queue_add`, `_advance_edge_queue`, `_on_edge_return_done` with ticket 196's stall handling, `_finish_edge_queue`, `_finish_edge_return`, `_any_homing_active`), `src/rbl/hardware/galil_workers.py` (`StrokeTestWorker`), `src/rbl/services/stroke_test_writer.py`, `tests/test_edge_return_tab.py` (`_deferred_fake_worker`, the queue and paired-run tests), `tests/test_edge_return_queue.py`.

## What to build

Glossary terms: **Stroke test**, **Test queue**, **Paired run** (`CONTEXT.md`).

The operator can run a stroke test solo or paired, and mix stroke and edge-return rows in one queue for a long unattended session.

1. `edge_return_queue.py` (module docstring updated: it is the test queue now; the module and the `EdgeReturnQueueRow` name stay, to keep the change small): a frozen dataclass `StrokeQueueRow(axes: str, cycles: int)`, and `TestQueueRow = EdgeReturnQueueRow | StrokeQueueRow`. `row_label` gives a stroke row `f"{axes_text} · stroke test · {SC.STROKE_TEST_SPEED_COUNTS_PER_SEC} cps · {row.cycles} cycles"`, with `axes_text` built exactly as for edge-return rows. `axes_to_run` takes either row type.
2. `_build_edge_return_box`: a `QLabel` `lbl_test_queue` with text `"Test queue"` directly above `lst_edge_queue`. Below the edge-return settings, a stroke row: `cbo_stroke_axis` (same six items and data as `cbo_edge_axis`, built from `SC.AXIS_NAMES` and `SC.EDGE_RETURN_PAIRS`), `spn_stroke_cycles` (1–100, default `SC.STROKE_TEST_DEFAULT_CYCLES`), `btn_stroke_run` `"Run stroke test"`, and `btn_stroke_queue_add` `"Add stroke test to queue"`.
3. A stroke run (from its button or a queue row) starts one `StrokeTestWorker(self.galil, axis, cycles, self)` per axis. Every worker is registered in `self._edge_workers` before any is started, as `_start_edge_return_run` does, so busy checks, Cancel, the queue and ticket 196's stall stop work unchanged. While it runs, `btn_stroke_run` reads `"Cancel stroke test"` and cancels every worker. The other run buttons are disabled as for an edge-return run. Console start line: `f"# Stroke test on {'+'.join(axes)} at 1800 cps, {cycles} cycles"`.
4. Each stroke worker's `done` writes its CSV with `write_stroke_test_csv(axis, readings, paired_axis=<partner or "">, run_end_reason="completed" if ok else msg)` when it has at least one reading. It logs `f"# Stroke test CSV: {path}"` and, on success, `f"{axis} [{slit}] stroke test: {n} cycles, forward stops {min}..{max} cts, reverse stops {min}..{max} cts"`. It then goes through the same end-of-axis handling as an edge-return worker. Move the part of `_on_edge_return_done` after the CSV into one method `_finish_axis_run(axis, ok, msg, readings)` that both kinds call: stall handling, failed set, queue advance, run finish.
5. `_advance_edge_queue` starts an edge-return run for an `EdgeReturnQueueRow` and a stroke run for a `StrokeQueueRow`. The failed-axis rule and the stall stop apply to both.

## Acceptance criteria

- [x] Test `test_a_stroke_row_has_its_own_label` in `tests/test_edge_return_queue.py`: `row_label(StrokeQueueRow("AC", 10)) == "A+C — X+ with Y+ · stroke test · 1800 cps · 10 cycles"`, and `axes_to_run(StrokeQueueRow("BD", 5), {"B"}) == "D"`.
- [x] Test `test_a_paired_stroke_run_starts_both_axes_and_names_each_other` in `tests/test_edge_return_tab.py` (deferred fake `StrokeTestWorker`; `paths.HOMING_DIR` is `tmp_path`): choosing `A+C` with 4 cycles and clicking `btn_stroke_run` builds workers for A and C with `cycles == 4`, both started before either finishes. After both report success, `stroke_test_A_*.csv` has `paired_axis` `"C"` and `stroke_test_C_*.csv` has `"A"`.
- [x] Test `test_the_test_queue_runs_edge_and_stroke_rows_in_order` in `tests/test_edge_return_tab.py`: a queue of an edge-return row for A then a stroke row for C runs an edge-return worker for A first and, only after it finishes, a stroke worker for C. The console holds `# Queue finished: 2 ran, 0 skipped`.
- [x] Test `test_a_stroke_stall_stops_the_queue` in `tests/test_edge_return_tab.py`: a queue of a stroke row `BD` then an edge-return row `A`. B finishes with readings ending in `StrokeReading(..., stall=True)`. D was cancelled and `tab.galil.stop` was called with `"D"`, no worker starts for A, `is_zeroed("B")` is `False`, and the stall banner is visible.
- [x] Test `test_the_queue_is_labelled_test_queue` in `tests/test_edge_return_tab.py`: `tab.lbl_test_queue.text() == "Test queue"`, and no `QLabel`, `QPushButton` or `QGroupBox` text in the tab contains `"Edge-return queue"`.

**What tests may fake:** `EdgeReturnWorker` and `StrokeTestWorker` (deferred fakes with the real `done` signature), the Galil (MagicMock). `MotorTab`, the queue rules and both CSV writers are real.

**Out of scope:** renaming the `edge_return_queue` module, `EdgeReturnQueueRow` or the tab's `_edge_*` attributes; saving the queue between sessions; feeding stroke legs to estimated drift (ticket 201 handles runs generically); stroke speeds other than 1800.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_queue.py tests/test_edge_return_tab.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16 (agent):** Built `StrokeQueueRow` / `TestQueueRow` in `src/rbl/services/edge_return_queue.py` and wired solo/paired `StrokeTestWorker` runs, stroke CSV/summary logging, mixed queue execution, `lbl_test_queue`, and shared `_finish_axis_run` stall/failure/queue handling into `src/rbl/gui/motor_tab.py`. Merged `origin/master` (ticket 201) cleanly. Proving tests: `test_a_stroke_row_has_its_own_label` (`tests/test_edge_return_queue.py`), `test_a_paired_stroke_run_starts_both_axes_and_names_each_other`, `test_the_test_queue_runs_edge_and_stroke_rows_in_order`, `test_a_stroke_stall_stops_the_queue`, and `test_the_queue_is_labelled_test_queue` (`tests/test_edge_return_tab.py`). PR #279 CI (`lint` and `test (3.14)`) passed.
