# 191: Slits settings store

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 11, 12, 38; Implementation Decisions: "Auto-Home All in pairs", "Estimated drift display")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 6 and 9), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/config/zwo_settings_store.py` (the whole module: copy its shape, `validate_settings`, `load_settings`, `save_settings`, `SettingsLoadWarning`, atomic save), `src/rbl/config/paths.py` (`CONFIG_DIR`, `ZWO_SETTINGS_STORE`), `tests/conftest.py` (`_never_touch_the_real_zwo_settings_store`), the tests of the ZWO store (find them with `grep -rln zwo_settings_store tests`).

## What to build

The Stepper Motors tab (`MotorTab`, which the spec calls the Slits tab) persists nothing today. It needs two settings that survive a restart: whether Auto-Home pairs axes, and the re-home threshold. This ticket adds only the store. Tickets 192 and 201 put it on screen.

The store holds these two settings and nothing else. It must not hold, read or change anything about limit or home switch direction or polarity (`HOME_SWITCH_TRIPPED_IS_LOW`, `CN`, which way is forward): those stay in `hardware_config.py`.

1. `src/rbl/config/paths.py`: `SLIT_SETTINGS_STORE: Path = CONFIG_DIR / "slit_settings.json"`.
2. `src/rbl/config/hardware_config.py`: `AUTO_HOME_PAIRED_DEFAULT = True` and `REHOME_THRESHOLD_MM_DEFAULT = 0.1`, with a comment naming ADR 0012.
3. New `src/rbl/config/slit_settings_store.py`, the same shape as `zwo_settings_store.py`:
   - `STORE_PATH = SLIT_SETTINGS_STORE`
   - frozen dataclass `SlitSettings(auto_home_paired: bool, rehome_threshold_mm: float)` with `defaults()`
   - `validate_settings(raw: dict) -> tuple[SlitSettings, list[SettingsLoadWarning]]`. `auto_home_paired` must be a `bool`. `rehome_threshold_mm` must be a finite number with `0 < x <= 5.0`. A rejected key falls back to its default with one warning, an absent key takes its default silently, and unknown keys are ignored.
   - `load_settings(path=None)` and `save_settings(settings, path=None) -> bool`: never raise, and save is atomic (temp file plus `os.replace`).
4. `tests/conftest.py`: an autouse fixture `_never_touch_the_real_slit_settings_store` pointing `slit_settings_store.STORE_PATH` at `tmp_path / "slit_settings.json"`, worded like the ZWO one.

## Acceptance criteria

- [x] Test `test_slit_settings_default_to_paired_and_a_tenth_of_a_mm` in `tests/test_slit_settings_store.py` (new file): with no file, `load_settings(tmp_path / "s.json")` returns `SlitSettings(auto_home_paired=True, rehome_threshold_mm=0.1)` and no warnings.
- [x] Test `test_slit_settings_round_trip` in `tests/test_slit_settings_store.py`: saving `SlitSettings(False, 0.25)` returns `True`, and loading it back gives the same value and no warnings.
- [x] Test `test_a_bad_slit_setting_falls_back_with_one_warning` in `tests/test_slit_settings_store.py`: a file holding `{"auto_home_paired": "yes", "rehome_threshold_mm": -1}` loads as the defaults with exactly two warnings, keyed `auto_home_paired` and `rehome_threshold_mm`. A file holding `[1, 2]` or invalid JSON loads as the defaults with one warning keyed `"_file"`.
- [x] Test `test_slit_settings_store_never_touches_the_real_file` in `tests/test_slit_settings_store.py`: inside a test, `slit_settings_store.STORE_PATH` is under `tmp_path` (the conftest fixture is active).

**What tests may fake:** nothing beyond `tmp_path`. The store and its files are real.

**Out of scope:** any widget (tickets 192, 201); any other setting; any change to `hardware_config` switch-direction constants.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_slit_settings_store.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16:** Implemented the Slits tab settings store and its test isolation (PR #266):
  - Added `SLIT_SETTINGS_STORE` (`CONFIG_DIR / "slit_settings.json"`) to `src/rbl/config/paths.py`.
  - Added `AUTO_HOME_PAIRED_DEFAULT = True` and `REHOME_THRESHOLD_MM_DEFAULT = 0.1` to `src/rbl/config/hardware_config.py` (citing ADR 0012).
  - Created `src/rbl/config/slit_settings_store.py` with frozen `SlitSettings`, `SettingsLoadWarning`, `validate_settings`, `load_settings`, and atomic `save_settings`.
  - Added autouse `_never_touch_the_real_slit_settings_store` to `tests/conftest.py`.
  - Proved all criteria in `tests/test_slit_settings_store.py`:
    - `test_slit_settings_default_to_paired_and_a_tenth_of_a_mm` proves default loading with no file.
    - `test_slit_settings_round_trip` proves atomic save and lossless reload.
    - `test_a_bad_slit_setting_falls_back_with_one_warning` proves field-level fallback/warnings and `"_file"` warnings on non-object or invalid JSON.
    - `test_slit_settings_store_never_touches_the_real_file` proves the autouse `conftest.py` fixture redirects `STORE_PATH` under `tmp_path`.
  - Local gates (`ruff check .`, `check_tests_first.py`, `type_gate.py`, `pytest ... tests/test_slit_settings_store.py` — 21 passed) and CI (`lint`, `test (3.14)`) passed.
