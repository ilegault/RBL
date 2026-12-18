# ADR 0013 - Slits rest before every move; a stalled leg is stopped by a budget

- **Status:** Accepted
- **Date:** 2026-12-18
- **Amends:** ADR 0012 decision 7 (stroke-test legs) and decision 8 (what counts as a stall);
  ADR 0011 decision 2 (creep mode: Step retired); ADR 0010 (homing's `HM` move gets a budget)

## Context

On 2026-12-18, in a paired stroke run (B with D, 15:39), axis D stalled on the out leg of
cycle 3, the move that starts straight after the reverse-limit stop of cycle 2. The
controller kept sending steps at 1800 cps while the jaw did not move, about 55,400 counts
(about 31 s), with a loud grinding noise, until the developer cancelled. D's next run
recorded a forward stop of 72,082 counts against 16,638 before. No stall was reported: the
stroke test checks for a stall only after a leg comes to rest at a switch, and a leg was
allowed 100,000 counts (`STROKE_TEST_MOVE_COUNTS`, about 55 s). The first cycle of a run
has no earlier cycle to compare with. In the same run B's reverse stop jumped 123 counts.
A home's `HM` has a 180 s timeout (`HOME_SEEK_TIMEOUT_S`), so a stalled `HM` could grind
for three minutes.

The developer cannot reproduce the stall by hand. What the tests do that hand moves do not:

- They stop on a limit switch. The Galil decelerates at `SD` when a limit switch stops an
  axis, not at `DC`. The app never set `SD`, so it is the factory default 256,000 counts/s2,
  ten times `DC` (25,600): from 1800 cps the axis stops in about 7 ms and 6 counts. Hand
  moves end on `DC`, away from the switches. (ADR 0012's "about 63 counts at 1800 cps" for
  a switch stop assumed `DC`; with `SD` at 256,000 it is about 6.)
- They start the next move, usually in the opposite direction, about 0.2 to 0.6 s after
  the stop (one poll at rest). With `LC 1` the drive has just dropped to reduced current.

D ran normally again after the event, so a broken gear is not assumed. The developer is in
no hurry, wants the motors and gears to last, and wants the sources of uncertainty kept
apart: speeds stay as they are, and a limit stop stays hard so the stop position stays
close to where the switch tripped.

## Decision

1. **Rest pause.** No automated motion command (a move or `HM`) is sent to a slit axis
   until 2.0 s (`REST_PAUSE_S`) after it is at rest. This covers every routine: homing,
   Auto-Home All, the edge-return test and the stroke test. Cancel works during the
   pause; Stop and Emergency Stop never wait for it. Operator moves get it too: the Move
   and Jog buttons of an axis are disabled for 2.0 s after it comes to rest, with a light
   grey bar filling inside the button, on the Stepper Motors tab and the Overview.
2. **Speeds do not change**: 1800 cps for moves and stroke legs, 900 for homing, the
   chosen approach speed for edge-return.
3. **`SD` stays 256,000, set on purpose.** `startup_sequence()` sends it
   (`LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2`), and `_SD` is read back and logged per axis on
   connect. The coast past the trip point is speed^2 / (2 x SD): about 6.3 counts at 1800
   cps, 1.6 at 900. It is a fixed offset in the uncertainty, not scatter.
4. **Leg budget.** A stroke-test leg moves at most 18,000 counts
   (`FULL_STROKE_LEG_BUDGET_COUNTS`; the longest stroke on 2026-12-18 was about 16,650). A
   leg that ends at its commanded end without reaching its limit is a stall. An `HM` is
   stopped and reported as a stall once it has sent more than its expected distance plus
   1000 counts (`LEG_BUDGET_MARGIN_COUNTS`) without stopping: 2000 after a pre-home move,
   the out-counts in an edge-return cycle, 18,000 from anywhere else. Once true strokes are
   in config, "18,000" becomes that axis's true stroke plus 1000. A stall in a home marks
   the axis not zeroed.
5. **Every record says which regime it ran under**: `rest_pause_s` and
   `limit_decel_counts_per_sec2` columns in the edge-return CSV, the stroke-test CSV and
   the homing log.
6. **Step creep and the switch map are retired.** The edge-return test finds the release
   edge by sweep only. Their old CSVs stay as history. With them gone the rest pause has no
   exceptions; until their removal lands they do not get it.

## Consequences

- A stroke cycle grows from about 18.5 s to about 22.5 s; an edge-return sweep cycle from
  about 4 s to about 10 s.
- Runs from before this decision have no `rest_pause_s` value; they stay separable.
- A stalled leg or home grinds for at most about 1000 counts past what was expected (about
  0.6 s at 1800 cps, 1.1 s at 900), not 31 to 180 s.
- Stroke-test slip rates still include two hard limit stops per cycle, which an ordinary
  move ending on `DC` never has.

## Alternatives considered

- **`SD` equal to `DC` (gentler limit stops).** The jaw would coast about 63 counts past the
  trip at 1800 cps instead of 6, and every stop position would move against all earlier
  data. The developer wants the stops tight.
- **Slowing down before each switch.** These slits slip at slow speed, and it adds a
  variable instead of removing one.
- **A pause only when the direction reverses.** A rule with exceptions is easier to break;
  2 s per move costs nothing here.
- **Inspecting D's gearbox first.** D ran normally after the event, and the gearbox cannot
  be opened with confidence; the motor coupling and wavy washer can be.
