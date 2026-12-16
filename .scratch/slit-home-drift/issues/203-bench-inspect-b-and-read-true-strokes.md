# 203: Bench: inspect B, then read the four true strokes on the thimbles

**Status:** ready-for-developer

**Runner:** developer

**Auto-merge:** no

**Blocked by:** 198 (stroke runs on the tab, to drive each axis to its stops), 199 (`slit_calibration.TRUE_STROKES`)

**Spec:** `.scratch/slit-home-drift/spec.md` (Further Notes: bench work; user story 28)
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decision 5 and Consequences: bench order)

## What to build

Bench work, done by the developer. No agent claims this ticket.

1. Inspect B's washer (B and A both took the jaw collision, and B loses 20–47 counts per cycle at 900). Record what you found under `## Comments`.
2. For each axis A–D, run a 1-cycle stroke test from the tab, solo, so the axis ends at its reverse stop. Read the thimble three times. Jog the axis out until the forward limit stops it (or run another 1-cycle stroke and stop it after its out leg) and read the thimble three times at the forward stop. Scale: one division is 0.001 in (16 counts), one turn is 25 divisions (400 counts). A stall-size jump is over 60 divisions.
3. True stroke in mm = (mean forward reading − mean reverse reading) × 25.4. Add one entry per axis to `src/rbl/config/slit_calibration.py` `TRUE_STROKES`:
   `"A": TrueStroke(mm=<mm>, date="<YYYY-MM-DD>", reverse_readings_in=(r1, r2, r3), forward_readings_in=(f1, f2, f3)),`
4. Commit that on its own branch and open a PR. A change to `src/` needs a test change or the documented escape (AGENTS.md §11, tests-first check): config data entered by hand takes the escape in the PR text, naming the reason in words.

## Acceptance criteria

- [ ] B's washer inspected and the finding written under `## Comments` (by hand)
- [ ] `TRUE_STROKES` holds A, B, C and D, each with its date and six readings (by hand)
- [ ] Every true stroke, converted to counts (mm × 629.92126), is within a few hundred counts of that axis's forward stop minus reverse stop in the 1-cycle stroke CSV. A bigger gap means a reading or a stall is wrong (by hand)

## Comments
