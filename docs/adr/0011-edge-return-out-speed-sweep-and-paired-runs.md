# ADR 0011 - Edge-return test: out speed, sweep creep, queue and paired runs

- **Status:** Accepted; amended by ADR 0012 (test queue, stall stop); decision 2 amended by ADR 0013 (Step creep retired, sweep only)
- **Date:** 2026-12-03
- **Amends:** ADR 0010 decision 6 (how the edge-return test moves out and finds the release edge)

## Context

One edge-return run at 50-58 cps takes about 14 minutes per axis. At 50 cps almost all of a
cycle is the two 2000-count trips at the approach speed: the move out (about 40 s) and the
`HM` approach (about 40 s). The one-count creep to the release edge is 5-14 counts there, a
few seconds. At 900 and 1800 cps it is the reverse: the trips take a couple of seconds, and
the creep of 60-200 one-count steps, each waited on at rest with a 0.2 s poll, takes 20-60 s
per cycle (2026-12-02 CSVs, axes A and D).

The developer wants many more runs at 58, 500, 900 and 1800 cps on all four axes in one
bench session, and wants the speed-ups not to change what the data says without the CSV
showing it. The evidence that slow speeds lose steps is the cycle-to-cycle drift of the stop
position, which the creep does not touch.

## Decision

1. **Out speed is a choice per run**: the pre-home move's speed (1800 cps,
   `DEFAULT_SPEED_COUNTS_PER_SEC`), or the approach speed as ADR 0010 had it. The app offers
   1800 first. Moving out faster than the approach still never leaves the switch slower than
   it arrived (ADR 0009 amendment), and it is what real homing does before `HM`.
2. **Creep mode is a choice per run.** *Step* is the release-edge creep of ADR 0010,
   unchanged. *Sweep* moves out continuously at the approach speed and reads the home switch
   and the step count in one controller query while it moves. Every cycle records an edge
   bracket: the last step count seen with the switch tripped and the first seen clear. In
   Step mode the bracket is (edge - 1, edge). The edge column is the bracket's clear end in
   both modes.
3. **Every CSV row records the run's settings and how it ended**: out speed, out-counts,
   creep mode, the axis it was paired with, when the cycle finished, and why the run ended.
   The app reports data; it does not judge a run good or bad. The safety stops (`HM` ending
   without the home switch, no release within 400 counts, timeouts, cancel) stay, because
   they protect the jaws; their reason goes into the CSV.
4. **An edge-return queue** runs operator-built rows in order. An axis that hits a safety
   stop is left out of every later row.
5. **Paired runs** test two non-opposing axes at the same time: A with C (X+ with Y+) and B
   with D (X- with Y-). Only these two pairs are offered. The X and Y jaws are in separate
   planes, so a failed switch on one cannot drive a jaw into the other, and each pair has one
   axis on each half of the stepper driver (A/B, C/D). This is a measurement, not homing:
   ADR 0010 decision 5 (Auto-Home one axis at a time) is unchanged. Whether running in
   parallel changes slip is itself what the first paired runs are for; the CSV's paired-axis
   column lets solo and paired runs be compared.

## Consequences

- At 58 cps with out at 1800 cps a cycle drops from about 70 s to about 37 s; a paired run
  covers two axes in that time. At 900 and 1800 cps a sweep cycle takes a few seconds.
- New runs with out at 1800 cps measure slip on the slow approach only; older runs measured
  slow-out plus slow-in. The out-speed column keeps them apart.
- A sweep's bracket widens with the approach speed and with link traffic (a paired run
  shares the one Galil link). The width is in the CSV rather than hidden.

## Alternatives considered

- **Shorter out-counts.** Already possible (500 minimum), but slip that grows with distance
  travelled would shrink with it, and earlier runs used 2000.
- **Jumping most of the stop-to-edge gap before creeping.** Changes how many one-count steps
  each cycle takes, which is one of the things under suspicion.
- **Faster polling of the Step creep.** With `LC 1` the driver drops to 25% current the moment
  the pulses stop; reading sooner could catch the jaw before it settles, and there is no bench
  time to show it does not.
- **Parallel runs on opposing jaws.** A failed switch could drive one jaw into the other.
