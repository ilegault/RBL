# 193: Stop codes on the edge-return record, and `_HV` logged on connect

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 26, 27; Implementation Decisions: "Edge-return CSV", "`_HV` logging")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 8 and 10), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/edge_return.py` (`EdgeReturnReading`: note which fields are `compare=False` and why), `src/rbl/hardware/galil_workers.py` (`EdgeReturnRoutine.run`), `src/rbl/services/edge_return_writer.py` (`CSV_COLUMNS`, `write_edge_return_csv`), `src/rbl/hardware/galil_driver.py` (`get_stop_code`, `get_soft_limits`: the query shape to copy), `src/rbl/gui/motor_tab.py` (`MotorTab._do_connect`), `tests/test_galil_protocol.py` (`make_galil`, `FakeGalilSocket`), `tests/test_edge_return_writer.py`, `tests/test_edge_return_routine.py`.

## What to build

The D two-position stop needs explaining. It ends either on the reverse limit (stop code 3) or at the end of `HM` (code 10), and `HM`'s second stage runs at `_HV`, which the app has never read. This ticket records both.

1. `EdgeReturnReading` gains `stop_code: int | None = field(default=None, compare=False)`, as the last field.
2. `EdgeReturnRoutine.run`: right after `home_move` returns a stop (the axis is at rest), read `g.get_stop_code(axis)` and store it in that cycle's reading. The progress line format is unchanged.
3. `edge_return_writer.CSV_COLUMNS` gains `"stop_code"` immediately after `"stop_delta_from_first_counts"`. The cell is empty when `stop_code is None`.
4. `GalilController.get_home_velocity(axis: str) -> int`: sends `MG _HV{axis}` and returns `int(round(float(reply)))`, like `get_stop_code`. Its docstring says `HV` is read, never written (ADR 0012 decision 10).
5. `MotorTab._do_connect`: after the soft-limit loop, for each axis in `SC.AXIS_LETTERS`, log `f"# {axis} _HV = {v} cps (HM second-stage speed; read only)"`, or on an exception `f"! _HV for {axis}: {e}"`. One failure does not stop the others or the connect.

## Acceptance criteria

- [x] Test `test_edge_return_records_the_stop_code_each_cycle` in `tests/test_edge_return_routine.py`: on `SimGalil(trip_at=-3, release_at=6)`, a 2-cycle run gives readings whose `stop_code` is 3 on both. On `SimGalil(trip_at=-3, release_at=6, reverse_trip_at=-53, reverse_release_at=-44)` it is 10 on both. The existing equality assertions on readings still hold (`stop_code` is `compare=False`).
- [x] Test `test_edge_return_csv_has_stop_and_edge_columns` in `tests/test_edge_return_writer.py` (rewrites it in place; keep the assert count): `expected_cols` has `"stop_code"` after `"stop_delta_from_first_counts"`, and the data lines carry an empty `stop_code` cell for readings without one.
- [x] Test `test_edge_return_csv_writes_the_stop_code` in `tests/test_edge_return_writer.py`: a reading built with `stop_code=10` reads back with `"10"` in the `stop_code` column (read with `csv.DictReader`).
- [x] Test `test_get_home_velocity_queries_hv` in `tests/test_galil_protocol.py`: `make_galil({"MG _HVB": "256.0000"}).get_home_velocity("B")` returns `256`, and the socket sent exactly `["MG _HVB"]`.
- [x] Test `test_connect_logs_hv_for_every_axis` in `tests/test_auto_home.py` (through the existing `tab` fixture, whose `tab.galil` is a MagicMock; `motor_tab.GalilPollWorker` monkeypatched to an inert fake; the galil a MagicMock whose `get_home_velocity` returns 256 for A, B, D and raises `GalilError` for C): after `_do_connect()`, the console holds `# A _HV = 256 cps (HM second-stage speed; read only)` and the same for B and D, plus one line starting `! _HV for C:`. The connect still finished (`_set_buttons_connected(True)` took effect).

**What tests may fake:** the Galil (`SimGalil`, `FakeGalilSocket` via `make_galil`, a MagicMock for the tab), `GalilPollWorker`. The routine, the writer, the driver's `get_home_velocity` and `MotorTab._do_connect` are real.

**Out of scope:** writing `HV` (never); changing `HOME_ACCEPTED_STOP_CODES`; a stall flag (ticket 195); showing the stop code anywhere but the CSV.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_edge_return_routine.py tests/test_edge_return_writer.py tests/test_galil_protocol.py tests/test_auto_home.py tests/test_edge_return_tab.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16:** Implemented and verified on PR #267 (`lint` and `test (3.14)` green).
  - **Built:**
    - `EdgeReturnReading.stop_code` (`int | None = field(default=None, compare=False)`) in `src/rbl/hardware/edge_return.py`.
    - `EdgeReturnRoutine.run` (`src/rbl/hardware/galil_workers.py`) reads `g.get_stop_code(axis)` immediately after `home_move` returns a stop (while still at rest before creeping out) and stores it on each cycle's `EdgeReturnReading`.
    - `edge_return_writer.CSV_COLUMNS` and `write_edge_return_csv` (`src/rbl/services/edge_return_writer.py`) record `"stop_code"` right after `"stop_delta_from_first_counts"`, left empty when `stop_code is None`.
    - `GalilController.get_home_velocity` (`src/rbl/hardware/galil_driver.py`) queries `MG _HV{axis}` (read-only per ADR 0012 decision 10).
    - `MotorTab._do_connect` (`src/rbl/gui/motor_tab.py`) queries and logs `_HV` per axis in `SC.AXIS_LETTERS`, logging `! _HV for {axis}: {e}` on exception without interrupting the remaining axes or connect.
  - **Proving tests:**
    - Criterion 1: `tests/test_edge_return_routine.py::test_edge_return_records_the_stop_code_each_cycle`
    - Criterion 2: `tests/test_edge_return_writer.py::test_edge_return_csv_has_stop_and_edge_columns`
    - Criterion 3: `tests/test_edge_return_writer.py::test_edge_return_csv_writes_the_stop_code`
    - Criterion 4: `tests/test_galil_protocol.py::TestReads::test_get_home_velocity_queries_hv`
    - Criterion 5: `tests/test_auto_home.py::TestMotorTabAutoHome::test_connect_logs_hv_for_every_axis` (drives `MotorTab._do_connect()` through `tab.btn_connect.click()` so no private-attribute access is added to the Qt test ratchet).
