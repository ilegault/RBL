"""
galil_driver.py
Raw TCP socket interface to a Galil DMC-4103 controller.

Galil ASCII protocol on port 23:
  - Send:    command followed by '\\r'
  - Receive: response terminated by ':' (success) or '?' (error)
  - On '?':  send 'TC1' to retrieve the human-readable error reason

Thread-safe via an internal lock.
"""
import socket
import threading


class GalilError(RuntimeError):
    """A DMC command returned '?'. .code is the Galil error number if parseable."""
    def __init__(self, command: str, msg: str, code: int = None):
        super().__init__(f"{command} -> {msg}")
        self.command = command
        self.msg     = msg
        self.code    = code


def parse_sweep_sample(reply: str) -> tuple[bool, int, bool]:
    """Parse an `MG _HMx, _TDx, _BGx` reply into (home_tripped, step_count, moving)."""
    from rbl.config import hardware_config as SC

    parts = reply.split()
    if len(parts) != 3:
        raise ValueError(f"Expected 3 values in sweep sample reply, got {reply!r}")
    try:
        hm_val, td_val, bg_val = (float(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"Invalid sweep sample reply {reply!r}") from exc
    home_tripped = hm_val < 0.5 if SC.HOME_SWITCH_TRIPPED_IS_LOW else hm_val > 0.5
    return (home_tripped, int(round(td_val)), bg_val > 0.5)


class GalilController:
    """Raw TCP socket interface to a Galil DMC controller.

    Lifecycle:
        g = GalilController()
        g.connect("192.168.42.1")
        g.startup_sequence()          # CN, MT, YA, SH ABCD, SP, AC
        g.get_position("A")           # -> int counts
        g.move_absolute("A", 5000)
        g.disconnect()
    """
    DEFAULT_PORT = 23

    def __init__(self):
        self.sock = None
        self.lock = threading.Lock()
        self.ip   = None
        self.port = self.DEFAULT_PORT

    # ---- Lifecycle -------------------------------------------------------

    def connect(self, ip: str, port: int = DEFAULT_PORT, timeout: float = 3.0):
        """Open the socket. Closes any previous connection first."""
        self.disconnect()
        self.sock = socket.create_connection((ip, port), timeout=timeout)
        self.sock.settimeout(2.0)
        self.ip   = ip
        self.port = port

    def disconnect(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    @property
    def connected(self) -> bool:
        return self.sock is not None

    # ---- Core command ----------------------------------------------------

    def cmd(self, command: str) -> str:
        """Send one DMC command, return stripped response, raise GalilError on '?'."""
        if not self.connected:
            raise ConnectionError("Galil not connected")
        with self.lock:
            try:
                self.sock.sendall((command + "\r").encode("ascii"))
                buf = b""
                while not (buf.endswith(b":") or buf.endswith(b"?")):
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        raise ConnectionError("Galil closed the connection")
                    buf += chunk
                if buf.endswith(b"?"):
                    self.sock.sendall(b"TC1\r")
                    err = b""
                    while not err.endswith(b":"):
                        chunk = self.sock.recv(4096)
                        if not chunk:
                            raise ConnectionError("Galil closed during TC1")
                        err += chunk
                    err_text = err[:-1].decode("ascii", errors="replace").strip()
                    code = None
                    parts = err_text.split(None, 1)
                    if parts and parts[0].isdigit():
                        code = int(parts[0])
                    raise GalilError(command, err_text, code=code)
                return buf[:-1].decode("ascii", errors="replace").strip()
            except socket.timeout as e:
                raise ConnectionError(f"Timeout on {command!r}") from e

    # ---- Startup ---------------------------------------------------------

    def startup_sequence(self, axes: str = "ABCD",
                         speed: int = 1800, accel: int = 25600):
        """Full initialization sequence per the 2HA075520 spec email.

        Sends: CN, MT (step motor), YA (1/2 step), KS (stepper smoothing),
        LC (low-current hold), AC/DC, SD (limit-switch deceleration, ADR 0013),
        SP, ST, MO, AG, then SH to enable the specified axes.
        Call once after connect().
        """
        from rbl.config import hardware_config as SC
        n = len(axes)

        def rep(v):
            return ",".join(str(v) for _ in range(n))

        self.cmd(f"CN {SC.CN_CONFIG}")
        self.cmd(f"MT {rep(SC.MOTOR_TYPE)}")
        self.cmd(f"YA {rep(SC.STEP_RESOLUTION)}")
        self.cmd(f"KS {rep(f'{SC.MOTOR_SMOOTHING:g}')}")
        self.cmd(f"LC {rep(SC.LOW_CURRENT_ON)}")
        self.cmd(f"AC {rep(accel)}")
        self.cmd(f"DC {rep(accel)}")
        self.cmd(f"SD {rep(SC.LIMIT_SWITCH_DECEL_COUNTS_PER_SEC2)}")
        self.cmd(f"SP {rep(speed)}")
        self.cmd("ST")
        self.cmd("MO")
        self.cmd(f"AG {rep(SC.AMP_GAIN)}")
        self.cmd(f"SH {axes}")

    # ---- Reads -----------------------------------------------------------

    def get_position(self, axis: str) -> int:
        """Current reference position of axis, in counts (MG _RPx)."""
        return int(round(float(self.cmd(f"MG _RP{axis}"))))

    def get_step_count(self, axis: str) -> int:
        """Step pulses actually sent to the motor (MG _TDx); trails _RPx while
        the smoothing filter is still sending pulses.
        """
        return int(round(float(self.cmd(f"MG _TD{axis}"))))

    def get_stop_code(self, axis: str) -> int:
        """Why the axis last stopped (MG _SCx). 10 = stopped after HM/FI."""
        return int(round(float(self.cmd(f"MG _SC{axis}"))))

    def get_home_velocity(self, axis: str) -> int:
        """HM second-stage homing velocity in counts/s (MG _HVx).

        HV is read, never written (ADR 0012 decision 10).
        """
        return int(round(float(self.cmd(f"MG _HV{axis}"))))

    def get_limit_decel(self, axis: str) -> int:
        """Limit-switch deceleration in counts/s^2 (MG _SDx).

        Sent by startup_sequence (ADR 0013).
        """
        return int(round(float(self.cmd(f"MG _SD{axis}"))))

    def is_moving(self, axis: str) -> bool:
        return float(self.cmd(f"MG _BG{axis}")) > 0.5

    def get_soft_limits(self, axis: str) -> dict:
        """Read burned soft limits FL (forward) and BL (back) from flash."""
        return {
            "forward_counts": int(round(float(self.cmd(f"MG _FL{axis}")))),
            "back_counts":    int(round(float(self.cmd(f"MG _BL{axis}")))),
        }

    def get_switch_states(self, axis: str) -> dict:
        """Hardware limit + home switch states (True = active/tripped).

        All three read LOW when tripped, which is the composition of two
        separate facts and is why it is not derivable from CN alone:

          - CN's m=1 makes the limit inputs "active high", where ACTIVE is
            defined electrically (>=1 mA flowing), not as "the slit reached its
            limit"; and
          - the switches are NORMALLY CLOSED, so current flows while the axis
            is CLEAR and reaching the limit breaks the circuit.

        Clear axis -> closed -> current -> reads 1. Tripped -> open -> no
        current -> reads 0. See LIMIT_SWITCH_TRIPPED_IS_LOW, which is where
        that conclusion is written down and argued.
        """
        from rbl.config import hardware_config as SC

        def tripped(operand: str, tripped_is_low: bool) -> bool:
            value = float(self.cmd(f"MG {operand}{axis}"))
            return value < 0.5 if tripped_is_low else value > 0.5

        return {
            "forward_switch": tripped("_LF", SC.LIMIT_SWITCH_TRIPPED_IS_LOW),
            "reverse_switch": tripped("_LR", SC.LIMIT_SWITCH_TRIPPED_IS_LOW),
            "home_switch":    tripped("_HM", SC.HOME_SWITCH_TRIPPED_IS_LOW),
        }

    def sample_home_sweep(self, axis: str) -> tuple[bool, int, bool]:
        """Read home switch, step count, and motion state in one controller query."""
        return parse_sweep_sample(self.cmd(f"MG _HM{axis}, _TD{axis}, _BG{axis}"))

    def is_motor_off(self, axis: str) -> bool:
        """Returns True if the axis is de-energised (MO state, _MO=1)."""
        return float(self.cmd(f"MG _MO{axis}")) > 0.5

    def model_info(self) -> str:
        return self.cmd("TH")

    # ---- Multi-axis argument builder --------------------------------------

    @staticmethod
    def axis_vector(axes: str, value) -> str:
        """Galil's positional argument list over ABCD, for a command sent to
        several axes at once.

        Galil addresses axes by POSITION in the argument list, not by name, so
        a value for C is the third slot and the slots before it must exist even
        when empty: `SP ,,225` is C only. Building that here — once, from an
        axis set — is what lets the multi-axis routine send one `SP` for four
        axes instead of four, without any caller doing comma arithmetic.

            axis_vector("ABCD", 225) -> "225,225,225,225"
            axis_vector("AC",   225) -> "225,,225"
        """
        slots = [str(value) if a in axes else "" for a in "ABCD"]
        return ",".join(slots).rstrip(",")

    # ---- Motion ----------------------------------------------------------

    def move_absolute(self, axis: str, position_counts: int):
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"PA {prefix}{position_counts}")
        self.cmd(f"BG {axis}")

    def move_absolute_at(self, axis: str, position_counts: int,
                         speed_counts_per_sec: int):
        """Absolute move at an explicit speed: SP, then PA, then BG.

        The Galil keeps one speed per axis, shared with jog and HM's first
        stage, so a move that does not send its own inherits whatever the
        last jog or home left behind."""
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"SP {prefix}{speed_counts_per_sec}")
        self.cmd(f"PA {prefix}{position_counts}")
        self.cmd(f"BG {axis}")

    def move_relative(self, axis: str, delta_counts: int):
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"PR {prefix}{delta_counts}")
        self.cmd(f"BG {axis}")

    def jog_start(self, axis: str, signed_speed: int):
        """Begin continuous jog at signed counts/sec. Stop with .stop(axis)."""
        # Galil positional syntax: A→"JG 500", B→"JG ,500", C→"JG ,,500", D→"JG ,,,500"
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"JG {prefix}{signed_speed}")
        self.cmd(f"BG {axis}")

    def stop(self, axis: str):
        """Decelerated stop on one axis."""
        self.cmd(f"ST {axis}")

    def abort(self):
        """Emergency stop — all axes, immediate. Never raises."""
        try:
            self.cmd("AB")
        except Exception:
            pass

    def enable(self, axes: str = "ABCD"):
        """SH — energise specified axes (e.g. 'A', 'AB', 'ABCD')."""
        self.cmd(f"SH {axes}")

    def disable(self, axes: str = "ABCD"):
        """MO — de-energise specified axes."""
        self.cmd(f"MO {axes}")

    def define_zero(self, axis: str):
        """DP — define current position as zero."""
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"DP {prefix}0")

    def define_encoder_zero(self, axis: str) -> None:
        """DE — define encoder position as zero (sent alongside DP 0 per ADR 0010)."""
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"DE {prefix}0")

    def home(self, axis: str) -> None:
        """HM + BG — start the Galil's built-in home sequence on one axis.

        Does not set speed; callers call set_speed() first (ADR 0010).
        """
        self.cmd(f"HM {axis}")
        self.cmd(f"BG {axis}")

    def set_speed(self, axis: str, speed_counts_per_sec: int):
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"SP {prefix}{speed_counts_per_sec}")

    def set_accel(self, axis: str, accel_counts_per_sec2: int):
        prefix = "," * "ABCD".index(axis)
        self.cmd(f"AC {prefix}{accel_counts_per_sec2}")
        self.cmd(f"DC {prefix}{accel_counts_per_sec2}")

    # ---- Multi-axis motion -------------------------------------------------

    def jog_start_multi(self, axes: str, signed_speed: int):
        """Begin a jog on every axis in `axes` at one signed speed."""
        self.cmd(f"JG {self.axis_vector(axes, signed_speed)}")
        self.cmd(f"BG {axes}")

    def move_relative_multi(self, axes: str, delta_counts: int):
        self.cmd(f"PR {self.axis_vector(axes, delta_counts)}")
        self.cmd(f"BG {axes}")

    def define_zero_multi(self, axes: str):
        self.cmd(f"DP {self.axis_vector(axes, 0)}")

    def set_speed_multi(self, axes: str, speed_counts_per_sec: int):
        self.cmd(f"SP {self.axis_vector(axes, speed_counts_per_sec)}")


# --- Self-test (no hardware) -------------------------------------------------

if __name__ == "__main__":
    e = GalilError("PA A=99999", "22 Soft limit hit", code=22)
    assert e.code == 22
    assert "Soft limit hit" in e.msg
    assert str(e).startswith("PA A=99999")

    g = GalilController()
    assert not g.connected
    g.disconnect()
    assert not g.connected

    try:
        g.cmd("TH")
        raise AssertionError("Should have raised ConnectionError")
    except ConnectionError:
        pass

    print("[OK] galil_driver self-test passed")
