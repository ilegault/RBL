# ADR 0012 - Slits are homed once; lost steps are measured, not gated

- **Status:** Accepted; decisions 7 and 8 amended by ADR 0013 (rest pause, leg budget)
- **Date:** 2026-12-16
- **Supersedes:** ADR 0010 decision 2 (two passes that must agree) and decision 5 (Auto-Home
  All one axis at a time)
- **Amends:** ADR 0011 (the edge-return queue becomes the test queue, and a stall stops it)

## Context

ADR 0010 homes with two `HM` passes and refuses to set zero when their stop positions differ
by more than 4 counts. On 2026-12-16 Auto-Home All refused A (pass gap 9 counts, about
14 um) and B (5 counts).

The gate does not judge the zero. Zero is defined at the second stop, the commanded position
at the moment the home switch stopped the axis, so steps lost before that moment cannot
reach the zero. The gap only measures the steps lost on one round trip of about 4000 counts
(pre-home move out at 1800 cps, `HM` back at 900), and a good zero is thrown away because of
it.

The edge-return CSVs (2026-11-23 to 2026-12-04) show the drift per cycle (2000 out at 1800,
`HM` back) is mostly one-directional and differs by axis and speed: A about -5 counts per
cycle with `HM` at 900, B -20 to -47, C about -1, D about 0. A and B both hit each other in
the jaw collision; it is not known which is more damaged. D at 1800 stops at two positions
about 120 counts apart, and in run `D_20261203_153313` lost about 28,900 counts in one cycle
(a stall) while the run still reported every cycle `completed`.

From the DMC-41x3 command reference: in stepper mode `HM` is two stages, the second
approaching the home edge again at `HV` (default 256 cps, never set by the app). On these
slits the reverse limit usually ends stage 1 (stop code 3) so stage 2 does not run; when it
does (code 10) it runs in the slow range where these slits slip. The position latch (`AL`)
works only on encoder and general inputs, not on limit or home inputs, so a switch position
is always a stop position after deceleration (`DC` 25600: about 63 counts at 1800 cps).

Each slit drive has a micrometer thimble that turns with the motor: one division is 0.001 in
(16 counts), one turn 25 divisions (400 counts), matching the 629.92 counts/mm scale. It
shows motion the jaw really made, and it is the only position reference outside the
controller. Home and the reverse limit are only one reference; with a single reference every
measurement is a closed loop and only the difference between in and out slip can be seen.
The forward limit is a second reference, and the thimble gives the true distance between them.

The developer operates the slits at 1800 cps and homes at 900, and wants the app to report
what it measured, not decide in the moment what is good or bad. He will run long test queues
unattended and wants them stopped if a jaw stalls.

## Decision

1. **Homing is one home pass**: the pre-home move if needed, `HM` at 900, the stop check of
   ADR 0010 decision 1, then `DP 0` and `DE 0` at the stop. Homing fails only when that pass
   fails. A pass that ends with the home switch tripped and the reverse limit clear is
   accepted, zero is set, and a warning is shown and logged.
2. **Every home on a zeroed axis records its home drift**: the stop position read before
   zero is redefined. A home drift over 1000 counts (stall size) still sets zero, shows a
   prominent warning, and Auto-Home All carries on.
3. **Homing log:** one CSV appended forever, one row per home: time, axis, stop code, home
   drift (blank if the axis was not zeroed), estimated drift at that moment, travel since the
   last zero split by speed and direction, and any warning.
4. **Slip rates** are signed counts lost per count moved, per axis, speed and direction, for
   the three motions an operator uses: out at 1800, in at 1800, and in at 900 (the home
   move). A tested analysis function computes them and prints config entries; the developer
   pastes them into config with the date and source CSV names. The app never recomputes a
   rate on its own. With true stroke S counts (thimble mm x 629.92126) and stalls left out:
   out rate at 1800 = (mean out-leg count - S) / S; in rate at 1800 = (mean in-leg count - S)
   / S; the spread of each is its leg-to-leg standard deviation. The in rate at 900 comes
   from edge-return runs (out 2000 at 1800, `HM` back) once the out rate at 1800 is known.
5. **True stroke** is read on the thimble once per axis, three readings at the reverse stop
   and three at the forward stop, averaged, and stored in config with the date and the
   readings. An axis is re-read after any hardware change to it.
6. **Estimated drift** is how far the jaw is from its commanded position now: for every move
   since the last zero, the counts the controller actually sent times the slip rate for that
   axis, speed and direction, summed. Its spread is the per-move spreads added linearly. It
   is unknown when a needed rate does not exist, and from any motion at a speed other than
   1800 (except a home) until the next home. It is shown on each axis and logged; it turns
   amber above the re-home threshold (operator-adjustable on the Slits tab, default 0.1 mm).
   It never blocks anything.
7. **Stroke test:** each cycle moves out at 1800 until the forward limit stops the axis
   (forward stop), then in at 1800 until the reverse limit stops it (reverse stop), with no
   `HM` and no zeroing. It runs solo or paired like edge-return. Each cycle records both stops,
   both stop codes and a stall flag.
8. **Test queue:** edge-return and stroke runs share one queue. A stall is a stop position
   that moves more than 1000 counts from the same stop in the cycle before. A stall ends the
   run on both axes of a pair, starts no further rows, leaves both axes at rest, marks the
   stalled axis not zeroed, and shows a non-modal red banner that stays until dismissed.
   Edge-return also records the stop code each cycle.
9. **Auto-Home All homes in pairs by default**: A with C, then B with D (jaws that cannot
   meet). A setting turns pairing off (one axis at a time). If an axis in a pair fails, the
   pair finishes and the next pair is not started.
10. **`_HV` is read and logged per axis on connect.** `HV` is not changed until the stop
    codes from the D retest show whether `HM` stage 2 runs.

## Consequences

- No home is refused for lost steps any more. Lost steps are reported as home drift
  (measured) and estimated drift (predicted) instead.
- Until slip rates are in config, estimated drift reads unknown. Bench order: inspect B,
  read the four true strokes, then at least 3 stroke-test runs of 10 cycles per axis on at
  least 2 days.
- Paired homing roughly halves Auto-Home time.
- Not in this decision: partial strokes (slip by region of travel), home-then-move, and
  homing all four axes at once.

## Alternatives considered

- **Keep the agreement gate with an adjustable limit, or ask the operator on a gap.** Either
  still judges the zero by a number that does not describe it.
- **An uncertainty that grows with time at a speed.** Steppers lose steps in events tied to
  speed, load and direction, not per second, and the measured drift is mostly a one-way
  bias, not scatter.
- **Home-only measurements.** They cannot separate in from out slip, or a slip that is the
  same both ways from a scale error.
