# 192: Auto-Home All in pairs

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 189 (`AutoHomeAllWorker` with `zeroed_axes` and `axis_result`), 191 (the settings store)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 10, 11, 12, 13, 14; Implementation Decisions: "Auto-Home All in pairs")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 9; supersedes ADR 0010 decision 5), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md` (the pairs), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_workers.py` (`AutoHomeAllWorker.run`, `_summary`), `src/rbl/config/hardware_config.py` (`EDGE_RETURN_PAIRS`), `src/rbl/config/slit_settings_store.py`, `src/rbl/gui/motor_tab.py` (`_build_auto_home_box`, `_start_auto_home`, `_on_auto_home_done`, and `_start_edge_return_run` for how paired edge-return runs move two axes at once), `src/rbl/hardware/galil_driver.py` (`GalilController.cmd` and its lock: the only coordination two axes need), `tests/test_auto_home.py` (`TestAutoHomeAllWorker`, `TestMotorTabAutoHome`, especially `test_the_together_path_is_gone` and `test_no_homing_text_mentions_the_old_passes`).

## What to build

Glossary term: **Paired run** (`CONTEXT.md`).

Auto-Home takes half as long when it homes jaws that cannot meet at the same time: A with C, then B with D.

1. `AutoHomeAllWorker.__init__` gains `paired: bool = False`. With `paired=False` the behaviour is exactly today's, so the existing `TestAutoHomeAllWorker` tests stay unchanged as the pairing-off tests. With `paired=True`, the requested axes are grouped by `SC.EDGE_RETURN_PAIRS` (an axis whose partner was not requested runs alone), in pair order `AC` then `BD`. For each group, `axis_started` is emitted for each axis, each axis's `AxisHomeRoutine.run()` runs on its own `threading.Thread`, and both are joined. Then for each axis in pair order: `axis_result`, the progress line, `axis_finished`. If any axis in a group failed and `stop_on_failure`, every later axis is skipped. The summary format is unchanged.
2. Do not add a new lock, and do not reintroduce the names `MultiAxisHomeRoutine`, `MultiAxisHomeWorker`, `begin_home`, `begin_home_multi`, `set_home_velocity`, or the word "Together" or "together" in any text (`test_the_together_path_is_gone` and `test_no_homing_text_mentions_the_old_passes` must keep passing unchanged).
3. `MotorTab`: a `QCheckBox` `chk_auto_home_paired`, text `"Home in pairs (A+C, then B+D)"`, in the auto-home box. It is checked from `slit_settings_store.load_settings()` at construction and disabled while Auto-Home runs. On toggle it saves `dataclasses.replace(load_settings()[0], auto_home_paired=<checked>)`: load, replace one field, save, so the re-home threshold (ticket 201) is never overwritten. `_start_auto_home` passes `paired=self.chk_auto_home_paired.isChecked()`.
4. Texts depend on the checkbox. Paired on (exact strings; 900 is `SC.HOMING_SPEED_COUNTS_PER_SEC`):
   - button `"Auto-Home All — In Pairs"`
   - `lbl_auto_home` standing text: `"Homes all four slits in pairs, A with C then B with D, with one HM pass at 900 cps per axis, zeroed at the stop. A failure lets its pair finish and stops before the next pair. Start it and work on another tab."`
   - tooltip: `"Homes A with C, then B with D, with one HM pass at 900 cps each, zeroing at the stop. If an axis fails, its pair finishes and the next pair is not started."`
   - confirmation body: `"Each axis will be moved off its switch if needed, homed with one HM pass at 900 cps, and zeroed at the stop — A with C at the same time, then B with D.\n\nTwo jaws that cannot meet move at a time. Make sure the slits are clear to travel.\n\nStart?"`

   Paired off: ticket 188's strings and the button `"Auto-Home All — One at a Time"`. Toggling the box updates the button, the standing text and the tooltip at once. After a run ends, the button text goes back to the text for the current setting.

## Acceptance criteria

- [x] Test `test_paired_auto_home_homes_a_with_c_at_the_same_time` in `tests/test_auto_home.py`: with a `SimGalil` subclass whose `home("A")` waits (timeout 2 s) on a `threading.Event` that `home("C")` sets, `AutoHomeAllWorker(sim, ["A", "B", "C", "D"], paired=True)` run synchronously homes all four (`done` is `True` with `"4/4 axes homed"`). `axis_finished` order is `A, C, B, D`. Every `home` for B or D in `sim.calls` comes after both `define_zero` calls for A and C.
- [x] Test `test_a_failure_in_a_pair_finishes_the_pair_and_skips_the_next` in `tests/test_auto_home.py`: with C's slit set to reach its reverse limit before home (as the existing test test_a_failure_stops_the_run_and_names_what_was_skipped does for B), a paired run gives `axis_finished` `[("A", True), ("C", False)]`. `define_zero` happened for A only, `sim.calls` has no call naming B or D, and the summary contains `"not attempted: B, D"`.
- [x] Test `test_the_pairing_box_defaults_on_and_persists` in `tests/test_auto_home.py`: a new `MotorTab` has `chk_auto_home_paired` checked and button text `"Auto-Home All — In Pairs"`. Unchecking it saves `auto_home_paired=False` (read back with `load_settings()`), and a second new `MotorTab` starts unchecked with button text `"Auto-Home All — One at a Time"`.
- [x] Test `test_auto_home_confirmation_describes_hm_homing` and test `test_auto_home_note_and_tooltip_describe_hm_homing` in `tests/test_auto_home.py` (rewrites both in place; keep the assert count): with the box checked, the confirmation, standing text and tooltip equal the paired strings in step 4. Test `test_a_declined_confirmation_starts_nothing` (rewrites it in place) expects the button text `"Auto-Home All — In Pairs"`.
- [x] Test `test_start_auto_home_passes_the_pairing_choice` in `tests/test_auto_home.py` (worker class monkeypatched to record its constructor keywords): starting Auto-Home with the box checked passes `paired=True`, and with it unchecked passes `paired=False`.

**What tests may fake:** the Galil (`SimGalil` and subclasses), the confirmation dialog, the worker class in the tab tests. `AutoHomeAllWorker`, `AxisHomeRoutine`, `MotorTab` and the settings store are real.

**Out of scope:** homing all four axes at once; opposing-jaw pairs (A+B, C+D); the single-axis Home button; the re-home threshold box (ticket 201).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Implemented (PR #278)

- Built `AutoHomeAllWorker(..., paired: bool = False)` in `src/rbl/hardware/galil_workers.py`: groups requested axes by `SC.EDGE_RETURN_PAIRS` (`AC`, then `BD`), runs each axis in a pair concurrently via `threading.Thread` over `AxisHomeRoutine.run()`, joins both, emits `axis_result`, progress, and `axis_finished` in pair order, and skips later pairs when any axis in a pair fails and `stop_on_failure` is true. `paired=False` retains the sequential path unchanged.
- Built `MotorTab.chk_auto_home_paired` (`"Home in pairs (A+C, then B+D)"`) in `src/rbl/gui/motor_tab.py`: initialized from `slit_settings_store.load_settings()`, disabled while Auto-Home runs, persisting changes via `dataclasses.replace(load_settings()[0], auto_home_paired=...)` so other settings are preserved, updating the button, standing note, tooltip, and confirmation text, and passing `paired` into `AutoHomeAllWorker`.
- Proving tests in `tests/test_auto_home.py`:
  - `TestAutoHomeAllWorker::test_paired_auto_home_homes_a_with_c_at_the_same_time` proves concurrent A+C homing followed by B+D.
  - `TestAutoHomeAllWorker::test_a_failure_in_a_pair_finishes_the_pair_and_skips_the_next` proves pair-failure handling and skipping B and D.
  - `TestMotorTabAutoHome::test_the_pairing_box_defaults_on_and_persists` proves default-on, persistence across `MotorTab` instances, and preservation of `rehome_threshold_mm`.
  - `TestMotorTabAutoHome::test_auto_home_confirmation_describes_hm_homing`, `test_auto_home_note_and_tooltip_describe_hm_homing`, and `test_a_declined_confirmation_starts_nothing` prove the paired UI strings.
  - `TestMotorTabAutoHome::test_start_auto_home_passes_the_pairing_choice` proves `_start_auto_home` passes `paired=True` / `paired=False` and locks/restores the checkbox and button text.
- CI green on PR #278 (`lint` and `test (3.14)`).
