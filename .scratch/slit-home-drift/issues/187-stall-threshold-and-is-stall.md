# 187: Stall threshold and the pure stall check

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** None (can start immediately)

**Spec:** `.scratch/slit-home-drift/spec.md` (Implementation Decisions: "Stall threshold", "Stall detection")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 2 and 8), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/hardware/edge_return.py` (`is_lost_step_jump`: the shape to copy, a pure function reading its threshold from `hardware_config`), `src/rbl/config/hardware_config.py` (the ADR 0010 block around `HOME_ACCEPTED_STOP_CODES`), `tests/test_edge_return.py`.

## What to build

Glossary term: **Stall** (`CONTEXT.md`, Slit motion).

A prefactor that three later tickets share (home drift, the edge-return stall, the stroke test). Nothing calls it yet.

1. `src/rbl/config/hardware_config.py`: add `STALL_THRESHOLD_COUNTS = 1000` next to the ADR 0010 homing constants, with the comment `# ADR 0012: a stop position that moves more than this from the same stop before is a stall`.
2. New `src/rbl/hardware/stall.py`, a pure module (no Qt, no Galil imports; the docstring says why: it is tested directly and used by routines and by the GUI). One function:

   `def is_stall(previous_counts: int, current_counts: int) -> bool` returns `abs(current_counts - previous_counts) > SC.STALL_THRESHOLD_COUNTS`. It reads the threshold from `hardware_config` at call time, so a test can monkeypatch it.

## Acceptance criteria

- [x] Test `test_a_jump_over_the_threshold_is_a_stall` in `tests/test_stall.py` (new file): `is_stall(0, 1001)`, `is_stall(5000, 3999)` and `is_stall(-12, -1013)` are all `True`.
- [x] Test `test_a_jump_at_or_under_the_threshold_is_not_a_stall` in `tests/test_stall.py`: `is_stall(0, 1000)`, `is_stall(0, -1000)`, `is_stall(-12, -20)` and `is_stall(7, 7)` are all `False`.
- [x] Test `test_stall_threshold_is_1000_counts_and_read_at_call_time` in `tests/test_stall.py`: `SC.STALL_THRESHOLD_COUNTS == 1000`; with it monkeypatched to 10, `is_stall(0, 11)` is `True` and `is_stall(0, 10)` is `False`.

**What tests may fake:** nothing. Pure functions only.

**Out of scope:** calling `is_stall` from any routine or widget (tickets 189, 195, 197); any change to `LOST_STEP_*` or `is_lost_step_jump`.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_stall.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

### 2026-12-16 — Implemented and verified (PR #265)
- Added `STALL_THRESHOLD_COUNTS = 1000` (with ADR 0012 comment) in `src/rbl/config/hardware_config.py`.
- Added pure `src/rbl/hardware/stall.py` with `is_stall(previous_counts: int, current_counts: int) -> bool` reading `SC.STALL_THRESHOLD_COUNTS` at call time.
- Added `tests/test_stall.py`:
  - `test_a_jump_over_the_threshold_is_a_stall` proves jumps > 1000 counts return `True`.
  - `test_a_jump_at_or_under_the_threshold_is_not_a_stall` proves jumps <= 1000 counts return `False`.
  - `test_stall_threshold_is_1000_counts_and_read_at_call_time` proves default 1000 and call-time threshold lookup via `monkeypatch`.
- Gate (`ruff check .`, `check_tests_first.py`, `type_gate.py`, `pytest tests/test_stall.py`) and CI (`lint`, `test (3.14)`) passed.
