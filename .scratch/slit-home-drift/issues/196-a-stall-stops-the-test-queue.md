# 196: A stall stops the run, its partner and the queue

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 195 (`EdgeReturnReading.stall` and the stalled run's return)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 21, 22, 23, 24, 25; Implementation Decisions: "Test queue")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 8; amends ADR 0011), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`, `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/services/edge_return_queue.py` (pure queue rules, no Qt), `src/rbl/gui/motor_tab.py` (`_start_edge_return_run`, `_on_edge_return_done`, `_advance_edge_queue`, `_finish_edge_queue`, `_finish_edge_return`, `_build_edge_return_box`, `_emergency_stop`), `src/rbl/state/motor_control.py` (`mark_zeroed`, `clear_zeroed`, `is_zeroed`), `tests/test_edge_return_tab.py` (`_deferred_fake_worker`, `test_one_failed_axis_does_not_stop_its_partner`, `test_cancel_stops_the_queue_after_the_current_run`), `tests/test_edge_return_queue.py`.

## What to build

Glossary terms: **Stall**, **Test queue**, **Zeroed** (`CONTEXT.md`).

The developer runs long queues unattended. A stall must stop everything on that pair and stay visible until he has seen it. The queue must know a run stalled from data, not from the message text.

1. `src/rbl/services/edge_return_queue.py`: a pure function `def run_stalled(readings: Sequence[object]) -> bool`. It returns `True` when `readings` is non-empty and its last item has a truthy `stall` attribute (`getattr(r, "stall", False)`), so ticket 197's stroke readings work unchanged. The tab decides "stalled" only through this function.
2. `src/rbl/state/motor_control.py`: `def clear_zeroed_axis(self, axis_letter: str) -> None` removes one axis from `_zeroed_axes`. The class docstring and `CONTEXT.md` already say a stall un-zeroes an axis. The code comment by `_zeroed_axes` gets that rule too.
3. `MotorTab._on_edge_return_done`: when `run_stalled(readings)`, before anything else:
   - log `f"✗ STALL {msg}"` (instead of the plain `✗` line)
   - `self.beamline.clear_zeroed_axis(axis)`
   - for every other axis still in `self._edge_workers`, call `worker.cancel()` then `self.galil.stop(that_axis)` (decelerated stop: both jaws left at rest where they are). Log `f"# Stopped {that_axis}: its partner {axis} stalled"`.
   - set `self._edge_stalled = True` and show the banner (step 4)

   The CSV is written as for any failure (`run_end_reason` is the stall message). A partner's later `done` (cancelled) does not put the partner in the queue's failed set. When the run's last worker reports, and `_edge_stalled` is set, a running queue ends with no further rows. It logs `f"# Queue stopped by a stall: {ran} ran, {not_started} not started"`, where `not_started` is the rows after the current one. The buttons come back as at the end of a cancelled queue. `_edge_stalled` resets when a run or queue starts.
4. Banner: in `_build_edge_return_box`, above the queue list, a `QLabel` `lbl_stall_banner` (word-wrapped, stylesheet `f"background:{theme.FAULT}; color:white; font-weight:bold; padding:6px;"`) and a `QPushButton` `btn_stall_dismiss` `"Dismiss"`. Both are hidden at start. On a stall the label text is `f"STALL on axis {axis} [{SC.AXIS_NAMES[axis]}]: {msg} The run and the queue were stopped and {axis} is no longer zeroed. Check the jaw before moving it."` and both are shown. Only `Dismiss` hides them. A later run does not hide them, and a second stall replaces the text. It is non-modal: no dialog, nothing else is disabled by it.

## Acceptance criteria

- [x] Test `test_run_stalled_reads_the_last_reading` in `tests/test_edge_return_queue.py`: `run_stalled([])` is `False`. A list ending in an `EdgeReturnReading(..., stall=True)` is `True`. A list whose stalled reading is not last is `False`. A list of plain objects without a `stall` attribute is `False`.
- [x] Test `test_a_stall_stops_the_partner_and_the_queue` in `tests/test_edge_return_tab.py` (deferred fake workers): a queue of rows `AC`, `B` runs. Worker A finishes with `ok=False`, readings ending in a stall reading. Worker C is then cancelled, `tab.galil.stop` was called with `"C"`, and C finishing (cancelled) starts no worker for B. The console holds `# Queue stopped by a stall: 1 ran, 1 not started`, and `btn_edge_queue_run` reads `"Run queue"`.
- [x] Test `test_a_stall_unzeroes_only_the_stalled_axis` in `tests/test_edge_return_tab.py`: with A and C marked zeroed before an `AC` run, after A's stall `tab.beamline.is_zeroed("A")` is `False` and `is_zeroed("C")` is `True`.
- [x] Test `test_the_stall_banner_stays_until_dismissed` in `tests/test_edge_return_tab.py`: after a solo B run stalls, `lbl_stall_banner` is visible (`isVisibleTo(tab)`) and its text starts `"STALL on axis B [X-]:"`. A following solo run that succeeds leaves it visible. Clicking `btn_stall_dismiss` hides it.
- [x] Test `test_a_stalled_run_writes_its_csv_with_the_stall_reason` in `tests/test_edge_return_tab.py` (`paths.HOMING_DIR` is `tmp_path`): the stalled axis's CSV exists, and its last row's `run_end_reason` equals the stall message passed to `done`.

**What tests may fake:** `EdgeReturnWorker` (the deferred fake already in `tests/test_edge_return_tab.py`, real `done` signature), the Galil (MagicMock). `MotorTab`, `Beamline`, `run_stalled` and the CSV writer are real.

**Out of scope:** stroke runs in the queue (ticket 198); renaming the queue (198); stopping the queue for a non-stall failure (unchanged: the failed axis is dropped, as today); any sound, e-mail or remote alert.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_queue.py tests/test_edge_return_tab.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Implemented and verified on PR #275

Built:
- `src/rbl/services/edge_return_queue.py`: added pure `run_stalled(readings)` checking `getattr(readings[-1], "stall", False)` when `readings` is non-empty.
- `src/rbl/state/motor_control.py`: added `MotorControlMixin.clear_zeroed_axis(axis_letter)` and updated the docstring/comment on `_zeroed_axes` for stall un-zeroing.
- `src/rbl/gui/motor_tab.py`: updated `_on_edge_return_done`, `_finish_edge_queue`, `_start_edge_return_run`, `_on_edge_queue_run_clicked`, and `_build_edge_return_box` to log `✗ STALL <msg>`, un-zero only the stalled axis, cancel and send `galil.stop(...)` to any active partner without adding it to `_edge_queue_failed`, stop any running queue with `# Queue stopped by a stall: <ran> ran, <not_started> not started`, write the run CSV with `run_end_reason` equal to the stall message, and display the persistent non-modal red stall banner (`lbl_stall_banner` + `btn_stall_dismiss`) until dismissed.

Acceptance criteria proven by tests:
- `test_run_stalled_reads_the_last_reading` (`tests/test_edge_return_queue.py`) → criterion 1 (`run_stalled` behavior on empty, trailing stall, non-trailing stall, and plain objects).
- `test_a_stall_stops_the_partner_and_the_queue` (`tests/test_edge_return_tab.py`) → criterion 2 (partner cancelled and `galil.stop("C")` called, queue stopped after 1 ran / 1 not started, buttons restored).
- `test_a_stall_unzeroes_only_the_stalled_axis` (`tests/test_edge_return_tab.py`) → criterion 3 (only the stalled axis is un-zeroed).
- `test_the_stall_banner_stays_until_dismissed` (`tests/test_edge_return_tab.py`) → criterion 4 (banner visibility, text, persistence across a subsequent successful run, replacement on a second stall, and dismissal via `btn_stall_dismiss`).
- `test_a_stalled_run_writes_its_csv_with_the_stall_reason` (`tests/test_edge_return_tab.py`) → criterion 5 (CSV exists and `run_end_reason` equals the stall message).

CI: `lint` and `test (3.14)` passed on PR #275.
