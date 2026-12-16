# Spec: slits homed once, lost steps measured and reported instead of gated

Status: ready-for-agent

**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (supersedes ADR 0010
decisions 2 and 5, amends ADR 0011), `docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`
(decisions 1, 3, 4, 6, 7 still stand), `docs/adr/0011-edge-return-out-speed-sweep-and-paired-runs.md`,
`docs/adr/0001-tests-first-and-no-muted-failures.md`
**Glossary:** `CONTEXT.md`, Slit motion: Home drift, Slip rate, Estimated drift, Stall, Stroke
test, Forward stop / Reverse stop, Thimble, True stroke, Test queue (new); Home pass, Zeroed
(changed). Edge-return queue is renamed Test queue.
**Tickets:** `.scratch/slit-home-drift/issues/` (made by `/ticket-set`)

## Problem Statement

Homing refuses to set zero when its two `HM` passes stop more than 4 counts apart. On
2026-12-16 that refused A (9 counts, about 14 um) and B (5 counts), leaving them with no zero.
The gap does not describe the zero: zero is set at the second stop, so steps lost earlier
never reach it. It only measures the slip on one round trip, and a good zero is thrown away
because of it.

Meanwhile the developer has no measure of what he actually cares about: how far each jaw is
from where the app says it is, after a session of moves at 1800 cps. The edge-return data
shows the slip is mostly one-directional and differs by axis (B loses 20-47 counts per cycle
at 900, C about 1), and nothing in the app separates in-slip from out-slip, because every
existing measurement starts and ends at the same switch.

Long unattended test queues are also unsafe today: in run `D_20261203_153313` axis D stalled
(lost about 28,900 counts in one cycle), every cycle was still reported `completed`, and the
queue kept going.

Auto-Home All moves one axis at a time, which is slow, though jaws that cannot meet (A+C,
B+D) are already run together in edge-return tests.

## Solution

- A home is one pass: pre-home move if needed, `HM` at 900, the existing stop check, zero at
  the stop. It fails only for a switch or limit fault.
- Every home of an axis that is already zeroed first reads its stop position, the **home
  drift**: how far the controller's count had wandered from the jaw since the last zero. Every
  home goes into one homing log CSV, so real use builds a record of drift over weeks.
- A new **stroke test** moves an axis limit to limit at 1800 (out to the forward limit, in to
  the reverse limit), so each leg runs between two switches that do not move. With the **true
  stroke** read once per axis on the drive's **thimble**, a tested analysis turns stroke-test
  and edge-return CSVs into signed **slip rates** per axis, speed and direction, printed for the
  developer to paste into config.
- With slip rates in config, each axis shows its **estimated drift**: how far the jaw is from
  its commanded position now, with a spread, turning amber above an adjustable re-home
  threshold (default 0.1 mm). It never blocks anything.
- Edge-return and stroke runs share one **test queue**. A **stall** (a stop position that jumps
  more than 1000 counts cycle to cycle) ends the run on both paired axes, stops the queue,
  marks the stalled axis not zeroed and raises a red banner that stays until dismissed.
- Auto-Home All homes in pairs (A+C, then B+D) by default, with a setting to go one at a time.
- Stop codes are recorded everywhere, and `_HV` is logged on connect, so the D two-position
  stop can be explained after a retest.

## User Stories

1. As the developer, I want homing to always set zero when the home switch is reached, so that a few lost steps on the way never leave an axis without a reference.
2. As the developer, I want a home to be a single `HM` pass at 900 cps after the pre-home move, so that homing matches NEC's procedure and takes half the time.
3. As the developer, I want homing to fail only when the home switch is not reached, the reverse limit is tripped without the home switch, or the axis never comes to rest, so that a failure always means a switch or limit problem.
4. As the developer, I want a home that ends with the home switch tripped but the reverse limit clear to be accepted with a warning, so that I learn whether that happens without losing a good zero.
5. As the developer, I want every home of an already zeroed axis to read the stop position before zeroing, so that I see how far that axis had drifted since its last home.
6. As the developer, I want the home result to show the home drift in counts and mm, so that I can judge it at a glance.
7. As the developer, I want a home drift over 1000 counts to still set zero but show a prominent warning, so that a stall since the last home is never missed and the axis still ends up correctly referenced.
8. As the developer, I want every home logged as one row in a single homing log CSV that keeps growing, so that I can plot weeks of drift together.
9. As the developer, I want each homing log row to carry time, axis, stop code, home drift (blank if the axis was not zeroed), estimated drift at that moment, travel since the last zero split by speed and direction, and any warning, so that measured and predicted drift can be compared.
10. As the developer, I want Auto-Home All to home A and C together, then B and D together, so that it takes about half as long without moving two jaws that can meet.
11. As the developer, I want a setting to turn pairing off and home one axis at a time, so that I can fall back if pairing ever looks suspect.
12. As the developer, I want pairing on by default, so that the normal Auto-Home is the fast one.
13. As the developer, I want a failure in a pair to let that pair finish and then stop Auto-Home before the next pair, so that a jaw whose opposite jaw just failed never moves.
14. As the developer, I want the Auto-Home confirmation, note and tooltip to describe one `HM` pass and the pairing, so that the screen never describes a rule that no longer exists.
15. As the developer, I want a stroke test that moves out at 1800 until the forward limit stops the axis and in at 1800 until the reverse limit stops it, repeated, so that each leg runs between two fixed switches.
16. As the developer, I want the stroke test never to home or redefine zero, so that it measures the controller's count against the switches and nothing else.
17. As the developer, I want each stroke-test cycle to record the forward stop, the reverse stop, both stop codes and a stall flag, so that a run's CSV holds everything it measured.
18. As the developer, I want to run a stroke test solo or paired (A+C, B+D), so that a full characterization takes half the bench time.
19. As the developer, I want stroke tests and edge-return tests in one test queue, so that a long unattended session can mix them.
20. As the developer, I want a cycle whose stop position jumps more than 1000 counts from the same stop in the cycle before to count as a stall, so that a stall is caught the moment it is visible.
21. As the developer, I want a stall to end the run on both axes of its pair and start no further queue rows, so that a jaw is never driven again after it stalled while I am not looking.
22. As the developer, I want both axes left at rest where they are after a stall, so that nothing moves until I look.
23. As the developer, I want the stalled axis marked not zeroed, so that a count thousands off never shows as a position in mm.
24. As the developer, I want a red banner on the Slits tab that stays until I dismiss it and does not block the app, so that I see the stall when I come back or connect by remote desktop.
25. As the developer, I want the stall written to the run's CSV and the log, so that the record of what happened is not just a banner.
26. As the developer, I want every edge-return cycle to record its stop code, so that the D two-position stop can be traced to `HM` ending on the reverse limit (3) or at the end of `HM` (10).
27. As the developer, I want `_HV` read and logged for every axis when the Galil connects, so that I know what speed `HM`'s second stage would run at.
28. As the developer, I want the true stroke of each axis stored in config with the date and the raw thimble readings, so that every slip rate can be traced to the stroke it used.
29. As the developer, I want an analysis I run myself that takes stroke-test CSVs, edge-return CSVs and the stored true strokes and prints slip-rate config entries, so that a rate only changes when I decide it should.
30. As the developer, I want the out and in slip rates at 1800 computed from the stroke-test legs against the true stroke, with stalls left out, so that each direction gets its own number.
31. As the developer, I want the in slip rate at 900 (the home move) computed from edge-return runs once the out rate at 1800 is known, so that a home's measured drift can be compared with the estimate.
32. As the developer, I want each printed slip rate to carry its spread, the number of legs behind it, the date and the source CSV names, so that I can see how much to trust it.
33. As the developer, I want each axis to show its estimated drift with a spread, in counts and mm, so that I know how far the jaw might be from where the app says it is.
34. As the developer, I want estimated drift built from the counts the controller actually sent on each move, so that a move cut short by Stop is counted correctly.
35. As the developer, I want estimated drift to read unknown when a needed slip rate is missing or after any motion at a speed other than 1800 (other than a home), until the next home, so that it never shows a number it cannot back up.
36. As the developer, I want estimated drift to reset to zero at every home, so that it always counts from the last zero.
37. As the developer, I want the estimated drift to turn amber above a re-home threshold I can set on the Slits tab, default 0.1 mm, so that I get a hint to re-home without anything being blocked.
38. As the developer, I want the re-home threshold to persist between app runs, so that I set it once.
39. As the developer, I want nothing about estimated drift to block a move, a home or a test, so that the app reports and I decide.

## Implementation Decisions

- **One home pass** (`AxisHomeRoutine.run`): pre-home move, one `home_move` at the homing speed, then zero. The two-pass loop and the agreement constant `HOME_STOP_AGREEMENT_COUNTS` are removed. The stop check of ADR 0010 decision 1 is unchanged. A pass that ends with the home switch tripped and the reverse limit clear returns success with a warning string the caller shows and logs.
- **Home drift:** if the axis is zeroed when the home pass reaches rest, the stop position read then is the home drift; it is read before `define_zero`. The routine's result carries the stop position, the stop code, the home drift (or none) and any warnings, not only a message string, so the GUI and the homing log use the same values.
- **Stall threshold** is one config constant, 1000 counts, used by both the test queue's stall detection and the home-drift warning.
- **Homing log:** one CSV, append-only, next to the edge-return CSVs. Columns: time, axis, stop code, home drift counts, estimated drift counts, estimated drift spread counts, travel since zero by (speed, direction) bucket, warning. Written by a writer function with no Qt imports, like the edge-return writer.
- **Auto-Home All in pairs:** the worker runs A and C, then B and D. Within a pair the two axes home at the same time (as paired edge-return runs already move two axes); the driver lock keeps one command on the wire. With pairing off it runs A, B, C, D in turn as today. Any failure in a pair: the pair finishes, the next pair is not started, and the summary names failed and skipped axes. Pairing is a persisted setting, on by default. It must not reintroduce the names `MultiAxisHomeRoutine`, `MultiAxisHomeWorker`, `begin_home`, `begin_home_multi`, `set_home_velocity` or the word "Together" (an existing test guards the retired together path).
- **Stroke test routine:** a new routine beside `EdgeReturnRoutine`, same shape (plain class, a `QThread` wrapper, `progress` and `cancelled` callbacks, returns success, message and readings, never raises, never calls `define_zero` or `define_encoder_zero`). Each cycle: set speed 1800, move out until the forward limit stops the axis, wait at rest, read stop position and stop code (forward stop); move in until the reverse limit stops it, same reads (reverse stop). The out and in moves are open-ended moves that the limit ends; a move that comes to rest without its limit tripped fails the run. Readings are a frozen dataclass per cycle.
- **Stall detection** is a pure function: given the previous and current stop positions at the same switch, is the jump over the threshold. It is applied per cycle in both the stroke test and the edge-return test. On a stall the routine stops and returns failure with a stall reason that the queue tells apart from other failures.
- **Test queue:** the edge-return queue model becomes the test queue: each row is an edge-return run or a stroke run with its own settings, pairing rules unchanged. Existing rule kept: an axis that fails a run for safety is dropped from later rows. New rule: a stall cancels the partner's run on the same pair and starts no further rows. After a stall the stalled axis is marked not zeroed and a non-modal red banner is shown on the Slits tab until dismissed. GUI label text "Edge-return queue" becomes "Test queue".
- **Edge-return CSV** gains a stop code column per cycle. **Stroke-test CSV** is a new writer with columns: axis, slit, speed, cycle, forward stop, forward stop code, reverse stop, reverse stop code, stall flag, paired axis, cycle end time, run end reason.
- **`_HV` logging:** a driver query for an axis's homing velocity, called for every axis on connect and written to the log. `HV` is never written.
- **True strokes and slip rates in config:** config holds, per axis, the true stroke in mm with the date and the six raw thimble readings, and a table of slip rates keyed by (axis, speed, direction) for (1800, out), (1800, in), (900, in), each with rate, spread, leg count, date and source CSV names. Both start empty. Only the developer edits them.
- **Slip-rate analysis** is a pure function module plus a small command-line entry point. Inputs: stroke-test and edge-return CSV rows and the true strokes. With S = true stroke mm x 629.92126 and stall cycles excluded: out leg k = forward stop k - reverse stop k-1; in leg k = forward stop k - reverse stop k; out rate at 1800 = (mean out leg - S) / S; in rate at 1800 = (mean in leg - S) / S; spread = standard deviation of the per-leg rates. Positive means counts sent that the jaw did not move. In rate at 900 from edge-return cycles: per-cycle stop drift with the 2000-count out leg's expected slip (out rate at 1800 x 2000) removed, divided by the counts the `HM` leg traveled. With the sign convention above (positive means counts sent that the jaw did not move), that is in rate at 900 = (out rate at 1800 x out counts - stop drift) / `HM` counts; ticket 200 derives it. Output is printed config entries; the app never computes rates itself.
- **Estimated drift** is a pure accumulator object per axis: reset at each home; fed with (counts actually sent, speed, direction) for every completed motion; returns drift counts and spread counts (spreads summed linearly) or unknown. Unknown if any fed motion has a speed or direction with no slip rate in config, or a speed other than 1800 that is not a home. The GUI feeds it from the controller's commanded position before and after each motion it starts, not from the requested distance.
- **Estimated drift display:** each axis panel shows "Est. drift: <counts> ± <spread> cts (<mm> mm)" or "Est. drift: unknown". Amber when |drift| + spread exceeds the re-home threshold. The threshold is a spin box on the Slits tab in mm, default 0.1, persisted the same way as other Slits tab settings.
- **Testability requirements (not preferences):** stall detection, slip-rate analysis, the estimated-drift accumulator and the test-queue rules are pure functions or plain classes with no Qt or Galil imports, because they are tested directly without a widget or simulator. The home and stroke routines take the controller as a constructor argument and never reach for a global, because they are tested against the simulated controller.

## Testing Decisions

- A good test drives the real routine or function through its public surface and checks what it recorded or decided: where zero landed, what home drift was read, which axes moved, what the CSV contains, whether the queue stopped. No test asserts on private helpers or on the order of internal calls except where the order is the behavior (an opposite jaw never moving after a failure; drift read before zero is defined).
- **Simulated controller** (`tests/sim_slit.py`): extended with a forward limit (a trip position; a move that reaches it stops with stop code 2 and `forward_switch` reads tripped) and the existing slip and stall hooks reused for scripted stalls. Used for: one-pass homing, home drift read before zero, accepted-with-warning home, Auto-Home pairing and failure rules, stroke-test cycles and stall end, edge-return stall end. Prior art: `tests/test_auto_home.py`, `tests/test_edge_return_routine.py`, `tests/test_sim_galil_home.py`.
- **Pure functions:** stall detection, slip-rate analysis (hand-computed legs and strokes, stalls excluded, edge-return 900 in-rate), estimated-drift accumulator (reset, sum, linear spread, unknown rules), test-queue rules (stall stops the queue, safety failure drops an axis). Prior art: `tests/test_edge_return.py`, `tests/test_edge_return_queue.py`.
- **Writers:** homing log append across two calls, stroke-test CSV columns, edge-return stop-code column, each read back from disk. Prior art: `tests/test_edge_return_writer.py`.
- **Slits tab** through the existing `tab` fixture: banner appears on a stall and stays until dismissed, threshold box default 0.1 mm and persisted, amber state above threshold, pairing setting default on, Auto-Home texts. Prior art: `tests/test_auto_home.py::TestMotorTabAutoHome`, `tests/test_edge_return_tab.py`.
- **Driver protocol:** `_HV` query sends the right command and parses the reply. Prior art: `tests/test_galil_protocol.py`.
- **Existing tests rewritten in place under the same name** (none deleted):
  - `tests/test_auto_home.py::TestHmHoming::test_hm_home_from_clear_zeroes_at_the_second_stop` (one pass; the name stays, the body checks zero at the single stop)
  - `tests/test_auto_home.py::TestHmHoming::test_hm_home_moves_off_the_switch_before_each_pass`
  - `tests/test_auto_home.py::TestHmHoming::test_hm_home_rejects_a_bad_stop_and_sets_no_zero` (the stops-disagree case is replaced by a far-apart pair of stops that now zeroes)
  - `tests/test_auto_home.py::TestAutoHomeAllWorker::test_homes_every_axis_in_order`
  - `tests/test_auto_home.py::TestAutoHomeAllWorker::test_one_axis_at_a_time` (checks pairing off; pairing on gets new tests)
  - `tests/test_auto_home.py::TestAutoHomeAllWorker::test_a_failure_stops_the_run_and_names_what_was_skipped`
  - `tests/test_auto_home.py::TestMotorTabAutoHome::test_auto_home_confirmation_describes_hm_homing`
  - `tests/test_auto_home.py::TestMotorTabAutoHome::test_auto_home_note_and_tooltip_describe_hm_homing`
  - `tests/test_galil_protocol.py::TestMotionCommands::test_hm_homing_constants_match_adr_0010` (the agreement assert is dropped; the other constants stay)
  - Edge-return queue tests whose labels say "Edge-return queue" follow the rename.
- **Guard tests** (pass on today's code; `/ticket-set` marks their tickets `Auto-merge: no`): `HV` is never written by any routine; `tests/test_auto_home.py::TestMotorTabAutoHome::test_the_together_path_is_gone` stays as is and must keep passing.

## Out of Scope

- Partial strokes (slip by region of travel). Parked until full-stroke in/out rates exist.
- Home-then-move (homing before every commanded position) and moving to saved targets after Auto-Home.
- Homing all four axes at once.
- Changing `HV` or the homing speed.
- Recomputing slip rates inside the app, or any queue-level summary file.
- Stepper position maintenance (`YS`/`QS`); the slits have no encoders.

## Further Notes

- Bench work, owned by the developer (`ready-for-developer` tickets): inspect B's washer; read the four true strokes on the thimbles (three readings at each stop); retest D with stop codes logged; run at least 3 stroke-test runs of 10 cycles per axis on at least 2 days; run the slip-rate analysis and paste the entries into config.
- Until slip rates are in config, estimated drift reads unknown on every axis. That is the expected first state, not a bug.
- Thimble scale: one division 0.001 in = 16 counts; one turn 25 divisions = 400 counts. A stall-sized jump is over 60 divisions.
