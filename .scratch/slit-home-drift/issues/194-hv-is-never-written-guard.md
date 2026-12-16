# 194: Guard: the app never writes `HV`

**Status:** done

**Runner:** any

**Auto-merge:** no

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (Testing Decisions: "Guard tests"; Out of Scope: "Changing `HV` or the homing speed")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 10), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/galil_driver.py` (every command string the driver builds), `tests/test_auto_home.py` (`test_the_together_path_is_gone`: a guard of the same kind).

## What to build

`HV` (the speed of `HM`'s second stage) stays at the controller's value until the D retest's stop codes show whether stage 2 runs. This guard fails the day any Galil code builds a command that sets `HV`.

The scan covers every `.py` file under `src/rbl/` whose text contains `GalilController` or `galil_driver` (today: `gui/motor_tab.py`, `hardware/galil_driver.py`, `hardware/galil_workers.py`, `hardware/serial_transport.py`, `state/motor_control.py`). The test selects the files by that rule, not from a fixed list, so new Galil code is covered. It does not scan the whole tree, because "HV" also means high voltage there ("HV Amplifiers", "HV interlock"), and those strings would match.

In each selected file, it looks for a string literal that starts with `HV` followed by a space, comma or `{`, using the regex `["']HV[\s,{]` on the raw file text. Reading `_HV` (`MG _HV...`) does not match, because `_` comes before `HV`. On failure, the test names each file and line.

This guard passes on today's code, so it cannot fail on the base branch. That is why this ticket is `Auto-merge: no` and its criterion names the test without backticks: the developer merges it.

## Acceptance criteria

- [x] Test test_no_source_file_writes_hv in `tests/test_galil_protocol.py`: the scan above selects at least the three files `galil_driver.py`, `galil_workers.py` and `motor_tab.py`, and finds no match in any selected file. A string written in the test itself with the literal `"HV ,,,256"` does match the same regex, so the regex is proven able to fail. (no test: guard test, passes on base)

**What tests may fake:** nothing. It reads the real source tree.

**Out of scope:** reading `_HV` (ticket 193); any change to source code.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_galil_protocol.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16:** Added `test_no_source_file_writes_hv` to `tests/test_galil_protocol.py`. The test scans every `.py` file under `src/rbl/` containing `GalilController` or `galil_driver` (asserting at least `galil_driver.py`, `galil_workers.py`, and `motor_tab.py` are selected), verifies `re.compile(r"""["']HV[\s,{]""")` matches `"HV ,,,256"`, and asserts zero matches across all selected files (reporting `file:line` on failure). Proves the sole acceptance criterion; local gate and PR #269 CI (`lint` and `test (3.14)`) passed. Held for developer merge (`Auto-merge: no`).
