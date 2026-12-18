# CLAUDE.md — orientation for AI sessions working on RBL

## Agent skills

### Issue tracker

Issues live as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context layout: one `CONTEXT.md` at the repo root, ADRs in `docs/adr/`. See `docs/agents/domain.md`.

RBL is the desktop control/DAQ application for the **Right Beam Line** in the
Ion Beam Laboratory at UW–Madison NEEP. It plans, drives, monitors, and logs an
electrostatic raster beamline: four slit motors, four HV deflection amplifiers,
two function generators, two vacuum gauge controllers, an oscilloscope used as a
beam profiler, and a camera.

**Read this before touching code.** Then read the module docstring of whatever
file you are about to edit — this codebase puts its *reasoning* in docstrings,
not in a wiki, and those docstrings are the actual spec.

---

## 1. Quick facts

| | |
|---|---|
| Language / runtime | Python 3.10+ (dev venv is Windows, `.venv\Scripts\`; `__pycache__` shows cp310 and cp314) |
| GUI | PySide6 (Qt 6), Fusion style, custom light palette |
| Entry point | `python -m rbl.main` → `src/rbl/gui/app.py:main()` |
| Package | `src/rbl/` — ~39 000 lines across 105 modules (src layout) |
| Tests | `pytest` — ~1 414 test functions in `tests/` |
| Build | `pyinstaller rbl.spec --clean`, or `build.bat` (builds + copies `dist/` to a USB drive) |
| Target OS | Windows 10/11 on the control PC. Nothing else is supported. |
| Repo | `master`; remote `origin` = `github.com/ilegault/RBL`. CI on push and PR. |

```
# first-time setup (installs rbl package in editable mode into the venv)
.venv\Scripts\activate
pip install -e .

# run the app
python -m rbl.main

# run the tests (Qt runs offscreen automatically, see tests/conftest.py)
pytest                    # whole suite
pytest tests/test_raster_model.py -x -q
```

---

## 2. Layered architecture — the one rule that matters

```
rbl/config/     numbers only. Constants + tiny pure helpers. No I/O, no Qt, no state.
rbl/hardware/   instrument protocol + pure physics/math. No app state, no GUI.
rbl/state/      Beamline: the single owner of every instrument. Converts raw
                volts/counts -> physical units. Publishes typed snapshots as Qt signals.
rbl/services/   long-running orchestration: run state machines, loggers, recorders.
rbl/gui/        widgets. Render snapshots, emit intent. Own no driver, convert no volts.
```

**Imports flow downward only:** `gui → services → state → hardware → config`.
Four upward imports currently exist and are documented as defects in
`docs/IMPROVE_CODEBASE_ARCHITECTURE.md` — do not add a fifth.

### Three invariants that the whole design rests on

1. **One instrument, one owner.** No `QWidget` constructs, holds, or tears down a
   driver. `Beamline` (`rbl/state/beamline.py`) owns the LabJack T7, the Galil,
   both DG1022Z, both vacuum controllers, and the scope. Tabs reach hardware
   through `Beamline` methods or signals. This is why connecting the T7 from the
   Slit Currents tab also connects it for the HV Amplifiers tab — there is one
   physical T7.
2. **One conversion.** Raw volts become amps / kV / mA in exactly one place
   (`rbl/state/labjack_link.py`), and are published as frozen dataclasses from
   `rbl/state/snapshots.py`. A widget that converts volts itself is a bug: two
   screens can then disagree about the same physical reading.
3. **Every number has one home.** Tunables live in `rbl/config/*`, never as
   literals inside a widget. `raster_defaults.py`'s docstring explains the
   motivating incident: nine spin-box defaults were buried in a GUI constructor.

---

## 3. The object graph

```
MainWindow (rbl/gui/app.py)
│
├─ Beamline (rbl/state/beamline.py)   ← ONE per process, owns all instruments
│    assembled from mixins, one per instrument, so the class keeps ONE public API:
│      labjack_link.py       T7 handle + stream worker + window → LogAmpState/AmpState
│      funcgen_control.py    both DG1022Z, readback, the ±5 V peak interlock
│      motor_control.py      Galil, poll ingestion, slit moves (published, not just sent)
│      vacuum_link.py        both gauge controllers → VacuumState
│      scope_link.py         TDS 2012 worker → ScopeState
│      hv_interlock_link.py  pressure → permitted-kV ceiling, republished
│
├─ BeamlineSnapshotProvider ─┐
├─ CameraSource ─────────────┤→ SessionRecorder (one per process)
│                            ┘
└─ 12 tabs, each wrapped in a QScrollArea inside a QStackedWidget
     Overview · Vacuum · Stepper Motors · Slit Currents · Beam Profiler ·
     Camera · Raster Planner · Function Generators · HV Amplifiers ·
     Dynamic Adjustment · HV Calibration · Load Characterization
```

`MainWindow.__init__` is the wiring diagram. Every cross-tab connection is made
there and carries a comment explaining *why* that connection exists. If you are
adding a feature that spans two tabs, the connection belongs there, not in a tab
reaching for `self.parent()`.

### Signal flow, in one breath

Hardware worker thread → `Beamline` mixin ingests and converts → `Beamline` emits
a typed snapshot → `MainWindow` fans it out (or the tab is connected directly) →
tab renders. Intent travels back the other way: tab emits a request signal →
`MainWindow` or `Beamline` acts → hardware.

Two LabJack channels exist deliberately:
- `logamps_changed` / `amps_changed` — **converted** snapshots, what tabs render.
- `raw_window_ready` — the **unconverted** stream window, for consumers that need
  the original volts (calibration runner, load characterizer, dynamic adjustment).

---

## 4. Threading contract

- All Qt widget work is on the GUI thread. Nothing else touches a widget.
- Blocking instrument I/O lives in `QThread` workers:
  `labjack_stream_worker.py`, `galil_workers.py`, `vacuum_worker.py`,
  `scope_worker.py`, `camera_source.py`, `video_transcoder.py`,
  `gui/widgets/port_picker.py`.
- Workers communicate **only** by Qt signals. Never call a widget method from a
  worker thread.
- A worker owns its port/handle for its lifetime. `SerialTransport` enforces
  one-port-one-lock (`_OPEN_PORTS_LOCK`) so two objects cannot open the same COM
  port.
- LJM stream calls (`eStreamStart/Read/Stop`) happen **only** on the stream
  worker thread.
- Long connect sequences are stepped one instrument per event-loop turn
  (`MainWindow._connect_all_next`, `QTimer.singleShot(0, …)`) so the window
  repaints between instruments instead of looking hung.
- Teardown order matters and is encoded in `Beamline.shutdown()`: stop the stream
  before closing the T7 handle; abort Galil motion before disconnecting; **never**
  disable function-generator outputs on exit — they are meant to hold state.

---

## 5. Where the physics lives

Pure, testable, GUI-free math — this is the research value of the repo:

| Module | Answers |
|---|---|
| `hardware/raster_model.py` | deflection, required drive amplitude, dwell uniformity |
| `hardware/slit_raster_model.py` | the same, when turnaround happens on the **slit jaws** rather than the sample |
| `hardware/beam_reconstruction.py` | beam position/width from four slit currents + four slit edges |
| `hardware/profile_fwhm.py` | FWHM / 1-e² / FWTM from a scope waveform, multi-peak |
| `hardware/bpm_calibration.py` | ms → mm from the BPM's fiducial marks |
| `hardware/load_model.py` | complex load admittance, amplifier operating envelope |
| `hardware/edge_metrics.py` | overshoot, settling, creep, rise time from a step |
| `hardware/ac_metrics.py` | noise-rejecting peak/RMS on a monitor waveform |
| `hardware/regulation.py` | healthy amplifier vs one that stopped following its input |
| `hardware/hv_interlock.py` | permitted plate kV at a given chamber pressure |
| `config/steerer_geometry.py` | the actual steerer + drift geometry of this beamline |

These take plain floats and return plain floats/dataclasses. Keep them that way —
they are the reason the app can be trusted in a defect-study write-up.

---

## 6. Persistence — what the app writes to disk

| Path | Written by |
|---|---|
| `~/.config/rbl/funcgen.json` | `config/persistence.py` (keyed on instrument serial) |
| `~/.config/rbl/load_calibration.json` | `config/load_calibration_store.py` |
| `~/Desktop/RBL_log/data/calibration/` | `services/calibration_writer.py` (CSV + JSON sidecar) |
| `~/Desktop/RBL_log/data/scope/` | `services/profile_logger.py` |
| `~/Desktop/RBL_log/data/vacuum/` | `services/vacuum_logger.py` |
| `~/Desktop/RBL_log/data/*.jsonl` | `trip_history`, `conditioning_history`, `dynamic_adjustment_history` |
| `~/Desktop/RBL_log/logs/` | `services/session_recorder.py` (CSV + video segments) |

CSVs flush after every row on purpose: a 12-hour drift run that dies at hour 11
must leave 11 hours of usable data. `csv_log_writer.py` rolls the schema when a
new instrument connects mid-run rather than silently dropping its columns.

---

## 7. Conventions to follow

- **Module docstrings explain WHY, with a `WHY THIS EXISTS` section.** Not what
  the code does — the reader can see that. Record the bug, the constraint, or the
  physical fact that forced the design. Match this style; it is the single best
  thing about the codebase.
- **`config/theme.py` roles, not hex codes.** A value is `OK` / `WARN` / `FAULT`
  / `MUTED` first. If amber means "approaching the peak rating" on one tab, it
  must mean that everywhere.
- **Frozen dataclass snapshots carry `connected`** so a view can tell "no data
  because it isn't hooked up" from "no data yet".
- **Numeric entry uses `gui/widgets/inputs.py`**, never a bare `QDoubleSpinBox` —
  the plain widget re-interprets its text on every keystroke and mangles typed
  values. Combo boxes and spin boxes are the no-scroll variants so a stray mouse
  wheel over the tab cannot change a setpoint.
- **Devices are optional.** Every tab must work with nothing connected. The
  Raster Planner and all pure-math paths run with no hardware at all.
- **Safety features are load-bearing, not decoration.** The ±5 V peak interlock,
  the vacuum↔HV pressure ladder, the over-current trip freeze, the regulation
  fault detector. Do not "simplify" one without reading its docstring and
  `docs/AMP_ENVELOPE_AND_HV_SAFETY_PLAN.md`.

---

## 8. Testing

- `tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen` before any PySide6 import
  and has an **autouse** fixture redirecting the load-calibration store to a temp
  file — a test once wrote a fabricated capacitance into the operator's real
  store, and the Raster Planner labels that value "measured".
- `tests/payloads.py` builds real `LabJackStreamWorker` windows and feeds them
  through a real `Beamline`, so tests exercise the production path rather than
  poking private methods on a widget. **Use it** for anything that puts a voltage
  on a screen.
- Prefer testing the pure `hardware/` math directly; GUI tests should assert on
  what the snapshot pipeline produced, not on internal widget state.

---

## 9. Known traps

1. **Line endings.** There is no `.gitattributes` and `core.autocrlf` is unset.
   The working tree is CRLF, the index is LF, so `git status` currently reports
   ~164 files modified with ~50 000 insertions that are pure line-ending churn.
   **Do not interpret that as real uncommitted work, and do not commit it.** See
   `docs/IMPROVE_CODEBASE_ARCHITECTURE.md` item 0.1 for the fix.
2. **`OVERVIEW_TAB_INDEX = 4`** in `app.py` is a hand-maintained index into the
   `addTab` calls. Insert a tab above it and the app opens on the wrong screen.
3. **Split view reshuffles the stack.** Right-clicking a tab *removes* its scroll
   area from `_outer_stack`, so stack indices shift. `_stack_index()` exists for
   exactly this; use it rather than assuming tab index == stack index.
4. **Stale `__pycache__`** contains modules that no longer exist
   (`amp_test_runner`, `labjack_poller`). Don't be misled by a grep hit in a
   `.pyc`; always restrict to `--include='*.py'`.
5. **PyInstaller `vendor/`.** Bundled driver installers have been retired
   completely — bundling them inside or shipping them beside the app got the app
   flagged as a dropper. System drivers are installed once on the control PC.
   See `docs/ANTIVIRUS_FALSE_POSITIVE.md`.
6. **Print vs logging.** 246 `print()` calls and 29 modules using `logging`
   coexist. The exe builds with `console=True`, so prints are visible but nothing
   lands in a log file. Prefer `logging.getLogger(__name__)` in new code.

---

## 10. Where the prior reasoning is written down

In-repo:
`docs/AMP_ENVELOPE_AND_HV_SAFETY_PLAN.md` (the phased safety plan the calibration,
conditioning, ramp, regulation and dynamic-adjustment features implement — phase
numbers referenced throughout the code point here),
`docs/UI_FIXES_CAPTURE_QUALITY_AND_RASTER_RESTRUCTURE.md`,
`docs/SCOPE_WAVEFORM_BLANK_AND_IDENTIFY_SPAM.md`,
`docs/ANTIVIRUS_FALSE_POSITIVE.md`,
`docs/IMPROVE_CODEBASE_ARCHITECTURE.md` (the prioritized refactor backlog).

In the Claude project "Right Beam line": session findings on beam-width ladders,
slit-limited raster, scope FWHM, BPM ms→mm calibration, raster planner drift and
rebuild, steerer geometry decision, JSON logging rewrite, and the instrument
manuals (Galil DMC-41x3, DG1000Z, EEL5000, VGC083, XGS-600, XY steerer). Search
the project before re-deriving a number.

---

## 11. Working agreement for AI sessions

- Read the module docstring before editing the module. It usually already answers
  "why is it like this".
- Run the tests your change touches while you work, and every gate command before
  the PR, with `pytest` limited to those tests. CI runs all 1 414 tests on the PR,
  merged with the latest `master`; that run is what proves a refactor harmless.
- When you change behaviour, update the docstring's reasoning — a stale *why* is
  worse than none.
- New tunable number → `rbl/config/`. New instrument protocol → `rbl/hardware/`.
  New long-running run → `rbl/services/`. New screen → `rbl/gui/`, wired in
  `MainWindow.__init__`.
- Don't leave `.claude-session.bak` files in the tree; three were committed once
  already.

### Fix or escalate — never mute a failing test

Binding rule, from `docs/adr/0001-tests-first-and-no-muted-failures.md` (read it
before touching a failing test): **a failing test is fixed or escalated, never
muted.** That means never marking it `xfail`, never deleting or weakening the
assertion, never loosening a tolerance, and never narrowing its inputs until it
happens to pass. Those are all the same move — making the test stop reporting the
problem instead of fixing the problem — and ADR 0001 exists because that move was
tried once and produced eleven false "expected failures," three of which cited a
calibration ladder step that does not exist in the codebase.

**When you cannot fix a failing test, stop and escalate. Do not guess at a domain
decision and do not work around it.** The escalation procedure has four steps:

1. **Commit your finished work to the branch.** Whatever is done and correct so
   far is preserved, not lost.
2. **Set the ticket's own `Status:` line to `blocked`.**
3. **Append a comment under the ticket's `## Comments` heading**: what you
   attempted, what failed, and what needs a human decision. (See
   `docs/agents/issue-tracker.md` for the comment convention.)
4. **Open the pull request as a draft.** Master is not touched.

The ticket file travels with the branch, so the draft PR plus its failing CI run
*is* the report — a planning session can read the ticket directly off the branch
with no separate handoff. This is also why the report must be written into the
ticket file itself, in `.scratch/`, and not anywhere under `.claude/`: that
directory is gitignored in this repo, so anything written there never gets
pushed and no reviewer — human or AI — will ever see it.

### Tests-first CI check and documented escape

CI enforces that any pull request or commit modifying application code under `src/` must also modify tests under `tests/` (`scripts/check_tests_first.py`). Changes touching only documentation (`docs/`), build scripts (`scripts/`, `tools/`), CI configurations (`.github/`), or tests (`tests/`) pass automatically.

A change under `src/` must also touch `tests/`. A `.py` file whose code is unchanged
once docstrings and comments are removed does not count as a change. Otherwise the
escape is explicit and visible, and its reach depends on where it is written: a tag
(`[no-test-needed: <reason>]`, `[tests-exempt: <reason>]` or `[skip-test-gate]`) in
a commit message covers only the files that commit changed, and a file is exempt
only when every commit that changed it is tagged; the same tag in the PR title or
body, or the `tests-exempt` / `skip-test-gate` label, covers the whole PR, and CI
re-runs when the PR text or labels change. The check fails, never passes, when it
cannot work out what changed.

### Implementing a ticket — the protocol

This repo is worked by more than one agentic tool, and not all of them have slash
commands. Anything an implementer must obey lives here, in this file, because this
file is the only thing every tool reads. A rule that lives only in a command binds
only the tool that has that command.

1. Read the `ACTIVE-PLAN` block below. It names the ticket set and which tickets are
   unblocked. Read the ticket file, and read every ADR it references.
2. **Work the frontier.** Never start a ticket whose `Blocked by:` line names an
   unfinished ticket. If everything unblocked is a developer bench task, say so and
   stop — do not claim it and do not invent work around it.
3. Set the ticket's `Status:` line to `in-progress` before you start, and to `done`
   when it lands. Use exactly those two words. Three spellings of "finished" were
   used across the last ticket set and the frontier stopped being machine-readable.
4. One ticket per branch. One pull request per ticket. Never commit to `master`.
5. Before you open the PR, run every gate command, with `pytest` limited to the
   tests your change touches. CI runs the full suite on the PR, merged with the
   latest `master`, and watching it is part of the ticket (rule 10). A refactor
   that cannot be proved harmless is not finished.
6. **A failing test is fixed or escalated, never muted.** No `xfail`, no deleted or
   weakened assertions, no loosened tolerances, no narrowed inputs until it passes.
   These are all the same move. `docs/adr/0001-tests-first-and-no-muted-failures.md`
   is binding and explains what happened the one time it was tried.
7. When you cannot fix a failing test, escalate in four steps: commit the finished
   work to the branch; set the ticket's `Status:` to `blocked`; append what you
   attempted, what failed, and what needs a human decision under the ticket's
   `## Comments` heading; open the pull request as a **draft**.
8. **The escalation report goes in the ticket file, under `.scratch/`.** Never under
   `.claude/` — that directory is gitignored, so anything written there is never
   pushed and no reviewer, human or agent, will ever see it.
9. Update the module docstring's reasoning when you change behaviour. A stale *why*
   is worse than none.
10. **After pushing, watch CI and fix what it finds** — up to two fix-and-push
    cycles, then escalate. See the section directly below; it is binding.
11. **The claim commit carries no test-gate escape tag, and no PR title or body ever
    quotes one.** A claim commit changes only the ticket file under `.scratch/`, which
    the tests-first gate already passes, so a tag there exempts nothing and only makes
    the engine's integrity gate HOLD the branch for a human. Worse, an escape tag
    written anywhere in a PR title or body, even inside a sentence reporting on it,
    exempts the **whole PR** from the tests-first gate (ticket 84, PR #177). When a
    report must mention one, name it in words ("the claim commit's escape tag") and
    never type the bracketed tag itself.

### Watching CI, and fixing what it finds

**Do not open the pull request and walk away.** The session that wrote the code is
by far the cheapest place to fix it: it still holds the ticket, the ADRs, the diff
and its own reasoning. The same failure found an hour later costs a fresh session
that has to re-read all of that before it can even read the error message.

After pushing the branch and opening the PR:

```
gh pr checks --watch --fail-fast
```

`--watch` blocks until every check resolves; `--fail-fast` returns as soon as one
fails. The full gate here is four checks on a Windows runner and the suite is
~1 400 tests, so a complete run takes many minutes. Wait it out — a slow check is not a reason to stop watching.

If `gh` is not installed or not authenticated, install it (`winget install
GitHub.cli` on Windows, then `gh auth login`). If you genuinely cannot reach it,
**say plainly that CI was not observed.** Never report a run green that you did
not watch resolve.

#### When it goes green

Tick the acceptance criteria individually, set the ticket's `Status:` to `done`,
commit the ticket file, report what landed, and stop. Do not start the next ticket.

#### When it goes red

**Read the failure before theorising about it.**

```
gh run list --branch "$(git branch --show-current)" --limit 1 --json databaseId --jq '.[0].databaseId'
gh run view <run-id> --log-failed
```

`--log-failed` prints only the steps that failed. **Never pull the full run log
into context** — on this repo that is thousands of lines of passing tests, and it
tells you nothing the failed-step output does not.

Then fix and push again, under a budget.

#### The budget: two fix-and-push cycles, then escalate

Not three. Not "one more, I think I have it this time." A third attempt at the same
failure means the diagnosis is wrong, and the cost of being wrong a third time is
higher than the cost of a person spending five minutes on it.

Each cycle is: read the failed-step log, diagnose the **root cause**, fix it, commit
with a message naming what the failure actually was, push, watch again.

#### Classify the failure, and say which you concluded

State your classification in the commit message. A fix whose reasoning is not
written down is indistinguishable from a guess that happened to work.

- **A real defect** — the test is right, the code is wrong. Fix the code. This is
  the test doing its job; it is good news.
- **A harness defect** — the test asserts something the code never promised, or
  models the world wrong (a fake that does not behave like the real thing, a
  fixture that leaks). Fix the test, and say in the commit message why the old
  assertion was wrong. **This is the category an agent under pressure abuses**, so
  the bar is: you can state what the test should have asserted instead, and it
  still fails if the behaviour is wrong.
- **An environment difference** — passes locally, fails in CI. Windows path separators, CRLF vs LF, a Qt
  timing assumption that does not hold under `-n auto` on a loaded runner, a
  missing entry in `requirements-dev.txt`, a test that depended on a file the
  runner does not have. Fix
  the cause. "It's environmental" is a diagnosis, not an excuse, and it is never a
  reason to skip or condition the test on CI.

#### The loop makes muting more tempting, not less

You can now watch the build go red and push again thirty seconds later. That is
precisely the situation `docs/adr/0001-tests-first-and-no-muted-failures.md` was
written for. Under time pressure the cheapest-looking move is to edit the test
rather than the code, and it is the one move that is always forbidden: no `xfail`,
no `skip`, no deleted or weakened assertion, no loosened tolerance, no narrowed
input, no `try/except` swallowing the error the test existed to surface.

**If you are editing a test so that it stops reporting a problem you have not
fixed, you are escalating, not fixing.** Stop and escalate.

#### When the budget runs out

Escalate in the four steps — commit the finished work, set the ticket's `Status:`
to `blocked`, append to `## Comments`, convert the PR to a draft
(`gh pr ready --undo`). In the ticket comment, record:

- what CI said, quoted from the failed-step log, not paraphrased
- what you concluded each attempt, and what each attempt changed
- why you think it is still red
- what decision you need from a human

The draft PR plus its failing run **is** the report. Nothing else needs writing,
and nothing goes anywhere a reviewer cannot reach.

#### A red check you did not cause is not yours to fix silently

If `master` is already failing, or a check fails for a reason unrelated to your
diff, say so and do not bury the fix inside your ticket's branch. A refactor with
someone else's bug fix smuggled into it cannot be reviewed.

<!-- ACTIVE-PLAN:START -->
## Active implementation plan

_Written by the planning model on 2026-12-18 23:17. Implement this. If something in it is wrong, say so before changing course._

# Rest pause, leg budget and SD on record (ADR 0013, afternoon slice)

**Goal** - Every automated slit routine (homing, Auto-Home All, edge-return, stroke test) holds
an axis at rest for 2.0 s before sending it any move or `HM`. A stroke leg or an `HM` that
keeps sending steps without reaching its switch is stopped within about 1000 counts and
reported as a stall. `SD` is sent explicitly and read back. Every edge-return CSV,
stroke-test CSV and homing-log row records the rest pause and `SD` it ran under. Speeds do
not change.

Binding: `docs/adr/0013-slits-rest-before-every-move-and-legs-have-a-budget.md` (new, already
in the working tree), `docs/adr/0012-...`, `docs/adr/0011-...`, `docs/adr/0001-tests-first-and-no-muted-failures.md`.
Glossary: `CONTEXT.md`, Slit motion: **Rest pause**, **Limit stop**, **Leg budget** (new),
**Stall** (amended). The ADR, the two ADR status-line edits and the `CONTEXT.md` edits are
already in the working tree, uncommitted: commit them with this change.

Work on branch `rest-pause-and-leg-budget`; one PR. The developer will run the app from this
branch at the bench before the PR merges.

**Skills** - none.

**Files touched**

- `src/rbl/config/hardware_config.py` - four new constants; `STROKE_TEST_MOVE_COUNTS` becomes the leg budget.
- `src/rbl/hardware/galil_driver.py` - `startup_sequence()` sends `SD`; new `get_limit_decel()`.
- `src/rbl/hardware/galil_workers.py` - `HomeResult.stalled`; `AxisHomeRoutine.rest_pause()`; rest pause before every motion command; `HM` budget; stroke leg budget; module docstring.
- `src/rbl/gui/motor_tab.py` - log `_SD` on connect; a stalled home makes the axis not zeroed.
- `src/rbl/services/edge_return_writer.py` - two new columns.
- `src/rbl/services/stroke_test_writer.py` - two new columns.
- `src/rbl/services/homing_log_writer.py` - two new columns; upgrade an old header in place.
- `tests/sim_slit.py` - `stall_on_move`, `grind_on_home`, `is_moving` while grinding, `rest_before_each_motion()` helper.
- `tests/test_stroke_test_routine.py`, `tests/test_edge_return_routine.py`, `tests/test_auto_home.py`, `tests/test_galil_protocol.py`, `tests/test_edge_return_writer.py`, `tests/test_stroke_test_writer.py`, `tests/test_homing_log_writer.py` - new tests below; one rewrite in place.
- `docs/adr/0013-...md` (new), `docs/adr/0011-...md`, `docs/adr/0012-...md`, `CONTEXT.md` - already edited; commit only.

**Steps**

1. `src/rbl/config/hardware_config.py`, directly above `STALL_THRESHOLD_COUNTS`, add:
   ```python
   REST_PAUSE_S = 2.0                              # ADR 0013: at rest this long before any automated motion command
   LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2 = 256000     # ADR 0013: SD (Galil factory value), sent on purpose
   LEG_BUDGET_MARGIN_COUNTS = 1000                 # ADR 0013: counts allowed past the expected distance
   FULL_STROKE_LEG_BUDGET_COUNTS = 18_000          # ADR 0013: longest stroke on 2026-12-18 was ~16,650
   STOP_CODE_COMMANDED_END = 1                     # _SC 1: stopped at the commanded end of an independent move
   ```
   Change `STROKE_TEST_MOVE_COUNTS = 100_000` to `STROKE_TEST_MOVE_COUNTS = FULL_STROKE_LEG_BUDGET_COUNTS  # ADR 0013 leg budget`.

2. `src/rbl/hardware/galil_driver.py`, `GalilController.startup_sequence`: directly after
   `self.cmd(f"DC {rep(accel)}")` add `self.cmd(f"SD {rep(SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2)}")`.
   Add `SD` to the docstring's "Sends:" list after AC/DC. Directly after `get_home_velocity`
   add:
   ```python
   def get_limit_decel(self, axis: str) -> int:
       """Limit-switch deceleration in counts/s^2 (MG _SDx). Sent by startup_sequence (ADR 0013)."""
       return int(round(float(self.cmd(f"MG _SD{axis}"))))
   ```

3. `src/rbl/gui/motor_tab.py`, the connect method containing the `_HV` loop (`f"# {axis} _HV = {v} cps (HM second-stage speed; read only)"`):
   directly after that loop add a second loop over `SC.AXIS_LETTERS`:
   `v = self.galil.get_limit_decel(axis)`, log `f"# {axis} _SD = {v} cts/s^2 (limit-switch deceleration)"`,
   and if `v != SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2` also log
   `f"! {axis} _SD is {v}, expected {SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2}"`. On exception log
   `f"! _SD for {axis}: {e}"` and continue, exactly like the `_HV` loop.

4. `src/rbl/hardware/galil_workers.py`, `HomeResult`: add a last field `stalled: bool = False`.

5. `AxisHomeRoutine`: add class attribute `_REST_SLICE_S = 0.1`. In `__init__` add
   `self.last_pre_home_moved = False` and `self.last_home_move_stalled = False`. Add, under
   "Shared wait":
   ```python
   def rest_pause(self) -> bool:
       """Hold the axis at rest for REST_PAUSE_S before the next motion command (ADR 0013).

       A fixed number of sleep slices, never a wall-clock deadline, because the tests patch
       time.sleep and must be able to count the pause. Returns False as soon as cancelled.
       """
       for _ in range(round(SC.REST_PAUSE_S / self._REST_SLICE_S)):
           if self._cancelled():
               return False
           time.sleep(self._REST_SLICE_S)
       return True
   ```
   The fixed-slice form is a requirement, not a style: the routine tests patch
   `galil_workers.time.sleep`, and a deadline loop would spin in real time.

6. `AxisHomeRoutine.pre_home_move`: set `self.last_pre_home_moved = False` as its first line.
   Directly before `g.set_speed(axis, SC.DEFAULT_SPEED_COUNTS_PER_SEC)` insert
   `if not self.rest_pause(): return False, f"{axis}: cancelled in the pre-home move"`.
   Directly after `g.move_relative(axis, counts)` set `self.last_pre_home_moved = True`.

7. `AxisHomeRoutine.home_move`: new signature `home_move(self, speed: int, budget_counts: int | None = None)`.
   First line: `self.last_home_move_stalled = False`. `budget = SC.FULL_STROKE_LEG_BUDGET_COUNTS if budget_counts is None else budget_counts`.
   After the "on the home switch before the home move" check and the progress line, and
   before `g.set_speed(axis, speed)`, in this order:
   `td0 = int(g.get_step_count(axis))`, then
   `if not self.rest_pause(): return False, f"{axis}: cancelled during the home move", None`.
   (`int(...)` is required: some tests drive this with a `MagicMock` controller.)
   Inside the `while g.is_moving(axis):` loop, after the timeout check and before
   `time.sleep(self._SEEK_POLL_S)`:
   ```python
   sent = abs(int(g.get_step_count(axis)) - td0)
   if sent > budget:
       g.stop(axis)
       self.wait_at_rest(timeout=15.0)
       self.last_home_move_stalled = True
       return (
           False,
           f"{axis}: stall in the home move — {sent} cts sent without reaching "
           f"the home switch (budget {budget}) — stopped",
           None,
       )
   ```
   Update the docstring: rest pause, budget, stall.

8. `AxisHomeRoutine.run`: replace `self.home_move(SC.HOMING_SPEED_COUNTS_PER_SEC)` with
   `self.home_move(SC.HOMING_SPEED_COUNTS_PER_SEC, budget)` where
   `budget = SC.PRE_HOME_MOVE_COUNTS + SC.LEG_BUDGET_MARGIN_COUNTS if self.last_pre_home_moved else SC.FULL_STROKE_LEG_BUDGET_COUNTS`.
   In `_finish`, pass `stalled=self.last_home_move_stalled` to `HomeResult`.

9. `AxisHomeRoutine.sweep_to_release`: after `lo = g.get_position(axis)` and before
   `g.set_speed(axis, speed)` insert
   `if not self.rest_pause(): return False, f"{axis}: cancelled while sweeping off the home switch", None`.
   `creep_to_release`, `back_out_of_home` and `SwitchMapRoutine` are NOT changed (ADR 0013
   decision 6: they are being retired).

10. `EdgeReturnRoutine.run`, inside the cycle loop: directly before `g.set_speed(axis, out_speed)` insert
    `if not home.rest_pause(): return (False, f"{axis}: edge-return cancelled after {k - 1} cycles", readings)`.
    Replace `home.home_move(self.approach_speed)` with
    `home.home_move(self.approach_speed, self.out_counts + SC.LEG_BUDGET_MARGIN_COUNTS)`.
    Directly after that call, before the existing `if not ok or stop is None:` return, add:
    ```python
    if not ok and home.last_home_move_stalled:
        pos = g.get_position(axis)
        readings.append(EdgeReturnReading(
            pos, pos, edge_lo_counts=None, edge_hi_counts=None,
            ended_at=self._clock(), stop_code=g.get_stop_code(axis), stall=True,
        ))
        return False, msg, readings
    ```
    The stall is carried by `reading.stall` (read by `edge_return_queue.run_stalled`), never by
    the message text.

11. `StrokeTestRoutine.run`: directly before each of the two
    `g.set_speed(axis, SC.STROKE_TEST_SPEED_COUNTS_PER_SEC)` lines insert
    `if not home.rest_pause(): return (False, f"{axis}: stroke test cancelled after {k - 1} cycles", readings)`.
    Out leg: replace the `if not sw["forward_switch"]:` block with: if `fcode == SC.STOP_CODE_COMMANDED_END`,
    append `StrokeReading(fwd, fcode, None, None, stall=True, ended_at=self._clock())` and return
    `(False, f"{axis}: stall on cycle {k}/{self.cycles} — out leg sent {SC.STROKE_TEST_MOVE_COUNTS} cts without reaching the forward limit — run stopped", readings)`;
    otherwise return the existing soft-limit message unchanged.
    In leg: same shape. If `rcode == SC.STOP_CODE_COMMANDED_END`, append
    `StrokeReading(fwd, fcode, rev, rcode, stall=True, ended_at=self._clock())` and return
    `(False, f"{axis}: stall on cycle {k}/{self.cycles} — in leg sent {SC.STROKE_TEST_MOVE_COUNTS} cts without reaching the reverse limit — run stopped", readings)`;
    otherwise the existing message unchanged.
    Update the class docstring and the module docstring's stroke-test and homing reasoning
    (rest pause, leg budget, ADR 0013).

12. `src/rbl/gui/motor_tab.py`:
    - `_on_homing_done`: after `if success: self.beamline.mark_zeroed(self.axis)` add
      `elif self._last_home_result is not None and self._last_home_result.stalled: self.beamline.clear_zeroed_axis(self.axis)`.
    - `_on_auto_axis_finished`: as the first statement inside `if not ok:` (before the
      `panel is None` return), add: `result = self._auto_results.get(axis)`; if
      `result is not None and result.stalled`: `self.beamline.clear_zeroed_axis(axis)`.

13. Writers. Append `"rest_pause_s"` and `"limit_decel_counts_per_sec2"` (in that order) to the
    end of `CSV_COLUMNS` (`edge_return_writer.py`), `STROKE_CSV_COLUMNS` (`stroke_test_writer.py`)
    and `HOMING_LOG_COLUMNS` (`homing_log_writer.py`), and write `SC.REST_PAUSE_S` and
    `SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2` as the last two cells of every row
    (`homing_log_writer.py` gains `from rbl.config import hardware_config as SC`).
    `append_homing_log_row`: if the file exists, is non-empty, and its first row differs from
    `HOMING_LOG_COLUMNS` but is a prefix of it, rewrite the file once with the new header and
    every existing row padded with `""` for the missing columns, then append. Never drop or
    reorder an existing row. Update each module docstring.

14. `tests/sim_slit.py` (all new behaviour defaults off, so no existing test changes):
    - `SimSlit.__init__`: kwargs `stall_on_move: dict[int, int] | None = None` and
      `grind_on_home: dict[int, int] | None = None`, stored as dicts; `self.grind_remaining = 0`.
    - `SimGalil.move_relative`: directly after `s._move_count += 1`, if `s._move_count in s.stall_on_move`:
      `lost = min(s.stall_on_move[s._move_count], abs(delta_counts))`, `sign = 1 if delta_counts > 0 else -1`,
      `s.offset += sign * lost`, `delta_counts -= sign * lost`; if `delta_counts == 0`: `s.stop_code = 1` and return.
      (Commanded position advances, the jaw does not: a stall.)
    - `SimGalil.home`: directly after `s._home_count += 1`, if `s._home_count in s.grind_on_home`:
      `s.grind_remaining = s.grind_on_home[s._home_count]` and return without moving.
    - `get_step_count`: if `s.grind_remaining > 0`: `step = min(400, s.grind_remaining)`,
      `s.offset -= step`, `s.grind_remaining -= step`; then return as now.
    - `is_moving`: `return self.slits[axis].grind_remaining > 0`.
    - `stop`: also, if `s.grind_remaining > 0`: set it to 0 and `s.stop_code = 4`.
    - Module-level helper:
      ```python
      def rest_before_each_motion(calls) -> list[float]:
          """For each move_relative/home in `calls`, the summed ("sleep", (s,)) entries
          immediately before it, skipping only set_speed and get_step_count entries."""
      ```
    - Update the module docstring.

15. Tests. Each new test records sleeps with
    `monkeypatch.setattr(galil_workers.time, "sleep", lambda s: sim.calls.append(("sleep", (s,))))`
    where it needs them (this overrides the autouse no-sleep fixture).
    - `tests/test_stroke_test_routine.py`:
      `test_every_stroke_leg_starts_after_a_rest_pause` (2 cycles; every value from
      `rest_before_each_motion` is `>= SC.REST_PAUSE_S - 1e-9`, and there is one per `move_relative`);
      `test_stroke_legs_move_the_leg_budget` (every `move_relative` magnitude is `SC.FULL_STROKE_LEG_BUDGET_COUNTS`);
      `test_an_out_leg_that_runs_out_its_budget_is_a_stall` (`stall_on_move={3: 20000}`: 2 readings, `readings[1].stall`, reverse fields `None`, "out leg sent 18000 cts" in msg, exactly 3 `move_relative`);
      `test_an_in_leg_that_runs_out_its_budget_is_a_stall` (`stall_on_move={2: 20000}`: 1 reading, stall, `reverse_stop_code == 1`);
      `test_a_cancel_during_the_rest_pause_sends_no_move` (cancelled once any sleep is recorded: no `move_relative`, msg `"C: stroke test cancelled after 0 cycles"`).
    - `tests/test_edge_return_routine.py`:
      `test_every_edge_return_motion_starts_after_a_rest_pause` (sweep mode, 2 cycles, sim kwargs as in `test_sweep_brackets_the_release_edge`; one value per `move_relative`/`home`, each `>= SC.REST_PAUSE_S - 1e-9`);
      `test_a_grinding_hm_is_stopped_at_its_budget_and_ends_the_run` (`grind_on_home={2: 30000}`, out 2000: last reading `.stall`, `run_stalled(readings)`, a `stop` call, "stall in the home move" in msg, `abs(stop_counts of the stall reading - stop_counts of reading 0)` between 3000 and 3400).
    - `tests/test_auto_home.py`:
      `test_every_home_motion_starts_after_a_rest_pause` (`SimGalil(axes="C", start_at=-5)`: pre-home move and `home` both preceded);
      `test_a_grinding_home_after_a_pre_home_move_stops_within_3000_counts` (`start_at=-5, grind_on_home={1: 30000}`: ok False, `result.stalled`, `zeroed_at == []`, no `define_zero`, counts sent 3000 to 3400);
      `test_a_grinding_home_from_an_unknown_start_stops_within_18000_counts` (`start_at=2000`, `grind_on_home={1: 30000}`: sent 18000 to 18400);
      `test_auto_home_unzeroes_an_axis_whose_home_stalled` (tab fixture: `mark_zeroed("B")`, set `tab._auto_results["B"]` to a `HomeResult` with `success=False, stalled=True`, call `_on_auto_axis_finished("B", False, "B: stall")`, assert not zeroed; also a non-stalled failure on a zeroed axis leaves it zeroed);
      `test_connect_logs_sd_for_every_axis` (same shape as `test_connect_logs_hv_for_every_axis`, with `get_limit_decel` returning 256000 except C raising `GalilError`; also a mismatch value logs the `!` line).
    - `tests/test_galil_protocol.py`: rewrite `TestStartupSequence.test_full_sequence_order_and_content`
      in place (same name, no fewer asserts): insert `"SD 256000,256000,256000,256000"` after the
      `DC` line. This is an intended change of the startup sequence (ADR 0013 decision 3), not
      a loosened test. Add `test_get_limit_decel_queries_sd` (`{"MG _SDB": "256000.0000"}` gives `256000`).
    - `tests/test_edge_return_writer.py`, `tests/test_stroke_test_writer.py`: one test each that the
      last two header cells are the new column names and every row ends `"2.0", "256000"`.
    - `tests/test_homing_log_writer.py`: a test for the new cells, and
      `test_an_old_header_is_upgraded_in_place_and_old_rows_kept` (old 8-column header plus one
      row, then append: header equals `HOMING_LOG_COLUMNS`, 2 rows, old row's `rest_pause_s`
      is `""`, new row's is `"2.0"`).
    - If an existing test asserts an exact call list that now has the new `get_step_count` read
      before `home`, rewrite it in place to include that read (same name, no fewer asserts). Any
      other existing test that fails is escalated per AGENTS.md, never muted.

**Verification**

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_stroke_test_routine.py tests/test_edge_return_routine.py tests/test_auto_home.py tests/test_galil_protocol.py tests/test_edge_return_writer.py tests/test_stroke_test_writer.py tests/test_homing_log_writer.py tests/test_sim_galil_home.py tests/test_edge_return_tab.py
```

pytest runs on the touched test files only; CI runs the full suite on the PR. Passing: all
four commands exit 0.

By hand at the bench (developer): on connect the console shows `# A _SD = 256000 ...` for all
four axes. A stroke test shows a visible stop of about 2 s at each limit before the jaw reverses,
and its CSV ends in `2.0,256000`. A single home pauses about 2 s after the pre-home move before
`HM`.

**Out of scope** (later ticket set, ADR 0013): rest pause and the grey progress bar on the
Move/Jog buttons (Stepper Motors tab and Overview); removing Step creep and the switch map;
the coast term on homing-log rows; true strokes in config replacing 18,000. Do not change any
speed, `AC`, `DC`, `HV`, switch polarity, or `STALL_THRESHOLD_COUNTS`. Do not touch
`creep_to_release`, `back_out_of_home` or `SwitchMapRoutine`.

Previously active: the slit-home-drift set (187-205). All code tickets are done; 203, 204
and 205 are bench tasks, `ready-for-developer`.
<!-- ACTIVE-PLAN:END -->
