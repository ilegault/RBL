"""
capture_client.py
The application's one owner of the Capture Process (ZWO camera child).

WHY THIS EXISTS
---------------
ADR 0008: the ZWO camera is driven by a separate process so that USB frame
ingestion, preview stretching and disk writes can never stall the GUI or the
steerer motors. Something in the GUI process must still start that child, speak
the line protocol to it, and turn its output into Qt signals. That is this
class, and nothing else may own the child (invariant 1: one instrument, one
owner).

* The GUI never touches a full frame. The child sends a downscaled JPEG
  preview; this class decodes it into a ``QImage`` and nothing larger crosses
  the pipe.
* The pipe is the contract. Every line is validated by
  ``rbl.hardware.capture_protocol`` in both directions; a first line that is
  not a compatible ``hello`` makes us send ``shutdown`` and never open the
  camera.
* A heartbeat ``QTimer`` runs while the child does. If the application dies the
  heartbeat stops and the child shuts itself down.
* If the child sends no ``hello`` within ``hello_timeout_s`` (10 s by default),
  the hello timer expires, logs an error, and kills the child.
* If the child does not reply to ``open`` within ``open_reply_timeout_s`` (15 s
  by default), the open-reply timer warns and emits ``open_timed_out``, but does
  not kill the child or fail: per ADR 0008, after ``hello`` only the child's own
  events or exit end things, and a late open reply is still accepted.
* Refusals (``error`` replies) are reported on ``error`` and ``reply`` but never
  end anything by themselves; only the child's events or its exit do.
* Every error is logged to ``rbl.log`` through ``_fail`` before being emitted on
  ``error``, so nothing reported by CaptureClient is lost.
* A pre-hello ``fatal`` line from the child is passed through verbatim via
  ``_fail``, with no shutdown message and the coming exit marked expected.
* An empty camera list in ``hello`` ends the attempt immediately with
  "No ZWO camera detected on USB" and shuts down the child.
* ``capture_command_line`` and ``capture_child_env`` are pure so the frozen and
  source layouts are testable on one machine. CI never pip-installs ``rbl``
  (it runs from ``src`` via ``pytest.ini``), so when not frozen the child is
  given the ``rbl`` package's parent on ``PYTHONPATH``; in development this also
  makes the child independent of the working directory.
* The ``beamline`` command carries the cup position label so every frame log
  row says whether the beam could have reached the camera (ADR 0003). It is
  sent only when the label changes, and once right after each ``open``.
* Only the Open sequence is narrated at INFO (DLL resolution, child start and
  PID, hello, sent open, open reply ok/error, child exit) so reading ``rbl.log``
  after a failed Open shows exactly how far it got. Heartbeat, status and
  preview traffic is never logged per message (D1) to avoid flooding the log
  at ~30 fps.
* Child stderr is buffered and drained line by line, parsed by
  ``child_log_level`` to preserve the child's own log level (falling back to
  WARNING for tracebacks and loader messages), and logged prefixed with
  ``[capture pid <pid>]`` (D10).
"""
from __future__ import annotations

import base64
import binascii
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Optional

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtGui import QImage

import rbl
from rbl.config import paths
from rbl.config.capture_config import (
    CAPTURE_HEARTBEAT_INTERVAL_S,
    CAPTURE_HELLO_TIMEOUT_S,
    CAPTURE_OPEN_REPLY_TIMEOUT_S,
    CAPTURE_SHUTDOWN_WAIT_S,
    PREVIEW_WB_DEFAULT,
)
from rbl.hardware import capture_protocol as proto
from rbl.hardware.capture_protocol import cup_position_label
from rbl.snapshots import CupActuationState

_log = logging.getLogger("rbl.capture")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ALUMINA_UNKNOWN = ""

_CHILD_LOG_RE = re.compile(
    r"^\S+\s+\S+\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+\["
)
_LEVEL_MAP = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def drain_lines(buf: bytearray) -> list[bytes]:
    """Remove and return every complete \\n-terminated line from buf as bytes."""
    lines: list[bytes] = []
    while b"\n" in buf:
        pos = buf.index(b"\n")
        line = bytes(buf[: pos + 1])
        del buf[: pos + 1]
        lines.append(line)
    return lines


def child_log_level(line: str) -> int:
    """The logging level of a child stderr line matching its format, or WARNING."""
    m = _CHILD_LOG_RE.match(line)
    if m is not None:
        return _LEVEL_MAP.get(m.group(1), logging.WARNING)
    return logging.WARNING


def capture_command_line(frozen: bool, executable: str, args: list[str]) -> list[str]:
    """The child's argv. Frozen, the exe itself; otherwise ``python -m rbl.main``."""
    if frozen:
        return [executable, "--capture-process", *args]
    return [executable, "-m", "rbl.main", "--capture-process", *args]


def capture_child_env(
    frozen: bool, rbl_parent: str, env: Mapping[str, str]
) -> dict[str, str]:
    """A copy of ``env``; unless frozen, ``rbl_parent`` leads ``PYTHONPATH``."""
    out = dict(env)
    if not frozen:
        existing = out.get("PYTHONPATH")
        out["PYTHONPATH"] = (
            rbl_parent + os.pathsep + existing if existing else rbl_parent
        )
    return out


class CaptureClient(QObject):
    hello = Signal(dict)
    opened = Signal(dict)
    closed = Signal()
    status = Signal(dict)
    preview = Signal(QImage, dict)
    event = Signal(str, str)  # type: ignore[assignment]  # name fixed by spec D9; shadows QObject.event
    error = Signal(str)
    exited = Signal(int)
    reply = Signal(int, dict)
    open_timed_out = Signal()

    def __init__(
        self,
        parent: Optional[QObject] = None,
        *,
        hello_timeout_s: float | None = None,
        open_reply_timeout_s: float = CAPTURE_OPEN_REPLY_TIMEOUT_S,
    ) -> None:
        super().__init__(parent)
        self._hello_timeout_s = float(
            CAPTURE_HELLO_TIMEOUT_S if hello_timeout_s is None else hello_timeout_s
        )
        self._open_reply_timeout_s = float(open_reply_timeout_s)
        self._pending_open_id: Optional[int] = None
        self._proc: Optional[QProcess] = None
        self._buf = bytearray()
        self._stderr_buf = bytearray()
        self._child_pid: int = 0
        self._next_id = 1
        self._open = False
        self._got_hello = False
        self._shutting_down = False
        self._pending: dict[int, str] = {}
        self._last_label: Optional[str] = None
        self._cup_label = "UNKNOWN"
        self._heartbeat = QTimer(self)
        self._heartbeat.setInterval(int(CAPTURE_HEARTBEAT_INTERVAL_S * 1000))
        self._heartbeat.timeout.connect(self._send_heartbeat)

        self._hello_timer = QTimer(self)
        self._hello_timer.setSingleShot(True)
        self._hello_timer.setInterval(int(self._hello_timeout_s * 1000))
        self._hello_timer.timeout.connect(self._on_hello_timeout)

        self._open_reply_timer = QTimer(self)
        self._open_reply_timer.setSingleShot(True)
        self._open_reply_timer.setInterval(int(self._open_reply_timeout_s * 1000))
        self._open_reply_timer.timeout.connect(self._on_open_reply_timeout)

    @property
    def hello_timeout_s(self) -> float:
        return self._hello_timeout_s

    @property
    def open_reply_timeout_s(self) -> float:
        return self._open_reply_timeout_s

    # ----------------------------------------------------------- lifecycle
    def start(
        self,
        camera: str = "zwo",
        heartbeat_timeout_s: float | None = None,
        extra_args: list[str] | None = None,
    ) -> None:
        if self.is_running():
            return
        args = ["--camera", camera]
        if camera == "zwo":
            frozen = bool(getattr(sys, "frozen", False))
            dll = paths.zwo_sdk_dll_path(
                frozen, _bundle_dir(), _REPO_ROOT, os.environ
            )
            _log.info(
                "ZWO SDK DLL: %s (from RBL_ZWO_SDK_DLL: %s, exists: %s)",
                dll,
                bool(os.environ.get("RBL_ZWO_SDK_DLL")),
                dll.is_file(),
            )
            if not dll.is_file():
                self._fail(
                    f"ZWO SDK library not found: {dll}. "
                    "Copy ASICamera2.dll there or set RBL_ZWO_SDK_DLL."
                )
                return
            args += ["--sdk-dll", str(dll)]
        if heartbeat_timeout_s is not None:
            args += ["--heartbeat-timeout-s", str(heartbeat_timeout_s)]
        if extra_args:
            args += list(extra_args)
        frozen = bool(getattr(sys, "frozen", False))
        argv = capture_command_line(frozen, sys.executable, args)
        rbl_parent = str(Path(rbl.__file__).resolve().parent.parent)
        env = capture_child_env(frozen, rbl_parent, os.environ)
        qenv = QProcessEnvironment()
        for key, value in env.items():
            qenv.insert(key, value)

        self._buf.clear()
        self._stderr_buf.clear()
        self._child_pid = 0
        self._open = False
        self._got_hello = False
        self._shutting_down = False
        self._pending.clear()
        self._pending_open_id = None
        self._last_label = None
        self._cup_label = "UNKNOWN"
        self._hello_timer.stop()
        self._open_reply_timer.stop()
        proc = QProcess(self)
        proc.setProcessEnvironment(qenv)
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_process_error)
        proc.started.connect(self._on_started)
        self._proc = proc
        _log.info("Starting Capture Process: %s", argv)
        proc.start(argv[0], argv[1:])
        self._heartbeat.start()
        self._hello_timer.start()

    def _on_started(self) -> None:
        if self._proc is not None:
            pid = self._proc.processId()
            self._child_pid = pid
            _log.info("Capture Process started, pid %d", pid)
            if self._hello_timer.isActive():
                self._hello_timer.start()

    def is_running(self) -> bool:
        return (
            self._proc is not None
            and self._proc.state() != QProcess.ProcessState.NotRunning
        )

    def is_ready(self) -> bool:
        """True when the child process is running and its initial hello message has arrived."""
        return self.is_running() and self._got_hello

    def is_open(self) -> bool:
        return self._open and self.is_running()

    def shutdown(self) -> None:
        self._hello_timer.stop()
        self._open_reply_timer.stop()
        self._heartbeat.stop()
        proc = self._proc
        if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
            return
        self._shutting_down = True
        self._write(proto.ShutdownCmd())
        if not proc.waitForFinished(int(CAPTURE_SHUTDOWN_WAIT_S * 1000)):
            proc.kill()
            proc.waitForFinished(2000)

    # ------------------------------------------------------------ commands
    def open(self, camera_index: int = 0) -> int:
        cmd_id = self._command(proto.OpenCmd(camera_index))
        if cmd_id >= 0:
            self._pending_open_id = cmd_id
            self._open_reply_timer.start()
            _log.info("Sent open (id %d, camera index %d)", cmd_id, camera_index)
        return cmd_id

    def close(self) -> int:
        return self._command(proto.CloseCmd())

    def apply(self, **settings: Any) -> int:
        return self._command(proto.SetCmd(**settings))

    def set_preview(
        self,
        mode: str,
        brightness: float,
        wb_r: float = PREVIEW_WB_DEFAULT,
        wb_b: float = PREVIEW_WB_DEFAULT,
    ) -> int:
        return self._command(proto.PreviewCmd(mode, brightness, wb_r, wb_b))

    def auto_exposure(self) -> int:
        return self._command(proto.AutoExposureCmd())

    def auto_white_balance(self) -> int:
        return self._command(proto.AutoWhiteBalanceCmd())

    def start_recording(
        self,
        folder: str,
        session_t0_utc: str,
        first_segment_index: int = 0,
        first_frame_index: int = 0,
    ) -> int:
        return self._command(
            proto.StartRecordingCmd(
                folder, session_t0_utc, first_segment_index, first_frame_index
            )
        )

    def stop_recording(self) -> int:
        return self._command(proto.StopRecordingCmd())

    def photo(self, folder: str, burst: int = 1) -> int:
        return self._command(proto.PhotoCmd(folder, burst))

    def take_darks(self, folder: str, frames: int) -> int:
        return self._command(proto.TakeDarksCmd(folder, frames))

    def on_cup_actuation_state(self, state: CupActuationState) -> Optional[int]:
        """Send ``beamline`` only when the cup label changed; the id if sent."""
        label = cup_position_label(state.connected, state.stale, state.confirmed)
        self._cup_label = label
        if label == self._last_label or not self.is_open():
            return None
        return self._send_beamline()

    def _send_beamline(self) -> int:
        self._last_label = self._cup_label
        return self._command(proto.BeamlineCmd(self._cup_label, _ALUMINA_UNKNOWN))

    # ------------------------------------------------------------- plumbing
    def _fail(self, text: str) -> None:
        _log.error("%s", text)
        self.error.emit(text)

    def _command(self, cmd: Any) -> int:
        if not self.is_running():
            self._fail("Capture Process is not running")
            return -1
        return self._write(cmd)

    def _write(self, cmd: Any) -> int:
        assert self._proc is not None
        cmd_id = self._next_id
        self._next_id += 1
        msg = cmd.to_message(cmd_id)
        try:
            data = proto.encode(msg)
        except proto.ProtocolError as exc:
            self._fail(str(exc))
            return -1
        self._pending[cmd_id] = msg["type"]
        self._proc.write(data)
        return cmd_id

    def _send_heartbeat(self) -> None:
        if self.is_running() and not self._shutting_down:
            self._write(proto.HeartbeatCmd())

    def _log_stderr_line(self, raw_line: bytes) -> None:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line:
            _log.log(
                child_log_level(line),
                "[capture pid %d] %s",
                self._child_pid,
                line,
            )

    def _on_stderr(self) -> None:
        if self._proc is not None:
            self._stderr_buf.extend(
                bytes(self._proc.readAllStandardError().data())
            )
        for raw in drain_lines(self._stderr_buf):
            self._log_stderr_line(raw)

    def _on_stdout(self) -> None:
        if self._proc is not None:
            self._buf.extend(bytes(self._proc.readAllStandardOutput().data()))
        for line in drain_lines(self._buf):
            if line.strip():
                self._handle_line(line)

    def _handle_line(self, line: bytes) -> None:
        try:
            msg = proto.decode(line)
            if not self._got_hello:
                if msg.get("type") == "fatal":
                    self._hello_timer.stop()
                    self._shutting_down = True
                    self._fail(msg["message"])
                    return
                proto.check_hello(msg)
        except proto.ProtocolError as exc:
            self._hello_timer.stop()
            if not self._got_hello and self.is_running():
                self._shutting_down = True
                self._write(proto.ShutdownCmd())
            self._fail(str(exc))
            return
        mtype = msg["type"]
        if mtype == "hello":
            self._hello_timer.stop()
            if "pid" in msg:
                self._child_pid = int(msg["pid"])
            _log.info(
                "Capture Process hello: protocol %d, cameras %r",
                msg["protocol"],
                msg["cameras"],
            )
            if msg.get("cameras") == []:
                self._got_hello = True
                self._shutting_down = True
                self._write(proto.ShutdownCmd())
                self._fail("No ZWO camera detected on USB")
                return
            self._got_hello = True
            self.hello.emit(msg)
        elif mtype in ("ok", "error"):
            self._handle_reply(msg)
        elif mtype == "status":
            self.status.emit(msg)
        elif mtype == "preview":
            self._handle_preview(msg)
        elif mtype == "event":
            if msg["event"] == "camera_lost":
                self._open = False
            self.event.emit(msg["event"], msg["detail"])
        elif mtype == "fatal":
            self._fail(msg["message"])

    def _handle_reply(self, msg: dict[str, Any]) -> None:
        reply_to = msg["reply_to"]
        if reply_to == self._pending_open_id:
            self._open_reply_timer.stop()
            self._pending_open_id = None
            if msg["type"] == "ok":
                _log.info(
                    "Open reply ok (id %d): %s %s",
                    reply_to,
                    msg["model"],
                    msg["serial"],
                )
            elif msg["type"] == "error":
                _log.info(
                    "Open reply error (id %d): %s: %s",
                    reply_to,
                    msg["code"],
                    msg["message"],
                )
        sent = self._pending.pop(reply_to, None)
        if msg["type"] == "error":
            self._fail(f"{msg['code']}: {msg['message']}")
            self.reply.emit(reply_to, msg)
            return
        self.reply.emit(reply_to, msg)
        if sent == "open":
            self._open = True
            self.opened.emit(msg)
            self._send_beamline()
        elif sent == "close":
            self._open = False
            self.closed.emit()

    def _handle_preview(self, msg: dict[str, Any]) -> None:
        fields = {k: v for k, v in msg.items() if k != "jpeg_b64"}
        try:
            data = base64.b64decode(msg["jpeg_b64"], validate=True)
        except (binascii.Error, ValueError) as exc:
            self._fail(str(exc))
            return
        image = QImage.fromData(data)
        if image.isNull():
            self._fail("preview JPEG could not be decoded")
            return
        self.preview.emit(image, fields)

    def _on_process_error(self, err: QProcess.ProcessError) -> None:
        self._hello_timer.stop()
        if err == QProcess.ProcessError.FailedToStart:
            self._heartbeat.stop()
            self._fail("Capture Process failed to start")

    def _on_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        if self._proc is not None:
            self._stderr_buf.extend(
                bytes(self._proc.readAllStandardError().data())
            )
        for raw in drain_lines(self._stderr_buf):
            self._log_stderr_line(raw)
        if self._stderr_buf:
            self._log_stderr_line(bytes(self._stderr_buf))
            self._stderr_buf.clear()

        self._hello_timer.stop()
        self._open_reply_timer.stop()
        self._heartbeat.stop()
        self._open = False
        _log.info(
            "Capture Process exited: code %d, status %s, expected %s",
            code,
            status.name,
            self._shutting_down,
        )
        self.exited.emit(code)
        if not self._shutting_down:
            self._fail(f"Capture Process exited unexpectedly ({code})")

    def _on_hello_timeout(self) -> None:
        self._shutting_down = True
        self._fail(
            f"Capture Process sent no hello within {self._hello_timeout_s:g} s"
        )
        if self._proc is not None:
            self._proc.kill()

    def _on_open_reply_timeout(self) -> None:
        open_id = self._pending_open_id
        if open_id is not None:
            _log.warning(
                "No reply to open (id %d) within %g s",
                open_id,
                self._open_reply_timeout_s,
            )
        self.open_timed_out.emit()


def _bundle_dir() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None
