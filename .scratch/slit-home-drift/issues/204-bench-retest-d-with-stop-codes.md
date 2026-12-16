# 204: Bench: retest D with stop codes logged

**Status:** ready-for-developer

**Runner:** developer

**Auto-merge:** no

**Blocked by:** 193 (stop codes on the edge-return record, `_HV` logged on connect)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 26, 27; Further Notes: "retest D with stop codes logged")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 10)

## What to build

Bench work, done by the developer. No agent claims this ticket.

D at 1800 stops at two positions about 120 counts apart. With stop codes recorded, the two positions can be traced to `HM` ending on the reverse limit (code 3) or at the end of `HM`'s second stage (code 10), which runs at `_HV`.

1. Connect the Galil and copy the four `# <axis> _HV = ... cps` console lines under `## Comments`.
2. Run D's edge-return test with out speed 1800, `HM` at 900, 20 cycles, solo.
3. In the CSV, group the cycles by `stop_code` and note each group's stop positions. Record the result under `## Comments`: whether the two stop positions line up with codes 3 and 10.
4. Decide whether `HV` needs changing. Do not change it here: if it does, that is a new grilling session and an ADR (ADR 0012 decision 10).

## Acceptance criteria

- [ ] `_HV` for all four axes recorded under `## Comments` (by hand)
- [ ] D's 20-cycle CSV attached or named, with the stop positions grouped by stop code under `## Comments` (by hand)
- [ ] A written conclusion on whether `HM` stage 2 runs on D, and whether `HV` needs a decision (by hand)

## Comments
