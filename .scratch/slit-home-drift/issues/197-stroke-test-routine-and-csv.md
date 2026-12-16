# 197: Stroke test routine, a realistic forward limit in the simulator, and the stroke CSV

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 187 (`is_stall`)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 15, 16, 17, 20; Implementation Decisions: "Stroke test routine", "Stall detection", "Edge-return CSV ... Stroke-test CSV"; Testing Decisions: "Simulated controller")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 7 and 8), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_workers.py` (`EdgeReturnRoutine` and `EdgeReturnWorker`: copy their shape; `AxisHomeRoutine.wait_at_rest`, `_restore_speeds`), `src/rbl/hardware/edge_return.py` (`EdgeReturnReading`), `src/rbl/hardware/stall.py`, `src/rbl/services/edge_return_writer.py` (copy its shape), `tests/sim_slit.py` (all of it: `SimSlit._apply_delta`, `_update_switches`, `SimGalil.move_relative`, `get_switch_states`, `home`, `slip_on_home`), `tests/test_sim_galil_home.py`, `tests/test_edge_return_routine.py`.

## What to build

Glossary terms: **Stroke test**, **Forward stop** / **Reverse stop**, **Stall** (`CONTEXT.md`).

The stroke test moves an axis from limit to limit at 1800 cps, so each leg runs between two switches that do not move. It never homes and never redefines zero. The developer wants the simulated test as close to the bench as possible, so the simulator gets a forward limit that behaves like the real one.

**Simulator (`tests/sim_slit.py`)**: every new `SimSlit` keyword defaults to "off". With the defaults, nothing an existing test sees changes.

1. `forward_trip_at: int | None = None` and `forward_release_at: int | None = None` (when `None` but a trip is set, it is `forward_trip_at - 9`), physical positions with hysteresis like the home switch. `forward_tripped` is updated in `_update_switches`, and `SimGalil.get_switch_states` returns it as `"forward_switch"`.
2. `decel_counts_per_sec2: int | None = None`: when set, a move that a limit ends keeps going `int(speed ** 2 / (2 * decel_counts_per_sec2))` counts past the trip point, capped by the counts left in the move. `speed` is the slit's last `set_speed`. With `DC` 25600 at 1800 cps that is 63 counts, as on the bench (ADR 0012).
3. `forward_soft_limit: int | None = None`, in commanded counts (`rp`), like the controller's burned `FL`: a positive move stops where `rp` reaches it (plus the same decel overshoot), with stop code 2 and the forward switch **clear**. That is how a real `FL` stop looks.
4. A positive `move_relative` steps one count at a time when any of the three above is set. It stops at the forward limit (stop code 2) or at the soft limit (code 2). A positive move that starts with the forward limit tripped raises `GalilError("BG", "22 Begin not possible due to limit switch", 22)`, as the controller does. A negative move that the reverse limit ends gets the decel overshoot when `decel_counts_per_sec2` is set.
5. `slip_on_move: dict[int, int] | None = None`: after the slit's n-th `move_relative` (1-based), the jaw is short by that many counts. For a positive move, `offset += value`; for a negative move, `offset -= value` (the commanded position is ahead of the jaw in the direction of travel). A value of thousands scripts a stall.

**Routine** (`src/rbl/hardware/galil_workers.py`, beside `EdgeReturnRoutine`; module docstring gains a STROKE TEST section):

6. `src/rbl/config/hardware_config.py`: `STROKE_TEST_SPEED_COUNTS_PER_SEC = 1800`, `STROKE_TEST_MOVE_COUNTS = 100_000` (longer than any slit's travel; a limit ends every leg), `STROKE_TEST_LEG_TIMEOUT_S = 90.0`, `STROKE_TEST_DEFAULT_CYCLES = 10`, with a comment naming ADR 0012 decision 7.
7. New `src/rbl/hardware/stroke_test.py`: frozen dataclass `StrokeReading` with `forward_stop_counts: int`, `forward_stop_code: int`, `reverse_stop_counts: int | None`, `reverse_stop_code: int | None`, `stall: bool = field(default=False, compare=False)`, `ended_at: datetime | None = field(default=None, compare=False)`.
8. `StrokeTestRoutine(galil, axis, cycles, progress=None, cancelled=None, clock=datetime.now)` with `run() -> tuple[bool, str, list[StrokeReading]]`, which never raises. It never calls `home`, `define_zero` or `define_encoder_zero`. It uses an `AxisHomeRoutine(g, axis, progress, cancelled)` only for `wait_at_rest` and `_restore_speeds` (in `finally`).
   - If the forward limit reads tripped at the start: return `(False, f"{axis}: on the forward limit — move it off before a stroke test", [])`. Nothing moves.
   - Each cycle k: if cancelled, return `(False, f"{axis}: stroke test cancelled after {k - 1} cycles", readings)`. Otherwise:
     - **Out leg:** `set_speed(axis, 1800)`, `move_relative(axis, +STROKE_TEST_MOVE_COUNTS)`, `wait_at_rest(timeout=STROKE_TEST_LEG_TIMEOUT_S)`. On a cancel, call `stop(axis)` and return the cancel message. On a timeout, return `f"{axis}: timeout on the out leg of cycle {k}/{cycles}"`. Then read switches, `get_stop_code` and `get_position`. If the forward switch is not tripped, return `(False, f"{axis}: out leg of cycle {k} came to rest at {pos} cts without the forward limit (stop code {code}) — check the soft limit FL", readings)`.
     - **Stall check:** if a previous reading exists and `is_stall(previous.forward_stop_counts, fwd)`, append `StrokeReading(fwd, fcode, None, None, stall=True, ended_at=clock())` and return `(False, f"{axis}: stall on cycle {k}/{cycles} — forward stop at {fwd} cts, {fwd - previous.forward_stop_counts:+d} cts from the cycle before (over {SC.STALL_THRESHOLD_COUNTS}) — run stopped", readings)`.
     - **In leg:** the same with `-STROKE_TEST_MOVE_COUNTS`, the reverse switch and the word "in", and the failure text `"... without the reverse limit (stop code {code})"`. The reverse stall check against `previous.reverse_stop_counts` uses the word `reverse` and appends the complete reading with `stall=True`.
     - Otherwise append the reading and emit progress `f"{axis}: cycle {k}/{cycles} — forward stop {fwd} cts, reverse stop {rev} cts"`.
   - On success: `(True, f"{axis}: {cycles} stroke cycles at 1800 cps", readings)`.
9. `StrokeTestWorker(QThread)` with `progress = Signal(str)`, `done = Signal(bool, str, list)`, `cancel()`, constructor `(galil, axis, cycles=SC.STROKE_TEST_DEFAULT_CYCLES, parent=None)`, shaped like `EdgeReturnWorker`.

**Writer:** new `src/rbl/services/stroke_test_writer.py`, shaped like `edge_return_writer.py`.

10. `STROKE_CSV_COLUMNS = ["axis", "slit", "speed_cps", "cycle", "forward_stop_counts", "forward_stop_code", "reverse_stop_counts", "reverse_stop_code", "stall", "paired_axis", "cycle_end_time", "run_end_reason"]`. Ticket 200's analysis reads these exact names.
11. `write_stroke_test_csv(axis_letter, readings, directory=None, now=None, *, speed_cps=SC.STROKE_TEST_SPEED_COUNTS_PER_SEC, paired_axis="", run_end_reason="") -> Path` writes `stroke_test_{axis}_{now:%Y%m%d_%H%M%S}.csv` under `paths.HOMING_DIR` (read at call time), one row per reading. `stall` is `"1"` or `"0"`, and `None` is an empty cell.

## Acceptance criteria

- [x] Test `test_sim_forward_limit_stops_a_long_move_with_decel_overshoot` in `tests/test_sim_galil_home.py`: on `SimGalil(axes="C", start_at=0, trip_at=-3, release_at=6, reverse_trip_at=-10, reverse_release_at=-2, forward_trip_at=15000, decel_counts_per_sec2=25600)` after `sim.set_speed("C", 1800)`, `move_relative("C", 100000)` leaves `get_position("C") == 15063`, stop code 2 and `forward_switch` tripped. A second positive move raises `GalilError` with code 22. `move_relative("C", -100000)` leaves position `-73`, stop code 3, `forward_switch` clear and `reverse_switch` tripped.
- [x] Test `test_sim_soft_limit_stops_a_move_with_the_switch_clear` in `tests/test_sim_galil_home.py`: the same slit with `forward_soft_limit=12000` stops a `+100000` move at `12063` with stop code 2 and `forward_switch` clear.
- [x] Test `test_stroke_test_records_both_stops_each_cycle` in `tests/test_stroke_test_routine.py` (new file): on the slit from the first criterion, `StrokeTestRoutine(sim, "C", 3).run()` returns `(True, "C: 3 stroke cycles at 1800 cps", readings)` with three `StrokeReading(15063, 2, -73, 3)`. Every `set_speed` in `sim.calls` is 1800, and there is no `home`, `define_zero` or `define_encoder_zero` call.
- [x] Test `test_stroke_test_fails_on_a_soft_limit_stop` in `tests/test_stroke_test_routine.py`: with `forward_soft_limit=12000`, the run returns `ok is False`, no readings, and the message `"C: out leg of cycle 1 came to rest at 12063 cts without the forward limit (stop code 2) — check the soft limit FL"`.
- [x] Test `test_stroke_test_stops_on_a_stall` in `tests/test_stroke_test_routine.py`: with `slip_on_move={3: 5000}` (the second cycle's out leg), a 5-cycle run returns `ok is False` with 2 readings. The second has `stall is True`, `reverse_stop_counts is None` and a forward stop 5000 above the first's. `sim.calls` has no `move_relative` after the third.
- [x] Test `test_stroke_csv_columns_and_cells` in `tests/test_stroke_test_writer.py` (new file): `STROKE_CSV_COLUMNS` equals the list in step 10. Writing `[StrokeReading(15063, 2, -73, 3), StrokeReading(20063, 2, None, None, stall=True)]` for axis C with `paired_axis="A"` and `run_end_reason="x"` into `tmp_path` reads back (with `csv.DictReader`) as rows with `slit` `"Y+"`, `speed_cps` `"1800"`, cycles `"1"` and `"2"`, stall `"0"` then `"1"`, the second row's reverse cells `""`, and `paired_axis` `"A"` on both.

**What tests may fake:** the Galil, and only with `SimGalil` (the realistic slit above, not a MagicMock), so the routine is tested against limit behaviour like the bench's. Files go to `tmp_path`. The routine, the readings and the writer are real.

**Out of scope:** any widget, the queue, pairing (ticket 198); the slip-rate maths (200); homing or zeroing in any form; any change to which way the limit or home switches read in the real driver (`get_switch_states`, `HOME_SWITCH_TRIPPED_IS_LOW`, `CN`); any change to `jog_start` in the simulator.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_sim_galil_home.py tests/test_stroke_test_routine.py tests/test_stroke_test_writer.py tests/test_edge_return_routine.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Done (PR #271)

Built:
- Extended `tests/sim_slit.py` (`SimSlit` / `SimGalil`) with optional `forward_trip_at`, `forward_release_at`, `decel_counts_per_sec2`, `forward_soft_limit`, and `slip_on_move` (all defaulting to off).
- Added stroke-test constants (`STROKE_TEST_SPEED_COUNTS_PER_SEC`, `STROKE_TEST_MOVE_COUNTS`, `STROKE_TEST_LEG_TIMEOUT_S`, `STROKE_TEST_DEFAULT_CYCLES`) to `src/rbl/config/hardware_config.py`.
- Created `src/rbl/hardware/stroke_test.py` (`StrokeReading`) and added `StrokeTestRoutine` and `StrokeTestWorker` to `src/rbl/hardware/galil_workers.py`.
- Created `src/rbl/services/stroke_test_writer.py` (`STROKE_CSV_COLUMNS`, `write_stroke_test_csv`).

Proving tests (all passing locally and in CI on PR #271):
- Forward limit + decel overshoot + GalilError 22 + reverse limit: `tests/test_sim_galil_home.py::test_sim_forward_limit_stops_a_long_move_with_decel_overshoot`
- Soft limit `FL` stop with switch clear: `tests/test_sim_galil_home.py::test_sim_soft_limit_stops_a_move_with_the_switch_clear`
- Stroke test records both stops at 1800 cps without homing/zeroing: `tests/test_stroke_test_routine.py::test_stroke_test_records_both_stops_each_cycle`
- Stroke test fails cleanly on soft-limit stop: `tests/test_stroke_test_routine.py::test_stroke_test_fails_on_a_soft_limit_stop`
- Stroke test stops on a stall with `stall=True` and `reverse_stop_counts=None`: `tests/test_stroke_test_routine.py::test_stroke_test_stops_on_a_stall`
- Stroke CSV columns and cell values: `tests/test_stroke_test_writer.py::test_stroke_csv_columns_and_cells`
