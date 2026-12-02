# 181: Only time the Capture Process spends listening counts as heartbeat silence

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** none (single follow-up ticket from the planning session, 2026-12-02, after PR 245)
**Binding:** `docs/adr/0008-zwo-camera-owned-by-a-capture-process.md` (decision 5), `docs/adr/0001-tests-first-and-no-muted-failures.md`
**Glossary:** `CONTEXT.md` — **Heartbeat**, **Heartbeat silence** (new, under Camera)

**Read first:** `src/rbl/capture/process.py` (module docstring; `CaptureProcess.__init__` where
`_last_heartbeat_time` is set; `CaptureProcess.run`'s main loop: the heartbeat check and the
`_cmd_queue.get` that follows it; `_end_for_exit`; `main`'s `stdin_reader`),
`src/rbl/config/capture_config.py` (`CAPTURE_HEARTBEAT_INTERVAL_S`, `CAPTURE_HEARTBEAT_TIMEOUT_S`),
`tests/test_capture_endings.py` (how `CaptureProcess` is driven in-process: `send=sent.append`,
`FakeCamera()`, `proc.run` on a daemon thread, a `shutdown` command and `join` in `finally`),
`tests/test_capture_config.py` (`EXPECTED`).

## Why

PR 245's first CI run (2026-11-24, Windows, Python 3.14, `-n auto`) errored in the setup of
`tests/test_zwo_controls.py`. The child's own log said `Heartbeat timed out (10.0 s); shutting down
cleanly`, then the client logged `Capture Process exited unexpectedly (0)`, and `wait_until` ran out
its 30 s. The child had already sent `hello` (the heartbeat check only runs after it), then ended
itself before the client saw it ready. A rerun passed.

The cause is in `CaptureProcess`. The heartbeat clock starts in `__init__`, and each pass of `run()`'s
main loop compares it **before** taking the next command off `_cmd_queue`. So when the Capture Process
itself is paused (a loaded CI runner; on the lab PC, a disk or USB stall), the first check after it
resumes counts the whole pause as silence and ends the process, while the application's heartbeats
are already waiting in the pipe or the queue. ADR 0008 decision 5 is about the application
disappearing. A pause of the Capture Process is not evidence of that, and on the lab PC this mistake
would end a recording while the application is alive.

## The rule

**Heartbeat silence** is time the Capture Process spent listening without receiving any command. A
gap between two consecutive passes of the main loop counts at most
`CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S` (1.0 s, one heartbeat interval). The clock starts at the first
pass of the main loop, not at construction. Any command still resets it, as today. The 10 s limit
(`CAPTURE_HEARTBEAT_TIMEOUT_S`) and the 1 s heartbeat interval do not change.

## What to build

1. `src/rbl/config/capture_config.py`: add `CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S = 1.0` on the line
   directly under `CAPTURE_HEARTBEAT_TIMEOUT_S`, with the comment
   `# Longest gap between two main-loop passes that counts as heartbeat silence; a longer gap means the Capture Process was paused, not listening.`
2. `src/rbl/capture/process.py`: import `CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S` in the existing
   `from rbl.config.capture_config import (...)` block (alphabetical order). Add a module-level
   function, above `class CaptureProcess`:
   `def counted_silence_s(gap_s: float) -> float:` returning
   `min(max(gap_s, 0.0), CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S)`, with a one-line docstring. It **must**
   be a pure module-level function, outside the class and the loop, so the counting rule is tested
   without a process, a thread or a clock.
3. `CaptureProcess.__init__`: delete the line `self._last_heartbeat_time = self._monotonic()` and add,
   in its place, `self._heartbeat_silence_s = 0.0` and `self._last_loop_time: float | None = None`.
4. `CaptureProcess.run`, main loop (`while self._running:`):
   - Directly after `now = self._monotonic()` at the top of the pass, add: if
     `self._last_loop_time is not None`, then
     `self._heartbeat_silence_s += counted_silence_s(now - self._last_loop_time)`; then, in every
     case, `self._last_loop_time = now`.
   - The heartbeat check becomes `if self._heartbeat_silence_s > self._heartbeat_timeout_s:`. Its
     `_log.warning` text and `self._end_for_exit("heartbeat_lost")` / `break` stay exactly as they are.
   - Where a command is taken off `_cmd_queue`, replace `self._last_heartbeat_time = self._monotonic()`
     with `self._heartbeat_silence_s = 0.0`.
   - Nothing else in the loop changes: the check stays before the `get`, and the status and preview
     blocks keep reading their own `now`.
5. `src/rbl/capture/process.py` module docstring: add a section titled
   `HEARTBEAT SILENCE (ticket 181)` between the "A killed process loses at most..." paragraph and
   `PHOTOS AND DARK FRAMES (ticket 68)`. In three or four sentences it says: silence is time spent
   listening, so a gap between main-loop passes counts at most `CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S`
   and the clock starts at the first pass; why (a paused Capture Process resumed with heartbeats
   already waiting and ended itself, seen in CI on PR 245, and on the lab PC it would end a recording
   while the application is alive); and that the 10 s limit of ADR 0008 decision 5 is unchanged.
6. `tests/test_capture_config.py`: add `"CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S": 1.0,` to `EXPECTED` on
   the line directly under `"CAPTURE_HEARTBEAT_TIMEOUT_S": 10.0,`.
7. New file `tests/test_capture_heartbeat_silence.py`, with a `WHY THIS EXISTS` module docstring
   (PR 245's CI failure, in two sentences). Its tests drive a real `CaptureProcess` in-process as
   `tests/test_capture_endings.py` does: `sent: list[dict] = []`, `FakeCamera()`,
   `heartbeat_timeout_s=10.0`, and `monotonic=clock`, where `clock` is a small class in the test file
   with a float attribute `t` (starting at 0.0) and a `__call__` returning it. `proc.run` runs on a
   daemon thread; every test queues `{"type": "shutdown", "id": 9}` and `join(timeout=10.0)`s in a
   `finally`. "Wait for hello" means poll `sent` every 0.02 s, for at most 5 s of real time, until it
   holds a message whose `type` is `hello`. Use `caplog.set_level(logging.WARNING, logger="rbl.capture")`
   to read the child's warning.

## Acceptance criteria

- [x] Test `test_a_listening_gap_counts_at_most_one_second` in `tests/test_capture_heartbeat_silence.py`:
      `counted_silence_s(0.02) == 0.02`, `counted_silence_s(1.0) == 1.0`,
      `counted_silence_s(30.0) == 1.0` and `counted_silence_s(-0.5) == 0.0`.
- [x] Test `test_a_pause_before_the_loop_starts_is_not_heartbeat_silence` in
      `tests/test_capture_heartbeat_silence.py`: the process is constructed with the clock at 0.0, then
      `clock.t = 30.0` is set **before** the thread starts. After hello appears in `sent` and a further
      0.5 s of real time, the thread is still alive and `caplog.text` does not contain
      "Heartbeat timed out". (Today the process ends on its first loop pass.)
- [x] Test `test_a_pause_while_listening_counts_one_second_and_silence_still_ends_it` in
      `tests/test_capture_heartbeat_silence.py`: after hello, `clock.t += 30.0` (the pause), then 0.3 s
      of real time: the thread is alive. Then 32 steps of `clock.t += 0.25` with a 0.05 s real sleep
      after each (8 s of listening): the thread is still alive and `caplog.text` does not contain
      "Heartbeat timed out". Then keep stepping `clock.t += 0.25` every 0.05 s until the thread ends or
      10 s of real time pass: the thread has ended, before any `shutdown` was queued, and `caplog.text`
      contains "Heartbeat timed out (10.0 s)".
- [x] (no test: an in-place rewrite of an existing test, which CI runs) `EXPECTED` in
      `tests/test_capture_config.py` gains `"CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S": 1.0`, so
      test_numbers_only checks the new constant.
- [x] (no test: CI's full suite) No test is deleted, and every existing test passes unchanged,
      including test_heartbeat_keeps_alive_and_its_loss_ends_the_process and
      test_heartbeat_loss_closes_files_and_exits in `tests/test_capture_process.py`.

**What tests may fake:** the clock (`monotonic=`) and the camera (`FakeCamera`). Real: the
`CaptureProcess`, its command queue, its main loop on a thread, and `send`. Never call
`_dispatch_command`, never set `_heartbeat_silence_s` or `_last_loop_time` from a test, and never call
`run()`'s internals directly.

**Out of scope:** `CAPTURE_HEARTBEAT_TIMEOUT_S` and `CAPTURE_HEARTBEAT_INTERVAL_S`; the client's
heartbeat `QTimer` in `src/rbl/services/capture_client.py`; the hello timeout and ticket 152's test
fixture; any test-only override that raises the heartbeat limit (do not add one to `tests/conftest.py`);
`stdin_reader` and `build_arg_parser` (including the `--heartbeat-timeout-s` help text); ADR 0008's
text; ticket 153 (hello before OpenCV).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_capture_heartbeat_silence.py tests/test_capture_config.py tests/test_capture_endings.py tests/test_capture_process.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

2026-12-02: Added `CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S = 1.0` in `src/rbl/config/capture_config.py`, `counted_silence_s` in `src/rbl/capture/process.py`, and updated `CaptureProcess` to accumulate capped listening silence starting on the first main-loop pass rather than comparing against construction time. Covered by `tests/test_capture_heartbeat_silence.py` (3 new tests, all seen failing before implementation) and `tests/test_capture_config.py::test_numbers_only`, plus the 11-file capture test selection (172 passed).
