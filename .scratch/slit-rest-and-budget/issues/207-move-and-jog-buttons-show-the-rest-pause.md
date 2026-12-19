# 207: Move and Jog buttons wait out the rest pause with a grey bar

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 206 (`Beamline.rest_fraction`, `RestTracker`)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 1)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 1), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:**
- `src/rbl/gui/motor_tab.py`: `AxisControls.__init__` (where `btn_move`, `btn_jog_neg`, `btn_jog_pos` are built), `set_enabled`, `set_motion_controls_enabled`, `update_state`, `MotorTab._on_state`
- `src/rbl/gui/app.py`, line with `raw_state_changed.connect(self.beamline.ingest_motor_poll)` (Beamline sees each poll before the panels do)
- `src/rbl/gui/widgets/slit_control.py`: `SlitControl.__init__` (the `btn_move` stylesheet), `set_enabled`
- `src/rbl/gui/overview_tab.py`: `_on_motors`, `_redraw_slits`
- `tests/test_slit_cross_screen.py`: the `screens` fixture builds both tabs on one Beamline

## What to build

Glossary term: **Rest pause** (`CONTEXT.md`).

While an axis rests after a move, its Move and Jog buttons are disabled, and a light grey bar fills across each one from left to right over the 2.0 s. When the bar is full they come back. This applies to Move to, Jog − and Jog + on the Stepper Motors tab, and Move on the Overview. Beamline already refuses these moves (ticket 206); this ticket shows it. Stop, Home/Cancel and Emergency Stop are never touched.

1. **New `src/rbl/gui/widgets/rest_bar.py`** with a pure function `rest_bar_style(fraction: float) -> str`. With `f = min(max(fraction, 0.0), 0.998)` it returns exactly:
   `QPushButton:disabled { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d9d9d9, stop:{f:.3f} #d9d9d9, stop:{f + 0.001:.3f} transparent, stop:1 transparent); }`
2. **`AxisControls`:**
   - Keep a `self._controls_unlocked` bool. `set_enabled(on)` and `set_motion_controls_enabled(on)` set it, then call `self._apply_rest()`.
   - New `_apply_rest()`: `fraction = self.beamline.rest_fraction(self.axis)`. For each of `btn_move`, `btn_jog_neg`, `btn_jog_pos`: `setEnabled(self._controls_unlocked and fraction >= 1.0)`, and its stylesheet becomes its original stylesheet (saved at build time) plus `rest_bar_style(fraction)` while `fraction < 1.0`, or the original alone once rested.
   - `update_state` calls `_apply_rest()`.
   - A `QTimer` (`self._rest_timer`, 50 ms) runs `_on_rest_tick`, which calls `_apply_rest()`. `_apply_rest` starts the timer while `fraction < 1.0` and stops it once `fraction >= 1.0`.
   - A rest pause ending must never re-enable a button that a homing run or the Auto-Home lock disabled.
3. **`SlitControl`:**
   - New `set_rest_fraction(fraction: float)`, with the same enabled rule (`set_enabled`'s value and `fraction >= 1.0`).
   - The same stylesheet rule on `btn_move`, keeping its existing stylesheet.
4. **`OverviewTab`:**
   - In `_redraw_slits`, after `ctrl.set_enabled(...)`, call `ctrl.set_rest_fraction(self.beamline.rest_fraction(letter))` when `letter` is not `None`.
   - Add a 50 ms `QTimer` (`self._rest_timer`) running `_on_rest_tick`. It re-applies `set_rest_fraction` for every slit, and it runs only while any slit has `fraction < 1.0`.

## Acceptance criteria

- [x] Test `test_motor_tab_move_and_jog_buttons_wait_out_the_rest_pause` in `tests/test_rest_pause_buttons.py` (new). Setup: one `Beamline` with a fake Galil and `beamline._rest = RestTracker(SC.REST_PAUSE_S, clock)`; a `MotorTab` with every panel `set_enabled(True)`; `motors.raw_state_changed` connected to `beamline.ingest_motor_poll` as `app.py` does; polls fed through `MotorTab._on_state`. A poll with A moving, then a poll at t=1.0 with A at rest. Then:
  - axis A's `btn_move`, `btn_jog_neg` and `btn_jog_pos` are disabled, and axis B's are enabled
  - with the clock at 3.0 and `_on_rest_tick` called on A's panel, A's three buttons are enabled
- [x] Test `test_overview_move_button_waits_out_the_rest_pause` in `tests/test_rest_pause_buttons.py`: same Beamline setup with an `OverviewTab`, and the polls reach it through `beamline.ingest_motor_poll`.
  - after A comes to rest at t=1.0, the X+ slit control's `btn_move` is disabled and the Y+ one's is enabled
  - with the clock at 3.0 and the tab's `_on_rest_tick` called, X+ `btn_move` is enabled
- [x] Test `test_the_rest_bar_fills_as_the_pause_runs` in `tests/test_rest_pause_buttons.py`:
  - `rest_bar_style(0.5)` contains `stop:0.500 #d9d9d9`
  - on the Stepper Motors tab, with the clock at 2.0 (halfway) and `_on_rest_tick` called, A's `btn_move.styleSheet()` contains `stop:0.500`
  - at 3.0 it contains no `qlineargradient`, and the original stylesheet text is still in it
- [x] Test `test_a_rest_pause_ending_does_not_unlock_a_homing_axis` in `tests/test_rest_pause_buttons.py`: with A's panel `set_motion_controls_enabled(False)` during A's pause, A's three buttons stay disabled after the clock passes 3.0 and `_on_rest_tick` runs; `btn_stop` stays enabled throughout.
- [x] Existing tests still pass (no test: CI's full suite)

**What tests may fake:** the Galil (a fake like `_FakeGalil` in `tests/test_slit_cross_screen.py`), the clock. `Beamline`, `RestTracker`, both tabs and their widgets are real; timers are driven by calling `_on_rest_tick`, not by waiting.

**Out of scope:**
- Any change to Beamline's refusal (ticket 206).
- Disabling anything other than Move and Jog.
- Animating buttons for routines (routines lock the panels already).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_rest_pause_buttons.py tests/test_slit_cross_screen.py tests/test_overview_tab.py tests/test_slit_control.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- 2026-12-19: Implemented the operator rest-pause progress bar and button disabling across `src/rbl/gui/widgets/rest_bar.py` (`rest_bar_style`), `src/rbl/gui/motor_tab.py` (`AxisControls`: `_controls_unlocked`, `_apply_rest`, `_on_rest_tick`, 50 ms `_rest_timer` / `rest_timer`), `src/rbl/gui/widgets/slit_control.py` (`SlitControl.set_rest_fraction`), and `src/rbl/gui/overview_tab.py` (`OverviewTab._redraw_slits`, `_on_rest_tick`, 50 ms `_rest_timer` / `rest_timer`).
  - Proved by `tests/test_rest_pause_buttons.py` (driven through public `wire_poll_worker`, `showEvent`, `rest_timer.timeout.emit()`, and `time.monotonic` monkeypatch so the Qt test private-access ratchet stays clean):
    - `test_motor_tab_move_and_jog_buttons_wait_out_the_rest_pause`
    - `test_overview_move_button_waits_out_the_rest_pause`
    - `test_the_rest_bar_fills_as_the_pause_runs`
    - `test_a_rest_pause_ending_does_not_unlock_a_homing_axis`
  - CI PR #289 (`lint` and `test (3.14)`) passed.
