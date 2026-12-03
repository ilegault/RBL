# 183: Sweep creep: find the release edge in one move out and record its bracket

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 182 (the bracket fields on `EdgeReturnReading`, the CSV columns, `cbo_edge_out_speed` in the same box)

**Spec:** `.scratch/edge-return-speedup/spec.md` (user stories 2, 3)
**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (decision 2), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_driver.py` (`GalilController.get_switch_states` for how `_HM` is decoded with `SC.HOME_SWITCH_TRIPPED_IS_LOW`, `get_step_count`, `is_moving`, `move_relative`, `stop`), `src/rbl/hardware/galil_workers.py` (`AxisHomeRoutine.creep_to_release`, `wait_at_rest`, `EdgeReturnRoutine.run`), `tests/sim_slit.py` (`SimSlit`, `SimGalil._record`, `SimGalil.move_relative` and its `pending_delta` lag), `tests/test_galil_protocol.py` (its fake socket), `tests/test_edge_return_routine.py`, `tests/test_edge_return_tab.py`.

## What to build

Glossary terms: **Sweep creep**, **Step creep**, **Edge bracket** (`CONTEXT.md`, Slit motion).

1. `src/rbl/hardware/galil_driver.py`: a module-level pure function `parse_sweep_sample(reply: str) -> tuple[bool, int, bool]` that takes the reply to `MG _HMx, _TDx, _BGx` (three numbers separated by whitespace, e.g. ` 0.0000 -1185.0000 1.0000`) and returns `(home_tripped, step_count, moving)`, decoding the home switch exactly as `get_switch_states` does (`SC.HOME_SWITCH_TRIPPED_IS_LOW`), step count rounded to int, moving = value > 0.5. Any reply that is not exactly three numbers raises `ValueError` naming the reply. It is pure, outside the class, so the decoding is tested without a socket. `GalilController.sample_home_sweep(axis) -> tuple[bool, int, bool]` sends `MG _HM{axis}, _TD{axis}, _BG{axis}` with one `cmd` call and returns `parse_sweep_sample` of the reply. One query is a requirement: the switch state and the step count must come from the same controller reply.
2. `src/rbl/hardware/galil_workers.py`: `AxisHomeRoutine.sweep_to_release(speed) -> tuple[bool, str, tuple[int, int] | None]`. It reads `lo = get_position` (the stop position, at rest, switch tripped), `set_speed(speed)`, `move_relative(axis, SC.HOME_CREEP_MAX_COUNTS)`, then loops on `sample_home_sweep` with no sleep between samples (each sample is one round trip). On a tripped sample, `lo` becomes its step count. On the first clear sample, `hi` is its step count; it calls `stop(axis)`, then `wait_at_rest`, and returns `(True, "", (lo, hi))`. If a sample shows not moving and still tripped, it calls `wait_at_rest`, then samples once more: clear → that sample's step count is `hi`; still tripped → returns `False` with exactly `f"{axis}: home switch did not release within {SC.HOME_CREEP_MAX_COUNTS} counts — check the sensor"` (the Step creep's text). Cancelled → `stop(axis)` and `f"{axis}: cancelled while sweeping off the home switch"`. A 60 s deadline → `stop(axis)` and `f"{axis}: timeout while sweeping off the home switch"`. It never calls `define_zero` or `define_encoder_zero`.
3. `EdgeReturnRoutine.__init__` (and `EdgeReturnWorker`) gain keyword `creep_mode: str = "step"`; anything other than `"step"` or `"sweep"` raises `ValueError`. In `run`, `"step"` is today's `creep_to_release` path from ticket 182, unchanged. `"sweep"` calls `sweep_to_release(self.approach_speed)` and builds `EdgeReturnReading(stop, hi, edge_lo_counts=lo, edge_hi_counts=hi, ended_at=...)`. The success message adds `, sweep` after the speed in Sweep mode only, so Step mode's message is unchanged.
4. `tests/sim_slit.py`: `SimSlit` gains `sweep_counts_per_sample: int = 0`. `SimGalil.sample_home_sweep(axis)` models a move in flight: when the slit's `sweep_counts_per_sample` is above 0, a positive `move_relative` on it becomes an in-flight move that each `sample_home_sweep` advances by that many counts (one count at a time through `_step_by`, so hysteresis applies) and reports `moving` while counts remain; `stop(axis)` drops what remains; any other recorded call finishes the in-flight move at once, as `pending_delta` is finished today. With `sweep_counts_per_sample == 0` (the default) nothing about the sim changes, which is what keeps every existing sim test passing.
5. `MotorTab._build_edge_return_box`: a `NoScrollComboBox` named `cbo_edge_creep`, labelled `Creep`, after `cbo_edge_out_speed`, with exactly two items: `Sweep` (data `"sweep"`) then `Step (one count at a time)` (data `"step"`). Index 0 at start. Tooltip: `How the test finds where the home switch releases. Sweep moves out continuously and records the two positions the edge lies between; Step moves one count at a time and reads at rest.` Disabled while a run is in progress, like `cbo_edge_out_speed`. `_on_edge_run_clicked` passes `creep_mode=self.cbo_edge_creep.currentData()` to the worker and appends `, <mode> creep` to the console start line. `_on_edge_return_done` writes that mode to the CSV instead of the fixed `"step"`.

## Acceptance criteria

- [x] Test `test_parse_sweep_sample_reads_switch_steps_and_motion` in `tests/test_galil_protocol.py`: `parse_sweep_sample` decodes tripped and clear switch values per `SC.HOME_SWITCH_TRIPPED_IS_LOW`, returns the step count as an int (`-1185.0000` → `-1185`) and the moving flag; a two-number reply raises `ValueError`. With the protocol tests' fake socket, `sample_home_sweep("C")` sends exactly `MG _HMC, _TDC, _BGC` once.
- [x] Test `test_sweep_brackets_the_release_edge` in `tests/test_edge_return_routine.py` (`SimGalil(trip_at=-3, release_at=6, start_at=2000, sweep_counts_per_sample=3)`, real routine, `creep_mode="sweep"`, 3 cycles): every reading has `edge_lo_counts` < 6 ≤ `edge_hi_counts`, `edge_hi_counts - edge_lo_counts` ≤ 3, `edge_counts == edge_hi_counts`, and no reading came from a `creep_to_release` call (no `("move_relative", ("A", 1))` in `sim.calls`).
- [x] Test `test_sweep_fails_when_the_switch_never_releases` in `tests/test_edge_return_routine.py` (`SimGalil` with `release_at` beyond 400 counts out, `sweep_counts_per_sample=50`): the run returns `False` with the exact "did not release within 400 counts — check the sensor" message, no zero is defined, and the readings from earlier cycles are kept.
- [x] Test `test_sweep_cancel_stops_the_axis` in `tests/test_edge_return_routine.py`: cancelling during a sweep returns the "cancelled while sweeping off the home switch" message and `("stop", ("A",))` is in `sim.calls` after the sweep's `move_relative`.
- [x] Test `test_creep_choice_reaches_the_worker_and_the_csv` in `tests/test_edge_return_tab.py` (fake worker): with `cbo_edge_creep` at index 0 the worker gets `creep_mode="sweep"`, the console start line ends `sweep creep`, and every CSV row's `creep_mode` is `sweep`; at index 1 they are `step`.

**What tests may fake:** the edge-return worker in tab tests; the socket in protocol tests (the existing fake). `parse_sweep_sample`, the routine, `SimGalil` and the writer are real. `time.sleep` is patched out as the routine tests already do.

**Out of scope:** any change to the Step creep or `wait_at_rest`; the queue (184); paired runs (185); a sweep anywhere in homing.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_galil_protocol.py tests/test_edge_return_routine.py tests/test_edge_return_tab.py tests/test_edge_return_writer.py tests/test_sim_galil_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

2026-12-03: Implemented Sweep creep (`parse_sweep_sample`, `GalilController.sample_home_sweep`, `AxisHomeRoutine.sweep_to_release`, `creep_mode` on `EdgeReturnRoutine`/`EdgeReturnWorker`, `SimSlit.sweep_counts_per_sample` + `SimGalil.sample_home_sweep`, and `MotorTab.cbo_edge_creep`). Covered by `test_parse_sweep_sample_reads_switch_steps_and_motion`, `test_sweep_brackets_the_release_edge`, `test_sweep_fails_when_the_switch_never_releases`, `test_sweep_cancel_stops_the_axis`, and `test_creep_choice_reaches_the_worker_and_the_csv`. Bench verification of sweep brackets on live hardware remains in ticket 186.
