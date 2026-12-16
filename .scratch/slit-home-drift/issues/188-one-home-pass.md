# 188: One home pass

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 1, 2, 3, 14; Implementation Decisions: "One home pass")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 1; supersedes ADR 0010 decision 2), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md` (decision 1, the stop check, is unchanged), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_workers.py` (module docstring section "HOMING WITH HM AT 900 CPS", `AxisHomeRoutine.run`, `pre_home_move`, `home_move`), `src/rbl/gui/motor_tab.py` (`MotorTab._AUTO_HOME_STANDING`, `_build_auto_home_box`, `_start_auto_home`), `src/rbl/config/hardware_config.py` (`HOME_STOP_AGREEMENT_COUNTS`), `tests/test_auto_home.py` (`TestHmHoming`, `TestMotorTabAutoHome`), `tests/sim_slit.py`, `tests/test_galil_protocol.py` (`test_hm_homing_constants_match_adr_0010`).

## What to build

Glossary term: **Home pass** (`CONTEXT.md`, Slit motion, as changed by ADR 0012).

Homing today runs two `HM` passes and refuses zero when the stops differ by more than 4 counts. That refused A and B on 2026-12-16. After this ticket, a home is one pass.

1. `AxisHomeRoutine.run`: `pre_home_move()`, then one `home_move(SC.HOMING_SPEED_COUNTS_PER_SEC)`, then `define_zero` and `define_encoder_zero`. Speeds are still restored in `finally`. The cancellation check between passes goes away with the second pass. `pre_home_move` and `home_move` are unchanged. `run()` still returns `(success, message)`.
2. After `home_move` succeeds, `run()` reads `get_stop_code(axis)` (the axis is at rest) and the success message is exactly `f"{axis}: homed — stop at {stop} cts (stop code {code}), DP=0"`. Progress emits `f"{axis}: home pass — stopped at {stop} cts"`. Failure messages from `pre_home_move` and `home_move` are unchanged.
3. Delete `HOME_STOP_AGREEMENT_COUNTS` from `hardware_config.py` and every use of it.
4. Update the module docstring's homing section: one pass, zero at its stop, and why (zero is defined at the stop, so steps lost before it never reach the zero; ADR 0012).
5. Auto-Home texts in `motor_tab.py`. Copy these strings exactly (`{900}` is `SC.HOMING_SPEED_COUNTS_PER_SEC`):
   - `_AUTO_HOME_STANDING`: `"Homes all four slits, one at a time, with one HM pass at 900 cps per axis, zeroed at the stop. Stops at the first axis that fails. Start it and work on another tab."`
   - `btn_auto_home_seq` tooltip: `"Homes A, then B, then C, then D with one HM pass at 900 cps each, zeroing at the stop. Stops at the first axis that fails."`
   - The `_start_auto_home` confirmation body: `"Each axis will be moved off its switch if needed, homed with one HM pass at 900 cps, and zeroed at the stop — A, then B, then C, then D.\n\nOnly one axis moves at a time. Make sure the slits are clear to travel.\n\nStart?"` The title is unchanged.

Every test below is rewritten in place under the same name and must keep **at least as many `assert` statements** as it has today (the integrity gate counts them per file).

## Acceptance criteria

- [x] Test `test_hm_home_from_clear_zeroes_at_the_second_stop` in `tests/test_auto_home.py` (rewrites it in place; the name stays): on `SimGalil()`, axis C, `run()` returns `(True, "C: homed — stop at -12 cts (stop code 3), DP=0")`; progress contains `"C: home pass — stopped at -12 cts"` and no line containing `pass 1/2` or `pass 2/2`; exactly one `home` call; zeros are `define_zero` then `define_encoder_zero` for C; the last speed set is 1800; `zeroed_at == [-12]`.
- [x] Test `test_hm_home_moves_off_the_switch_before_each_pass` in `tests/test_auto_home.py` (rewrites it in place): starting on the switch, the motion calls are exactly `move_relative(C, 2000)` at 1800 then `home(C)` at 900; starting clear, they are exactly one `home(C)`; on the forward limit, `pre_home_move()` returns `(True, "")` and moves nothing.
- [x] Test `test_hm_home_rejects_a_bad_stop_and_sets_no_zero` in `tests/test_auto_home.py` (rewrites it in place): the stuck-switch, reverse-limit, neither-switch, stop-code-1 and on-switch-precondition cases keep their exact messages and no-zero assertions. The "stops disagree" block becomes: on `SimGalil(trip_at=-3, release_at=6, slip_on_home={2: 8})`, two `run()` calls on C both return `True`, and `zeroed_at` has two entries.
- [x] Test `test_hm_homing_constants_match_adr_0010` in `tests/test_galil_protocol.py` (rewrites it in place): the speed, pre-home move and accepted stop codes asserts stay, and the agreement assert becomes `assert not hasattr(SC, "HOME_STOP_AGREEMENT_COUNTS")` (same assert count).
- [x] Test `test_auto_home_confirmation_describes_hm_homing` and test `test_auto_home_note_and_tooltip_describe_hm_homing` in `tests/test_auto_home.py` (rewrites both in place): the confirmation body, `lbl_auto_home` text and tooltip equal the strings in step 5. The tooltip test asserts `"one HM pass at 900 cps"` in the tooltip and `"within"` not in it.
- [x] Existing tests still pass (no test: CI's full suite).

**What tests may fake:** the Galil (`tests/sim_slit.py` `SimGalil`, or the `_galil` MagicMock already in `tests/test_auto_home.py`), the confirmation dialog (`tab._confirm_auto_home`). `AxisHomeRoutine` and `MotorTab` are real.

**Out of scope:** home drift, warnings or a result object (ticket 189); the homing log (190); pairing (192); any change to `home_move`'s stop check or `HOME_ACCEPTED_STOP_CODES`; `HV`; anything about which way the limit or home switches read or trip (`HOME_SWITCH_TRIPPED_IS_LOW`, `CN`).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_auto_home.py tests/test_galil_protocol.py tests/test_sim_galil_home.py tests/test_edge_return_routine.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Implemented (PR #268)

- **Built:**
  - `src/rbl/hardware/galil_workers.py`: updated `AxisHomeRoutine.run` to run `pre_home_move()`, one `home_move(SC.HOMING_SPEED_COUNTS_PER_SEC)`, emit `"{axis}: home pass — stopped at {stop} cts"`, read `get_stop_code(axis)`, define `DP=0` and `DE=0`, and return `(True, f"{axis}: homed — stop at {stop} cts (stop code {code}), DP=0")`, restoring speed in `finally`. Updated module and method docstrings for ADR 0012.
  - `src/rbl/config/hardware_config.py`: removed `HOME_STOP_AGREEMENT_COUNTS` and updated the homing comment.
  - `src/rbl/gui/motor_tab.py`: updated `_AUTO_HOME_STANDING`, `btn_auto_home_seq` tooltip, `_start_auto_home` confirmation body, `AxisControls.btn_home` tooltip (removing `SC.HOME_STOP_AGREEMENT_COUNTS`), and the module docstring.
- **Verification (criterion -> test):**
  - Single pass from clear, progress/message/zero/speed: `tests/test_auto_home.py::TestHmHoming::test_hm_home_from_clear_zeroes_at_the_second_stop`
  - Pre-home move before single pass & forward-limit no-op: `tests/test_auto_home.py::TestHmHoming::test_hm_home_moves_off_the_switch_before_each_pass`
  - Bad stop rejection & slipped homes still zeroing: `tests/test_auto_home.py::TestHmHoming::test_hm_home_rejects_a_bad_stop_and_sets_no_zero`
  - Agreement constant removed: `tests/test_galil_protocol.py::TestMotionCommands::test_hm_homing_constants_match_adr_0010`
  - Auto-Home confirmation, standing note & tooltip: `tests/test_auto_home.py::TestMotorTabAutoHome::test_auto_home_confirmation_describes_hm_homing` and `test_auto_home_note_and_tooltip_describe_hm_homing`
  - Updated existing tests for single-pass homing: `tests/test_auto_home.py::TestRoutineEndToEnd::test_the_speeds_go_back_after_a_failure_too`, `tests/test_gui_hardware.py::TestHomingWorker::test_three_passes_then_define_zero`
  - Full CI (`lint` and `test (3.14)` on PR #268) passed green.
