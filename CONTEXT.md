# CONTEXT

The vocabulary of the Right Beamline (RBL) control application: what each word
means in this project. Terms only — no implementation detail, no design notes,
no plans. Those live in `docs/adr/` and `docs/`.

If a term here and the code disagree, one of them is wrong. Say which, and ask.
Do not silently pick a side.

---

## Beam optics

**Steerer** — the pair of electrostatic deflection plates that bend the beam on
one axis.

**Differential voltage** — the plate-to-plate voltage across a steerer axis.
**Per-plate voltage** is exactly half of it. Voltages are quoted differentially
unless a figure is explicitly labelled per-plate. The two happen to coincide
numerically at a generator gain of 1000, which is why per-plate figures are
always labelled rather than left to context.

**Deflection** — the *angle* the steerer imparts to the beam. Plate length
affects the angle and only the angle.

**Displacement** — the *distance* that angle produces at the point of interest.
It is the deflection angle times the drift distance, and nothing else: no pivot
correction, no geometric fudge.

**Drift distance** — the free flight path between the steerer and the point of
interest. See *Known collisions* below.

**Turnaround** — the region at each end of a raster sweep where the beam
reverses direction and therefore lingers. Sizing a sweep so that the turnaround
falls off the sample (or off the slit jaws) is a deliberate goal, not an
accident of the geometry.

**Slit reconstruction** — inferring where the beam is from the currents landing
on four slit jaws. A centred beam is solvable without knowing the beam width; an
off-centre one is not, and the reported interval widens to say so rather than
returning a confident number.

---

## Instruments and readings

**Window** — one block of samples off the stream, covering a short span of time,
carrying every channel that the active profile scans. The unit in which readings
arrive.

**Profile** — a named scan list. It determines which channels appear in a window
and at what rate. A channel absent from the active profile reads as absent, not
as zero.

**Snapshot** — a typed, converted reading derived from a window. Raw volts become
amps, kilovolts and milliamps exactly once, before any screen sees them. Screens
render snapshots; they do not convert.

**Device view** — one device's state as rendered on one tab. A single device
usually has several views, on different tabs.

**Cross-tab agreement** — the invariant that every view of one device shows the
same value for that device. An operator reading a number off one screen and
acting on it must not be able to get a different number from another screen.

---

## Calibration

**Ladder** — the ordered set of setpoints a calibration sweep visits.
A **rung** is one setpoint on it.

**Pass type** — the order in which one pass traverses the ladder. `up` and
`down` each visit every rung twice, out and back on each polarity; `random`
visits each rung once, shuffled. The three pass types therefore produce
sequences of *different lengths*, by design. Any code or test that assumes they
are the same length is wrong.

**Hard trip** — the abort of a calibration or characterization run when the
current monitor has stayed at the rail for 5 ms or more. It exists to catch a dead
short. A square edge charging the load leaves the rail sooner. Because the monitor
cannot read above about 20 mA, it is defined by time at the rail, not by a current
level. Never raised during a session or a drift pass (ADR 0006).

**Soft trip** — the abort of a calibration run once the current has stayed above
the soft-trip level (19 mA, just under the rail) for a minimum duration across
consecutive windows. It exists to catch a sustained overload without firing on a
transient. Never raised during a session or a drift pass (ADR 0006).

---

## Amplifier limits and load

**Continuous rating** - the 20 mA an amplifier may supply for as long as it is
driven. The EEL5000 manual calls it "20 mA peak DC".

**Burst rating** - the 100 mA an amplifier may supply for at most 4 ms at a time.
A burst is never an operating point; it is the headroom a spike may use. It exists
only in the amplifier's 100 mA peak AC configuration. The factory configuration is
20 mA DC, which has no burst (`docs/hardware/eel5000-manufacturer-notes.md`).

**Recovery period** - in the 100 mA configuration, the rest of the 100 ms that
begins with a burst. During it the amplifier supplies at most the continuous 20 mA,
and another burst is available once it ends. The manual's "10 mA" is wrong.

**Current limit setting** - the front-panel CURRENT pot, 0.5 to 20 mA (dial 50 =
10 mA, dial 100 = 20 mA; one minor division is about 2 mA). Amplifier LIMIT clamps
the instantaneous current there. Amplifier TRIP turns the HV off when it is reached.
The manual's "0.5 to 10 mA" is wrong.

**Current monitor scale** - 1 V at the current monitor is 2 mA of amplifier current,
so its ±10 V span covers ±20 mA (ADR 0007). The manual's "1 V = 10 mA" is wrong. A
reading at the end of the span is a lower bound on the current, not a measurement.

**At the rail** - a current-monitor sample at the end of its span, |V| ≥ 9.9 V
(about 19.8 mA). The current was at least that; how much more is unknown. What is
recorded about time at the rail is how long it lasted, never a peak.

**Operating point** - the shape, frequency and amplitude an amplifier is commanded to
hold. Changing any of the three is a new operating point.

**Reference current** - the steady current an amplifier draws during the first minute
at an operating point, together with the noise measured over that same minute. It is
captured again whenever the operating point changes.

**Spike threshold** - twice the reference current, raised only as far as needed to sit
five noise widths above the reference. With a quiet monitor it is simply twice the
reference.

**Current spike** - one interval during which an amplifier's current exceeds the spike
threshold for at least two consecutive samples (one sample over a 5-sigma line is
noise: about eight an hour). Its duration, peak and charge describe it. A spike shorter than the monitor
and sampling can resolve has a known charge but only a lower bound on its peak. The
continuous and burst ratings are fixed reference levels, not what defines a spike.

**Load capacitance** - the capacitance an amplifier output drives, measured, never
assumed. It belongs to a load condition and is quoted with when and how it was
measured.

**Load condition** - what is physically connected to an amplifier's output during
a measurement: *disconnected* (the amplifier alone), *cable only* (the HV cable
attached, its far end open) or *on plates* (cable, feedthrough and steerer
plates). Differences between conditions locate where the capacitance lives.

**Characterization result** - one measured load capacitance (and leakage) for one
amplifier at one plate position, under one load condition, by one method, at one time.
Results are kept, never overwritten; the newest one for each combination is what the
application plans from, shown with its age.

**Hardware change** - a dated note that the load may have changed (an amplifier swap is
one kind). Characterization results older than the latest hardware change are shown as
predating it.

**Plate position** - one of the four steerer plates an amplifier can drive: X+, X-,
Y+ or Y-. A position is a place on the beamline, not an amplifier.

**Amplifier** - one physical EEL5000 unit, known by its serial number. An amplifier
can move between plate positions; its measurements move with it.

**Amplifier assignment** - which amplifier drives which plate position, from a given
date. Every load measurement belongs to the assignment in force when it was taken.

**Amplifier swap** - the recorded change from one amplifier assignment to the next,
with its date and an optional note.

---

## Beam interception and collection

**Slit current** — the current a single slit jaw intercepts. There are four, one
per jaw.

**Cup current** — the current collected by the Faraday cup, which sits
downstream of the slits. It is the part of the beam that passed through the
aperture rather than landing on a jaw. One number, measured in a different place
by a different instrument. It is not a fifth slit current.

**Transmitted current** — a synonym for cup current, preferred where the point
being made is the physics (what got through) rather than which instrument read
it.

**Insertion** — one period during which the Faraday cup is in the beam path. The
cup is moved by hand and reports no position, so the application infers an
insertion from the current it sees rather than being told about it.

**Acquisition run** — the samples recorded across one insertion. One insertion
produces one run.

**Idle ping** — a reading taken at low rate while no run is active. Its only job
is to notice an insertion beginning. It is evidence that the application was
watching; it is not measurement data.

**Run start current** and **run end current** — the cup currents at which a run
starts and ends. The run end current is deliberately the lower of the two, so
a current sitting near the boundary cannot start and stop runs repeatedly. ADRs 0002
and 0003 and the code call these the **arm threshold** and **release threshold**; on
screen and in prose they are run start current and run end current.

---

## Cup actuation and dose

**Commanded position** — where the application has told the cup to go. It is a
statement about what was asked for, never about where the cup is.

**Confirmed position** — where the Faraday Cup Controller's own status contacts say
the cup is. This is the authority. Between the two lies a real mechanical lag, and a
cup that was commanded and did not move is the specific failure the pair exists to
expose.

**In transit** — neither the IN nor the OUT status contact asserted. The normal
reading while the cup is moving. Distinct from **indeterminate**, where both are
asserted at once, which is a wiring or controller fault and is never resolved in
favour of one.

**AUTO mode** — the controller state in which it honours remote commands. In LOCAL it
accepts a contact closure and does nothing, so the application reads the AUTO status
contact and does not assume it. LOCAL is not free of the application: the front-panel
buttons still move the cup only while the **interlock** is closed.

**Interlock** — the loop across the controller's remote connector (P1 5–13) that must
be closed before the cup can go OUT by any route: a remote command in AUTO, or the
front-panel buttons in LOCAL. The controller manual's name for it. Cup OUT needs the
interlock closed *and* the OUT command closed; anything else leaves the cup IN. Not
an "enable" — that name is retired. Distinct from the vacuum HV interlock, which
gates high voltage and has nothing to do with the cup. The application closes it on T7
connect and on every cup command and opens it on disconnect and shutdown; the operator
can also *release* it (open, which drives the cup IN) and *close* it from the Faraday
Cup tab. There is no feedback contact: the tab shows the state last commanded.

**Asserted** — a status contact reporting its condition true (cup IN, cup OUT, or
AUTO). Say *asserted*, not *closed*: which way the contact moves when its condition
is true is a wiring fact the bench establishes, and it has been assumed wrong twice.
On this controller all three contacts close when asserted, so an asserted line reads
0 on the T7's pull-ups (meter, 2026-11-08 and 2026-11-20). Which FIO input carries
which contact is a bench fact too: FIO3 carries IN, FIO2 carries OUT, FIO4 carries AUTO.

**Raw contact word** — the `FIO_STATE` integer exactly as the T7 read it, before
decoding into a confirmed position and AUTO mode. The cup log writes it in the
`status_word` column of position and impossible-status rows, so a wrong decode can be
checked against what the contacts actually said.

**Sampling insertion** — a short, commanded insertion whose purpose is to measure the
transmitted current once, not to irradiate anything. Seconds, not minutes. The thing
a sampling insertion is optimised for is brevity: every second it spends in the beam
is a second the specimen is not being irradiated.

**Sampling cycle** — the repeating schedule of sampling insertions across an
irradiation. Its **period** is the interval between insertions and its **dwell** is
how long each one lasts.

**Settle window** — the span at the start of an insertion during which the
picoammeter is still autoranging and its readings are not yet trustworthy. Samples
inside it are recorded but excluded from the insertion's mean.

**Beam-on interval** — the span of time that one insertion's measured current is held
to represent. It runs between insertions, not during them: while the cup is in the
beam, the specimen is not being irradiated.

**Accumulated charge** — the integral of transmitted current over the irradiation, by
zero-order hold: each insertion's current multiplied by its beam-on interval, summed.
It is the honest description of what a periodic sample supports, and it is an
approximation whose error is whatever the beam drifted between insertions.

**Displacement coefficient** — displacements per ion per unit fluence, quoted at a
stated depth. It comes from SRIM, it is entered by an operator, and nothing in this
application can derive it. A dpa figure whose coefficient cannot be traced to a
version and a depth is not a result.

**Fails into the beam** — the property that any loss of drive returns the cup to the
beam path. It belongs to the wiring, not to any code path, and must stay that way.

**Acquisition settings** - the five values an operator can change on the Faraday Cup
tab that decide how a run is bounded and which of its samples count: arm threshold,
release threshold, settle window, cycle period, cycle dwell. Two further values, the
arm debounce and the release interval, are settings but not operator-editable: they
change in the settings file only, with the application closed. See ADR 0002,
amendment 2026-09-24.

**Settings file** - `~/.config/rbl/cup_settings.json`, the stored acquisition
settings. The application owns it while running and rewrites it after every committed
edit; a hand edit made while the application is open is lost. `cup_config.py` holds
the defaults, and the file holds only what an operator changed.

**Settings lock** - the state in which the arm threshold, release threshold and settle
window cannot be edited, because an acquisition run is open or automatic cup insertion
is running. Locked fields are disabled, never silently ignored. Period and dwell are never
locked.

**Pending change** - an edit to the cycle period or dwell that has been accepted but
not yet applied, because applying it would alter an insertion in progress or a
countdown already running. It is displayed with the time it takes effect: the next
period boundary for a period change, the next insertion for a dwell change.

**Saved boundary** - the time automatic cup insertion would have inserted next when it
was stopped. It is kept so that restarting can resume the original schedule rather than
starting a fresh countdown, and it is dropped once the application closes, once the cup
log closes, or once a fresh start sets a boundary of its own. A saved boundary already in the past cannot be resumed and
never produces a catch-up insertion.

**Insertion uncertainty** - the relative standard error of one insertion's post-settle
mean current: the spread of its post-settle samples divided by the square root of their
number, as a fraction of the mean. It says how well one insertion pinned down the
current while the cup was in the beam. It says nothing about drift between insertions,
which is the dominant error in the accumulated charge and which no insertion can observe.
Not to be confused with that dose error, and never called just "the error".

**Dwell mode** - how an insertion decides when to end. In **fixed dwell** it ends when
the dwell has elapsed. In **target uncertainty** it ends as soon as its insertion
uncertainty is at or below the **target uncertainty**, provided it has at least the
minimum number of post-settle samples, or when the **maximum dwell** is reached,
whichever comes first. The fixed dwell and the maximum dwell are two separate values for
two separate modes: editing one never changes the other, and neither is ever called
just "the dwell" where the mode is not obvious.

**Converged insertion** - an insertion in target-uncertainty mode that reached its target
before its maximum dwell. One that reached the maximum dwell first is **not converged**;
its mean still stands as the best estimate of the current and still counts if the
insertion is a counted insertion.

---

## Logging and sessions

**Monitoring log** — the continuous vacuum log. It starts when the application opens,
rolls to a new file at local midnight, and files by month under `data/vacuum/YYYY-MM/`.
It is the only log that runs without being asked for and the only one that rolls over.
See ADR 0004.

**Session** — one Start Session to Stop Session on the Overview tab, and one folder.
Everything recorded for an experiment goes inside it: the beamline CSV, the event log,
the session's `vacuum.csv`, the session's cup log and any video. Video is optional and
may start and stop any number of times within a session. A session never rolls over.

**Cup log** — the Faraday cup record for one session or one test. It is open only when
an operator opened it. A cup log opened with a session lives in the session folder; one
opened from the Overview cup panel without a session is a **test cup log** and lives
under `data/faraday_cup/YYYY-MM/`. At most one cup log is open at a time.

**Not logging** — the state with no cup log open. The cup still reads, moves by hand and
displays, and nothing is written. Shown in the WARN colour wherever cup data is shown.

**Automatic cup insertion** — the sampling cycle running: the application inserting and
withdrawing the cup on its own schedule. It runs only while a cup log is open. Formerly
called *arming the cycle*. Starting it is "start automatic cup insertion", never "arm".

**Manual insertion** — any insertion automatic cup insertion did not command: the Insert
button, a force start, or a hand insertion at the controller. Recorded when a cup log is
open, never counted toward the dose. Typically a beam check before irradiation begins.

**Counted insertion** — an automatic insertion, the only kind that contributes to the
accumulated dose.

**Excluded interval** — a span of time removed from the beam-on interval it falls in:
the cup-in time of a manual insertion, or a stop gap the operator said had no beam on the
specimen.

**Stop gap** — the time between an operator stopping automatic cup insertion and starting
it again in the same cup log. On restart the operator says whether the beam was on the
specimen during it; the answer decides whether it is held at the last current or
excluded.

**Dose continuation** — carrying the accumulated totals from the previous session's cup
log into a new session's. Offered at every session start, with no time limit, because an
irradiation can span more than one session.

**Compact mode** — the Overview's Session Recorder showing only what a run needs:
open/close the camera, the Preview, start/stop the session, take a photo, add a note,
and the status line. It changes what is shown, never what is recorded, and is off each
time the application opens.

---

## Camera

**USB camera** — the generic webcam the application opens through OpenCV. It records
inside the application, as it always has.

**ZWO camera** — the ZWO ASI585MC, a scientific camera read through ZWO's own library at
full bit depth. Only one camera, USB or ZWO, is in use at a time; the operator picks
which. See ADR 0008.

**Capture Process** — the separate program that is the only thing ever to open the ZWO
camera. It runs in the background, started and stopped by the application, and has no
window of its own. The application sends it commands and shows what it sends back. It
is never called "the recorder". See ADR 0008.

**Heartbeat** — the short "still here" message the application sends the Capture Process
every second. After 10 seconds of **heartbeat silence** the Capture Process closes its files,
releases the camera and exits, because the application has gone. See ADR 0008.

**Heartbeat silence** — time the Capture Process spent listening without receiving any
command. A stretch in which the Capture Process itself was paused (a stalled machine, a slow
command) counts as one second at most, because a paused Capture Process is no evidence that
the application has gone.

**Master Recording** — the full-quality frames the Capture Process writes to disk for a
session: every pixel exactly as the camera delivered it, never converted, compressed or
colour-corrected. It is the data. Everything else is a view of it.

**Segment** — one file of a recording, made under one unchanging set of camera
settings. A change to exposure, gain, bit depth or region of interest ends the segment
and starts the next, so no segment ever mixes settings.

**Settings record** — the description written for each segment of the Master Recording:
every camera setting in force for it, the camera's identity, and why the segment ended.

**Frame log** — one row per frame written to the Master Recording: when it arrived, which
segment and frame it is, the cup position and the alumina position at that moment. It
records facts, never conclusions. Its cup position is the end-station Faraday cup's
confirmed position only; the upstream cups are manual and unrecorded, so whether beam
reached the target cannot be read from the frame log alone.

**Region of interest (ROI)** — the rectangle of the sensor the ZWO camera reads out and
records. Everything outside it is never captured. It cannot be changed while the ZWO
camera is recording video; every ROI control is disabled then.

**Draft ROI** — the rectangle drawn over the Preview on the Camera tab that is not yet
the ROI. It can be held to an aspect ratio, moved and resized; nothing the camera
records changes until the operator applies it. Discarding it changes nothing.

**Last ROI** — the most recent ROI, other than the full sensor, that the camera
confirmed. It is remembered across launches; **Back to ROI** restores it exactly, and at
the full sensor it is shown as the Draft ROI.

**Preview** — the small, slow, brightness-stretched picture of the ZWO camera shown on
screen. It is for watching only: it is never saved, and its brightness says nothing
about intensity.

**Preview white balance** — the red and blue gains applied to the Preview so a colour
camera's picture looks natural on screen. Set once by **Auto white balance** or back to
1.0 by **Reset colour**. It changes the Preview only: the Master Recording, photos and
Dark Frames are never colour-corrected.

**Auto exposure** — one click that measures the current ZWO frame once and sets one
exposure from it, as an ordinary recorded setting change that starts a new Segment. It
never adjusts again on its own; the camera's own continuous auto exposure and auto gain
are never used.

**Dark Frame** — a frame taken with the lens capped at a given exposure, gain, bit depth
and region of interest. It measures the sensor's own offset and hot pixels, does not
depend on the beamline, and is kept in a library reused across sessions.

---

## Slit motion

**Slit speed** — the speed, in counts per second, that every motion the operator
commands on an axis runs at: a jog, and a move commanded from any screen. There is
no separate jog speed or move speed. Homing and the measurements (edge-return test,
switch map) do not use it; they run at their own speeds.

**Home switch** — the optical sensor on each slit axis that marks its reference
point. It trips when the jaw is fully in, at beam centre. On these slits it trips at
the same point as the reverse limit.

**Pre-home move** — before a home pass, if the axis is on the home switch or the reverse
limit, one move out of 2000 counts at the slit speed, after which both switches must read
clear. NEC's own procedure; it is skipped when the axis is already clear of both.

**Homing speed** — the speed of the home move: 900 cps, NEC's homing velocity. Fixed; the
operator cannot change it.

**Home pass** — a pre-home move if needed, then the Galil's `HM` at the homing speed,
waiting until the axis is at rest. On these slits the reverse limit ends `HM`, so the pass
is accepted when the home switch reads tripped and the stop code is 3 (or 10). Homing is one
home pass followed by defining zero at its stop. Homing fails only when the pass itself
fails, never because of how far the stop position has moved.

**Stop position** — the commanded position, at rest, where a home pass's `HM` stopped. It
is where homing puts zero, and the edge-return test records it every cycle.

**Release edge** — the position where the home switch first reads clear as the axis moves
out from the stop position, found by a step creep or a sweep creep. Only the edge-return
test measures it; homing does not use it.

**Step creep** — finding the release edge by stepping out one count at a time from the stop
position and reading the home switch at rest after every step.

**Sweep creep** — finding the release edge by moving out continuously at the approach speed
and reading the home switch, together with how far the axis has stepped, while it moves.
Faster than a step creep; its readings are not taken at rest.

**Edge bracket** — the pair of positions that the release edge lies between: the last one
seen with the home switch tripped and the first seen clear. A step creep's bracket is one
count wide; a sweep creep's is as wide as the axis moved between two readings.

**At rest** — an axis whose last move is completely finished: the controller has
sent every step pulse of the move to the motor and none is still on its way. Planning
a move can finish before its last pulses go out, so "the move is done" is not yet at
rest. Every switch reading taken during homing, an edge-return test or a switch map is
taken at rest.

**Approach speed** — the speed the edge-return test runs `HM` and sweeps out at, set in the
Approach speed box (2 to 2000 cps, default 900). Homing does not use it; homing always runs
at the homing speed.

**Out speed** — the speed of the edge-return test's move out before each `HM`: either the
pre-home move's 1800 cps, or the approach speed. Chosen per run and recorded with it.

**Reverse limit** — the switch that stops an axis moving further in, toward zero and
beam centre. It is not the home switch, although on these slits both trip at the same
count. A home pass that stops with the reverse limit tripped and the home switch clear has
failed and sets no zero.

**Forward limit** — the switch that stops an axis moving further out, toward the wall.

**Zeroed** — an axis whose zero has been defined (by homing, or by the operator) since the
Galil was last connected. Reconnecting the Galil or an emergency stop makes every
axis not zeroed again, and a stall makes the stalled axis not zeroed. A slit position on an axis that is not zeroed is an offset
from wherever the controller happened to start, not a distance from beam centre.

**Rest pause** — the 2.0 s an axis is held at rest after any move before the next motion
command is sent to it, by any routine or by the operator. It exists so the motor never
starts straight out of a stop, above all a hard limit stop. Stop and Emergency Stop never
wait for it.

**Limit stop** — a stop made by a limit switch. The controller brakes at its limit-switch
deceleration (`SD`), ten times harder than an ordinary stop, so the axis coasts only a few
counts past where the switch tripped (about 6 at 1800 cps).

**Leg budget** — the most counts one move toward a switch may send before it is treated as
a stall: the expected distance plus 1000, or 18,000 when the distance is not known. A motor
that grinds without moving is stopped within about a second instead of running out its
move.

**Lost step** — a step the controller sent that the motor did not take. The
controller still counts it, so the commanded position moves on and the jaw does
not. A stalled stepper loses steps in whole groups of four full steps.

**Home drift** — on an axis that is already zeroed, the stop position a home pass reads
before homing redefines zero. It is how far the commanded position has moved away from the
jaw since the last zero: the steps lost since then, including any lost in the home pass
itself. Homing records it whenever the axis was zeroed, then zeroes as usual.

**Slip rate** — the counts an axis loses per count it moves, for one axis, one speed and
one direction (in or out). Signed, because these slits lose steps in a consistent direction
rather than at random. A slip rate belongs to the hardware it was measured on and carries
the date it was measured.

**Estimated drift** — how far the jaw is from its commanded position right now, estimated:
each move since the axis's last zero, its counts times the slip rate for that axis, speed
and direction, added up. A home's home drift is the estimated drift plus whatever the home
pass itself slipped. An estimate, not a measurement: a stall can lose thousands of steps at
once, and no slip rate predicts it.

**Stall** — one event in which a stepper loses a whole block of steps at once, hundreds to
tens of thousands of counts, as opposed to the few counts a cycle that slip loses. A test
cycle whose stop position jumps by stall size from the cycle before is a stall: the run
ends, the rest of the queue is not started, and the operator is warned. A
leg or `HM` that runs past its leg budget without stopping is also a stall.

**Stroke test** — a measurement of slip by direction: move an axis out until the forward
limit stops it and record the forward stop, then in until the reverse limit stops it and
record the reverse stop, and repeat, without homing or redefining zero. Each leg runs
between two switches that do not move, so each leg's count, set against the true stroke,
shows that leg's slip.

**Forward stop** / **Reverse stop** — the commanded position, at rest, where the forward or
reverse limit stopped an axis during a stroke test.

**Thimble** — the micrometer dial on each slit drive. It turns with the motor, so it shows
motion the jaw really made, not motion the controller counted. One division is 0.001 in
(16 counts); one turn is 25 divisions (400 counts). The only position reference outside the
controller.

**True stroke** — the distance between an axis's reverse stop and forward stop, read on the
thimble. It does not change while that axis's switches and drive are left alone, so it is
read once per axis and again after any hardware change to it.

**Edge-return test** — a measurement of homing repeatability: move an axis out at the out
speed, run `HM` at the approach speed, record the stop position, creep out to the release
edge and record its edge bracket, without redefining zero, and repeat. How each column
spreads, and whether it jumps in lost-step-sized groups, separates switch jitter from lost
steps; comparing the two columns shows whether the creep out is itself losing steps. The
test reports what it measured; it does not judge a run good or bad.

**Paired run** — an edge-return test on two axes at once whose jaws cannot meet: A with C
(X+ with Y+) or B with D (X- with Y-). Never two jaws of the same pair of slits. Each axis's
record names the axis it ran alongside.

**Test queue** — a list of edge-return and stroke-test runs the operator builds, each with
its own axis or paired run and settings, run one after another. An axis that stops a run for
safety is left out of the rest of the queue; a stall stops the whole queue.

**Switch map** — a measurement of where an axis's switches change state: step the
axis slowly in through the home switch and the reverse limit, then back out, reading
every switch at each step, without redefining zero. It shows where each switch's edge
is, which one trips first, the gap between them, and how far apart the trip and
release points are.

---

## Known collisions

**"Beam current" means two things.** The four slit currents and the one cup
current are both current from the beam, read in different places, and they do
not agree with each other — nor should they. Prefer *slit current* and *cup
current*. Do not write *beam current* unqualified.

**"Trip" means two things.** The application's *hard trip* and *soft trip* are
aborts it raises from the current monitor. The amplifier's own LIMIT and TRIP are
front-panel modes of its internal current circuit: LIMIT clamps the instantaneous
current at the current limit setting and the output stops following its input;
TRIP turns the HV off when the setting is reached (reset by HV ON under manual
control; it re-enables itself within milliseconds under remote control). Say
*amplifier LIMIT* or *amplifier TRIP* for the hardware, never bare "trip".

**"Drift" means two unrelated things.** In optics it is the flight distance
between the steerer and the sample. In calibration it is a long-running pass
that holds a setpoint and watches it wander over hours. Prefer *drift distance*
and *drift pass* wherever both could be meant.

**"Position" means commanded or confirmed, never both.** They differ by a mechanical
lag and, when something is wrong, by more than that. Say which one is meant.

**"Session" used to mean two things.** The cup writer (`CupSessionWriter`) and older
code called one run of the application a session. A session is now only Start Session
to Stop Session on the Overview tab. The cup's file is a *cup log*. Do not use
*session* for an application run.

**"Arm" used to mean two things.** The arm threshold (a current) and arming the cycle (an
action). On screen these are now *run start current* and *start automatic cup
insertion*. The code identifiers keep the old names.

**"Recorder" means two things already.** `SessionRecorder` runs a session and
`VideoRecorder` writes the USB camera's video. The program that owns the ZWO camera is
the *Capture Process*; do not call it a recorder.
