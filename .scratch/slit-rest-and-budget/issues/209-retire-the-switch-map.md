# 209: Retire the switch map

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Deletes tests:** tests/test_switch_map.py::test_find_switch_edges_from_rows, tests/test_switch_map.py::test_switch_map_summary_line, tests/test_switch_map_routine.py::test_switch_map_finds_a_shared_switch, tests/test_switch_map_routine.py::test_switch_map_stops_at_the_cap_without_a_reverse_limit, tests/test_switch_map_routine.py::test_switch_map_steps_at_900, tests/test_switch_map_routine.py::test_switch_map_reads_switches_at_rest, tests/test_switch_map_tab.py::test_switch_map_box_shows_each_step_live, tests/test_switch_map_tab.py::test_switch_map_writes_its_csv_and_logs_it, tests/test_switch_map_tab.py::test_switch_map_refuses_while_homing, tests/test_switch_map_tab.py::test_homing_refuses_while_a_switch_map_runs, tests/test_switch_map_tab.py::test_switch_map_unlocks_after_a_failure, tests/test_switch_map_writer.py::test_switch_map_csv_rows

**Blocked by:** 208 (both edit `galil_workers.py` and `motor_tab.py`; this one lands second)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 2)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 6), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:**
- `src/rbl/hardware/galil_workers.py`: module docstring, the `from rbl.hardware.switch_map import` block, `AxisHomeRoutine.back_out_of_home` (its only caller is `SwitchMapRoutine`), `SwitchMapRoutine`, `SwitchMapWorker`
- `src/rbl/gui/motor_tab.py`: the `SWITCH MAP` section of the module docstring, the switch-map imports, `_build_switch_map_box` and the line that adds it, every use of `_switch_worker` (`_any_homing_active`, `_update_approach_speed_enabled`, the cancel-all handler, the switch-map run/row/done handlers)
- `src/rbl/config/hardware_config.py`: the `SWITCH_MAP_*` block, `HOME_START_BACKOFF_TRIES`, `HOME_START_BACKOFF_COUNTS`, and the comments naming the switch map

## What to build

The switch map was a one-off measurement (ADR 0009). ADR 0013 retires it so the rest pause has no exceptions. After this ticket the app has no switch map:
- no box on the Stepper Motors tab
- no routine or worker
- no CSV writer
- no constants

Its old CSVs stay on disk as history.

1. Delete `src/rbl/hardware/switch_map.py` and `src/rbl/services/switch_map_writer.py`.
2. **`galil_workers.py`:**
   - Delete `SwitchMapRoutine`, `SwitchMapWorker`, the `switch_map` imports and `AxisHomeRoutine.back_out_of_home`.
   - Update the module docstring: with Step creep (ticket 208) and the switch map gone, every slit motion command rests first.
3. **`hardware_config.py`:** delete every `SWITCH_MAP_*` constant, `HOME_START_BACKOFF_TRIES` and `HOME_START_BACKOFF_COUNTS`, and reword the comments that name the switch map.
4. **`motor_tab.py`:**
   - Delete the switch-map imports, `_build_switch_map_box` and the line that adds it, `_switch_worker`, the switch-map handlers and note text, and the `SWITCH MAP` docstring section.
   - Remove `_switch_worker` from `_any_homing_active`, `_update_approach_speed_enabled` and the cancel-all handler, leaving every other condition in them unchanged.
5. Delete `tests/test_switch_map.py`, `tests/test_switch_map_routine.py`, `tests/test_switch_map_tab.py` and `tests/test_switch_map_writer.py`. These are exactly the 12 tests on the **Deletes tests:** line.

## Acceptance criteria

- [x] Test `test_the_switch_map_modules_are_gone` in `tests/test_retired_slit_tools.py` (new):
  - `importlib.util.find_spec("rbl.hardware.switch_map")` and `find_spec("rbl.services.switch_map_writer")` are both `None`
  - `rbl.hardware.galil_workers` has neither `SwitchMapRoutine` nor `SwitchMapWorker`
  - `AxisHomeRoutine` has no `back_out_of_home`
  - no name in `dir(hardware_config)` starts with `SWITCH_MAP_`
- [x] Test `test_stepper_motors_tab_has_no_switch_map` in `tests/test_retired_slit_tools.py`, on a `MotorTab` built on a real `Beamline` with a fake Galil:
  - no `QGroupBox` child's title contains `Switch Map`
  - no `QPushButton` child's text contains `switch map` (case-insensitive)
  - the tab has no `_switch_worker` attribute
  - `_any_homing_active()` is `False` while idle
- [x] Existing tests still pass (no test: CI's full suite)

**What tests may fake:** the Galil. `MotorTab` and `Beamline` are real.

**Out of scope:**
- Old switch-map CSVs in the homing data folder (left alone).
- ADR 0009 and CONTEXT (they already record the retirement through ADR 0013).
- Step creep (ticket 208).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_retired_slit_tools.py tests/test_auto_home.py tests/test_edge_return_tab.py tests/test_no_scroll_inputs.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-19
Retired the switch map per ADR 0013 decision 6:
- Deleted `src/rbl/hardware/switch_map.py`, `src/rbl/services/switch_map_writer.py`, and the 4 switch-map test files (`tests/test_switch_map.py`, `tests/test_switch_map_routine.py`, `tests/test_switch_map_tab.py`, `tests/test_switch_map_writer.py` — the 12 tests listed in `Deletes tests:`).
- Removed `SwitchMapRoutine`, `SwitchMapWorker`, `switch_map` imports, and `AxisHomeRoutine.back_out_of_home` from `src/rbl/hardware/galil_workers.py`, and updated its module docstring.
- Removed `SWITCH_MAP_*`, `HOME_START_BACKOFF_TRIES`, and `HOME_START_BACKOFF_COUNTS` and reworded comments in `src/rbl/config/hardware_config.py`.
- Removed the Switch Map box, `_switch_worker`, handlers, docstring section, and `_switch_worker` conditions from `src/rbl/gui/motor_tab.py`.
- Criterion 1 proved by `tests/test_retired_slit_tools.py::test_the_switch_map_modules_are_gone`; criterion 2 proved by `tests/test_retired_slit_tools.py::test_stepper_motors_tab_has_no_switch_map`; criterion 3 proved by PR #287 CI full suite (`lint` and `test (3.14)` green).
