# 211: Thimble true strokes in slit_calibration

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Deletes tests:** tests/test_estimated_drift.py::test_slit_calibration_tables_start_empty

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-rest-and-budget/spec.md` (decision 4)
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 5), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/config/slit_calibration.py` (module docstring, `TrueStroke`, `TRUE_STROKES`), `src/rbl/hardware/slip_rate.py` (how `main` reads `TRUE_STROKES`: `strokes[axis].mm * SC.STEPS_PER_MM[axis]`), `tests/test_estimated_drift.py` (`test_slit_calibration_tables_start_empty`), `.claude/home-test/true_strokes_20261218.csv` (the raw readings).

## What to build

Glossary terms: **Thimble**, **True stroke** (`CONTEXT.md`).

The developer read each axis's true stroke on the thimble on 2026-12-18. The dial reads 0.001 in per division (16 counts). Whole turns came from the sleeve, which is marked in mm, and from the count stroke. The table below is the result. This ticket enters it as data; nothing is computed at run time.

1. **`slit_calibration.py`:**
   - `TrueStroke` keeps its fields and order (`mm`, `date`, `reverse_readings_in`, `forward_readings_in`).
   - Its docstring says each reading is the dial position within a turn, in inches (division x 0.001), as read at that stop. Whole turns were read from the sleeve, which is in mm.
   - The module docstring no longer says both tables start empty: `TRUE_STROKES` is filled, and `SLIP_RATES` still starts empty.
2. **`TRUE_STROKES` becomes exactly:**

   | Key | `mm` | `date` | `reverse_readings_in` | `forward_readings_in` |
   |---|---|---|---|---|
   | `"A"` | `25.71909` | `"2026-12-18"` | `(0.0146, 0.0143, 0.0142)` | `(0.0019, 0.0018, 0.0017)` |
   | `"B"` | `25.83021` | `"2026-12-18"` | `(0.0126, 0.0125, 0.0122)` | `(0.0044, 0.0044, 0.0146)` |
   | `"C"` | `24.92375` | `"2026-12-18"` | `(0.0045, 0.0045, 0.0042)` | `(0.0232, 0.0231, 0.0231)` |
   | `"D"` | `26.17629` | `"2026-12-18"` | `(0.0070, 0.0069, 0.0069)` | `(0.0012, 0.0014, 0.0016)` |

   Each entry gets a one-line comment giving its stroke in counts: A 16201, B 16271, C 15700, D 16489. On B, add: `# third forward reading (0.0146) is a probable misreading; B's stroke uses the other two`. On A, add: `# 122 counts short of its count stroke (16323): slip on the approach`.
3. **Remove `test_slit_calibration_tables_start_empty`** (on the **Deletes tests:** line). Its frozen-instance checks move into the new test below.

## Acceptance criteria

- [x] Test `test_true_strokes_hold_the_12_18_thimble_readings` in `tests/test_slit_calibration.py` (new):
  - `set(TRUE_STROKES)` is `{"A", "B", "C", "D"}`
  - every `date` is `"2026-12-18"`
  - `round(TRUE_STROKES[a].mm * SC.STEPS_PER_MM[a])` is 16201, 16271, 15700, 16489 for A, B, C, D
  - `TRUE_STROKES["B"].forward_readings_in == (0.0044, 0.0044, 0.0146)`
  - `SLIP_RATES == {}`
  - assigning to a `TrueStroke`'s `mm` or a `SlipRate`'s `rate` raises `FrozenInstanceError`
- [x] Existing tests still pass. `tests/test_slip_rate.py` passes its own `true_strokes=`, so it is unaffected. (no test: CI's full suite)

**What tests may fake:** nothing. The config module is read as shipped.

**Out of scope:**
- Using the strokes for the leg budget (ticket 212).
- Entering slip rates.
- Any GUI for editing calibration (only the developer edits this file).

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_slit_calibration.py tests/test_estimated_drift.py tests/test_slip_rate.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-19:** Built in PR #283.
  - Populated `rbl.config.slit_calibration.TRUE_STROKES` with the 2026-12-18 micrometer thimble measurements for axes `"A"`, `"B"`, `"C"`, `"D"` (with stroke count comments and the notes on A's 122-count approach slip and B's third forward reading), updated `TrueStroke` and module docstrings, and kept `SLIP_RATES` empty.
  - Removed `tests/test_estimated_drift.py::test_slit_calibration_tables_start_empty` (per `Deletes tests:`) and moved its frozen-instance assertions into `tests/test_slit_calibration.py::test_true_strokes_hold_the_12_18_thimble_readings`.
  - Proving tests: `tests/test_slit_calibration.py::test_true_strokes_hold_the_12_18_thimble_readings` proves all `TRUE_STROKES`/`SLIP_RATES`/immutability assertions; CI (`lint` and `test (3.14)` full suite on PR #283, run 50514426743 after rerunning the known intermittent `tests/test_faraday_cup_tab.py` worker crash) proves existing tests still pass.
