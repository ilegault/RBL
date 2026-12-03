# Spec: faster edge-return tests that report everything they did

**Binding:** `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`,
`docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`,
`docs/adr/0001-tests-first-and-no-muted-failures.md`
**Glossary:** `CONTEXT.md`, Slit motion: Out speed, Step creep, Sweep creep, Edge bracket,
Paired run, Edge-return queue (new); Release edge, Approach speed, Edge-return test (changed)
**Tickets:** `.scratch/edge-return-speedup/issues/182`–`186`

## Problem

An edge-return run at 50-58 cps takes about 14 minutes per axis, almost all of it the two
2000-count trips at the approach speed. At 900/1800 cps the one-count step creep, waited on at
rest every 0.2 s, is most of the run. The developer has a short bench session to collect runs at
58, 500, 900 and 1800 cps on all four axes, and needs every CSV to say exactly how it was taken
so solo/paired, fast-out/slow-out and step/sweep runs can be told apart afterwards.

## Solution

1. The out move before each `HM` runs at 1800 cps (the pre-home move's speed) or at the
   approach speed, chosen per run.
2. A Sweep creep finds the release edge in one continuous move out at the approach speed and
   records an edge bracket. The Step creep stays, unchanged.
3. Each CSV row carries the run's settings, when its cycle finished, and why the run ended.
4. An edge-return queue runs operator-built rows in order.
5. Paired runs (A+C, B+D) run two non-opposing axes at once, singly or from the queue.

## User stories

1. As the developer, I choose the out speed per run, so slow approaches can be tested without a
   slow move out, and I can still repeat the old way.
2. As the developer, I choose Step or Sweep per run, so fast-speed runs do not spend most of
   their time creeping.
3. As the developer, every CSV row says the out speed, out-counts, creep mode, the paired axis,
   when the cycle ended and why the run ended, so I can compare runs later without memory.
4. As the developer, I build a queue of runs, reorder and remove rows, run it, and cancel it.
5. As the developer, an axis that stops for safety is not driven again by later queue rows.
6. As the developer, I run A with C or B with D at the same time and see in the CSV which runs
   were paired, so I can check whether pairing changes the drift.
7. As the developer, the app reports numbers and never decides a run passed or failed.

## Decisions (from ADR 0011 and the grilling)

- Out speed choice: 1800 cps (`SC.DEFAULT_SPEED_COUNTS_PER_SEC`) offered first; approach speed second.
- Sweep speed is the approach speed. A sweep is one move of up to 400 counts
  (`SC.HOME_CREEP_MAX_COUNTS`) out, sampled with one controller query per reading
  (`MG _HMx, _TDx, _BGx`), stopped at the first clear reading.
- Edge bracket: Step mode (edge - 1, edge); Sweep mode (last tripped `_TD`, first clear `_TD`).
  `edge_counts` = the clear end in both modes.
- CSV keeps today's 8 columns in order and appends: `edge_lo_counts`, `edge_hi_counts`,
  `out_speed_cps`, `out_counts`, `creep_mode`, `paired_axis`, `cycle_end_time`, `run_end_reason`.
- Safety stops are unchanged and still end the run (or that axis of a pair).
- Pairs: only `AC` and `BD`. The two axes share the one `GalilController`; its command lock is
  the only coordination.
- Queue rows carry: axis or pair, approach speed, out speed choice, creep mode, cycles, out-counts.

## Out of scope

- Homing, Auto-Home and the two-pass 4-count agreement (ADR 0010 decisions 1-5). A separate note
  covers revisiting the agreement rule later; no tickets.
- The switch map.
- Any automatic verdict, pass/fail or lost-step judgement written to the CSV.
- Faster polling of the Step creep; jumping across the stop-to-edge gap; shorter default out-counts.
- Pairs of opposing jaws (A+B, C+D).
