# 201: Estimated drift on each axis, amber above the re-home threshold

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 191 (the settings store), 199 (`EstimatedDrift`, `slit_calibration`)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 33, 34, 35, 36, 37, 38, 39; Implementation Decisions: "Estimated drift", "Estimated drift display")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 6), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/estimated_drift.py` and the ticket text of 199 (the sign convention), `src/rbl/config/slit_calibration.py`, `src/rbl/config/slit_settings_store.py`, `src/rbl/state/motor_control.py` (`_init_motors`, `mark_zeroed`, `clear_zeroed`, `is_zeroed`, `move_axis_counts`, `ingest_motor_poll`, and the module docstring on layering), `src/rbl/gui/motor_tab.py` (`AxisControls.__init__` status form, `AxisControls._jog`, `AxisControls.update_state`, `MotorTab._build_auto_home_box`), `src/rbl/gui/theme.py` (`status_label`, `WARN`, `NEUTRAL`), `tests/test_auto_home.py` (the `tab` fixture).

## What to build

Glossary terms: **Estimated drift**, **Slip rate**, **Zeroed** (`CONTEXT.md`).

Each axis panel shows how far the jaw may be from where the app says it is. The amount is built from the counts the controller actually sent, so a move cut short by Stop counts correctly. It never blocks anything. Until slip rates are in config it reads "unknown" on every axis, and that is the expected first state.

**State (`src/rbl/state/motor_control.py`; no Qt):**

1. `_init_motors` makes one `EstimatedDrift(axis, slit_calibration.SLIP_RATES)` per axis, plus per-axis `_drift_baseline: int | None = None` and `_pending_motion: (start_pos, speed_cps, seen_moving) | None = None`, and `_rehome_threshold_mm = SC.REHOME_THRESHOLD_MM_DEFAULT`, with getter and setter `rehome_threshold_mm()` and `set_rehome_threshold_mm(mm)`.
2. `note_motion_started(axis, speed_cps)`: if a motion is pending, complete it first (step 3) using `self.galil.get_position(axis)`. Then record `(self.galil.get_position(axis), speed_cps, False)`. `move_axis_counts` calls it right before `move_absolute_at` (after the floor check). `AxisControls._jog` calls it right before `jog_start`.
3. `ingest_motor_poll`, per axis, with `pos` and `moving` from the snapshot:
   - **Pending motion:** if `moving`, set `seen_moving`. Otherwise, if `seen_moving` or `pos != start_pos`, call `feed(pos - start_pos, speed_cps)`, clear the pending motion and set the baseline to `pos`. Otherwise (the move has not started yet) leave it pending.
   - **No pending motion:** if the baseline is not `None` and `pos != baseline`, call `invalidate()`. Something moved the axis that the estimate was not told about: a home, an edge-return or stroke run, a console command. Then set the baseline to `pos`.
4. `mark_zeroed(axis)` also calls `reset()` on that axis's estimate and sets its baseline and pending motion to `None`. Zeroing by homing, by the Zero button and by a console `DP` all reset it.
5. `estimated_drift(axis) -> DriftEstimate | None` returns `None` when `not self.is_zeroed(axis)` (not zeroed means unknown: app start, reconnect, E-stop, a stall), else the accumulator's `estimate()`. `drift_travel(axis) -> dict` returns the accumulator's `travel()`. The module docstring gets a short ESTIMATED DRIFT section: what feeds it, what makes it unknown, and why it is fed from commanded positions.

**GUI (`src/rbl/gui/motor_tab.py`):**

6. `AxisControls`: a `QLabel` `lbl_drift`, added as a full-width row of the always-visible status form, under `Sw/Lim:`. `update_state` sets its text from `self.beamline.estimated_drift(self.axis)`:
   - known: `f"Est. drift: {round(c):+d} ± {round(s)} cts ({c / SC.STEPS_PER_MM[axis]:+.3f} mm)"`
   - unknown: `"Est. drift: unknown"`

   Style: `theme.status_label(theme.WARN)` when known and `abs(c) + s > self.beamline.rehome_threshold_mm() * SC.STEPS_PER_MM[axis]`, else `theme.status_label(theme.NEUTRAL, bold=False)`.
7. `MotorTab`: a `QDoubleSpinBox` `spn_rehome_threshold` in the auto-home box, labelled `"Re-home hint above"`: range 0.001–5.0, 3 decimals, step 0.01, suffix `" mm"`, tooltip `"Each axis's estimated drift turns amber above this. It never blocks anything."`. It is initialised from `slit_settings_store.load_settings()` and pushed to `beamline.set_rehome_threshold_mm`. On change it pushes the new value and saves `dataclasses.replace(load_settings()[0], rehome_threshold_mm=value)`, so the pairing setting is kept.

## Acceptance criteria

- [x] Test `test_estimated_drift_is_fed_from_commanded_positions` in `tests/test_estimated_drift_wiring.py` (new file; `slit_calibration.SLIP_RATES` monkeypatched to hold `("A", 1800, "out"): SlipRate(0.001, 0.0002, 20, "d", ("s",))` before `Beamline()` is built; `beamline.galil` a MagicMock whose `get_position` returns 0): after `mark_zeroed("A")`, `move_axis_counts("A", 10000)` at slit speed 1800 records the start. A poll with A at `pos=5000, moving=True`, then one at `pos=6000, moving=False` (cut short by Stop), gives `estimated_drift("A") == DriftEstimate(approx(6.0), approx(1.2))` and `drift_travel("A") == {(1800, "out"): 6000}`.
- [x] Test `test_an_unexplained_position_change_makes_the_estimate_unknown` in `tests/test_estimated_drift_wiring.py`: on a zeroed A, polls at `pos=0` then `pos=500` with no motion started give `estimated_drift("A") is None`. `mark_zeroed("A")` brings back `DriftEstimate(0.0, 0.0)`.
- [x] Test `test_estimated_drift_is_unknown_on_an_axis_that_is_not_zeroed` in `tests/test_estimated_drift_wiring.py`: a new `Beamline` gives `None` on every axis. After `mark_zeroed("B")` then `clear_zeroed()`, B gives `None`.
- [x] Test `test_axis_panel_shows_estimated_drift_and_turns_amber` in `tests/test_auto_home.py` (`tab` fixture; `tab.beamline.estimated_drift` monkeypatched): with `DriftEstimate(50.0, 5.0)` and the default threshold, after `update_state` the A panel's `lbl_drift.text() == "Est. drift: +50 ± 5 cts (+0.079 mm)"` with the neutral style. After `spn_rehome_threshold.setValue(0.05)` and another `update_state`, the style is `theme.status_label(theme.WARN)`. With `None`, the text is `"Est. drift: unknown"`.
- [x] Test `test_rehome_threshold_box_defaults_and_persists` in `tests/test_auto_home.py`: a new `MotorTab` has `spn_rehome_threshold.value() == 0.1`. Setting 0.25 makes `load_settings()[0]` equal `SlitSettings(auto_home_paired=True, rehome_threshold_mm=0.25)` and `tab.beamline.rehome_threshold_mm() == 0.25`. A second new `MotorTab` starts at 0.25.

**What tests may fake:** the Galil (MagicMock), `slit_calibration.SLIP_RATES` (monkeypatched dict), `Beamline.estimated_drift` in the panel test only. `Beamline`, `EstimatedDrift`, the settings store (temp file via conftest) and `MotorTab` are real.

**Out of scope:** the homing log columns (ticket 202); feeding stroke-test legs one by one (a run invalidates the estimate until the next home; see step 3); blocking or delaying any move, home or test because of the estimate (never); computing slip rates.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_estimated_drift_wiring.py tests/test_auto_home.py tests/test_gui_hardware.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16 (done):** Wired per-axis `EstimatedDrift` tracking and GUI display in PR #276:
  - `src/rbl/state/motor_control.py`: added per-axis `EstimatedDrift`, `_drift_baseline`, `_pending_motion`, `rehome_threshold_mm` / `set_rehome_threshold_mm`, `note_motion_started`, `estimated_drift`, `drift_travel`; updated `move_axis_counts`, `ingest_motor_poll`, `mark_zeroed`, `clear_zeroed`, `motors_disconnected`, and the module docstring (`ESTIMATED DRIFT`).
  - `src/rbl/gui/motor_tab.py`: added `AxisControls.lbl_drift` with amber threshold highlighting (`theme.WARN`), wired `AxisControls._jog` to `note_motion_started`, emitted `raw_state_changed` before `update_state` in `MotorTab._on_state`, and added persisted `spn_rehome_threshold` (`QuietDoubleSpinBox` with `unit_row(..., "mm")`) in `_build_auto_home_box`.
  - `tests/test_slit_cross_screen.py`: added `get_position` to `_FakeGalil` to match `GalilController`'s interface.
  - Criterion 1 proved by `tests/test_estimated_drift_wiring.py::test_estimated_drift_is_fed_from_commanded_positions`
  - Criterion 2 proved by `tests/test_estimated_drift_wiring.py::test_an_unexplained_position_change_makes_the_estimate_unknown`
  - Criterion 3 proved by `tests/test_estimated_drift_wiring.py::test_estimated_drift_is_unknown_on_an_axis_that_is_not_zeroed`
  - Criterion 4 proved by `tests/test_auto_home.py::TestMotorTabAutoHome::test_axis_panel_shows_estimated_drift_and_turns_amber`
  - Criterion 5 proved by `tests/test_auto_home.py::TestMotorTabAutoHome::test_rehome_threshold_box_defaults_and_persists`
  - Additional coverage: `test_pending_motion_waits_to_start_and_completes_on_new_motion` (`tests/test_estimated_drift_wiring.py`) and `test_jog_feeds_estimated_drift_via_commanded_position` (`tests/test_auto_home.py`).
