"""
Simulated slit axes and Galil controller for homing, edge-return, and switch-map tests.

WHY THIS EXISTS
---------------
The behaviour under test in slit homing (ADR 0009 and ADR 0010) is "where does
zero land given where the switch is, including hysteresis, overshoot, and lost
steps?". Scripted MagicMock return values cannot answer that; only a simulated
axis with a real position and switch hysteresis can.

ADR 0013 adds two stall models, both off by default so no older test changes:

  * `stall_on_move={n: lost}` — on the n-th move, `lost` counts of the move are
    commanded and sent (`_RP` and `_TD` advance) but the jaw does not move. A
    move lost entirely ends at its commanded end with stop code 1, which is how
    a stroke leg that runs out its leg budget looks to the routine.
  * `grind_on_home={n: counts}` — the n-th `HM` starts but the jaw never moves:
    `is_moving` stays true and each `get_step_count` read sends another 400
    counts until `stop` (stop code 4) or the grind runs out. This is the
    grinding `HM` the leg budget exists to stop.

`rest_before_each_motion(calls)` reads the rest pause a test recorded (by
patching `galil_workers.time.sleep` to append `("sleep", (s,))` to `calls`).
"""
from rbl.hardware.galil_driver import GalilError


class SimSlit:
    """One simulated slit axis with physical position, offset, and switch hysteresis."""

    def __init__(
        self,
        start_at: int = 2000,
        trip_at: int = -3,
        release_at: int = 6,
        reverse_trip_at: int | None = None,
        reverse_release_at: int | None = None,
        overshoot_per_100_cps: int = 1,
        slip_on_jog: dict[int, int] | None = None,
        slip_on_home: dict[int, int] | None = None,
        pulse_lag_calls: int = 0,
        sweep_counts_per_sample: int = 1,
        forward_trip_at: int | None = None,
        forward_release_at: int | None = None,
        decel_counts_per_sec2: int | None = None,
        forward_soft_limit: int | None = None,
        slip_on_move: dict[int, int] | None = None,
        stall_on_move: dict[int, int] | None = None,
        grind_on_home: dict[int, int] | None = None,
    ):
        self.phys = start_at
        self.offset = 0
        self.trip_at = trip_at
        self.release_at = release_at
        self.reverse_trip_at = trip_at if reverse_trip_at is None else reverse_trip_at
        self.reverse_release_at = (
            release_at if reverse_release_at is None else reverse_release_at
        )
        self.forward_trip_at = forward_trip_at
        if forward_trip_at is not None and forward_release_at is None:
            forward_release_at = forward_trip_at - 9
        self.forward_release_at = forward_release_at
        self.decel_counts_per_sec2 = decel_counts_per_sec2
        self.forward_soft_limit = forward_soft_limit
        self.overshoot_per_100_cps = overshoot_per_100_cps
        self.slip_on_jog = dict(slip_on_jog) if slip_on_jog is not None else {}
        self.slip_on_home = dict(slip_on_home) if slip_on_home is not None else {}
        self.slip_on_move = dict(slip_on_move) if slip_on_move is not None else {}
        self.stall_on_move = dict(stall_on_move) if stall_on_move is not None else {}
        self.grind_on_home = dict(grind_on_home) if grind_on_home is not None else {}
        self.grind_remaining = 0
        self.pulse_lag_calls = pulse_lag_calls
        self.sweep_counts_per_sample = sweep_counts_per_sample
        self.pending_delta = 0
        self._lag_remaining = 0
        self._sweep_remaining = 0
        self._pending_sweep_slip = 0

        self.home_tripped = self.phys <= self.trip_at
        self.reverse_tripped = self.phys <= self.reverse_trip_at
        self.forward_tripped = (
            self.forward_trip_at is not None and self.phys >= self.forward_trip_at
        )
        self.deepest = self.phys
        self.zeroed_at: list[int] = []
        self.stop_code = 1
        self.speed = 0
        self._jog_count = 0
        self._home_count = 0
        self._move_count = 0

    @property
    def rp(self) -> int:
        """Commanded position (_RP): physical position + controller offset + pending delta."""
        return self.phys + self.offset + self.pending_delta

    def _decel_overshoot(self) -> int:
        if self.decel_counts_per_sec2 is None:
            return 0
        return int(self.speed ** 2 / (2 * self.decel_counts_per_sec2))

    def _apply_delta(self, delta_counts: int) -> None:
        if delta_counts > 0:
            if self.forward_tripped:
                raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
            if (
                self.forward_trip_at is not None
                or self.forward_soft_limit is not None
                or self.decel_counts_per_sec2 is not None
            ):
                for i in range(delta_counts):
                    self._step_by(1)
                    hit_soft = (
                        self.forward_soft_limit is not None
                        and self.rp >= self.forward_soft_limit
                    )
                    if self.forward_tripped or hit_soft:
                        remaining = delta_counts - (i + 1)
                        for _ in range(min(self._decel_overshoot(), remaining)):
                            self._step_by(1)
                        self.stop_code = 2
                        return
            else:
                self._step_by(delta_counts)
            self.stop_code = 1
            return
        if delta_counts == 0:
            self.stop_code = 1
            return
        if self.reverse_tripped:
            raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
        for i in range(abs(delta_counts)):
            self._step_by(-1)
            if self.reverse_tripped:
                remaining = abs(delta_counts) - (i + 1)
                for _ in range(min(self._decel_overshoot(), remaining)):
                    self._step_by(-1)
                self.stop_code = 3
                return
        self.stop_code = 1

    def _apply_pending(self) -> None:
        delta = self.pending_delta
        self.pending_delta = 0
        self._lag_remaining = 0
        if delta:
            self._apply_delta(delta)

    def _update_switches(self) -> None:
        if self.phys <= self.trip_at:
            self.home_tripped = True
        elif self.phys >= self.release_at:
            self.home_tripped = False

        if self.phys <= self.reverse_trip_at:
            self.reverse_tripped = True
        elif self.phys >= self.reverse_release_at:
            self.reverse_tripped = False

        if self.forward_trip_at is not None:
            if self.phys >= self.forward_trip_at:
                self.forward_tripped = True
            elif (
                self.forward_release_at is not None
                and self.phys <= self.forward_release_at
            ):
                self.forward_tripped = False

    def _step_by(self, delta: int) -> None:
        self.phys += delta
        if self.phys < self.deepest:
            self.deepest = self.phys
        self._update_switches()


class SimGalil:
    """GalilController-shaped fake backed by per-axis SimSlit instances."""

    def __init__(self, axes: str = "ABCD", **slit_kwargs):
        self.connected = True
        self.slits: dict[str, SimSlit] = {
            axis: SimSlit(**slit_kwargs) for axis in axes
        }
        self.calls: list[tuple[str, tuple]] = []

    def _record(self, name: str, *args) -> None:
        if name not in ("sample_home_sweep", "stop"):
            for s in self.slits.values():
                if s._sweep_remaining:
                    rem = s._sweep_remaining
                    s._sweep_remaining = 0
                    s._apply_delta(rem)
                    if s._pending_sweep_slip:
                        s.offset += s._pending_sweep_slip
                        s._pending_sweep_slip = 0
        for s in self.slits.values():
            if s.pending_delta:
                if s._lag_remaining > 0:
                    s._lag_remaining -= 1
                else:
                    s._apply_pending()
        self.calls.append((name, args))

    def sample_home_sweep(self, axis: str) -> tuple[bool, int, bool]:
        self._record("sample_home_sweep", axis)
        s = self.slits[axis]
        if s._sweep_remaining > 0 and s.sweep_counts_per_sample > 0:
            step = min(s.sweep_counts_per_sample, s._sweep_remaining)
            for _ in range(step):
                s._step_by(1)
            s._sweep_remaining -= step
        return (s.home_tripped, s.phys + s.offset, s._sweep_remaining > 0)

    def get_switch_states(self, axis: str) -> dict:
        self._record("get_switch_states", axis)
        s = self.slits[axis]
        return {
            "forward_switch": s.forward_tripped,
            "reverse_switch": s.reverse_tripped,
            "home_switch": s.home_tripped,
        }

    def get_position(self, axis: str) -> int:
        self._record("get_position", axis)
        return self.slits[axis].rp

    def get_step_count(self, axis: str) -> int:
        self._record("get_step_count", axis)
        s = self.slits[axis]
        if s.grind_remaining > 0:
            # Steps sent while the jaw stays put: _TD (and _RP) advance, phys does not.
            step = min(400, s.grind_remaining)
            s.offset -= step
            s.grind_remaining -= step
        return s.phys + s.offset

    def is_moving(self, axis: str) -> bool:
        self._record("is_moving", axis)
        return self.slits[axis].grind_remaining > 0

    def get_stop_code(self, axis: str) -> int:
        self._record("get_stop_code", axis)
        return self.slits[axis].stop_code

    def set_speed(self, axis: str, speed_counts_per_sec: int) -> None:
        self._record("set_speed", axis, speed_counts_per_sec)
        self.slits[axis].speed = speed_counts_per_sec

    def stop(self, axis: str) -> None:
        self._record("stop", axis)
        s = self.slits[axis]
        s._sweep_remaining = 0
        if s.grind_remaining > 0:
            s.grind_remaining = 0
            s.stop_code = 4

    def define_zero(self, axis: str) -> None:
        self._record("define_zero", axis)
        s = self.slits[axis]
        s.zeroed_at.append(s.rp)
        s.offset = -s.phys

    def define_encoder_zero(self, axis: str) -> None:
        self._record("define_encoder_zero", axis)

    def home(self, axis: str) -> None:
        self._record("home", axis)
        s = self.slits[axis]
        if s.reverse_tripped:
            raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
        s._home_count += 1
        if s._home_count in s.grind_on_home:
            s.grind_remaining = s.grind_on_home[s._home_count]
            return
        while not (s.home_tripped or s.reverse_tripped):
            s._step_by(-1)
        if s.reverse_tripped:
            overshoot = (abs(s.speed) // 100) * s.overshoot_per_100_cps
            for _ in range(overshoot):
                s._step_by(-1)
            s.stop_code = 3
        else:
            s.stop_code = 10
        if s._home_count in s.slip_on_home:
            s.offset -= s.slip_on_home[s._home_count]

    def move_relative(self, axis: str, delta_counts: int) -> None:
        self._record("move_relative", axis, delta_counts)
        s = self.slits[axis]
        if s.pending_delta:
            s._apply_pending()
        if delta_counts > 0 and s.forward_tripped:
            raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
        if delta_counts < 0 and s.reverse_tripped:
            raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
        if delta_counts == 0:
            s.stop_code = 1
            return
        s._move_count += 1
        if s._move_count in s.stall_on_move:
            # Commanded position advances, the jaw does not: a stall.
            lost = min(s.stall_on_move[s._move_count], abs(delta_counts))
            sign = 1 if delta_counts > 0 else -1
            s.offset += sign * lost
            delta_counts -= sign * lost
            if delta_counts == 0:
                s.stop_code = 1
                return
        if s.pulse_lag_calls > 0:
            s.pending_delta = delta_counts
            s._lag_remaining = s.pulse_lag_calls
            return
        if delta_counts > 0 and s.sweep_counts_per_sample > 0:
            s._sweep_remaining = delta_counts
            if s._move_count in s.slip_on_move:
                s._pending_sweep_slip = s.slip_on_move[s._move_count]
            return
        s._apply_delta(delta_counts)
        if s._move_count in s.slip_on_move:
            slip = s.slip_on_move[s._move_count]
            s.offset += slip if delta_counts > 0 else -slip

    def jog_start(self, axis: str, signed_speed: int) -> None:
        self._record("jog_start", axis, signed_speed)
        if signed_speed > 0:
            raise AssertionError("homing never jogs out (positive jog_start)")
        s = self.slits[axis]
        if s.reverse_tripped:
            raise GalilError("BG", "22 Begin not possible due to limit switch", 22)
        s._jog_count += 1
        while not (s.home_tripped or s.reverse_tripped):
            s._step_by(-1)
        overshoot = (abs(signed_speed) // 100) * s.overshoot_per_100_cps
        for _ in range(overshoot):
            s._step_by(-1)
        s.stop_code = 3 if s.reverse_tripped else 4
        if s._jog_count in s.slip_on_jog:
            s.offset -= s.slip_on_jog[s._jog_count]


def rest_before_each_motion(calls) -> list[float]:
    """For each move_relative/home in `calls`, the summed ("sleep", (s,)) entries
    immediately before it, skipping only set_speed and get_step_count entries."""
    rests: list[float] = []
    for i, (name, _args) in enumerate(calls):
        if name not in ("move_relative", "home"):
            continue
        total = 0.0
        j = i - 1
        while j >= 0:
            prev_name, prev_args = calls[j]
            if prev_name == "sleep":
                total += prev_args[0]
            elif prev_name not in ("set_speed", "get_step_count"):
                break
            j -= 1
        rests.append(total)
    return rests
