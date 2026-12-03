# 184: An edge-return queue the operator builds row by row and runs in order

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 183 (rows carry the creep mode; same box and handlers)

**Spec:** `.scratch/edge-return-speedup/spec.md` (user stories 4, 5, 7)
**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (decisions 3, 4), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/gui/motor_tab.py` (`_build_edge_return_box`, `_on_edge_run_clicked`, `_on_edge_return_done`, `_finish_edge_return`, `_any_homing_active`, `_update_approach_speed_enabled`), `src/rbl/services/edge_return_writer.py`, `src/rbl/services/` (any existing small pure module, for layout), `tests/test_edge_return_tab.py` (`_fake_worker`, `tab`, `_choose_axis`).

## What to build

Glossary term: **Edge-return queue** (`CONTEXT.md`, Slit motion).

1. New module `src/rbl/services/edge_return_queue.py` (pure: no Qt, no Galil), with:
   - `@dataclass(frozen=True) class EdgeReturnQueueRow`: `axes: str` (one letter today, e.g. `"B"`; ticket 185 adds `"AC"`/`"BD"`), `approach_speed: int`, `out_speed: int | None`, `creep_mode: str`, `cycles: int`, `out_counts: int`.
   - `row_label(row) -> str`: exactly `f"{axes_text} · {approach_speed} cps · out {out_text} · {creep_mode} · {cycles} cycles · {out_counts} cts"`, where `axes_text` is `"B — X-"` style (letter, ` — `, `SC.AXIS_NAMES`) and `out_text` is `"1800 cps"` for an int and `"at approach"` for `None`.
   - `axes_to_run(row, failed_axes: set[str]) -> str`: the row's axes with every letter in `failed_axes` removed, order kept (`""` when none remain).
   These are pure functions outside the tab so the queue's rules are tested without Qt.
2. `MotorTab._build_edge_return_box`: below the existing row, a queue area: `lst_edge_queue` (`QListWidget`, one item per row, text `row_label(row)`), and buttons `btn_edge_queue_add` (`Add to queue`), `btn_edge_queue_up` (`Up`), `btn_edge_queue_down` (`Down`), `btn_edge_queue_remove` (`Remove`), `btn_edge_queue_clear` (`Clear`), `btn_edge_queue_run` (`Run queue`). The tab keeps the rows in `self._edge_queue: list[EdgeReturnQueueRow]`, and the list widget always shows them in that order. Add appends a row built from the box's current axis, approach speed (`spn_approach_speed`), `cbo_edge_out_speed`, `cbo_edge_creep`, `spn_edge_cycles` and `spn_edge_out`. Up/Down move the selected row one place and keep it selected; Remove deletes it; Clear empties the queue. Rows are not cleared after a queue runs, so it can be run again.
3. Running: `Run queue` refuses (note `_EDGE_NOTE_REFUSED`, as a single run does) when the Galil is not connected, anything is homing or testing, or the queue is empty. Otherwise it runs rows in order, one at a time, each through the same path as a single run: same worker, same console summary lines, same CSV written by `_on_edge_return_done` with that row's settings. While it runs, every queue button except `btn_edge_queue_run` (now `Cancel queue`), `btn_edge_run`, the box's settings controls and the motion controls of the row's axis are disabled. The console logs `# Queue row <i>/<n>: <row_label(row)>` before each row and `# Queue finished: <r> ran, <s> skipped` at the end (`# Queue cancelled: <r> ran, <s> skipped` after a cancel).
4. Safety: an axis whose run ends with `ok == False` (other than by cancel) goes into the queue's failed set. Before each row, `axes_to_run(row, failed)` decides what runs; an empty result skips the row with `# Queue row <i>/<n> skipped: axis <letters> stopped earlier`. Cancel cancels the running worker and starts no more rows. The failed set lasts for one queue run.

## Acceptance criteria

- [x] Test `test_axes_to_run_leaves_out_failed_axes` in `tests/test_edge_return_queue.py` (new file, pure): `axes_to_run` of a `"B"` row with `{"B"}` is `""`, with `set()` is `"B"`; and of an `"AC"` row with `{"C"}` is `"A"`. `row_label` of a B row at 58 cps, out 1800, sweep, 10 cycles, 2000 counts is exactly `B — X- · 58 cps · out 1800 cps · sweep · 10 cycles · 2000 cts`, and with `out_speed=None` contains `out at approach`.
- [x] Test `test_queue_runs_rows_in_order_with_their_own_settings` in `tests/test_edge_return_tab.py` (fake worker): three rows added with different axis/speed/out/creep settings run in order; the fake worker is built three times with exactly each row's axis, speed, `out_speed`, `creep_mode`, cycles and out-counts; three CSVs are written to `tmp_path`, each with its row's `out_speed_cps` and `creep_mode`; the console has the three `# Queue row i/3:` lines in order and `# Queue finished: 3 ran, 0 skipped`.
- [x] Test `test_queue_rows_can_be_reordered_removed_and_cleared` in `tests/test_edge_return_tab.py`: after adding rows for A, B, C, moving C up once, then removing the selected row, the list widget's texts equal `row_label` of the remaining rows in the new order and `tab._edge_queue` matches; Clear leaves both empty.
- [x] Test `test_a_failed_axis_is_skipped_for_the_rest_of_the_queue` in `tests/test_edge_return_tab.py` (fake worker): rows B, D, B where the first B run fails: the D row runs, the second B row does not build a worker, the console has `# Queue row 3/3 skipped: axis B stopped earlier`, and the failed run's CSV has its message in `run_end_reason`.
- [x] Test `test_cancel_stops_the_queue_after_the_current_run` in `tests/test_edge_return_tab.py` (fake worker that does not finish on `start`): clicking `btn_edge_queue_run` again during row 1 calls the worker's `cancel`; when that worker then reports done, no further worker is built, the console has `# Queue cancelled:`, and the queue's buttons and the axis's motion controls are enabled again.

**What tests may fake:** the edge-return worker. `edge_return_queue`, the tab, its widgets and the CSV writer are real; CSVs go to `tmp_path`.

**Out of scope:** paired rows (185); saving the queue between app sessions; editing a row in place (remove and re-add); any pass/fail judgement of a run.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_queue.py tests/test_edge_return_tab.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-03:** Implemented `src/rbl/services/edge_return_queue.py` (`EdgeReturnQueueRow`, `row_label`, `axes_to_run`) and the queue list, controls, runner, and failed-axis/cancel handling in `MotorTab` (`src/rbl/gui/motor_tab.py`). Covered by `test_axes_to_run_leaves_out_failed_axes` (`tests/test_edge_return_queue.py`) and the four queue tests in `tests/test_edge_return_tab.py`. Local gates (`ruff`, `check_tests_first.py`, `type_gate.py`, and 12 selected test files = 269 tests) passed. Bench verification of the queue on the real Galil is tracked in ticket 186.
