# 195: A stall ends an edge-return run

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 187 (`is_stall`), 193 (same reading, routine loop and CSV writer: `stop_code`)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 20, 25; Implementation Decisions: "Stall detection")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 8), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_workers.py` (`EdgeReturnRoutine.run` as ticket 193 left it), `src/rbl/hardware/edge_return.py` (`EdgeReturnReading`), `src/rbl/hardware/stall.py`, `src/rbl/services/edge_return_writer.py`, `tests/sim_slit.py` (`slip_on_home`), `tests/test_edge_return_routine.py` (`test_edge_return_shows_a_lost_step` for a scripted slip).

## What to build

Glossary term: **Stall** (`CONTEXT.md`).

In run `D_20261203_153313`, axis D lost about 28,900 counts in one cycle, and every cycle was still reported `completed`. After this ticket, the routine stops at the stalled cycle and says so in a way the caller can read without parsing text.

1. `EdgeReturnReading` gains `stall: bool = field(default=False, compare=False)`, as the last field.
2. `EdgeReturnRoutine.run`: after `home_move` returns this cycle's stop (and after ticket 193's stop-code read), if there is a previous reading and `is_stall(previous.stop_counts, stop)`, the routine does **not** creep or sweep to the release edge (that would move the axis after a stall). It appends `EdgeReturnReading(stop, stop, edge_lo_counts=None, edge_hi_counts=None, ended_at=self._clock(), stop_code=code, stall=True)` and returns `(False, msg, readings)` with exactly
   `msg = f"{axis}: stall on cycle {k}/{self.cycles} — stop at {stop} cts, {stop - previous.stop_counts:+d} cts from the cycle before (over {SC.STALL_THRESHOLD_COUNTS}) — run stopped"`.
   It never calls `stop`, `define_zero` or `define_encoder_zero` for a stall.
3. `write_edge_return_csv`: for a reading with `stall=True`, the `edge_counts`, `edge_delta_from_first_counts`, `edge_lo_counts` and `edge_hi_counts` cells are empty. Everything else is written as usual. The caller already puts the message in `run_end_reason`.
4. The module docstring of `galil_workers.py` (edge-return section) gains one sentence on the stall stop and why (ADR 0012 decision 8).

## Acceptance criteria

- [x] Test `test_edge_return_stops_on_a_stall_and_flags_the_reading` in `tests/test_edge_return_routine.py`: on `SimGalil(trip_at=-3, release_at=6, slip_on_home={3: 5000})`, a 5-cycle run on A returns `ok is False`. It has exactly 3 readings: the first two with `stall is False` and the third with `stall is True` and `stop_counts` 5000 below the second's. The message equals the format in step 2.
- [x] Test `test_a_stalled_cycle_moves_nothing_after_its_stop` in `tests/test_edge_return_routine.py`: in the same run, `sim.calls` holds no `move_relative`, `sample_home_sweep`, `home`, `define_zero` or `define_encoder_zero` after the third `home` call. The same holds with `creep_mode="sweep"`.
- [x] Test `test_a_slip_under_the_threshold_is_not_a_stall` in `tests/test_edge_return_routine.py`: with `slip_on_home={3: 999}`, the 5-cycle run returns `ok is True` with 5 readings, none flagged.
- [x] Test `test_edge_return_csv_blanks_the_edge_cells_of_a_stall_row` in `tests/test_edge_return_writer.py`: a run of `[EdgeReturnReading(-12, 6), EdgeReturnReading(-5012, -5012, stall=True)]` reads back (with `csv.DictReader`) with the second row's `stop_counts` `"-5012"` and its four edge cells `""`.

**What tests may fake:** the Galil (`SimGalil`). The routine, `is_stall` and the writer are real; CSVs go to `tmp_path`.

**Out of scope:** what the tab and the queue do about a stall (ticket 196); the stroke test (197); any change to lost-step analysis (`is_lost_step_jump`).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_routine.py tests/test_edge_return_writer.py tests/test_edge_return_tab.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16:** Implemented stall detection and immediate run stop in `EdgeReturnRoutine.run` (`src/rbl/hardware/galil_workers.py`), added `stall: bool = field(default=False, compare=False)` to `EdgeReturnReading` (`src/rbl/hardware/edge_return.py`), blanked the four edge cells on stall rows in `write_edge_return_csv` (`src/rbl/services/edge_return_writer.py`), and documented the stall stop in `galil_workers.py`.
  - Criterion 1 proved by `tests/test_edge_return_routine.py::test_edge_return_stops_on_a_stall_and_flags_the_reading`.
  - Criterion 2 proved by `tests/test_edge_return_routine.py::test_a_stalled_cycle_moves_nothing_after_its_stop`.
  - Criterion 3 proved by `tests/test_edge_return_routine.py::test_a_slip_under_the_threshold_is_not_a_stall`.
  - Criterion 4 proved by `tests/test_edge_return_writer.py::test_edge_return_csv_blanks_the_edge_cells_of_a_stall_row`.
  - PR #272 CI (`lint` and `test (3.14)`) passed.
