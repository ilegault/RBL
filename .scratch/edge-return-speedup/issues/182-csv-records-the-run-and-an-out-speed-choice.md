# 182: The edge-return CSV records how each run was taken, and the out speed becomes a choice

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/edge-return-speedup/spec.md` (user stories 1, 3, 7)
**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (decisions 1, 3), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/edge_return.py` (`EdgeReturnReading`), `src/rbl/hardware/galil_workers.py` (`EdgeReturnRoutine.__init__` and `run`, `EdgeReturnWorker`, `AxisHomeRoutine.creep_to_release`, `AxisHomeRoutine.pre_home_move` for how 1800 cps is named), `src/rbl/services/edge_return_writer.py` (`CSV_COLUMNS`, `write_edge_return_csv`), `src/rbl/gui/motor_tab.py` (`_build_edge_return_box`, `_on_edge_run_clicked`, `_on_edge_return_done`, `_finish_edge_return`, `_update_approach_speed_enabled`), `tests/test_edge_return_writer.py`, `tests/test_edge_return_routine.py` (the `SimGalil` tests, e.g. test_edge_return_moves_out_at_the_approach_speed), `tests/test_edge_return_tab.py` (`_fake_worker`, the `tab` fixture).

## What to build

Glossary terms: **Out speed**, **Edge bracket**, **Step creep** (`CONTEXT.md`, Slit motion).

1. `EdgeReturnReading` (in `src/rbl/hardware/edge_return.py`) gains three fields after `edge_counts`, all `dataclasses.field(default=None, compare=False)`: `edge_lo_counts: int | None`, `edge_hi_counts: int | None`, `ended_at: datetime | None`. `compare=False` is a requirement: every existing test compares readings with `EdgeReturnReading(stop, edge)` and must keep passing unchanged.
2. `EdgeReturnRoutine.__init__` gains keyword `out_speed: int | None = None` and keyword `clock: Callable[[], datetime] = datetime.now`. In `run`, the out move uses `self.out_speed` when it is not `None`, otherwise the approach speed (today's behaviour, so existing routine tests pass unchanged). `HM` still runs at the approach speed. Each reading is built as `EdgeReturnReading(stop, edge, edge_lo_counts=edge - 1, edge_hi_counts=edge, ended_at=self._clock())`: in Step creep the count before the edge was read tripped at rest, so the bracket is (edge − 1, edge). `EdgeReturnWorker.__init__` gains the same `out_speed` keyword and passes it through.
3. `src/rbl/services/edge_return_writer.py`: `CSV_COLUMNS` keeps its 8 names in order and appends exactly `edge_lo_counts`, `edge_hi_counts`, `out_speed_cps`, `out_counts`, `creep_mode`, `paired_axis`, `cycle_end_time`, `run_end_reason`. `write_edge_return_csv` gains keyword-only parameters `out_speed_cps: int | None = None`, `out_counts: int | None = None`, `creep_mode: str = "step"`, `paired_axis: str = ""`, `run_end_reason: str = ""`, written on every row. `edge_lo_counts`/`edge_hi_counts` come from the reading, blank when `None`. `cycle_end_time` is `reading.ended_at.isoformat(timespec="seconds")`, blank when `None`. A `None` out speed or out-counts is written blank. The file name is unchanged.
4. `MotorTab._build_edge_return_box`: a new `NoScrollComboBox` named `cbo_edge_out_speed`, labelled `Out speed`, placed after the Out (counts) box, with exactly two items: `1800 cps (pre-home move speed)` with data `SC.DEFAULT_SPEED_COUNTS_PER_SEC`, then `Approach speed` with data `None`. Index 0 is selected at start. Its tooltip: `Speed of the move out before each HM. 1800 cps is what homing's pre-home move uses; Approach speed repeats runs taken before December 2026.` It is disabled while an edge-return run is in progress and re-enabled in `_finish_edge_return`.
5. `MotorTab._on_edge_run_clicked` passes `out_speed=self.cbo_edge_out_speed.currentData()` to `EdgeReturnWorker` and remembers it, with the out-counts. The console start line becomes `# Edge-return test on <axis> at <speed> cps, out at <out> cps` where `<out>` is the out speed actually used (the approach speed when `None` is chosen). `_on_edge_return_done` calls `write_edge_return_csv` with `out_speed_cps` = the out speed actually used, `out_counts`, `creep_mode="step"`, `paired_axis=""` and `run_end_reason` = `"completed"` when `ok`, else `msg`. Everything else in the done handler is unchanged (the CSV is still written only with two or more readings).

## Acceptance criteria

- [x] Test `test_out_speed_runs_the_move_out_but_not_hm` in `tests/test_edge_return_routine.py` (`SimGalil`, real routine): with approach speed 58 and `out_speed=1800`, the last `set_speed` for the axis before every `("move_relative", ("A", 2000))` call is 1800, and the last one before every `("home", ("A",))` call is 58.
- [x] Test `test_readings_carry_a_step_bracket_and_a_cycle_time` in `tests/test_edge_return_routine.py` (`SimGalil` with `trip_at=-3, release_at=6`, an injected `clock` returning fixed datetimes in turn): each reading has `edge_lo_counts == 5`, `edge_hi_counts == 6`, and `ended_at` equal to the clock value for that cycle.
- [x] Test `test_edge_return_csv_records_how_the_run_was_taken` in `tests/test_edge_return_writer.py`: writing two readings (with brackets and `ended_at` set) for axis D with `out_speed_cps=1800, out_counts=2000, creep_mode="step", paired_axis="", run_end_reason="completed"` gives a header equal to the 16 names in order and rows whose last eight fields are exactly `5,6,1800,2000,step,,2026-12-04T09:00:00,completed` (and the second reading's values). Also rewrite test_edge_return_csv_rows and test_edge_return_csv_has_stop_and_edge_columns in place, same names, for the 16-column header, keeping at least as many asserts each; readings built without brackets or times give blank `edge_lo_counts`, `edge_hi_counts` and `cycle_end_time` cells.
- [x] Test `test_out_speed_choice_reaches_the_worker_and_the_csv` in `tests/test_edge_return_tab.py` (fake worker): with `cbo_edge_out_speed` at index 0, the worker is built with `out_speed=1800`, the console has `out at 1800 cps`, and the CSV's `out_speed_cps` column is `1800` on every row; with index 1 and approach speed 40, the worker gets `out_speed=None` and the CSV says `40`. A failed run's CSV has the failure message in `run_end_reason`; a successful one has `completed`.
- [x] (no test: CI's full suite) No test is deleted. Every existing test in `tests/test_edge_return_routine.py` and `tests/test_edge_return_tab.py` passes unchanged except that `_fake_worker`'s `Fake.__init__` accepts and records the new keyword arguments.

**What tests may fake:** the edge-return worker in tab tests (real `done` signature); the clock. `SimGalil`, the routine, the writer and the tab are real; CSVs go to `tmp_path`.

**Out of scope:** Sweep creep (183), the queue (184), paired runs (185). `creep_mode` is always `step` and `paired_axis` always blank in this ticket. No change to homing, Auto-Home or the switch map.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return.py tests/test_edge_return_routine.py tests/test_edge_return_writer.py tests/test_edge_return_tab.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

2026-12-03: Implemented out-speed selection (`1800 cps` pre-home speed or `Approach speed`), step-mode edge brackets (`edge_lo_counts`, `edge_hi_counts`), per-cycle `ended_at` timestamps, and the 16-column edge-return CSV across `edge_return.py`, `galil_workers.py`, `edge_return_writer.py`, and `motor_tab.py`. Covered by `test_out_speed_runs_the_move_out_but_not_hm`, `test_readings_carry_a_step_bracket_and_a_cycle_time` (`tests/test_edge_return_routine.py`), `test_edge_return_csv_records_how_the_run_was_taken`, `test_edge_return_csv_rows`, `test_edge_return_csv_has_stop_and_edge_columns` (`tests/test_edge_return_writer.py`), and `test_out_speed_choice_reaches_the_worker_and_the_csv` (`tests/test_edge_return_tab.py`).
