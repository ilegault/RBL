# 206: Beamline refuses operator Move and Jog during the rest pause

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 1)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 1), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/state/motor_control.py` (`MotorControlMixin._init_motors`, `ingest_motor_poll`, `motors_disconnected`, `floor_refusal`, `_refuse_below_floor`, `move_axis_counts`, `move_slit`, `emergency_stop`), `src/rbl/gui/motor_tab.py` (`AxisControls._jog`, `_stop`), `src/rbl/hardware/galil_workers.py` (`GalilPollWorker`, for the snapshot shape `{axis: {pos, moving, switches, enabled}}`), `tests/test_beamline.py` (`TestMotorIngestion`, `TestDeviceOwnership` for how a Beamline gets a `MagicMock` Galil).

## What to build

Glossary term: **Rest pause** (`CONTEXT.md`).

After an axis comes to rest, an operator Move or Jog on that axis is refused for `SC.REST_PAUSE_S` (2.0 s), whichever screen it comes from, and the refusal shows on the Command Console. Routines already rest on their own (PR #281) and talk to the driver directly; they are not affected. Stop and Emergency Stop never wait.

1. **New `src/rbl/hardware/rest_tracker.py`** with `class RestTracker`:
   - `__init__(self, pause_s: float, clock: Callable[[], float])`
   - `observe(self, axis: str, moving: bool, pos: int) -> None`
   - `remaining_s(self, axis: str) -> float`: `max(0.0, pause_s - (clock() - rest_started))`, or `0.0` if the axis is not in a pause
   - `fraction(self, axis: str) -> float`: `1.0 - remaining_s / pause_s`, so `0.0` just stopped and `1.0` rested
   - `forget(self) -> None`: every axis counts as rested

   An axis **comes to rest** at an observation with `moving=False` when the previous observation of that axis had `moving=True`, or had a different `pos` (a short move that finished between two polls). The first observation of an axis never starts a pause, so nothing is refused straight after connect. The module imports no Qt and reads no clock of its own. That is a requirement, not a preference: it is tested without a poll thread, a `QApplication` or real time.
2. **`MotorControlMixin._init_motors`:** `self._rest = RestTracker(SC.REST_PAUSE_S, time.monotonic)`.
3. **`ingest_motor_poll`:** for each axis, call `self._rest.observe(axis_letter, moving, pos)` before anything else in the loop. **`motors_disconnected`:** call `self._rest.forget()`.
4. **New methods on `MotorControlMixin`:**
   - `rest_refusal(axis_letter) -> str | None`: returns `f"{SC.AXIS_NAMES[axis_letter]}: resting {remaining:.1f} s after its last move — refused"` while `remaining_s > 0`, else `None`.
   - `rest_fraction(axis_letter) -> float`: returns `self._rest.fraction(axis_letter)`.
5. **`move_axis_counts`:** after the floor check and before `note_motion_started`, if `rest_refusal` returns a message: `self.log_motor("! " + msg)`, `self.command_failed.emit("motors", msg)`, return `False` without touching the driver. This covers Move on both tabs (the Overview reaches it through `move_slit`) and Jog − on a zeroed axis.
6. **New `MotorControlMixin.jog_axis(axis_letter, direction) -> bool`:**
   - Refuse exactly as step 5 does while resting.
   - Otherwise: `speed_cps = self.slit_speed_cps(axis_letter)`, then `self.note_motion_started(axis_letter, speed_cps)`, then `self.galil.jog_start(axis_letter, speed_cps if direction > 0 else -speed_cps)`, and return `True`.
   - Driver exceptions propagate, as in `move_axis_counts`.
7. **`AxisControls._jog`** (Stepper Motors tab): keep the zeroed Jog − branch as it is. In the other branch, replace the `note_motion_started` + `g.jog_start` pair with `self.beamline.jog_axis(self.axis, direction)`, still after the `> JG` console line. `_stop` and `emergency_stop` stay unchanged.
8. **Existing tests** that make a second operator move on the same axis within 2 s of a rest poll would now be refused. Rewrite each one in place: give its Beamline `beamline._rest = RestTracker(SC.REST_PAUSE_S, clock)` with a fake clock, and advance the clock 2.0 s between the moves. Keep at least as many asserts. The likely files are in the gate line below. Do not add an autouse fixture that turns the pause off.

## Acceptance criteria

- [x] Test `test_an_axis_that_just_stopped_is_resting_for_the_pause` in `tests/test_rest_tracker.py` (new; fake clock, a list-backed callable):
  - the axis is observed moving at t=0 and at rest at t=1.0
  - at t=1.0: `remaining_s` is 2.0 and `fraction` is 0.0
  - at t=2.0: 1.0 and 0.5
  - at t=3.0: 0.0 and 1.0
  - a second axis observed only at rest has `remaining_s` 0.0 throughout
- [x] Test `test_an_axis_seen_at_rest_on_connect_is_not_resting` in `tests/test_rest_tracker.py`:
  - an axis whose first observation is at rest has `remaining_s` 0.0 and `fraction` 1.0
  - an axis in a pause reads 0.0 / 1.0 straight after `forget()`
- [x] Test `test_a_move_finished_between_polls_still_starts_the_pause` in `tests/test_rest_tracker.py`: two observations at rest, with `pos` 0 then 500 and never moving, put the axis in a pause of 2.0 s from the second observation.
- [x] Test `test_a_move_during_the_rest_pause_is_refused_and_logged` in `tests/test_beamline.py`. Setup: a real `Beamline`, `galil = MagicMock(connected=True)` with `get_position` returning 0, and `beamline._rest = RestTracker(SC.REST_PAUSE_S, clock)`. A poll shows axis A moving, then a poll at t=1.0 shows it at rest. Then:
  - `move_slit("X+", 1.0)` returns `False`, and `galil.move_absolute_at` is not called
  - a `motor_logged` line contains `resting 2.0 s after its last move — refused`
  - `command_failed` was emitted with `"motors"`
  - `emergency_stop()` during the pause calls `galil.abort` once
  - with the clock at 3.0, `move_axis_counts("A", 100)` returns `True` and `galil.move_absolute_at` is called once
- [x] Test `test_a_jog_during_the_rest_pause_is_refused_and_sends_nothing` in `tests/test_beamline.py`, same setup:
  - during the pause, `jog_axis("A", +1)` returns `False` and `galil.jog_start` is not called
  - with the clock at 3.0, `jog_axis("A", +1)` returns `True` and `galil.jog_start` is called with `("A", 1800)`
  - `jog_axis("A", -1)` calls it with `("A", -1800)`
- [x] Existing tests still pass, including those rewritten under step 8 (no test: CI's full suite)

**What tests may fake:** the Galil (`MagicMock`), the clock. `Beamline`, `RestTracker` and `ingest_motor_poll` are real.

**Out of scope:**
- The buttons' disabled state and grey bar (ticket 207).
- The rest pause inside routines (done in PR #281).
- The Command Console's manual command line, which stays unrestricted.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_rest_tracker.py tests/test_beamline.py tests/test_estimated_drift_wiring.py tests/test_slit_cross_screen.py tests/test_overview_tab.py tests/test_auto_home.py tests/test_gui_hardware.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-19 — Implemented (PR #285)

**Built:**
- `src/rbl/hardware/rest_tracker.py`: pure `RestTracker` with injected clock and no Qt (`observe`, `remaining_s`, `fraction`, `forget`).
- `src/rbl/state/motor_control.py`: instantiated `self._rest = RestTracker(SC.REST_PAUSE_S, time.monotonic)` in `_init_motors`, fed `observe` in `ingest_motor_poll` and `forget` in `motors_disconnected`, added `rest_refusal`, `rest_fraction`, `_refuse_while_resting`, and `jog_axis`, and enforced the rest refusal in `move_axis_counts` and `jog_axis`.
- `src/rbl/gui/motor_tab.py`: routed non-zeroed `AxisControls._jog` through `self.beamline.jog_axis(self.axis, direction)`.

**Proving tests:**
- `tests/test_rest_tracker.py::test_an_axis_that_just_stopped_is_resting_for_the_pause`
- `tests/test_rest_tracker.py::test_an_axis_seen_at_rest_on_connect_is_not_resting`
- `tests/test_rest_tracker.py::test_a_move_finished_between_polls_still_starts_the_pause`
- `tests/test_beamline.py::TestMoveSlit::test_a_move_during_the_rest_pause_is_refused_and_logged`
- `tests/test_beamline.py::TestMoveSlit::test_a_jog_during_the_rest_pause_is_refused_and_sends_nothing`
- Existing tests passed unchanged locally (280 passed in gate subset) and in CI (`lint` + `test (3.14)` green on PR #285).
