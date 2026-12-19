"""
galil_workers.py
Background QThread workers for the Galil DMC-4103: state polling, the per-axis
homing routine, and the all-axes automatic homing sequencer.

Bare QThreads, not GUI widgets — moved out of motor_tab.py so they are
testable and constructible without a widget, matching labjack_stream_worker.py.

HOMING WITH HM AT 900 CPS (ADR 0010, ADR 0012)
----------------------------------------------
Slit homing uses NEC's procedure (`docs/adr/0010-slits-homed-with-hm-as-nec-specifies.md`,
amended by `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md`):

  1. Pre-home move (`pre_home_move`): if the axis is sitting on its home switch
     or reverse limit (and not on the forward limit), move out
     `PRE_HOME_MOVE_COUNTS` (2000 counts) at `DEFAULT_SPEED_COUNTS_PER_SEC`
     (1800 cps) and verify both switches read clear.
  2. Home move (`home_move`): set speed to `HOMING_SPEED_COUNTS_PER_SEC`
     (900 cps), run `HM <axis>` + `BG <axis>`, wait until idle and at rest
     (`_TD == _RP`), then read switches and `_SC`. Accept only home switch
     tripped with stop code in `HOME_ACCEPTED_STOP_CODES` (3 or 10).

Homing runs one pass and defines zero at its stop with `DP=0` and `DE=0`:
because zero is defined at that stop, any steps lost before the home switch
stopped the axis never reach the zero (ADR 0012). When the axis was already
zeroed (`zeroed=True`), `AxisHomeRoutine` reads the stop position before
`define_zero` as `home_drift_counts` and records any warnings (reverse limit
clear at the stop, or home drift above `STALL_THRESHOLD_COUNTS`) on
`HomeResult`; warnings never fail a home. Speed is always restored to
`DEFAULT_SPEED_COUNTS_PER_SEC` (1800 cps) in a `finally` block. `AxisHomeRoutine`
is that sequence for one axis, and `AutoHomeAllWorker` runs it over all four
axes — either in non-opposing pairs (A+C, then B+D) or one axis at a time.

REST PAUSE AND LEG BUDGET (ADR 0013)
------------------------------------
On 2026-12-18 axis D stalled on a stroke-test out leg that started a fraction
of a second after a hard reverse-limit stop; the controller ground on for about
55,400 counts because a leg was allowed 100,000 and a stall was only checked
after a leg reached a switch. Hand moves never did it. So:

  * Rest pause. Every automated motion command these routines send — the
    pre-home move, `HM`, the edge-return out move and release sweep, each stroke
    leg — is preceded by `AxisHomeRoutine.rest_pause()`: `REST_PAUSE_S` (2.0 s)
    at rest, in fixed sleep slices so Cancel stays live and tests can count it.
    `creep_to_release`, `back_out_of_home` and `SwitchMapRoutine` do not get it:
    they are being retired (ADR 0013 decision 6).
  * Leg budget. A stroke leg moves `FULL_STROKE_LEG_BUDGET_COUNTS` (18,000),
    longer than any stroke; one that ends at its commanded end (`_SC` 1) without
    its limit is a stall. An `HM` is stopped as a stall once `_TD` has moved more
    than its expected distance + `LEG_BUDGET_MARGIN_COUNTS`. A stalled home sets
    `HomeResult.stalled` and the Slits tab marks the axis not zeroed.
  * `SD` (limit-switch deceleration) is sent on purpose by `startup_sequence`;
    speeds are unchanged.

EDGE-RETURN TEST
----------------
`EdgeReturnRoutine` measures repeatability on one axis at `approach_speed`:
it runs `pre_home_move` once, then repeats N cycles of moving out `out_counts`
(+counts) at `out_speed` (defaulting to `approach_speed` when `None`), running
`HM` (`home_move`) at `approach_speed` to record the stop position and stop code
(read immediately at rest before creeping out moves the axis), and
creeping out one count at a time to the release edge (`creep_to_release`). It
never calls `define_zero` or `define_encoder_zero`. If a cycle's stop position
jumps by more than `STALL_THRESHOLD_COUNTS` from the cycle before, the routine
flags that reading as a stall and returns immediately without creeping or
moving the axis further, so a stalled jaw is never driven again unattended
(ADR 0012 decision 8). Each cycle's `HM` has a leg budget of `out_counts +
LEG_BUDGET_MARGIN_COUNTS`; an `HM` that runs it out ends the run with a reading
flagged `stall` (ADR 0013).

STROKE TEST (ADR 0012 decision 7)
---------------------------------
`StrokeTestRoutine` measures limit-to-limit repeatability at
`STROKE_TEST_SPEED_COUNTS_PER_SEC` (1800 cps). Each cycle moves out until the
forward limit stops the axis (`forward_stop_counts`), checks for a stall against
the cycle before, then moves in until the reverse limit stops it
(`reverse_stop_counts`) and checks for a reverse stall. It never calls `home`,
`define_zero`, or `define_encoder_zero`. Each leg rests `REST_PAUSE_S` first
and moves the leg budget `STROKE_TEST_MOVE_COUNTS` (= 18,000); a leg that ends
at its commanded end without its limit is reported as a stall (ADR 0013), so
the first cycle of a run is covered too, not only cycles with a cycle before.
"""
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from rbl.config import hardware_config as SC
from rbl.hardware.edge_return import EdgeReturnReading
from rbl.hardware.galil_driver import GalilController
from rbl.hardware.stall import is_stall
from rbl.hardware.stroke_test import StrokeReading
from rbl.hardware.switch_map import (
    SwitchMapRow,
    find_switch_edges,
    switch_change_line,
    switch_map_summary,
)

# ─── Background poll thread ───────────────────────────────────────────────────

class GalilPollWorker(QThread):
    """5 Hz state poll that tolerates isolated failures.

    WHY THIS EXISTS: the poll used to give up on its first exception. During a
    homing run the controller is busy and one slow reply is routine; that single
    exception disconnected the Galil and cancelled the run. Now an exception
    below SC.GALIL_POLL_MAX_CONSECUTIVE_ERRORS emits `warning` and carries on;
    only that many failures in a row emit `error` and stop. A good poll resets
    the count, so two scattered hiccups never add up to a disconnect.
    """
    state = Signal(dict)
    warning = Signal(str)
    error = Signal(str)

    def __init__(self, galil: GalilController, period_s: float = 0.2):
        super().__init__()
        self.galil    = galil
        self.period   = period_s
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        failures = 0
        while self._running and self.galil.connected:
            t0 = time.time()
            try:
                snapshot = {}
                for axis in SC.AXIS_LETTERS:
                    snapshot[axis] = {
                        "pos":      self.galil.get_position(axis),
                        "moving":   self.galil.is_moving(axis),
                        "switches": self.galil.get_switch_states(axis),
                        "enabled":  not self.galil.is_motor_off(axis),
                    }
                failures = 0
                self.state.emit(snapshot)
            except Exception as e:
                failures += 1
                if failures >= SC.GALIL_POLL_MAX_CONSECUTIVE_ERRORS:
                    self.error.emit(str(e))
                    break
                self.warning.emit(
                    f"Poll error {failures}/{SC.GALIL_POLL_MAX_CONSECUTIVE_ERRORS}: {e}")
            elapsed   = time.time() - t0
            remaining = max(0.0, self.period - elapsed)
            self.msleep(int(remaining * 1000))


# ─── The per-axis homing routine ──────────────────────────────────────────────


@dataclass(frozen=True)
class HomeResult:
    """Structured outcome of one `AxisHomeRoutine.run()` (ADR 0012)."""

    axis: str
    success: bool
    message: str
    stop_counts: int | None
    stop_code: int | None
    home_drift_counts: int | None
    warnings: tuple[str, ...]
    stalled: bool = False   # ADR 0013: the HM ran out its leg budget; the axis is not zeroed


class AxisHomeRoutine:
    """Everything one axis needs in order to end up homed and zeroed at DP=0, DE=0.

    Deliberately NOT a QThread. The identical routine has to run on the
    single-axis worker's thread and four times back-to-back on the sequencer's
    one thread. Something that has to be both cannot be the thing that owns a
    thread, so the caller supplies a progress callback and a cancellation
    predicate and drives `run()` on whatever thread it likes.

    ONE COMMAND AT A TIME falls out of this being straight-line code: every
    phase waits for the motion it started to stop (and for step pulses to
    finish via `wait_at_rest`) before it issues the next command, and
    GalilController.cmd holds a lock for the send/receive pair.
    """

    _SEEK_SETTLE_S = 0.5    # let BG actually start the move before believing _BG
    _SEEK_POLL_S   = 0.1    # how often the home move polls _BG
    _IDLE_POLL_S   = 0.2
    _REST_SLICE_S  = 0.1    # rest_pause sleeps in slices this long so Cancel stays live

    def __init__(self, galil: GalilController, axis: str,
                 progress=None, cancelled=None, zeroed: bool = False):
        self.galil          = galil
        self.axis           = axis
        self._progress      = progress or (lambda _msg: None)
        self._cancelled     = cancelled or (lambda: False)
        self.zeroed         = bool(zeroed)
        self.result: HomeResult | None = None
        self.last_pre_home_moved = False      # did the last pre_home_move actually move?
        self.last_home_move_stalled = False   # did the last home_move run out its budget?

    # ---- The whole routine ---------------------------------------------------

    def run(self) -> tuple[bool, str]:
        """Home this axis with one HM pass at 900 cps.

        Returns `(success, message)` — never raises, and sets `self.result`
        to a `HomeResult` on every path. Runs `pre_home_move()` then one
        `home_move(900)`, reads `get_stop_code(axis)` and
        `get_switch_states(axis)` before defining `DP=0` and `DE=0` at the
        stop (reading `home_drift_counts` if `self.zeroed`). Warnings never fail
        the home. Always restores the slit speed to
        `DEFAULT_SPEED_COUNTS_PER_SEC` in `finally`.

        ADR 0013: the axis rests `REST_PAUSE_S` before the pre-home move and
        before `HM`, and the `HM` is stopped and reported as a stall
        (`HomeResult.stalled`) once it has sent more than its leg budget:
        `PRE_HOME_MOVE_COUNTS + LEG_BUDGET_MARGIN_COUNTS` after a pre-home move,
        `FULL_STROKE_LEG_BUDGET_COUNTS` from anywhere else.
        """
        axis = self.axis
        self.last_home_move_stalled = False
        stop: int | None = None
        code: int | None = None
        drift: int | None = None
        warnings: tuple[str, ...] = ()

        def _finish(success: bool, message: str) -> tuple[bool, str]:
            self.result = HomeResult(
                axis=axis,
                success=success,
                message=message,
                stop_counts=stop,
                stop_code=code,
                home_drift_counts=drift,
                warnings=warnings,
                stalled=self.last_home_move_stalled,
            )
            return success, message

        try:
            ok, msg = self.pre_home_move()
            if not ok:
                return _finish(False, msg)
            # ADR 0013 leg budget: after a pre-home move the home switch is
            # about PRE_HOME_MOVE_COUNTS away; from anywhere else, up to a full stroke.
            budget = (
                SC.PRE_HOME_MOVE_COUNTS + SC.LEG_BUDGET_MARGIN_COUNTS
                if self.last_pre_home_moved
                else SC.FULL_STROKE_LEG_BUDGET_COUNTS
            )
            ok, msg, stop = self.home_move(SC.HOMING_SPEED_COUNTS_PER_SEC, budget)
            if not ok or stop is None:
                return _finish(False, msg)
            self._progress(f"{axis}: home pass — stopped at {stop} cts")
            if self.zeroed:
                drift = stop
            code = self.galil.get_stop_code(axis)
            sw = self.galil.get_switch_states(axis)

            warning_list: list[str] = []
            if not sw["reverse_switch"]:
                warning_list.append(
                    f"{axis}: home switch tripped but reverse limit clear "
                    f"at the stop (stop code {code})"
                )
            if self.zeroed and is_stall(0, stop):
                warning_list.append(
                    f"{axis}: home drift {stop:+d} cts is over stall size "
                    f"({SC.STALL_THRESHOLD_COUNTS} cts) — check for a stall"
                )
            warnings = tuple(warning_list)

            self.galil.define_zero(axis)
            self.galil.define_encoder_zero(axis)

            if self.zeroed:
                mm = stop / SC.STEPS_PER_MM[axis]
                msg = (
                    f"{axis}: homed — stop at {stop} cts (stop code {code}), "
                    f"home drift {stop:+d} cts ({mm:+.3f} mm), DP=0"
                )
            else:
                msg = f"{axis}: homed — stop at {stop} cts (stop code {code}), DP=0"
            for w in warnings:
                msg += f" — ⚠ {w}"
            return _finish(True, msg)
        except Exception as e:
            return _finish(False, f"{axis}: homing error — {e}")
        finally:
            self._restore_speeds()

    # ---- Phase 0: pre-home move & back-out ----------------------------------

    def pre_home_move(self) -> tuple[bool, str]:
        """Move off the home switch / reverse limit before running HM (ADR 0010).

        On the forward limit, or when both home switch and reverse limit are
        clear, no move is made. Otherwise moves out `PRE_HOME_MOVE_COUNTS` at
        `DEFAULT_SPEED_COUNTS_PER_SEC` and verifies both switches read clear.
        Rests `REST_PAUSE_S` before the move (ADR 0013) and records whether it
        moved in `last_pre_home_moved`, which sets the home move's leg budget.
        """
        self.last_pre_home_moved = False
        g, axis = self.galil, self.axis
        sw = g.get_switch_states(axis)
        if sw["forward_switch"]:
            self._progress(f"{axis}: on the forward limit — no pre-home move needed")
            return True, ""
        if not sw["home_switch"] and not sw["reverse_switch"]:
            return True, ""
        if self._cancelled():
            return False, f"{axis}: cancelled in the pre-home move"

        counts = SC.PRE_HOME_MOVE_COUNTS
        self._progress(
            f"{axis}: pre-home move ({counts} counts at "
            f"{SC.DEFAULT_SPEED_COUNTS_PER_SEC} cps)…"
        )
        if not self.rest_pause():
            return False, f"{axis}: cancelled in the pre-home move"
        g.set_speed(axis, SC.DEFAULT_SPEED_COUNTS_PER_SEC)
        g.move_relative(axis, counts)
        self.last_pre_home_moved = True
        if not self.wait_idle(timeout=15.0):
            if self._cancelled():
                return False, f"{axis}: cancelled in the pre-home move"
            return False, f"{axis}: timeout in the pre-home move"

        sw = g.get_switch_states(axis)
        if sw["home_switch"] or sw["reverse_switch"]:
            return (
                False,
                f"{axis}: still on the home switch after the pre-home move "
                f"of {counts} counts — zero not set",
            )
        return True, ""

    def back_out_of_home(self) -> tuple[bool, str]:
        """Back off the home switch / reverse limit.

        Still called by `SwitchMapRoutine`.
        """
        g, axis = self.galil, self.axis
        sw = g.get_switch_states(axis)
        if sw["forward_switch"]:
            self._progress(f"{axis}: on the forward limit — no back-out needed")
            return True, ""
        if not sw["home_switch"] and not sw["reverse_switch"]:
            return True, ""

        g.set_speed(axis, SC.HOME_SEEK_SPEED_COUNTS_PER_SEC)
        tries = SC.HOME_START_BACKOFF_TRIES
        counts = SC.HOME_START_BACKOFF_COUNTS
        for _ in range(tries):
            if self._cancelled():
                return False, f"{axis}: cancelled while backing out of home"
            self._progress(f"{axis}: backing out of home ({counts} counts)…")
            g.move_relative(axis, counts)
            if not self.wait_idle(timeout=15.0):
                return False, f"{axis}: timeout backing out of home"
            sw = g.get_switch_states(axis)
            if not sw["home_switch"] and not sw["reverse_switch"]:
                return True, ""

        return (
            False,
            f"{axis}: still on the home switch after backing out "
            f"{tries} × {counts} counts — zero not set",
        )

    # ---- Phase 1: HM home move (ADR 0010) -----------------------------------

    def home_move(
        self, speed: int, budget_counts: int | None = None
    ) -> tuple[bool, str, int | None]:
        """Run `HM` + `BG` at `speed`, wait until at rest, then check stop state.

        Every switch and stop-code read happens strictly after `wait_at_rest`
        so trailing step pulses cannot produce a stale reading (ADR 0010).
        Accepts only home switch tripped with stop code in
        `HOME_ACCEPTED_STOP_CODES` (3 or 10).

        ADR 0013: the axis rests `REST_PAUSE_S` before `HM` is sent. While the
        `HM` runs, the step pulses sent (`_TD` against its value before the
        move) are checked against `budget_counts` (default
        `FULL_STROKE_LEG_BUDGET_COUNTS`). An `HM` that sends more than its
        budget without stopping is grinding against a jaw that is not moving:
        it is stopped, `last_home_move_stalled` is set, and the move fails as
        a stall — at most about `LEG_BUDGET_MARGIN_COUNTS` of grinding, not
        the `HOME_SEEK_TIMEOUT_S` it once was.
        """
        self.last_home_move_stalled = False
        budget = (
            SC.FULL_STROKE_LEG_BUDGET_COUNTS if budget_counts is None else budget_counts
        )
        g, axis = self.galil, self.axis
        if self._cancelled():
            return False, f"{axis}: cancelled during the home move", None

        if g.get_switch_states(axis)["home_switch"]:
            return (
                False,
                f"{axis}: on the home switch before the home move — run the pre-home move first",
                None,
            )

        self._progress(
            f"{axis}: homing (HM) at {speed} cps "
            f"({SC.cps_to_mm_per_sec(axis, speed):.2f} mm/s)…"
        )
        td0 = int(g.get_step_count(axis))
        if not self.rest_pause():
            return False, f"{axis}: cancelled during the home move", None
        g.set_speed(axis, speed)
        g.home(axis)
        time.sleep(self._SEEK_SETTLE_S)   # BG has to take effect before _BG means anything

        deadline = time.time() + SC.HOME_SEEK_TIMEOUT_S
        while g.is_moving(axis):
            if self._cancelled():
                g.stop(axis)
                return False, f"{axis}: cancelled during the home move", None
            if time.time() >= deadline:
                g.stop(axis)
                return (
                    False,
                    f"{axis}: timed out after {SC.HOME_SEEK_TIMEOUT_S:.0f} s in the home move",
                    None,
                )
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
            time.sleep(self._SEEK_POLL_S)

        ok, rest_msg = self.wait_at_rest(timeout=15.0)
        if not ok:
            if rest_msg:
                return False, f"{axis}: {rest_msg}", None
            if self._cancelled():
                return False, f"{axis}: cancelled during the home move", None
            return False, f"{axis}: timeout waiting for the home move to come to rest", None

        sw = g.get_switch_states(axis)
        code = g.get_stop_code(axis)
        if sw["home_switch"]:
            if code in SC.HOME_ACCEPTED_STOP_CODES:
                return True, "", g.get_position(axis)
            return (
                False,
                f"{axis}: home move ended with stop code {code} — zero not set",
                None,
            )
        if sw["reverse_switch"]:
            return False, self._reverse_msg(axis), None
        return (
            False,
            f"{axis}: home move stopped before reaching the home switch (stop code {code})",
            None,
        )

    def _arrival(self) -> str:
        """One switch read: "home", "reverse" (reverse limit WITHOUT the home
        switch), or "" (neither)."""
        sw = self.galil.get_switch_states(self.axis)
        if sw["home_switch"]:
            return "home"
        if sw["reverse_switch"]:
            return "reverse"
        return ""

    def _at_home_limit(self) -> bool:
        return self._arrival() == "home"

    @staticmethod
    def _reverse_msg(axis: str) -> str:
        return (f"{axis}: reached the reverse limit before the home switch — "
                f"check the home switch and its cable")

    # ---- Release-edge helper (EdgeReturnRoutine only) -----------------------

    def creep_to_release(self, speed: int) -> tuple[bool, str, int | None]:
        """Step outward one count at a time at `speed`, reading the home switch
        at rest until it releases. Only the edge-return test calls it.
        """
        g, axis = self.galil, self.axis
        g.set_speed(axis, speed)
        steps = SC.HOME_CREEP_MAX_COUNTS // SC.HOME_CREEP_STEP_COUNTS
        for _ in range(steps):
            if self._cancelled():
                return (
                    False,
                    f"{axis}: cancelled while creeping off the home switch",
                    None,
                )
            g.move_relative(axis, SC.HOME_CREEP_STEP_COUNTS)
            ok, msg = self.wait_at_rest(timeout=15.0)
            if not ok:
                if msg:
                    return False, f"{axis}: {msg}", None
                if self._cancelled():
                    return (
                        False,
                        f"{axis}: cancelled while creeping off the home switch",
                        None,
                    )
                return (
                    False,
                    f"{axis}: timeout while creeping off the home switch",
                    None,
                )
            if not g.get_switch_states(axis)["home_switch"]:
                return True, "", g.get_position(axis)

        return (
            False,
            f"{axis}: home switch did not release within "
            f"{SC.HOME_CREEP_MAX_COUNTS} counts — check the sensor",
            None,
        )

    def sweep_to_release(self, speed: int) -> tuple[bool, str, tuple[int, int] | None]:
        """Move out continuously at `speed` and sample home + step count in one
        controller query until the home switch releases. Only the edge-return
        test calls it.
        """
        g, axis = self.galil, self.axis
        lo = g.get_position(axis)
        if not self.rest_pause():   # ADR 0013
            return False, f"{axis}: cancelled while sweeping off the home switch", None
        g.set_speed(axis, speed)
        g.move_relative(axis, SC.HOME_CREEP_MAX_COUNTS)

        deadline = time.time() + 60.0
        while time.time() < deadline:
            if self._cancelled():
                g.stop(axis)
                return (
                    False,
                    f"{axis}: cancelled while sweeping off the home switch",
                    None,
                )
            tripped, step_count, moving = g.sample_home_sweep(axis)
            if not tripped:
                hi = step_count
                g.stop(axis)
                ok, msg = self.wait_at_rest(timeout=15.0)
                if not ok:
                    if msg:
                        return False, f"{axis}: {msg}", None
                    if self._cancelled():
                        return (
                            False,
                            f"{axis}: cancelled while sweeping off the home switch",
                            None,
                        )
                    return (
                        False,
                        f"{axis}: timeout while sweeping off the home switch",
                        None,
                    )
                return True, "", (lo, hi)

            lo = step_count
            if not moving:
                ok, msg = self.wait_at_rest(timeout=15.0)
                if not ok:
                    if msg:
                        return False, f"{axis}: {msg}", None
                    if self._cancelled():
                        return (
                            False,
                            f"{axis}: cancelled while sweeping off the home switch",
                            None,
                        )
                    return (
                        False,
                        f"{axis}: timeout while sweeping off the home switch",
                        None,
                    )
                tripped_at_rest, step_at_rest, _ = g.sample_home_sweep(axis)
                if not tripped_at_rest:
                    return True, "", (lo, step_at_rest)
                return (
                    False,
                    f"{axis}: home switch did not release within "
                    f"{SC.HOME_CREEP_MAX_COUNTS} counts — check the sensor",
                    None,
                )

        g.stop(axis)
        return (
            False,
            f"{axis}: timeout while sweeping off the home switch",
            None,
        )

    def _restore_speeds(self):
        """Put SP back where the rest of the app expects it.

        Best-effort on purpose — this runs on the failure path too, where the
        link may be exactly what went wrong, and a raise here would replace a
        useful message with a connection error.
        """
        try:
            self.galil.set_speed(self.axis, SC.DEFAULT_SPEED_COUNTS_PER_SEC)
        except Exception:
            pass

    # ---- Shared wait ---------------------------------------------------------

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

    def wait_idle(self, timeout: float = 30.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._cancelled():
                return False
            try:
                if not self.galil.is_moving(self.axis):
                    return True
            except Exception:
                return False
            time.sleep(self._IDLE_POLL_S)
        return False

    def wait_at_rest(self, timeout: float = 15.0) -> tuple[bool, str]:
        """Wait until the axis is idle (_BG == 0) and every step pulse has
        been sent (_TD == _RP).

        Returns `(True, "")` at rest; `(False, "")` if cancelled, errored, or
        still moving at the deadline; and
        `(False, f"step pulses still pending: TD {td}, RP {rp}")` if the
        profiler stopped but `_TD` never caught up to `_RP`.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._cancelled():
                return False, ""
            try:
                if not self.galil.is_moving(self.axis):
                    break
            except Exception:
                return False, ""
            time.sleep(self._IDLE_POLL_S)
        else:
            return False, ""

        td = rp = None
        while time.time() < deadline:
            if self._cancelled():
                return False, ""
            try:
                td = self.galil.get_step_count(self.axis)
                rp = self.galil.get_position(self.axis)
            except Exception:
                return False, ""
            if td == rp:
                return True, ""
            time.sleep(self._IDLE_POLL_S)

        if td is None or rp is None:
            return False, ""
        return False, f"step pulses still pending: TD {td}, RP {rp}"


# ─── Auto-homing worker (one axis) ────────────────────────────────────────────

class HomingWorker(QThread):
    """`AxisHomeRoutine` for one axis (HM at 900 cps), on its own thread."""
    progress = Signal(str)
    result   = Signal(object)      # HomeResult
    done     = Signal(bool, str)   # success, message

    def __init__(self, galil: GalilController, axis: str, parent=None,
                 zeroed: bool = False):
        super().__init__(parent)
        self.galil      = galil
        self.axis       = axis
        self.zeroed     = bool(zeroed)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        routine = AxisHomeRoutine(
            self.galil, self.axis,
            progress=self.progress.emit,
            cancelled=lambda: self._cancelled,
            zeroed=self.zeroed,
        )
        ok, msg = routine.run()
        self.result.emit(routine.result)
        self.done.emit(ok, msg)

    def _wait_idle(self, timeout: float = 30.0) -> bool:
        """Retained for callers that drove the wait themselves."""
        return AxisHomeRoutine(
            self.galil, self.axis, cancelled=lambda: self._cancelled
        ).wait_idle(timeout)


# ─── Auto-homing worker (all axes, paired or one at a time) ──────────────────

class AutoHomeAllWorker(QThread):
    """Home every axis with `HM` at 900 cps, either in pairs or sequentially.

    This is the answer to "eight clicks before I can start calibrating
    anything": one press homes the whole set while the operator works on
    another tab.

    With `paired=False`, axes run strictly sequentially on one thread. With
    `paired=True` (ADR 0012 decision 9), non-opposing jaws that cannot meet
    (`EDGE_RETURN_PAIRS`: A+C, then B+D) run concurrently on per-axis threads,
    sharing `GalilController.cmd`'s lock; if either axis in a pair fails and
    `stop_on_failure` is True, the pair finishes and the next pair is skipped.
    """
    progress      = Signal(str)          # console line
    axis_started  = Signal(str)          # axis letter
    axis_result   = Signal(str, object)  # axis letter, HomeResult
    axis_finished = Signal(str, bool, str)   # axis letter, success, message
    done          = Signal(bool, str)    # all succeeded, summary

    def __init__(self, galil: GalilController, axes=None, parent=None,
                 stop_on_failure: bool = True,
                 zeroed_axes: frozenset[str] = frozenset(),
                 paired: bool = False):
        super().__init__(parent)
        self.galil           = galil
        self.axes            = list(axes if axes is not None else SC.AXIS_LETTERS)
        self.stop_on_failure = stop_on_failure
        self.zeroed_axes     = frozenset(zeroed_axes)
        self.paired          = bool(paired)
        self._cancelled      = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        if self.paired:
            self._run_paired()
        else:
            self._run_sequential()

    def _run_sequential(self):
        homed, failed, skipped = [], [], []

        for axis in self.axes:
            if self._cancelled:
                skipped = self.axes[self.axes.index(axis):]
                break

            slit = SC.AXIS_NAMES.get(axis, axis)
            self.axis_started.emit(axis)
            self.progress.emit(
                f"# Auto-home {len(homed) + len(failed) + 1}/{len(self.axes)}: "
                f"axis {axis} [{slit}] …")

            routine = AxisHomeRoutine(
                self.galil, axis,
                progress=self.progress.emit,
                cancelled=lambda: self._cancelled,
                zeroed=axis in self.zeroed_axes,
            )
            ok, msg = routine.run()

            self.progress.emit(f"{'✓' if ok else '✗'} {msg}")
            self.axis_result.emit(axis, routine.result)
            self.axis_finished.emit(axis, ok, msg)
            (homed if ok else failed).append(axis)

            if not ok and self.stop_on_failure:
                skipped = self.axes[self.axes.index(axis) + 1:]
                break

        self.done.emit(not failed and not skipped,
                       self._summary(homed, failed, skipped))

    def _pair_groups(self) -> list[list[str]]:
        requested = set(self.axes)
        groups: list[list[str]] = []
        for pair in SC.EDGE_RETURN_PAIRS:
            group = [a for a in pair if a in requested]
            if group:
                groups.append(group)
        grouped = {a for g in groups for a in g}
        for axis in self.axes:
            if axis not in grouped:
                groups.append([axis])
        return groups

    def _run_paired(self):
        homed, failed, skipped = [], [], []
        groups = self._pair_groups()
        total = len(self.axes)

        for group_idx, group in enumerate(groups):
            if self._cancelled:
                skipped = [a for g in groups[group_idx:] for a in g]
                break

            done_so_far = len(homed) + len(failed)
            for offset, axis in enumerate(group, start=1):
                slit = SC.AXIS_NAMES.get(axis, axis)
                self.axis_started.emit(axis)
                self.progress.emit(
                    f"# Auto-home {done_so_far + offset}/{total}: "
                    f"axis {axis} [{slit}] …"
                )

            routines: dict[str, AxisHomeRoutine] = {}
            outcomes: dict[str, tuple[bool, str]] = {}

            def _run_axis(ax: str, rt: AxisHomeRoutine) -> None:
                outcomes[ax] = rt.run()

            threads: list[threading.Thread] = []
            for axis in group:
                routine = AxisHomeRoutine(
                    self.galil,
                    axis,
                    progress=self.progress.emit,
                    cancelled=lambda: self._cancelled,
                    zeroed=axis in self.zeroed_axes,
                )
                routines[axis] = routine
                threads.append(
                    threading.Thread(
                        target=_run_axis,
                        args=(axis, routine),
                        name=f"auto-home-{axis}",
                    )
                )

            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            group_failed = False
            for axis in group:
                ok, msg = outcomes[axis]
                self.axis_result.emit(axis, routines[axis].result)
                self.progress.emit(f"{'✓' if ok else '✗'} {msg}")
                self.axis_finished.emit(axis, ok, msg)
                if ok:
                    homed.append(axis)
                else:
                    failed.append(axis)
                    group_failed = True

            if group_failed and self.stop_on_failure:
                skipped = [a for g in groups[group_idx + 1:] for a in g]
                break

        self.done.emit(
            not failed and not skipped,
            self._summary(homed, failed, skipped),
        )

    def _summary(self, homed, failed, skipped) -> str:
        if self._cancelled:
            head = "Auto-home cancelled"
        elif failed:
            head = f"Auto-home stopped on axis {failed[0]}"
        elif skipped:
            head = "Auto-home incomplete"
        else:
            head = "Auto-home complete"

        parts = [f"{len(homed)}/{len(self.axes)} axes homed"]
        if homed:
            parts.append("homed: " + ", ".join(homed))
        if failed:
            parts.append("failed: " + ", ".join(failed))
        if skipped:
            parts.append("not attempted: " + ", ".join(skipped))
        return f"{head} — " + "; ".join(parts)


# ─── Edge-return repeatability test (one axis, approach speed) ────────────────

class EdgeReturnRoutine:
    """Collect (stop, edge) readings on one axis at the approach speed.

    Not a QThread for the same reasons as `AxisHomeRoutine`: callers can run
    it on a worker thread (`EdgeReturnWorker`) or directly in tests. Never
    calls `define_zero`, `define_zero_multi`, or `define_encoder_zero`. The
    move out runs at `out_speed` when provided (e.g. 1800 cps, matching
    `pre_home_move`), or at the approach speed when `None`.
    """

    def __init__(
        self,
        galil: GalilController,
        axis: str,
        approach_speed: int,
        cycles: int,
        out_counts: int,
        progress=None,
        cancelled=None,
        out_speed: int | None = None,
        clock: Callable[[], datetime] = datetime.now,
        creep_mode: str = "step",
    ):
        if creep_mode not in ("step", "sweep"):
            raise ValueError(
                f"Invalid creep_mode {creep_mode!r}; expected 'step' or 'sweep'"
            )
        self.galil = galil
        self.axis = axis
        self.approach_speed = approach_speed
        self.cycles = cycles
        self.out_counts = out_counts
        self.out_speed = out_speed
        self.creep_mode = creep_mode
        self._clock = clock
        self._progress = progress or (lambda _msg: None)
        self._cancelled = cancelled or (lambda: False)

    def run(self) -> tuple[bool, str, list[EdgeReturnReading]]:
        """Run all cycles and return (success, message, readings). Never raises."""
        g, axis = self.galil, self.axis
        readings: list[EdgeReturnReading] = []
        home = AxisHomeRoutine(g, axis, self._progress, self._cancelled)
        out_speed = self.approach_speed if self.out_speed is None else self.out_speed
        try:
            ok, msg = home.pre_home_move()
            if not ok:
                return False, msg, readings

            for k in range(1, self.cycles + 1):
                if self._cancelled():
                    return (
                        False,
                        f"{axis}: edge-return cancelled after {k - 1} cycles",
                        readings,
                    )

                if not home.rest_pause():
                    return (
                        False,
                        f"{axis}: edge-return cancelled after {k - 1} cycles",
                        readings,
                    )
                g.set_speed(axis, out_speed)
                g.move_relative(axis, self.out_counts)
                if not home.wait_idle(timeout=60.0):
                    return False, f"{axis}: timeout on cycle {k}/{self.cycles}", readings

                ok, msg, stop = home.home_move(
                    self.approach_speed, self.out_counts + SC.LEG_BUDGET_MARGIN_COUNTS
                )
                if not ok and home.last_home_move_stalled:
                    # ADR 0013: the stall is carried by reading.stall (read by
                    # edge_return_queue.run_stalled), never by the message text.
                    pos = g.get_position(axis)
                    readings.append(
                        EdgeReturnReading(
                            pos,
                            pos,
                            edge_lo_counts=None,
                            edge_hi_counts=None,
                            ended_at=self._clock(),
                            stop_code=g.get_stop_code(axis),
                            stall=True,
                        )
                    )
                    return False, msg, readings
                if not ok or stop is None:
                    return False, msg, readings
                stop_code = g.get_stop_code(axis)

                if readings and is_stall(readings[-1].stop_counts, stop):
                    prev_stop = readings[-1].stop_counts
                    readings.append(
                        EdgeReturnReading(
                            stop,
                            stop,
                            edge_lo_counts=None,
                            edge_hi_counts=None,
                            ended_at=self._clock(),
                            stop_code=stop_code,
                            stall=True,
                        )
                    )
                    return (
                        False,
                        f"{axis}: stall on cycle {k}/{self.cycles} — stop at {stop} cts, "
                        f"{stop - prev_stop:+d} cts from the cycle before "
                        f"(over {SC.STALL_THRESHOLD_COUNTS}) — run stopped",
                        readings,
                    )

                if self.creep_mode == "sweep":
                    ok, msg, bracket = home.sweep_to_release(self.approach_speed)
                    if not ok or bracket is None:
                        return False, msg, readings
                    lo, hi = bracket
                    edge = hi
                else:
                    ok, msg, step_edge = home.creep_to_release(self.approach_speed)
                    if not ok or step_edge is None:
                        return False, msg, readings
                    edge = step_edge
                    lo, hi = edge - 1, edge

                readings.append(
                    EdgeReturnReading(
                        stop,
                        edge,
                        edge_lo_counts=lo,
                        edge_hi_counts=hi,
                        ended_at=self._clock(),
                        stop_code=stop_code,
                    )
                )
                self._progress(
                    f"{axis}: cycle {k}/{self.cycles} — stop at {stop} cts, edge at {edge} cts"
                )

            suffix = ", sweep" if self.creep_mode == "sweep" else ""
            return (
                True,
                f"{axis}: {self.cycles} edge returns at {self.approach_speed} cps{suffix}",
                readings,
            )
        except Exception as e:
            return False, f"{axis}: edge-return error — {e}", readings
        finally:
            home._restore_speeds()


class EdgeReturnWorker(QThread):
    """`EdgeReturnRoutine` for one axis at the approach speed, on its own thread."""

    progress = Signal(str)
    done = Signal(bool, str, list)

    def __init__(
        self,
        galil: GalilController,
        axis: str,
        approach_speed: int,
        cycles: int = SC.EDGE_RETURN_DEFAULT_CYCLES,
        out_counts: int = SC.EDGE_RETURN_DEFAULT_OUT_COUNTS,
        parent=None,
        out_speed: int | None = None,
        creep_mode: str = "step",
    ):
        if creep_mode not in ("step", "sweep"):
            raise ValueError(
                f"Invalid creep_mode {creep_mode!r}; expected 'step' or 'sweep'"
            )
        super().__init__(parent)
        self.galil = galil
        self.axis = axis
        self.approach_speed = approach_speed
        self.cycles = cycles
        self.out_counts = out_counts
        self.out_speed = out_speed
        self.creep_mode = creep_mode
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        routine = EdgeReturnRoutine(
            self.galil,
            self.axis,
            self.approach_speed,
            self.cycles,
            self.out_counts,
            progress=self.progress.emit,
            cancelled=lambda: self._cancelled,
            out_speed=self.out_speed,
            creep_mode=self.creep_mode,
        )
        ok, msg, readings = routine.run()
        self.done.emit(ok, msg, readings)


# ─── Stroke test (limit-to-limit at 1800 cps) ────────────────────────────────


class StrokeTestRoutine:
    """Move an axis limit-to-limit at 1800 cps and record both stops per cycle.

    Never calls `home`, `define_zero`, or `define_encoder_zero`, and never
    raises. Uses `AxisHomeRoutine` only for `rest_pause`, `wait_at_rest` and
    `_restore_speeds`. Every leg starts after a `rest_pause` and moves at most
    the leg budget; a leg that stops at its commanded end (stop code
    `STOP_CODE_COMMANDED_END`) without its limit switch is a stall (ADR 0013).
    """

    def __init__(
        self,
        galil: GalilController,
        axis: str,
        cycles: int = SC.STROKE_TEST_DEFAULT_CYCLES,
        progress=None,
        cancelled=None,
        clock: Callable[[], datetime] = datetime.now,
    ):
        self.galil = galil
        self.axis = axis
        self.cycles = cycles
        self._progress = progress or (lambda _msg: None)
        self._cancelled = cancelled or (lambda: False)
        self._clock = clock

    def run(self) -> tuple[bool, str, list[StrokeReading]]:
        """Run all stroke cycles and return (success, message, readings). Never raises."""
        g, axis = self.galil, self.axis
        readings: list[StrokeReading] = []
        home = AxisHomeRoutine(g, axis, self._progress, self._cancelled)
        try:
            if g.get_switch_states(axis)["forward_switch"]:
                return (
                    False,
                    f"{axis}: on the forward limit — move it off before a stroke test",
                    readings,
                )

            for k in range(1, self.cycles + 1):
                if self._cancelled():
                    return (
                        False,
                        f"{axis}: stroke test cancelled after {k - 1} cycles",
                        readings,
                    )

                # Out leg
                if not home.rest_pause():
                    return (
                        False,
                        f"{axis}: stroke test cancelled after {k - 1} cycles",
                        readings,
                    )
                g.set_speed(axis, SC.STROKE_TEST_SPEED_COUNTS_PER_SEC)
                g.move_relative(axis, SC.STROKE_TEST_MOVE_COUNTS)
                ok, rest_msg = home.wait_at_rest(timeout=SC.STROKE_TEST_LEG_TIMEOUT_S)
                if not ok:
                    if self._cancelled():
                        g.stop(axis)
                        return (
                            False,
                            f"{axis}: stroke test cancelled after {k - 1} cycles",
                            readings,
                        )
                    if rest_msg:
                        return False, f"{axis}: {rest_msg}", readings
                    return (
                        False,
                        f"{axis}: timeout on the out leg of cycle {k}/{self.cycles}",
                        readings,
                    )

                sw = g.get_switch_states(axis)
                fcode = g.get_stop_code(axis)
                fwd = g.get_position(axis)
                if not sw["forward_switch"]:
                    if fcode == SC.STOP_CODE_COMMANDED_END:
                        # ADR 0013: the leg sent its whole budget and no limit stopped it
                        readings.append(
                            StrokeReading(
                                fwd, fcode, None, None, stall=True, ended_at=self._clock()
                            )
                        )
                        return (
                            False,
                            f"{axis}: stall on cycle {k}/{self.cycles} — out leg sent "
                            f"{SC.STROKE_TEST_MOVE_COUNTS} cts without reaching the "
                            f"forward limit — run stopped",
                            readings,
                        )
                    return (
                        False,
                        f"{axis}: out leg of cycle {k} came to rest at {fwd} cts "
                        f"without the forward limit (stop code {fcode}) — check the soft limit FL",
                        readings,
                    )

                if readings and is_stall(readings[-1].forward_stop_counts, fwd):
                    prev_fwd = readings[-1].forward_stop_counts
                    readings.append(
                        StrokeReading(
                            fwd,
                            fcode,
                            None,
                            None,
                            stall=True,
                            ended_at=self._clock(),
                        )
                    )
                    return (
                        False,
                        f"{axis}: stall on cycle {k}/{self.cycles} — forward stop at {fwd} cts, "
                        f"{fwd - prev_fwd:+d} cts from the cycle before "
                        f"(over {SC.STALL_THRESHOLD_COUNTS}) — run stopped",
                        readings,
                    )

                # In leg
                if not home.rest_pause():
                    return (
                        False,
                        f"{axis}: stroke test cancelled after {k - 1} cycles",
                        readings,
                    )
                g.set_speed(axis, SC.STROKE_TEST_SPEED_COUNTS_PER_SEC)
                g.move_relative(axis, -SC.STROKE_TEST_MOVE_COUNTS)
                ok, rest_msg = home.wait_at_rest(timeout=SC.STROKE_TEST_LEG_TIMEOUT_S)
                if not ok:
                    if self._cancelled():
                        g.stop(axis)
                        return (
                            False,
                            f"{axis}: stroke test cancelled after {k - 1} cycles",
                            readings,
                        )
                    if rest_msg:
                        return False, f"{axis}: {rest_msg}", readings
                    return (
                        False,
                        f"{axis}: timeout on the in leg of cycle {k}/{self.cycles}",
                        readings,
                    )

                sw = g.get_switch_states(axis)
                rcode = g.get_stop_code(axis)
                rev = g.get_position(axis)
                if not sw["reverse_switch"]:
                    if rcode == SC.STOP_CODE_COMMANDED_END:
                        readings.append(
                            StrokeReading(
                                fwd, fcode, rev, rcode, stall=True, ended_at=self._clock()
                            )
                        )
                        return (
                            False,
                            f"{axis}: stall on cycle {k}/{self.cycles} — in leg sent "
                            f"{SC.STROKE_TEST_MOVE_COUNTS} cts without reaching the "
                            f"reverse limit — run stopped",
                            readings,
                        )
                    return (
                        False,
                        f"{axis}: in leg of cycle {k} came to rest at {rev} cts "
                        f"without the reverse limit (stop code {rcode})",
                        readings,
                    )

                if (
                    readings
                    and (prev_rev := readings[-1].reverse_stop_counts) is not None
                    and is_stall(prev_rev, rev)
                ):
                    readings.append(
                        StrokeReading(
                            fwd,
                            fcode,
                            rev,
                            rcode,
                            stall=True,
                            ended_at=self._clock(),
                        )
                    )
                    return (
                        False,
                        f"{axis}: stall on cycle {k}/{self.cycles} — reverse stop at {rev} cts, "
                        f"{rev - prev_rev:+d} cts from the cycle before "
                        f"(over {SC.STALL_THRESHOLD_COUNTS}) — run stopped",
                        readings,
                    )

                readings.append(
                    StrokeReading(fwd, fcode, rev, rcode, ended_at=self._clock())
                )
                self._progress(
                    f"{axis}: cycle {k}/{self.cycles} — forward stop {fwd} cts, "
                    f"reverse stop {rev} cts"
                )

            return (
                True,
                f"{axis}: {self.cycles} stroke cycles at "
                f"{SC.STROKE_TEST_SPEED_COUNTS_PER_SEC} cps",
                readings,
            )
        except Exception as e:
            return False, f"{axis}: stroke test error — {e}", readings
        finally:
            home._restore_speeds()


class StrokeTestWorker(QThread):
    """`StrokeTestRoutine` for one axis, on its own thread."""

    progress = Signal(str)
    done = Signal(bool, str, list)

    def __init__(
        self,
        galil: GalilController,
        axis: str,
        cycles: int = SC.STROKE_TEST_DEFAULT_CYCLES,
        parent=None,
    ):
        super().__init__(parent)
        self.galil = galil
        self.axis = axis
        self.cycles = cycles
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        routine = StrokeTestRoutine(
            self.galil,
            self.axis,
            self.cycles,
            progress=self.progress.emit,
            cancelled=lambda: self._cancelled,
        )
        ok, msg, readings = routine.run()
        self.done.emit(ok, msg, readings)


# ─── Switch map measurement ──────────────────────────────────────────────────

class SwitchMapRoutine:
    """Step an axis slowly in through home and reverse switches, then back out.

    Records every switch state at rest (every step pulse sent) after each
    single-count step, without ever calling `define_zero`. Never raises;
    returns `(ok, message, rows)`.
    """

    def __init__(
        self,
        galil: GalilController,
        axis: str,
        progress=None,
        cancelled=None,
        on_row=None,
    ):
        self.galil = galil
        self.axis = axis
        self._progress = progress or (lambda _msg: None)
        self._cancelled = cancelled or (lambda: False)
        self._on_row = on_row or (lambda _row: None)

    def _record_row(
        self,
        rows: list[SwitchMapRow],
        step: int,
        direction: str,
        prev_row: SwitchMapRow | None,
    ) -> SwitchMapRow:
        pos = self.galil.get_position(self.axis)
        sw = self.galil.get_switch_states(self.axis)
        row = SwitchMapRow(
            step=step,
            direction=direction,
            position_counts=pos,
            home=bool(sw["home_switch"]),
            reverse=bool(sw["reverse_switch"]),
            forward=bool(sw["forward_switch"]),
        )
        rows.append(row)
        self._on_row(row)
        if prev_row is not None:
            for attr, name in (("home", "home"), ("reverse", "reverse"), ("forward", "forward")):
                cur = getattr(row, attr)
                if cur != getattr(prev_row, attr):
                    self._progress(switch_change_line(self.axis, direction, name, cur, pos))
        return row

    def _seek_any_switch(self, home: AxisHomeRoutine) -> tuple[bool, str]:
        """Jog inward at seek speed until home or reverse switch trips."""
        g, axis = self.galil, self.axis
        speed = SC.HOME_SEEK_SPEED_COUNTS_PER_SEC
        g.set_speed(axis, speed)
        g.jog_start(axis, -speed)
        time.sleep(AxisHomeRoutine._SEEK_SETTLE_S)

        deadline = time.time() + SC.HOME_SEEK_TIMEOUT_S
        while time.time() < deadline:
            if self._cancelled():
                g.stop(axis)
                return False, f"{axis}: switch map cancelled"
            sw = g.get_switch_states(axis)
            if sw["home_switch"] or sw["reverse_switch"]:
                g.stop(axis)
                if not home.wait_idle(timeout=15.0):
                    if self._cancelled():
                        return False, f"{axis}: switch map cancelled"
                    return False, f"{axis}: timeout coming to rest on switch"
                return True, ""
            if not g.is_moving(axis):
                sw = g.get_switch_states(axis)
                if sw["home_switch"] or sw["reverse_switch"]:
                    return True, ""
                return False, f"{axis}: jog stopped before reaching home or reverse switch"
            time.sleep(AxisHomeRoutine._SEEK_POLL_S)

        g.stop(axis)
        return False, f"{axis}: timed out after {SC.HOME_SEEK_TIMEOUT_S:.0f} s seeking switch"

    def run(self) -> tuple[bool, str, list[SwitchMapRow]]:
        """Run the switch map on one axis and return (ok, message, rows)."""
        g, axis = self.galil, self.axis
        rows: list[SwitchMapRow] = []
        home = AxisHomeRoutine(g, axis, self._progress, self._cancelled)
        try:
            ok, msg = home.back_out_of_home()
            if not ok:
                return False, msg, rows

            ok, msg = self._seek_any_switch(home)
            if not ok:
                return False, msg, rows

            g.set_speed(axis, SC.HOME_SEEK_SPEED_COUNTS_PER_SEC)
            g.move_relative(axis, SC.SWITCH_MAP_BACKOFF_COUNTS)
            if not home.wait_idle(timeout=30.0):
                if self._cancelled():
                    return False, f"{axis}: switch map cancelled", rows
                return False, f"{axis}: timeout backing off for switch map", rows

            g.set_speed(axis, SC.SWITCH_MAP_STEP_SPEED_COUNTS_PER_SEC)
            step = 0
            prev_row: SwitchMapRow | None = None
            first_trip_pos: int | None = None
            inward_stop = ""

            # Inward pass: step -1 until reverse limit trips or 100-count cap
            while True:
                if self._cancelled():
                    return False, f"{axis}: switch map cancelled", rows
                if g.get_switch_states(axis)["reverse_switch"]:
                    inward_stop = "reverse limit"
                    break
                g.move_relative(axis, -SC.SWITCH_MAP_STEP_COUNTS)
                ok, msg = home.wait_at_rest(timeout=15.0)
                if not ok:
                    if msg:
                        return False, f"{axis}: {msg}", rows
                    if self._cancelled():
                        return False, f"{axis}: switch map cancelled", rows
                    return False, f"{axis}: timeout stepping inward", rows
                step += 1
                prev_row = self._record_row(rows, step, "in", prev_row)
                if first_trip_pos is None and (prev_row.home or prev_row.reverse):
                    first_trip_pos = prev_row.position_counts
                if prev_row.reverse:
                    inward_stop = "reverse limit"
                    break
                if (
                    first_trip_pos is not None
                    and prev_row.position_counts
                    <= first_trip_pos - SC.SWITCH_MAP_MAX_PAST_FIRST_TRIP_COUNTS
                ):
                    inward_stop = f"{SC.SWITCH_MAP_MAX_PAST_FIRST_TRIP_COUNTS}-count cap"
                    break

            # Outward pass: step +1 until both switches clear, then margin steps
            out_steps = 0
            margin_remaining: int | None = None
            while True:
                if self._cancelled():
                    return False, f"{axis}: switch map cancelled", rows
                if margin_remaining is None:
                    if out_steps >= SC.SWITCH_MAP_MAX_OUT_COUNTS:
                        return (
                            False,
                            f"{axis}: switches did not clear within "
                            f"{SC.SWITCH_MAP_MAX_OUT_COUNTS} counts — check the sensor",
                            rows,
                        )
                elif margin_remaining <= 0:
                    break

                g.move_relative(axis, SC.SWITCH_MAP_STEP_COUNTS)
                ok, msg = home.wait_at_rest(timeout=15.0)
                if not ok:
                    if msg:
                        return False, f"{axis}: {msg}", rows
                    if self._cancelled():
                        return False, f"{axis}: switch map cancelled", rows
                    return False, f"{axis}: timeout stepping outward", rows
                step += 1
                out_steps += 1
                prev_row = self._record_row(rows, step, "out", prev_row)
                if margin_remaining is None:
                    if not prev_row.home and not prev_row.reverse:
                        margin_remaining = SC.SWITCH_MAP_CLEAR_MARGIN_COUNTS
                else:
                    margin_remaining -= 1

            summary = switch_map_summary(axis, find_switch_edges(rows), inward_stop)
            self._progress(summary)
            return True, summary, rows
        except Exception as e:
            return False, f"{axis}: switch map error — {e}", rows
        finally:
            home._restore_speeds()


class SwitchMapWorker(QThread):
    """`SwitchMapRoutine` for one axis on its own thread."""

    progress = Signal(str)
    row = Signal(object)
    done = Signal(bool, str, list)

    def __init__(self, galil: GalilController, axis: str, parent=None):
        super().__init__(parent)
        self.galil = galil
        self.axis = axis
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        routine = SwitchMapRoutine(
            self.galil,
            self.axis,
            progress=self.progress.emit,
            cancelled=lambda: self._cancelled,
            on_row=self.row.emit,
        )
        ok, msg, rows = routine.run()
        self.done.emit(ok, msg, rows)
