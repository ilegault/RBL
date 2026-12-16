# 190: Homing log

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 189 (`HomeResult` and the `result` / `axis_result` signals)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 8, 9; Implementation Decisions: "Homing log")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 3), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/services/edge_return_writer.py` (the writer to copy: no Qt, directory from `rbl.config.paths` at call time, `now` injectable), `src/rbl/config/paths.py` (`HOMING_DIR`), `src/rbl/hardware/galil_workers.py` (`HomeResult`), `src/rbl/gui/motor_tab.py` (`AxisControls` homing handlers, `MotorTab` auto-home handlers as ticket 189 left them), `tests/test_edge_return_writer.py`.

## What to build

Glossary terms: **Home drift**, **Estimated drift** (`CONTEXT.md`).

One CSV that grows forever, one row per home, so weeks of drift can be plotted together.

1. New `src/rbl/services/homing_log_writer.py` (no Qt imports; the docstring says why it exists and that it only appends):
   - `HOMING_LOG_FILENAME = "homing_log.csv"`
   - `HOMING_LOG_COLUMNS = ["time", "axis", "stop_code", "home_drift_counts", "estimated_drift_counts", "estimated_drift_spread_counts", "travel_since_zero", "warning"]`
   - frozen dataclass `HomingLogRow` with `time: datetime`, `axis: str`, `stop_code: int | None`, `home_drift_counts: int | None`, `estimated_drift_counts: int | None = None`, `estimated_drift_spread_counts: int | None = None`, `travel_since_zero: str = ""`, `warning: str = ""`.
   - `def append_homing_log_row(row: HomingLogRow, directory: Path | None = None) -> Path` opens `<directory or paths.HOMING_DIR>/homing_log.csv` in append mode (`newline=""`, UTF-8). It creates the directory, writes the header only when the file is new or empty, and writes one row: `time` as `isoformat(timespec="seconds")`, `None` as an empty cell. It returns the path.
2. Every finished home writes one row, success or failure. That covers `AxisControls` on its `HomingWorker.result`, and `MotorTab` on each `AutoHomeAllWorker.axis_result`. The row is built from the `HomeResult`: `warning` is `"; ".join(result.warnings)`, or `"failed: " + result.message` when `not result.success`. The estimate and travel columns stay empty until ticket 202. Then log `# Homing log: <path>` once per home.

## Acceptance criteria

- [x] Test `test_homing_log_appends_rows_across_calls` in `tests/test_homing_log_writer.py` (new file): two `append_homing_log_row` calls into `tmp_path` give one file `homing_log.csv` with exactly one header line equal to `HOMING_LOG_COLUMNS` and two data rows, in call order.
- [x] Test `test_homing_log_row_cells` in `tests/test_homing_log_writer.py`: a row with `time=datetime(2026, 12, 16, 9, 30, 5)`, axis `"B"`, `stop_code=3`, `home_drift_counts=None` and `warning="x"` reads back as `["2026-12-16T09:30:05", "B", "3", "", "", "", "", "x"]`.
- [x] Test `test_every_single_axis_home_writes_a_homing_log_row` in `tests/test_auto_home.py` (`paths.HOMING_DIR` monkeypatched to `tmp_path`, the panel's `HomingWorker` replaced by a fake that emits `result` then `done`): one successful and one failed home of axis A give two rows. The failed row's `warning` starts with `"failed: "` and its `home_drift_counts` cell is empty.
- [x] Test `test_auto_home_writes_one_homing_log_row_per_axis` in `tests/test_auto_home.py` (the tab's auto-home worker driven by hand): `axis_result` for A, B, C, D gives four rows with axes `A, B, C, D` in order.

**What tests may fake:** the homing workers (real signal signatures), `paths.HOMING_DIR` (to `tmp_path`). The writer and the CSV on disk are real.

**Out of scope:** filling the estimate and travel columns (ticket 202); reading or plotting the log; rotating or trimming it.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_homing_log_writer.py tests/test_auto_home.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- 2026-12-16: Implemented `src/rbl/services/homing_log_writer.py` (`HOMING_LOG_FILENAME`, `HOMING_LOG_COLUMNS`, `HomingLogRow`, `append_homing_log_row`) with no Qt imports and wired `AxisControls._on_homing_result` and `MotorTab._on_auto_axis_result` in `src/rbl/gui/motor_tab.py` via `_record_home_result` to append one row per finished home and log `# Homing log: <path>`. Added an autouse `paths.HOMING_DIR` redirect in `tests/conftest.py` so existing homing tests do not write to the operator's Desktop log directory.
  - Criterion 1 proved by `tests/test_homing_log_writer.py::test_homing_log_appends_rows_across_calls`.
  - Criterion 2 proved by `tests/test_homing_log_writer.py::test_homing_log_row_cells`.
  - Criterion 3 proved by `tests/test_auto_home.py::TestHomeButton::test_every_single_axis_home_writes_a_homing_log_row`.
  - Criterion 4 proved by `tests/test_auto_home.py::TestMotorTabAutoHome::test_auto_home_writes_one_homing_log_row_per_axis`.
  - PR: https://github.com/ilegault/RBL/pull/277 (CI green: `lint` and `test (3.14)`).
