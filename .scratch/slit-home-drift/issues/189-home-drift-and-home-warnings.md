# 189: Home drift and home warnings

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 187 (`is_stall` and `STALL_THRESHOLD_COUNTS`), 188 (one home pass: same function)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 4, 5, 6, 7; Implementation Decisions: "One home pass", "Home drift")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 1 and 2), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_workers.py` (`AxisHomeRoutine.run` as ticket 188 left it, `HomingWorker`, `AutoHomeAllWorker`), `src/rbl/hardware/stall.py` (`is_stall`), `src/rbl/gui/motor_tab.py` (`AxisControls._start_homing`, `AxisControls._on_homing_done`, `MotorTab._start_auto_home`, `_on_auto_axis_finished`, `_on_auto_home_done`), `src/rbl/state/motor_control.py` (`is_zeroed`), `tests/test_auto_home.py` (`TestHmHoming`, `TestHomeButton`, `test_auto_home_failure_dialog_lists_each_failed_axis` for how a `QMessageBox.warning` is faked), `tests/sim_slit.py` (`slip_on_home`).

## What to build

Glossary terms: **Home drift**, **Stall**, **Zeroed** (`CONTEXT.md`, Slit motion).

A home of an axis that is already zeroed reads how far the count had wandered before it redefines zero. The result is kept as values, not only as a message, so the GUI and the homing log (ticket 190) use the same numbers.

1. In `galil_workers.py`, a frozen dataclass `HomeResult` with fields `axis: str`, `success: bool`, `message: str`, `stop_counts: int | None`, `stop_code: int | None`, `home_drift_counts: int | None`, `warnings: tuple[str, ...]`.
2. `AxisHomeRoutine.__init__` gains the keyword argument `zeroed: bool = False`. `run()` still returns `(success, message)` (every existing caller and test unpacks two values), and also sets `self.result: HomeResult` before returning, on every path including failures and exceptions. On failure, `stop_counts`, `stop_code` and `home_drift_counts` are whatever was read before the failure, else `None`.
3. After `home_move` succeeds and **before** `define_zero`: `stop = get_position` (that is what `home_move` returns), `code = get_stop_code`, `sw = get_switch_states`. If `zeroed`, `home_drift_counts = stop`, else `None`. Warnings, in this order:
   - if `not sw["reverse_switch"]`: `f"{axis}: home switch tripped but reverse limit clear at the stop (stop code {code})"`
   - if `zeroed` and `is_stall(0, stop)`: `f"{axis}: home drift {stop:+d} cts is over stall size ({SC.STALL_THRESHOLD_COUNTS} cts) — check for a stall"`

   Zero is set in every case. Warnings never fail the home.
4. Success message: when not zeroed, exactly ticket 188's `f"{axis}: homed — stop at {stop} cts (stop code {code}), DP=0"`. When zeroed: `f"{axis}: homed — stop at {stop} cts (stop code {code}), home drift {stop:+d} cts ({mm:+.3f} mm), DP=0"` with `mm = stop / SC.STEPS_PER_MM[axis]`. Each warning is appended as `f" — ⚠ {warning}"`.
5. `HomingWorker(galil, axis, parent=None, zeroed=False)` gains `result = Signal(object)`, emitted with `routine.result` just before `done`. `AutoHomeAllWorker(..., zeroed_axes: frozenset[str] = frozenset())` passes `zeroed=axis in zeroed_axes` to each routine, and gains `axis_result = Signal(str, object)`, emitted just before `axis_finished`.
6. GUI: `AxisControls._start_homing` passes `zeroed=self.beamline.is_zeroed(self.axis)`. `MotorTab._start_auto_home` passes `zeroed_axes=frozenset(a for a in SC.AXIS_LETTERS if self.beamline.is_zeroed(a))`. A single-axis home whose result has a stall-size warning shows `QMessageBox.warning(self, "Large home drift", <that warning>)` after logging. In Auto-Home, an axis with any warning shows panel status `"Homed ⚠"` with role `theme.WARN` (else `"Homed ✓"` as today). Every stall-size warning from the run is collected and shown after the run in one `QMessageBox.warning(self, "Auto-home: large home drift", "\n".join(warnings))`, also when the run succeeded. Auto-Home carries on after a warning.

## Acceptance criteria

- [x] Test `test_a_zeroed_axis_reads_its_home_drift_before_zero` in `tests/test_auto_home.py`: on `SimGalil(slip_on_home={2: 8})`, axis C is homed once with `zeroed=False` (result `home_drift_counts is None`), moved out with `sim.move_relative("C", 2000)`, then homed with `zeroed=True`. The second result has `home_drift_counts == -8`, `stop_counts == -8`, `stop_code == 3`, `success is True`, and a message containing `"home drift -8 cts (-0.013 mm)"`. In `sim.calls`, the last `get_position` for C before the second `define_zero` comes after the second `home`.
- [x] Test `test_a_stall_size_home_drift_warns_and_still_zeroes` in `tests/test_auto_home.py`: the same setup with `slip_on_home={2: 1500}` gives `success is True`, `home_drift_counts == -1500`, `warnings == ("C: home drift -1500 cts is over stall size (1000 cts) — check for a stall",)`, and `zeroed_at` has two entries.
- [x] Test `test_a_home_with_the_reverse_limit_clear_is_accepted_with_a_warning` in `tests/test_auto_home.py`: on `SimGalil(trip_at=-3, release_at=6, reverse_trip_at=-53, reverse_release_at=-44)`, C homes with `success is True`, `stop_code == 10`, `zeroed_at == [-3]`, and `warnings == ("C: home switch tripped but reverse limit clear at the stop (stop code 10)",)`.
- [x] Test `test_auto_home_passes_zeroed_axes_and_reports_each_result` in `tests/test_auto_home.py`: `AutoHomeAllWorker(SimGalil(), ["A", "C"], zeroed_axes=frozenset({"C"}))`, run synchronously, emits `axis_result` for A then C. A's `HomeResult.home_drift_counts is None` and C's is an `int`, each emitted before that axis's `axis_finished`.
- [x] Test `test_a_large_home_drift_shows_one_warning_dialog_after_auto_home` in `tests/test_auto_home.py` (through the `tab` fixture, with the worker's signals driven by hand and `QMessageBox.warning` monkeypatched): after `axis_result` for A carries a stall-size warning and `done(True, ...)` arrives, exactly one warning dialog titled `"Auto-home: large home drift"` was shown with that warning as its body, and A's panel status reads `"Homed ⚠"`.

**What tests may fake:** the Galil (`SimGalil`; the `_galil` MagicMock), `QMessageBox.warning`, the Auto-Home worker's thread (call `run()` synchronously or emit its signals by hand). `AxisHomeRoutine`, `HomeResult` and `MotorTab` are real.

**Out of scope:** writing anything to disk (the homing log is ticket 190); estimated drift (201); pairing (192); changing which way any switch reads or trips; `HV`.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_auto_home.py tests/test_edge_return_routine.py tests/test_switch_map_tab.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Implemented (PR #273)

**Built:**
- `src/rbl/hardware/galil_workers.py`: added frozen `HomeResult` dataclass; updated `AxisHomeRoutine` (`zeroed: bool = False`) to read `home_drift_counts` before `define_zero`, record reverse-limit-clear and stall-size home-drift warnings without failing or skipping zeroing, format drift and warnings into the message, and set `self.result` on every return path (including failures and exceptions); updated `HomingWorker` (`zeroed`, `result = Signal(object)`) and `AutoHomeAllWorker` (`zeroed_axes`, `axis_result = Signal(str, object)`).
- `src/rbl/gui/motor_tab.py`: wired `Beamline.is_zeroed` into `AxisControls._start_homing` and `MotorTab._start_auto_home`; added `"Large home drift"` warning dialog after logging on single-axis stall-size drift, `"Homed ⚠"` (`theme.WARN`) panel status on any warning in Auto-Home, and collected Auto-Home stall-size warnings into one `"Auto-home: large home drift"` dialog after the run (including when the run succeeded).

**Proving tests (`tests/test_auto_home.py`):**
- Criterion 1: `TestHmHoming::test_a_zeroed_axis_reads_its_home_drift_before_zero`
- Criterion 2: `TestHmHoming::test_a_stall_size_home_drift_warns_and_still_zeroes`
- Criterion 3: `TestHmHoming::test_a_home_with_the_reverse_limit_clear_is_accepted_with_a_warning`
- Criterion 4: `TestAutoHomeAllWorker::test_auto_home_passes_zeroed_axes_and_reports_each_result`
- Criterion 5: `TestMotorTabAutoHome::test_a_large_home_drift_shows_one_warning_dialog_after_auto_home`
- Additional coverage: `test_routine_sets_result_on_failure_and_exception`, `test_homing_worker_emits_result_before_done`, `test_auto_home_passes_zeroed_axes_and_collects_multiple_stall_warnings`, `test_single_axis_home_passes_zeroed_and_warns_after_logging`.
