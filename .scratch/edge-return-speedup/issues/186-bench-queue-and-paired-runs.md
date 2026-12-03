# 186: Bench: edge-return queue and paired runs at 58, 500, 900 and 1800 cps

**Status:** ready-for-developer

**Runner:** developer

**Auto-merge:** no

**Blocked by:** 182, 183, 184, 185 (run with whichever have landed; the CSV columns say which features each run used)

**Spec:** `.scratch/edge-return-speedup/spec.md`
**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`, `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`

## What to do

A bench session, not code. The app records; the developer judges. Suggested queue (10 cycles, 2000 out-counts unless noted). Rough times assume out at 1800 cps:

| # | Axes | Approach | Out | Creep | Why | ~time |
|---|---|---|---|---|---|---|
| 1 | D | 58 | 1800 | Sweep | solo baseline for the parallel check | 6 min |
| 2 | B+D | 58 | 1800 | Sweep | same D settings, now paired | 6 min |
| 3 | A+C | 58 | 1800 | Sweep | slow-speed slip, X+ and Y+ | 6 min |
| 4 | A+C, B+D | 500 | 1800 | Sweep | middle speed | 2 min |
| 5 | A+C, B+D | 900 | 1800 | Sweep | homing speed | 1 min |
| 6 | A+C, B+D | 1800 | 1800 | Sweep | slit speed | 1 min |
| 7 | C | 900 | 1800 | Step | Sweep against Step on a clean axis | 4 min |
| 8 | D | 58 | at approach | Sweep | links to the 2026-12-02 runs taken out at the approach speed | 12 min |

The first sweep run is also the first time `MG _HMx, _TDx, _BGx` runs against the real controller: if it errors, the sweep's console line says so; fall back to Step.

## Acceptance criteria

- [ ] (by hand) The first Sweep run completes on the real Galil, and its CSV's `edge_lo_counts`/`edge_hi_counts` bracket the edge (lo < hi). Record the bracket widths seen at 58 and at 1800 cps.
- [ ] (by hand) Runs 1 and 2 are both recorded; note D's stop drift per cycle in each, side by side, under Comments.
- [ ] (by hand) The CSV paths of every run are listed under Comments, with anything seen at the bench that the CSV does not show (sounds, a jaw visibly moving wrong, a stall).
- [ ] (by hand) Any safety stop is recorded with its console message and which later queue rows were skipped.

## Gate

None: no code changes. If the bench shows a bug, the developer writes a new ticket; this one records what was seen.

## Comments
