"""
Exhaustive tests for the Galil DMC-4103 ASCII protocol and command builders.

A FakeGalilSocket stands in for the real TCP socket: it records every byte
sent and replays scripted responses, so we can assert both the *exact command
strings* the driver emits and that the ':'/'?'/TC1 protocol is parsed
correctly — all without any hardware.
"""
import re
import socket
import threading
import time
from collections import deque
from pathlib import Path

import pytest

from rbl.config import hardware_config as SC
from rbl.hardware.galil_driver import GalilController, GalilError

# ── Fake socket ──────────────────────────────────────────────────────────────

class FakeGalilSocket:
    """Scriptable stand-in for a Galil TCP socket.

    responses: maps a command (no trailing '\\r') to either
        - a string  -> success; recv returns "<string>:"
        - ('?', tc1_text) -> error; recv returns "?", then TC1 returns tc1_text
    Unmapped commands succeed with "0:".
    """

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.sent = []                 # every command string sent (stripped of \r)
        self._recv_queue = deque()
        self._pending_tc1 = "0 Unknown error"
        self.closed = False
        self.timeout = None

    def settimeout(self, t):
        self.timeout = t

    def sendall(self, data):
        text = data.decode("ascii")
        cmd = text.rstrip("\r")
        self.sent.append(cmd)
        if cmd == "TC1":
            self._recv_queue.append((self._pending_tc1 + ":").encode("ascii"))
            return
        spec = self.responses.get(cmd, "0")
        if isinstance(spec, tuple) and spec and spec[0] == "?":
            self._pending_tc1 = spec[1]
            self._recv_queue.append(b"?")
        else:
            self._recv_queue.append((str(spec) + ":").encode("ascii"))

    def recv(self, bufsize):
        if self._recv_queue:
            return self._recv_queue.popleft()
        return b""    # connection closed

    def close(self):
        self.closed = True


def make_galil(responses=None):
    g = GalilController()
    g.sock = FakeGalilSocket(responses)
    g.ip = "127.0.0.1"
    return g


# ── Core cmd() protocol ──────────────────────────────────────────────────────

class TestCmdProtocol:
    def test_success_returns_stripped_text(self):
        g = make_galil({"TH": "DMC4103 rev 1.2"})
        assert g.cmd("TH") == "DMC4103 rev 1.2"

    def test_success_appends_carriage_return(self):
        g = make_galil()
        g.cmd("MO")
        assert g.sock.sent[0] == "MO"   # FakeSocket strips the \r it received

    def test_empty_success_response(self):
        g = make_galil({"ST": ""})
        assert g.cmd("ST") == ""

    def test_error_raises_galil_error_with_code(self):
        g = make_galil({"PA 99999": ("?", "22 Begin not possible/soft limit")})
        with pytest.raises(GalilError) as exc:
            g.cmd("PA 99999")
        assert exc.value.code == 22
        assert "soft limit" in exc.value.msg.lower()

    def test_error_sends_tc1(self):
        g = make_galil({"BG A": ("?", "7 Command not valid while running")})
        with pytest.raises(GalilError):
            g.cmd("BG A")
        assert "TC1" in g.sock.sent

    def test_error_without_numeric_code_has_none_code(self):
        g = make_galil({"XQ": ("?", "weird non-numeric reason")})
        with pytest.raises(GalilError) as exc:
            g.cmd("XQ")
        assert exc.value.code is None

    def test_closed_connection_raises_connection_error(self):
        g = make_galil()
        # Drain so recv returns b"" -> closed
        g.sock._recv_queue.clear()

        class ClosedSock(FakeGalilSocket):
            def recv(self, bufsize):
                return b""

        g.sock = ClosedSock()
        with pytest.raises(ConnectionError):
            g.cmd("TH")

    def test_timeout_raises_connection_error(self):
        g = make_galil()

        class TimeoutSock(FakeGalilSocket):
            def recv(self, bufsize):
                raise socket.timeout("timed out")

        g.sock = TimeoutSock()
        with pytest.raises(ConnectionError):
            g.cmd("TH")

    def test_cmd_when_not_connected_raises(self):
        g = GalilController()
        with pytest.raises(ConnectionError):
            g.cmd("TH")


# ── Reads ────────────────────────────────────────────────────────────────────

class TestReads:
    def test_get_position_parses_negative_float(self):
        g = make_galil({"MG _RPA": "-4096.0000"})
        assert g.get_position("A") == -4096

    def test_get_position_rounds(self):
        g = make_galil({"MG _RPB": "100.7"})
        assert g.get_position("B") == 101

    def test_get_stop_code_reads_mg_sc(self):
        g = make_galil({"MG _SCB": "10.0000"})
        assert g.get_stop_code("B") == 10
        assert "MG _SCB" in g.sock.sent

    def test_get_home_velocity_queries_hv(self):
        g = make_galil({"MG _HVB": "256.0000"})
        assert g.get_home_velocity("B") == 256
        assert g.sock.sent == ["MG _HVB"]

    def test_get_limit_decel_queries_sd(self):
        g = make_galil({"MG _SDB": "256000.0000"})
        assert g.get_limit_decel("B") == 256000
        assert g.sock.sent == ["MG _SDB"]

    def test_get_step_count_reads_mg_td(self):
        g = make_galil({"MG _TDC": "-125.0000"})
        assert g.get_step_count("C") == -125
        assert "MG _TDC" in g.sock.sent

    def test_is_moving_true(self):
        g = make_galil({"MG _BGA": "1.0000"})
        assert g.is_moving("A") is True

    def test_is_moving_false(self):
        g = make_galil({"MG _BGA": "0.0000"})
        assert g.is_moving("A") is False

    def test_is_motor_off_true(self):
        g = make_galil({"MG _MOA": "1.0000"})
        assert g.is_motor_off("A") is True

    def test_is_motor_off_false(self):
        g = make_galil({"MG _MOC": "0.0000"})
        assert g.is_motor_off("C") is False

    def test_soft_limits(self):
        g = make_galil({"MG _FLA": "500000.0", "MG _BLA": "-500000.0"})
        lim = g.get_soft_limits("A")
        assert lim["forward_counts"] == 500000
        assert lim["back_counts"] == -500000

    def test_a_tripped_switch_reads_low(self):
        """Not derivable from CN's m=1 on its own, and that is the trap: the
        _LF/_LR reference defines "active" ELECTRICALLY (>=1 mA flowing), and
        these switches are NORMALLY CLOSED, so current flows while the axis is
        CLEAR. Clear reads 1; tripped breaks the circuit and reads 0.

        The home switch is the same, and that one is measured rather than
        argued: MG _HMC reads 0 with C on its home switch, MG _HMB reads 1
        with B off it.
        """
        assert SC.LIMIT_SWITCH_TRIPPED_IS_LOW is True
        assert SC.HOME_SWITCH_TRIPPED_IS_LOW is True
        g = make_galil({"MG _LFA": "0", "MG _LRA": "1", "MG _HMA": "0"})
        sw = g.get_switch_states("A")
        assert sw["forward_switch"] is True    # 0 -> no current -> tripped
        assert sw["reverse_switch"] is False   # 1 -> current -> clear
        assert sw["home_switch"] is True

    def test_a_clear_axis_reads_clear_on_every_switch(self):
        """The observation that caught reading this backwards: with the slits
        clear the bench shows "Idle", never "FWD LIMIT active"."""
        g = make_galil({"MG _LFA": "1", "MG _LRA": "1", "MG _HMA": "1"})
        assert g.get_switch_states("A") == {"forward_switch": False,
                                            "reverse_switch": False,
                                            "home_switch": False}

    def test_the_polarity_is_configurable_not_hard_coded(self, monkeypatch):
        """Wiring is a property of the machine, so re-wiring to normally-open
        switches must be a constant to change, not a driver edit."""
        monkeypatch.setattr(SC, "LIMIT_SWITCH_TRIPPED_IS_LOW", False)
        g = make_galil({"MG _LFA": "1", "MG _LRA": "0", "MG _HMA": "1"})
        sw = g.get_switch_states("A")
        assert sw["forward_switch"] is True
        assert sw["reverse_switch"] is False

    def test_parse_sweep_sample_reads_switch_steps_and_motion(self, monkeypatch):
        from rbl.hardware.galil_driver import parse_sweep_sample

        assert SC.HOME_SWITCH_TRIPPED_IS_LOW is True
        assert parse_sweep_sample(" 0.0000 -1185.0000 1.0000") == (True, -1185, True)
        assert parse_sweep_sample(" 1.0000 6.0000 0.0000") == (False, 6, False)

        monkeypatch.setattr(SC, "HOME_SWITCH_TRIPPED_IS_LOW", False)
        assert parse_sweep_sample(" 1.0000 -1185.0000 1.0000") == (True, -1185, True)
        assert parse_sweep_sample(" 0.0000 6.0000 0.0000") == (False, 6, False)
        monkeypatch.setattr(SC, "HOME_SWITCH_TRIPPED_IS_LOW", True)

        with pytest.raises(ValueError, match="0.0000 -1185.0000"):
            parse_sweep_sample("0.0000 -1185.0000")

        g = make_galil({"MG _HMC, _TDC, _BGC": " 0.0000 -1185.0000 1.0000"})
        assert g.sample_home_sweep("C") == (True, -1185, True)
        assert g.sock.sent == ["MG _HMC, _TDC, _BGC"]



# ── Motion command builders (exact wire format) ──────────────────────────────

class TestMotionCommands:
    @pytest.mark.parametrize("axis,prefix", [("A", ""), ("B", ","),
                                             ("C", ",,"), ("D", ",,,")])
    def test_move_absolute_prefix_and_begin(self, axis, prefix):
        g = make_galil()
        g.move_absolute(axis, 1234)
        assert g.sock.sent == [f"PA {prefix}1234", f"BG {axis}"]

    @pytest.mark.parametrize("axis,prefix", [("A", ""), ("B", ","),
                                             ("C", ",,"), ("D", ",,,")])
    def test_move_relative_prefix_and_begin(self, axis, prefix):
        g = make_galil()
        g.move_relative(axis, -500)
        assert g.sock.sent == [f"PR {prefix}-500", f"BG {axis}"]

    def test_jog_start_positive(self):
        g = make_galil()
        g.jog_start("A", 500)
        assert g.sock.sent == ["JG 500", "BG A"]

    def test_jog_start_negative_on_axis_c(self):
        g = make_galil()
        g.jog_start("C", -250)
        assert g.sock.sent == ["JG ,,-250", "BG C"]

    def test_stop_single_axis(self):
        g = make_galil()
        g.stop("B")
        assert g.sock.sent == ["ST B"]

    def test_define_zero(self):
        g = make_galil()
        g.define_zero("D")
        assert g.sock.sent == ["DP ,,,0"]

    def test_home_sends_hm_then_bg(self):
        g = make_galil()
        g.home("C")
        assert g.sock.sent == ["HM C", "BG C"]
        assert not any(c.startswith("SP") for c in g.sock.sent)

    def test_define_encoder_zero_sends_de_with_the_axis_prefix(self):
        g = make_galil()
        g.define_encoder_zero("C")
        g.define_encoder_zero("A")
        assert g.sock.sent == ["DE ,,0", "DE 0"]

    def test_hm_homing_constants_match_adr_0010(self):
        assert SC.HOMING_SPEED_COUNTS_PER_SEC == 900
        assert SC.PRE_HOME_MOVE_COUNTS == 2000
        assert not hasattr(SC, "HOME_STOP_AGREEMENT_COUNTS")
        assert SC.HOME_ACCEPTED_STOP_CODES == (3, 10)

    def test_enable_disable(self):
        g = make_galil()
        g.enable("AB")
        g.disable("CD")
        assert g.sock.sent == ["SH AB", "MO CD"]

    def test_set_speed(self):
        g = make_galil()
        g.set_speed("B", 1800)
        assert g.sock.sent == ["SP ,1800"]

    def test_set_accel_sets_both_ac_and_dc(self):
        g = make_galil()
        g.set_accel("A", 25600)
        assert g.sock.sent == ["AC 25600", "DC 25600"]


class TestAbort:
    def test_abort_sends_ab(self):
        g = make_galil()
        g.abort()
        assert g.sock.sent == ["AB"]

    def test_abort_never_raises_even_on_error(self):
        g = make_galil({"AB": ("?", "1 some error")})
        # abort must swallow GalilError so the e-stop button can't itself fail
        g.abort()   # should not raise

    def test_abort_never_raises_when_disconnected(self):
        g = GalilController()
        g.abort()   # not connected -> still must not raise


# ── Startup sequence ─────────────────────────────────────────────────────────

class TestStartupSequence:
    def test_full_sequence_order_and_content(self):
        g = make_galil()
        g.startup_sequence(axes="ABCD", speed=1000, accel=25600)
        expected = [
            f"CN {SC.CN_CONFIG}",
            "MT -2.5,-2.5,-2.5,-2.5",
            "YA 2,2,2,2",
            "KS 2,2,2,2",
            "LC 1,1,1,1",
            "AC 25600,25600,25600,25600",
            "DC 25600,25600,25600,25600",
            "SD 256000,256000,256000,256000",
            "SP 1000,1000,1000,1000",
            "ST",
            "MO",
            "AG 3,3,3,3",
            "SH ABCD",
        ]
        assert g.sock.sent == expected

    def test_startup_sends_ks_after_ya(self):
        g = make_galil()
        g.startup_sequence(axes="AB", speed=900, accel=12800)
        assert "KS 2,2" in g.sock.sent
        ya_idx = g.sock.sent.index("YA 2,2")
        ks_idx = g.sock.sent.index("KS 2,2")
        lc_idx = g.sock.sent.index("LC 1,1")
        assert ya_idx < ks_idx < lc_idx

    def test_sequence_scales_to_two_axes(self):
        g = make_galil()
        g.startup_sequence(axes="AB", speed=900, accel=12800)
        # Per-axis replicated values must match the axis count
        mt = [c for c in g.sock.sent if c.startswith("MT")][0]
        assert mt == "MT -2.5,-2.5"
        sh = [c for c in g.sock.sent if c.startswith("SH")][0]
        assert sh == "SH AB"

    def test_sequence_aborts_on_error(self):
        # If MT fails, the error must propagate (caller handles disconnect).
        g = make_galil({"MT -2.5,-2.5,-2.5,-2.5": ("?", "1 bad MT")})
        with pytest.raises(GalilError):
            g.startup_sequence(axes="ABCD")


# ── Lifecycle ────────────────────────────────────────────────────────────────

class TestLifecycle:
    def test_disconnect_closes_socket(self):
        g = make_galil()
        sock = g.sock
        g.disconnect()
        assert sock.closed is True
        assert g.sock is None
        assert not g.connected

    def test_disconnect_is_idempotent(self):
        g = make_galil()
        g.disconnect()
        g.disconnect()   # must not raise
        assert not g.connected

    def test_thread_safety_serializes_commands(self):
        """The controller lock must prevent two threads' send/recv from
        interleaving on the shared socket."""

        class SerializingSocket(FakeGalilSocket):
            def __init__(self):
                super().__init__()
                self.active = 0
                self.max_active = 0
                self._c = threading.Lock()

            def sendall(self, data):
                with self._c:
                    self.active += 1
                    self.max_active = max(self.max_active, self.active)
                time.sleep(0.003)
                super().sendall(data)

            def recv(self, bufsize):
                time.sleep(0.003)
                out = super().recv(bufsize)
                with self._c:
                    self.active -= 1
                return out

        g = GalilController()
        g.sock = SerializingSocket()
        g.ip = "x"

        def worker():
            for _ in range(10):
                g.cmd("MG _RPA")

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert g.sock.max_active == 1, "commands interleaved — lock failed"


# ── Multi-axis (vector) command builders ─────────────────────────────────────

class TestAxisVector:
    """Galil addresses axes by POSITION in the argument list, so a value for C
    is the third slot and the slots before it must exist even when empty."""

    def test_all_four_axes(self):
        assert GalilController.axis_vector("ABCD", 225) == "225,225,225,225"

    def test_a_subset_keeps_its_positions(self):
        assert GalilController.axis_vector("AC", 225) == "225,,225"
        assert GalilController.axis_vector("B", 225) == ",225"
        assert GalilController.axis_vector("D", 225) == ",,,225"

    def test_negative_values(self):
        assert GalilController.axis_vector("ABCD", -500) == "-500,-500,-500,-500"


class TestMultiAxisMotion:
    def test_jog_start_multi(self):
        g = make_galil()
        g.jog_start_multi("ABCD", -500)
        assert g.sock.sent == ["JG -500,-500,-500,-500", "BG ABCD"]

    def test_move_relative_multi(self):
        g = make_galil()
        g.move_relative_multi("ABCD", 1000)
        assert g.sock.sent == ["PR 1000,1000,1000,1000", "BG ABCD"]

    def test_define_zero_multi(self):
        g = make_galil()
        g.define_zero_multi("ABCD")
        assert g.sock.sent == ["DP 0,0,0,0"]

    def test_speed_restores_are_vectors_too(self):
        g = make_galil()
        g.set_speed_multi("ABCD", 1000)
        assert g.sock.sent == ["SP 1000,1000,1000,1000"]

    def test_stop_takes_an_axis_mask(self):
        """One ST for several axes — how the multi-axis seek stops whatever is
        still moving when it is cancelled."""
        g = make_galil()
        g.stop("ABCD")
        assert g.sock.sent == ["ST ABCD"]


def test_move_absolute_at_sends_sp_then_pa_then_bg():
    g = make_galil()
    g.move_absolute_at("C", 3653, 750)
    assert g.sock.sent == ["SP ,,750", "PA ,,3653", "BG C"]


def test_no_source_file_writes_hv():
    """Guard (ADR 0012 decision 10): no Galil source file writes HV.

    Selects every .py file under src/rbl/ mentioning GalilController or
    galil_driver so new Galil code is covered automatically while high-voltage
    strings in unrelated tabs are excluded.
    """
    hv_write_re = re.compile(r"""["']HV[\s,{]""")
    assert hv_write_re.search('"HV ,,,256"')

    repo_root = Path(__file__).resolve().parents[1]
    src_rbl = repo_root / "src" / "rbl"

    selected: list[tuple[Path, str]] = []
    for path in sorted(src_rbl.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "GalilController" in text or "galil_driver" in text:
            selected.append((path, text))

    selected_names = {path.name for path, _ in selected}
    assert {"galil_driver.py", "galil_workers.py", "motor_tab.py"} <= selected_names

    violations: list[str] = []
    for path, text in selected:
        rel = path.relative_to(repo_root).as_posix()
        for lineno, line in enumerate(text.splitlines(keepends=True), start=1):
            if hv_write_re.search(line):
                violations.append(f"{rel}:{lineno}: {line.strip()}")

    assert violations == [], (
        "Galil source file(s) must never build a command that writes HV "
        "(ADR 0012 decision 10):\n" + "\n".join(violations)
    )
