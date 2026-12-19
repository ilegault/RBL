# 210: The homing log records the limit-stop coast

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 3)
**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decision 3), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/services/homing_log_writer.py` (`HOMING_LOG_COLUMNS`, `append_homing_log_row`, `_upgrade_old_header`), `src/rbl/config/hardware_config.py` (`HOMING_SPEED_COUNTS_PER_SEC`, `LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2`), `tests/test_homing_log_writer.py` (all four tests).

## What to build

Glossary term: **Limit stop** (`CONTEXT.md`).

A limit stop brakes at `SD`, so the axis coasts speed^2 / (2 x SD) counts past where the switch tripped: about 6.3 at 1800 cps and 1.6 at 900. ADR 0013 treats this as a fixed offset in the uncertainty. Each homing-log row records it, so the developer can subtract it without working it out.

1. **New `src/rbl/hardware/limit_stop.py`** with a pure function `limit_coast_counts(speed_cps: float, decel_counts_per_sec2: float) -> float` returning `speed_cps ** 2 / (2 * decel_counts_per_sec2)`, unrounded. It raises `ValueError` when `decel_counts_per_sec2 <= 0`. No Qt imports.
2. **`homing_log_writer.py`:**
   - Append `"limit_coast_counts"` as the last entry of `HOMING_LOG_COLUMNS`.
   - Each row's last cell is `f"{limit_coast_counts(SC.HOMING_SPEED_COUNTS_PER_SEC, SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2):.1f}"`, which is `"1.6"` today.
   - `HomingLogRow` does not change: like `rest_pause_s`, the value records the regime the home ran under.
   - `_upgrade_old_header` already pads a file whose header is a prefix of the new one. A log written with the current ten columns gains the new column with empty cells on old rows.
3. **Update the module docstring** so it says the last three columns record the regime.
4. **Existing tests** in `tests/test_homing_log_writer.py` that compare the last two header cells (`rows[0][-2:]`) or a literal ten-column list are rewritten in place for the new last column, keeping at least as many asserts.

## Acceptance criteria

- [x] Test `test_limit_coast_is_v_squared_over_twice_sd` in `tests/test_limit_stop.py` (new):
  - `limit_coast_counts(1800, 256000)` is exactly `6.328125`
  - `limit_coast_counts(900, 256000)` is exactly `1.58203125`
  - `limit_coast_counts(900, 0)` raises `ValueError`
- [x] Test `test_homing_log_rows_record_the_limit_coast` in `tests/test_homing_log_writer.py` (temp directory): one appended row gives a header ending `["rest_pause_s", "limit_decel_counts_per_sec2", "limit_coast_counts"]` and a row ending `["2.0", "256000", "1.6"]`.
- [x] Test `test_an_old_header_gains_the_coast_column_with_empty_cells` in `tests/test_homing_log_writer.py`. A log written with the first ten columns and one row, followed by one new append, gives:
  - the full new header
  - the old row's `limit_coast_counts` as `""` and its `limit_decel_counts_per_sec2` still `"256000"`
  - the new row's `limit_coast_counts` as `"1.6"`
- [x] Existing tests still pass (no test: CI's full suite)

**What tests may fake:** nothing beyond the temp directory. The writer, the CSV on disk and `limit_coast_counts` are real.

**Out of scope:**
- Adding the coast to the stroke-test or edge-return CSVs.
- Correcting any recorded position by the coast (it is recorded, not applied).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_limit_stop.py tests/test_homing_log_writer.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-19 — Implemented (PR #284)

- **Built:**
  - `src/rbl/hardware/limit_stop.py`: pure `limit_coast_counts(speed_cps, decel_counts_per_sec2) -> float` returning `speed_cps ** 2 / (2 * decel_counts_per_sec2)` and raising `ValueError` when `decel_counts_per_sec2 <= 0` (no Qt imports).
  - `src/rbl/services/homing_log_writer.py`: appended `"limit_coast_counts"` as the last entry of `HOMING_LOG_COLUMNS`, recorded `f"{limit_coast_counts(SC.HOMING_SPEED_COUNTS_PER_SEC, SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2):.1f}"` (`"1.6"`) at the end of each appended row, and updated the module docstring to document the last three regime columns.
  - `tests/test_homing_log_writer.py`: updated existing tests that checked the previous 10-column header or trailing 2 cells, and added the new acceptance tests.
- **Verification:**
  - `test_limit_coast_is_v_squared_over_twice_sd` (`tests/test_limit_stop.py`) proves the pure coast formula and non-positive deceleration guard.
  - `test_homing_log_rows_record_the_limit_coast` (`tests/test_homing_log_writer.py`) proves the new last column header and `"1.6"` cell value.
  - `test_an_old_header_gains_the_coast_column_with_empty_cells` (`tests/test_homing_log_writer.py`) proves upgrading a 10-column log pads old rows with `""` while preserving `"256000"` and writes `"1.6"` on new rows.
  - Full CI suite (`lint` + `test (3.14)`) passed on PR #284 (after rerunning an unrelated intermittent worker crash in `tests/test_faraday_cup_tab.py`).
