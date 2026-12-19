# Spec: the rest of ADR 0013 - operator rest pause, retirements, coast, true strokes

Status: ready-for-agent

**Binding:** `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (decisions 1, 3, 4, 6),
`docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 5, true stroke),
`docs/adr/0001-tests-first-and-no-muted-failures.md`
**Glossary:** `CONTEXT.md`, Slit motion: Rest pause, Limit stop, Leg budget, Stall, Thimble, True stroke.
No term is new or changed by this effort.
**Tickets:** `.scratch/slit-rest-and-budget/issues/206-*.md` to `212-*.md`
**Tracker conventions:** `docs/agents/issue-tracker.md`

## Where this starts

PR #281 (`4d57de4`) built the first slice of ADR 0013: the rest pause inside every routine, the
leg budgets with 18,000 counts as the full-stroke budget, `SD` sent and read back, and the
`rest_pause_s` / `limit_decel_counts_per_sec2` columns. This effort builds what that slice left out.

## Decisions

1. **Operator rest pause (ADR 0013 decision 1).** The Move and Jog buttons of an axis are refused
   for `REST_PAUSE_S` (2.0 s) after the axis comes to rest, on the Stepper Motors tab and the
   Overview. The refusal lives in `Beamline`, not in the buttons, so no screen can skip it. It is
   decided by a pure rest tracker fed by poll snapshots, with an injected clock. The buttons show
   it: disabled, with a light grey bar filling inside them. Stop and Emergency Stop never wait.
2. **Step creep and the switch map are removed (decision 6).** Edge-return finds the release
   edge by sweep only. The edge-return CSV keeps its `creep_mode` column and always writes
   `sweep`, so old and new files line up. Old switch-map CSVs stay as history.
3. **Coast on homing-log rows (decision 3).** The coast past the trip point is
   speed^2 / (2 x SD). Each homing-log row records it for the homing speed (900 cps: about 1.6
   counts) in a new last column, `limit_coast_counts`. It is an offset, not scatter.
4. **True strokes in config (ADR 0012 decision 5).** Read on the thimble on 2026-12-18
   (`.claude/home-test/true_strokes_20261218.csv`). The dial is 0-25, 0.001 in per division,
   16 counts per division, 400 counts per turn, as CONTEXT says; only the sleeve is marked in mm.
   Whole turns come from the sleeve and the count stroke, the fraction from the dial:

   | Axis | True stroke (counts) | mm (counts / 629.92126) |
   |---|---|---|
   | A | 16,201 | 25.71909 |
   | B | 16,271 | 25.83021 |
   | C | 15,700 | 24.92375 |
   | D | 16,489 | 26.17629 |

   A is 122 counts short of its count stroke (16,323); the developer reads that as slip and
   stores the dial value. B's third forward dial reading (14.6, against 4.4 and 4.4) is a probable
   misreading and was left out of B's stroke, but is stored as read.
5. **Leg budget from true strokes (decision 4).** A stroke leg, and an `HM` from an unknown
   start, may send the axis's true stroke + 1000 counts. An axis with no true stroke keeps 18,000.

## Test seams (confirmed by the developer)

- A pure rest tracker in `rbl.hardware.rest_tracker`; `Beamline` refuses Move/Jog during the
  pause; one GUI test file for the buttons.
- The existing edge-return routine and tab tests for the retirements.
- A pure coast function plus a homing-log writer test.
- A pure leg-budget function, tested against the slit simulator.

## Out of scope

- Slip rates in `slit_calibration.SLIP_RATES` (the developer pastes them from
  `python -m rbl.hardware.slip_rate` after runs on the new build).
- Bench tickets 203-205 (`.scratch/slit-home-drift/`).
- The intermittent CI worker crash in `tests/test_faraday_cup_tab.py`.
- Changing speeds, `SD`, or the rest pause inside routines.
