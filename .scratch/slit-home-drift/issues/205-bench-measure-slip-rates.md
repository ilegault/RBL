# 205: Bench: measure slip rates and put them in config

**Status:** ready-for-developer

**Runner:** developer

**Auto-merge:** no

**Blocked by:** 200 (slip-rate analysis), 203 (true strokes in config)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 29–32; Further Notes: bench work)
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 4 and Consequences: bench order)

## What to build

Bench work, done by the developer. No agent claims this ticket.

1. Run at least 3 stroke-test runs of 10 cycles per axis, on at least 2 different days. Pairs (A+C, B+D) halve the bench time. A stall stops the queue and shows the red banner. Note any stall under `## Comments`.
2. Run edge-return tests with out speed 1800 and `HM` at 900 on each axis (these give the in rate at 900).
3. Run `python -m rbl.hardware.slip_rate <all those CSVs>` from the repo root and read every comment line it prints.
4. Paste the printed entries into `src/rbl/config/slit_calibration.py` `SLIP_RATES`. Commit on its own branch and open a PR, with the tests-first escape in the PR text named in words, as in ticket 203.
5. After the next home of each axis, compare the homing log's `home_drift_counts` with `estimated_drift_counts` and note how well they agree under `## Comments`.

## Acceptance criteria

- [ ] At least 3 stroke runs of 10 cycles per axis, on at least 2 days, with their CSV names under `## Comments` (by hand)
- [ ] `SLIP_RATES` holds `(1800, "out")`, `(1800, "in")` and `(900, "in")` for every axis the analysis could compute, pasted unchanged (by hand)
- [ ] Each axis panel shows a number for estimated drift after a home and some moves at 1800, not "unknown" (by hand)
- [ ] The first measured-versus-estimated comparison noted under `## Comments` (by hand)

## Comments
