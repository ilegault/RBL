"""
process.py
The Capture Process: standalone child process owning the ZWO camera.

WHY THIS EXISTS
---------------
ADR 0008 requires that the ZWO camera be driven by a separate process (launched as
RBL.exe with --capture-process) so that USB frame ingestion, preview stretching,
and disk writes never stall the GUI or steerer motor control.
This process contains no Qt dependencies and communicates with the parent GUI
process via UTF-8 JSON lines on stdin and stdout according to capture_protocol.

RECORDING (ticket 66)
---------------------
The acquisition thread stamps each frame (arrival UTC from this process's own
perf_counter anchor, running acquired index, settings generation) and only ever
``put_nowait``s it on a bounded queue: a full queue drops and counts the frame,
because a stalled disk must never stall the camera. A writer thread owns the disk
(``rbl.capture.recording``). Any ``set`` bumps the generation, keep 1 in N included,
and the writer opens a new segment on a new generation, so no segment mixes
settings. A keep-1-in-N-only change does not restart the camera stream.

HOW A RECORDING ENDS (ticket 67)
--------------------------------
Every ending closes the open segment (header FrameCount rewritten, trailer appended,
settings record rewritten with ``closed_reason``) and the frame log, then sends
``segment_closed`` and ``recording_stopped`` (the reason is the detail). Sends on the
ending paths ignore a broken pipe, because the application may be the thing that vanished.

* ``stop``: the application asked.
* ``size_limit``: the next frame would take the SER past ``--segment-max-bytes``; the
  segment rolls and the recording continues (done in ``RecordingRun.write``).
* ``low_disk``: ``start_recording`` is refused with ``low_disk`` below the threshold; while
  recording, once a second, free space below it stops the recording and sends ``low_disk``.
  The camera stays open, so Preview and status continue.
* ``camera_lost``: a ``CameraLost`` or ``CAPTURE_CAMERA_LOST_TIMEOUTS`` consecutive timeouts.
  The acquisition thread cannot close the camera itself (it would join itself), so it hands
  the reason to the main loop, which closes the segment, sends ``camera_lost`` and closes the
  camera. The process stays alive; commands needing the camera reply ``not_open``.
* ``heartbeat_lost`` and ``shutdown`` (including end of stdin): close the segment and the
  frame log, then close the camera and exit 0 (ADR 0008 decision 5).

A killed process loses at most the frames written since the last header refresh from the
SER's frame count, never the frames before it.

HEARTBEAT SILENCE (ticket 181)
------------------------------
Heartbeat silence is time the Capture Process spent listening without receiving any
command, so a gap between two main-loop passes counts at most
``CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S`` and the silence clock starts at the first
pass. When the Capture Process itself was paused (seen in CI on PR 245 when it ended
itself with heartbeats already waiting, and on the lab PC during a disk or USB stall),
counting the pause as silence would end a recording while the application is alive.
The 10 s heartbeat timeout of ADR 0008 decision 5 is unchanged.

PHOTOS AND DARK FRAMES (ticket 68)
----------------------------------
``photo`` and ``take_darks`` register a *still job*. The acquisition thread feeds each
new frame to the open jobs (regardless of keep 1 in N, without pausing the stream or
touching the recording) and only does cheap work: keep a reference, or add into a
float64 sum. Packing and writing the FITS files happens on a short-lived finisher
thread, which sends the reply, so the acquisition thread never waits on the disk.
A photo frame that is also written to the SER carries its file name to the frame log
through ``StampedFrame.photo``. A camera loss, close or camera-affecting ``set`` while
a job is open fails it with ``camera_error``, because its frames would not agree.

FAKE FAILURE SEAMS FOR OPEN (ticket 98)
----------------------------------------
To let client and recorder tests exercise the Open failure modes end-to-end against a
real child process without physical hardware attached, four CLI flags (accepted only
when ``--camera fake``) simulate the ways a real camera open can fail:
* ``--fake-cameras-empty``: hello sends an empty ``cameras: []`` list.
* ``--fake-fatal MESSAGE``: sends a fatal line immediately and exits 1.
* ``--fake-no-hello``: sends nothing; blocks until stdin EOF, then exits 0.
* ``--fake-open-delay-s SECONDS``: fake camera sleeps in open before sending ok reply.
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import queue
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from rbl.capture.camera import (
    CameraInfo,
    CameraSettings,
    CaptureCamera,
    FakeCamera,
    ZwoCamera,
    load_zwo_library,
)
from rbl.capture.recording import (
    CUP_POSITION_UNKNOWN,
    RecordingRun,
    StampedFrame,
    parse_iso_utc,
    utc_from_anchor,
)
from rbl.capture.stills import (
    dark_file_name,
    next_photo_number,
    photo_cards,
    write_new_file,
)
from rbl.config.capture_config import (
    CAPTURE_CAMERA_LOST_TIMEOUTS,
    CAPTURE_DISK_STOP_BYTES,
    CAPTURE_FRAME_TIMEOUT_MIN_MS,
    CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S,
    CAPTURE_HEARTBEAT_TIMEOUT_S,
    CAPTURE_KEEP_ONE_IN_N_DEFAULT,
    CAPTURE_PREVIEW_JPEG_QUALITY,
    CAPTURE_PREVIEW_MAX_FPS,
    CAPTURE_PREVIEW_MAX_WIDTH_PX,
    CAPTURE_PROTOCOL_VERSION,
    CAPTURE_SEGMENT_MAX_BYTES,
    CAPTURE_STATUS_INTERVAL_S,
    CAPTURE_WRITE_QUEUE_FRAMES,
    PREVIEW_BRIGHTNESS_DEFAULT,
    PREVIEW_MODE_DEFAULT,
    PREVIEW_WB_DEFAULT,
    ZWO_BIT_DEPTH_DEFAULT,
    ZWO_EXPOSURE_US_DEFAULT,
    ZWO_GAIN_DEFAULT,
)
from rbl.hardware import capture_protocol
from rbl.hardware.auto_adjust import grey_world_gains, suggest_exposure_us
from rbl.hardware.capture_protocol import (
    estimate_bytes_per_hour,
    snap_roi,
)
from rbl.hardware.fits_format import pack_fits
from rbl.hardware.preview_stretch import (
    debayer_for_display,
    downscale_for_display,
    stretch_preview,
)

_log = logging.getLogger("rbl.capture")


@dataclass
class _StillJob:
    """An open ``photo`` or ``take_darks`` request, fed by the acquisition thread."""

    kind: str  # "photo" | "dark"
    cmd_id: int
    folder: Path
    count: int
    number: int = 0  # photo: NNN of this burst
    names: list[str] = field(default_factory=list)  # photo: planned file names
    frames: list[tuple[np.ndarray, datetime, CameraSettings]] = field(default_factory=list)
    acc: np.ndarray | None = None  # dark: float64 running sum
    n: int = 0
    first_utc: datetime | None = None
    settings: CameraSettings | None = None


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct command-line argument parser matching spec D1."""
    parser = argparse.ArgumentParser(
        description="RBL Capture Process: isolated owner of the ZWO camera."
    )
    parser.add_argument(
        "--camera",
        choices=["zwo", "fake"],
        default="zwo",
        help="Which camera implementation to use (default: zwo)",
    )
    parser.add_argument(
        "--sdk-dll",
        type=str,
        default=None,
        help="Absolute path to ASICamera2.dll (required when --camera zwo)",
    )
    parser.add_argument(
        "--disk-stop-bytes",
        type=int,
        default=CAPTURE_DISK_STOP_BYTES,
        help="Free disk bytes threshold that halts recording",
    )
    parser.add_argument(
        "--heartbeat-timeout-s",
        type=float,
        default=CAPTURE_HEARTBEAT_TIMEOUT_S,
        help="Seconds without a heartbeat before automatic clean shutdown",
    )
    parser.add_argument(
        "--segment-max-bytes",
        type=int,
        default=CAPTURE_SEGMENT_MAX_BYTES,
        help="Roll to a new SER segment before a file would exceed this many bytes "
        "(exists so the roll can be tested without writing GiB)",
    )
    parser.add_argument(
        "--fake-fail-after",
        type=int,
        default=None,
        help="Fake camera only: raise CameraLost after N frames",
    )
    parser.add_argument(
        "--fake-cameras-empty",
        action="store_true",
        help="Fake camera only: hello carries an empty cameras list",
    )
    parser.add_argument(
        "--fake-fatal",
        type=str,
        default=None,
        metavar="MESSAGE",
        help="Fake camera only: send fatal line with MESSAGE and exit 1",
    )
    parser.add_argument(
        "--fake-no-hello",
        action="store_true",
        help="Fake camera only: send nothing and block until stdin closes, then exit 0",
    )
    parser.add_argument(
        "--fake-open-delay-s",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="Fake camera only: sleep SECONDS in open before sending reply",
    )
    parser.add_argument(
        "--fake-no-frames",
        action="store_true",
        help="Fake camera only: get_frame sleeps its timeout and returns None",
    )
    parser.add_argument(
        "--fake-red-scale",
        type=float,
        default=1.0,
        metavar="F",
        help="Fake camera only: multiply red Bayer sites of generated frames by F",
    )
    return parser


def counted_silence_s(gap_s: float) -> float:
    """Return the portion of a main-loop gap that counts as heartbeat silence."""
    return min(max(gap_s, 0.0), CAPTURE_HEARTBEAT_MAX_COUNTED_GAP_S)


class CaptureProcess:
    """Orchestrates camera acquisition, command dispatch, and notifications."""

    def __init__(
        self,
        send: Callable[[dict[str, Any]], None],
        camera: CaptureCamera,
        camera_list: list[str] | None = None,
        disk_free: Callable[[str], int] = lambda p: shutil.disk_usage(p).free,
        monotonic: Callable[[], float] = time.monotonic,
        heartbeat_timeout_s: float = CAPTURE_HEARTBEAT_TIMEOUT_S,
        disk_stop_bytes: int = CAPTURE_DISK_STOP_BYTES,
        segment_max_bytes: int = CAPTURE_SEGMENT_MAX_BYTES,
    ) -> None:
        self._send = send
        self._camera = camera
        self._camera_list = camera_list
        self._disk_free = disk_free
        self._monotonic = monotonic
        self._heartbeat_timeout_s = heartbeat_timeout_s
        self._disk_stop_bytes = disk_stop_bytes
        self._segment_max_bytes = segment_max_bytes
        self._last_disk_check = self._monotonic()
        # Camera-loss reasons handed from the acquisition thread to the main loop.
        self._lost_queue: queue.Queue[str] = queue.Queue()

        self._is_open = False
        self._camera_info: CameraInfo | None = None
        self._applied_settings: CameraSettings | None = None
        self._keep_one_in_n = CAPTURE_KEEP_ONE_IN_N_DEFAULT
        self._settings_generation = 0
        self._preview_mode = PREVIEW_MODE_DEFAULT
        self._preview_brightness = PREVIEW_BRIGHTNESS_DEFAULT
        self._preview_wb_r = PREVIEW_WB_DEFAULT
        self._preview_wb_b = PREVIEW_WB_DEFAULT

        self._heartbeat_silence_s = 0.0
        self._last_loop_time: float | None = None
        self._last_status_time = 0.0
        self._last_preview_time = 0.0

        self._cmd_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._running = True
        self._exit_code = 0

        self._latest_frame: np.ndarray | None = None
        self._latest_frame_lock = threading.Lock()
        self._acquired_frames_total = 0
        self._last_fps_calc_time = self._monotonic()
        self._last_fps_calc_frames = 0

        self._acquisition_thread: threading.Thread | None = None
        self._acquisition_stop_event = threading.Event()

        # The process's own clock anchor (taken once, at start-up): per-frame UTC is
        # anchor + elapsed perf_counter, so a clock correction cannot reorder rows.
        self._anchor_perf = time.perf_counter()
        self._anchor_utc = datetime.now(timezone.utc)

        # (generation, keep_one_in_n, settings dict) is replaced as one tuple so the
        # acquisition thread always reads a consistent triple.
        self._stamp: tuple[int, int, dict[str, Any]] | None = None
        self._cup_position = CUP_POSITION_UNKNOWN
        self._alumina_position = ""

        # Recording: the acquisition thread only ever put_nowait()s; the writer thread
        # owns the disk. _rec_lock makes "flag cleared" and "nothing enqueued after the
        # stop sentinel" one fact.
        self._write_queue: queue.Queue[Any] = queue.Queue(maxsize=CAPTURE_WRITE_QUEUE_FRAMES)
        self._rec_lock = threading.Lock()
        self._recording = False
        self._accepting = False
        self._writer_thread: threading.Thread | None = None
        self._run: RecordingRun | None = None
        self._rec_folder = ""
        self._frames_dropped_queue = 0

        # Still jobs (photo / dark). _stills_lock guards the job list, the frame-index ->
        # photo-file-name map and the per-folder reserved photo numbers.
        self._stills_lock = threading.Lock()
        self._still_jobs: list[_StillJob] = []
        self._photo_names: dict[int, str] = {}
        self._photo_reserved: dict[str, int] = {}

    def queue_command(self, cmd: dict[str, Any]) -> None:
        """Enqueue a decoded command dictionary from the input reader."""
        self._cmd_queue.put(cmd)

    def run(self) -> int:
        """Main event loop running on the primary process thread."""
        # 1. First message, always: hello
        cams: list[str]
        if self._camera_list is not None:
            cams = self._camera_list
        elif isinstance(self._camera, FakeCamera):
            cams = ["Fake ASI"]
        else:
            try:
                cams = [self._camera.info().model]
            except Exception:
                cams = ["ZWO ASI"]

        self._send({
            "type": "hello",
            "protocol": CAPTURE_PROTOCOL_VERSION,
            "pid": os.getpid(),
            "cameras": cams,
        })

        min_preview_interval = 1.0 / CAPTURE_PREVIEW_MAX_FPS

        while self._running:
            now = self._monotonic()
            if self._last_loop_time is not None:
                self._heartbeat_silence_s += counted_silence_s(now - self._last_loop_time)
            self._last_loop_time = now

            # Heartbeat check
            if self._heartbeat_silence_s > self._heartbeat_timeout_s:
                _log.warning(
                    "Heartbeat timed out (%.1f s); shutting down cleanly",
                    self._heartbeat_timeout_s,
                )
                self._end_for_exit("heartbeat_lost")
                break

            # Process command queue
            try:
                cmd = self._cmd_queue.get(timeout=0.02)
                self._heartbeat_silence_s = 0.0
                self._dispatch_command(cmd)
            except queue.Empty:
                pass

            if not self._running:
                break

            self._check_camera_lost()
            self._check_disk()

            # Periodic status
            now = self._monotonic()
            if self._is_open and (now - self._last_status_time >= CAPTURE_STATUS_INTERVAL_S):
                self._last_status_time = now
                self._send_status(now)

            # Periodic preview
            if self._is_open and (now - self._last_preview_time >= min_preview_interval):
                with self._latest_frame_lock:
                    frame = self._latest_frame
                if frame is not None:
                    self._last_preview_time = now
                    self._send_preview(frame)

        return self._exit_code

    def _safe_send(self, msg: dict[str, Any]) -> None:
        """Send on an ending path, where the pipe may already be gone."""
        try:
            self._send(msg)
        except OSError:
            _log.warning("could not send %s: pipe closed", msg.get("type"))

    def _disk_probe(self, folder: str) -> str:
        """The folder, or its nearest existing parent (it is created on first write)."""
        path = Path(folder)
        while not path.exists() and path != path.parent:
            path = path.parent
        return str(path)

    def _end_recording(self, reason: str) -> None:
        """Close the open recording with ``reason`` and announce it."""
        if self._recording and self._run is not None:
            self._finish_recording(reason)
            self._safe_send({"type": "event", "event": "recording_stopped", "detail": reason})

    def _end_for_exit(self, reason: str) -> None:
        """Close any recording, then the camera, and leave the main loop with code 0."""
        self._end_recording(reason)
        self._fail_stills(f"process exit ({reason})")
        if self._is_open:
            self._close_camera()
        self._running = False
        self._exit_code = 0

    def _check_disk(self) -> None:
        if not self._recording:
            return
        now = self._monotonic()
        if now - self._last_disk_check < 1.0:
            return
        self._last_disk_check = now
        try:
            free = self._disk_free(self._disk_probe(self._rec_folder))
        except Exception:
            return
        if free < self._disk_stop_bytes:
            self._end_recording_low_disk(free)

    def _end_recording_low_disk(self, free: int) -> None:
        run = self._run
        if run is None:
            return
        self._finish_recording("low_disk")
        self._safe_send({"type": "event", "event": "low_disk", "detail": str(int(free))})
        self._safe_send({"type": "event", "event": "recording_stopped", "detail": "low_disk"})

    def _check_camera_lost(self) -> None:
        try:
            reason = self._lost_queue.get_nowait()
        except queue.Empty:
            return
        self._handle_camera_lost(reason)

    def _dispatch_command(self, cmd: dict[str, Any]) -> None:
        cmd_type = cmd.get("type")
        cmd_id = cmd.get("id", 0)

        if cmd_type == "open":
            self._handle_open(cmd_id, cmd.get("camera_index", 0))
        elif cmd_type == "close":
            self._handle_close(cmd_id)
        elif cmd_type == "set":
            self._handle_set(cmd_id, cmd)
        elif cmd_type == "preview":
            self._handle_preview(cmd_id, cmd)
        elif cmd_type == "auto_exposure":
            self._handle_auto_exposure(cmd_id)
        elif cmd_type == "auto_white_balance":
            self._handle_auto_white_balance(cmd_id)
        elif cmd_type == "heartbeat":
            # Heartbeat received; no reply
            pass
        elif cmd_type == "shutdown":
            self._handle_shutdown(cmd_id)
        elif cmd_type == "start_recording":
            self._handle_start_recording(cmd_id, cmd)
        elif cmd_type == "stop_recording":
            self._handle_stop_recording(cmd_id)
        elif cmd_type == "photo":
            self._handle_photo(cmd_id, cmd)
        elif cmd_type == "take_darks":
            self._handle_take_darks(cmd_id, cmd)
        elif cmd_type == "beamline":
            self._cup_position = cmd.get("cup_position", self._cup_position)
            self._alumina_position = cmd.get("alumina_position", self._alumina_position)
            self._send({"type": "ok", "reply_to": cmd_id})
        else:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "bad_request",
                "message": f"unknown command {cmd_type!r}",
            })

    def _handle_open(self, cmd_id: int, camera_index: int) -> None:
        if self._is_open and self._camera_info is not None and self._applied_settings is not None:
            # A second open while open replies the same fields again
            self._send({
                "type": "ok",
                "reply_to": cmd_id,
                "model": self._camera_info.model,
                "serial": self._camera_info.serial,
                "sdk_version": self._camera_info.sdk_version,
                "sensor_width": self._camera_info.sensor_width,
                "sensor_height": self._camera_info.sensor_height,
                "bayer_pattern": self._camera_info.bayer_pattern,
                "controls": self._camera.controls(),
                "settings": self._format_settings(),
            })
            return

        try:
            self._camera.open(camera_index)
            self._camera_info = self._camera.info()
            controls = self._camera.controls()
            offset = controls.get("Offset", {}).get("default", 0)
            usb_bandwidth = controls.get("BandWidth", {}).get("default", 50)

            settings = CameraSettings(
                exposure_us=ZWO_EXPOSURE_US_DEFAULT,
                gain=ZWO_GAIN_DEFAULT,
                bit_depth=ZWO_BIT_DEPTH_DEFAULT,
                roi=(0, 0, self._camera_info.sensor_width, self._camera_info.sensor_height),
                offset=offset,
                usb_bandwidth=usb_bandwidth,
                high_speed_mode=0,
            )
            self._applied_settings = self._camera.apply(settings)
            self._keep_one_in_n = CAPTURE_KEEP_ONE_IN_N_DEFAULT
            self._acquired_frames_total = 0
            self._last_fps_calc_frames = 0
            self._stamp = (
                self._settings_generation,
                self._keep_one_in_n,
                self._format_settings(),
            )
            self._is_open = True
            self._camera.start_stream()

            _log.info("camera opened: %s %s", self._camera_info.model, self._camera_info.serial)
            self._start_acquisition_thread()

            self._send({
                "type": "ok",
                "reply_to": cmd_id,
                "model": self._camera_info.model,
                "serial": self._camera_info.serial,
                "sdk_version": self._camera_info.sdk_version,
                "sensor_width": self._camera_info.sensor_width,
                "sensor_height": self._camera_info.sensor_height,
                "bayer_pattern": self._camera_info.bayer_pattern,
                "controls": controls,
                "settings": self._format_settings(),
            })
        except Exception as exc:
            _log.error("Failed to open camera: %s", exc)
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "camera_error",
                "message": str(exc),
            })

    def _handle_close(self, cmd_id: int) -> None:
        if not self._is_open:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "not_open",
                "message": "camera not open",
            })
            return

        if self._recording:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "recording",
                "message": "stop the recording before closing the camera",
            })
            return

        self._close_camera()
        self._send({"type": "ok", "reply_to": cmd_id})

    def _handle_set(self, cmd_id: int, cmd: dict[str, Any]) -> None:
        if not self._is_open or self._applied_settings is None or self._camera_info is None:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "not_open",
                "message": "camera not open",
            })
            return

        new_roi = self._applied_settings.roi
        if "roi" in cmd:
            r = cmd["roi"]
            new_roi = snap_roi(
                r["x"],
                r["y"],
                r["width"],
                r["height"],
                self._camera_info.sensor_width,
                self._camera_info.sensor_height,
            )

        new_exposure = cmd.get("exposure_us", self._applied_settings.exposure_us)
        new_gain = cmd.get("gain", self._applied_settings.gain)
        new_bit_depth = cmd.get("bit_depth", self._applied_settings.bit_depth)
        new_keep = cmd.get("keep_one_in_n", self._keep_one_in_n)

        changes: list[tuple[str, str]] = []
        old_set = self._applied_settings
        if new_exposure != old_set.exposure_us:
            changes.append(
                ("exposure_us", f"exposure_us: {old_set.exposure_us} -> {new_exposure}")
            )
        if new_gain != old_set.gain:
            changes.append(("gain", f"gain: {old_set.gain} -> {new_gain}"))
        if new_bit_depth != old_set.bit_depth:
            changes.append(
                ("bit_depth", f"bit_depth: {old_set.bit_depth} -> {new_bit_depth}")
            )
        if new_roi != old_set.roi:
            old_roi_str = (
                f"{old_set.roi[0]},{old_set.roi[1]},{old_set.roi[2]},{old_set.roi[3]}"
            )
            new_roi_str = f"{new_roi[0]},{new_roi[1]},{new_roi[2]},{new_roi[3]}"
            changes.append(("roi", f"roi: {old_roi_str} -> {new_roi_str}"))
        if new_keep != self._keep_one_in_n:
            changes.append(("keep_one_in_n", f"keep_one_in_n: {self._keep_one_in_n} -> {new_keep}"))

        if changes:
            camera_changed = any(name != "keep_one_in_n" for name, _ in changes)
            if camera_changed:
                self._fail_stills("camera settings changed during the capture")
                self._stop_stream_for_settings()
                target_settings = replace(
                    self._applied_settings,
                    exposure_us=new_exposure,
                    gain=new_gain,
                    bit_depth=new_bit_depth,
                    roi=new_roi,
                )
                self._applied_settings = self._camera.apply(target_settings)
            self._keep_one_in_n = new_keep
            # Any change, keep 1 in N included, starts a new generation: no segment
            # ever mixes settings, and the settings record carries keep_one_in_n.
            self._settings_generation += 1
            self._stamp = (
                self._settings_generation,
                self._keep_one_in_n,
                self._format_settings(),
            )
            if camera_changed:
                self._restart_stream_after_settings()

        self._send({
            "type": "ok",
            "reply_to": cmd_id,
            "settings": self._format_settings(),
        })

        for _, detail in changes:
            self._send({"type": "event", "event": "settings_changed", "detail": detail})

    def _handle_preview(self, cmd_id: int, cmd: dict[str, Any]) -> None:
        self._preview_mode = cmd.get("mode", self._preview_mode)
        self._preview_brightness = cmd.get("brightness", self._preview_brightness)
        self._preview_wb_r = cmd.get("wb_r", self._preview_wb_r)
        self._preview_wb_b = cmd.get("wb_b", self._preview_wb_b)
        self._send({"type": "ok", "reply_to": cmd_id})

    def _latest_frame_or_error(self, cmd_id: int) -> np.ndarray | None:
        if self._refuse_not_open(cmd_id):
            return None
        with self._latest_frame_lock:
            frame = None if self._latest_frame is None else self._latest_frame.copy()
        if frame is None:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "no_frame",
                "message": "no frame has arrived since open",
            })
            return None
        return frame

    def _handle_auto_exposure(self, cmd_id: int) -> None:
        frame = self._latest_frame_or_error(cmd_id)
        if frame is None:
            return
        assert self._applied_settings is not None
        exp_ctrl = self._camera.controls()["Exposure"]
        exposure_us = suggest_exposure_us(
            frame,
            self._applied_settings.bit_depth,
            self._applied_settings.exposure_us,
            exp_ctrl["min"],
            exp_ctrl["max"],
        )
        self._send({"type": "ok", "reply_to": cmd_id, "exposure_us": int(exposure_us)})

    def _handle_auto_white_balance(self, cmd_id: int) -> None:
        frame = self._latest_frame_or_error(cmd_id)
        if frame is None:
            return
        assert self._camera_info is not None
        wb_r, wb_b = grey_world_gains(frame, self._camera_info.bayer_pattern)
        self._send({"type": "ok", "reply_to": cmd_id, "wb_r": float(wb_r), "wb_b": float(wb_b)})

    def _handle_start_recording(self, cmd_id: int, cmd: dict[str, Any]) -> None:
        if not self._is_open or self._camera_info is None:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "not_open",
                "message": "camera not open",
            })
            return
        if self._recording:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "already_recording",
                "message": "already recording",
            })
            return

        info = self._camera_info
        try:
            free = self._disk_free(self._disk_probe(cmd["folder"]))
        except Exception:
            free = None
        if free is not None and free < self._disk_stop_bytes:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "low_disk",
                "message": f"only {int(free)} bytes free, below {self._disk_stop_bytes}",
            })
            return
        try:
            run = RecordingRun(
                Path(cmd["folder"]),
                session_t0_utc=parse_iso_utc(cmd["session_t0_utc"]),
                first_segment_index=cmd["first_segment_index"],
                first_frame_index=cmd["first_frame_index"],
                camera={
                    "model": info.model,
                    "serial": info.serial,
                    "sdk_version": info.sdk_version,
                    "bayer_pattern": info.bayer_pattern,
                },
                temperature_c=self._camera.temperature_c,
                counters=lambda: (self._camera.dropped_frames(), self._frames_dropped_queue),
                event=lambda name, detail: self._safe_send(
                    {"type": "event", "event": name, "detail": detail}
                ),
                monotonic=self._monotonic,
                max_segment_bytes=self._segment_max_bytes,
            )
        except Exception as exc:
            _log.error("Failed to start recording: %s", exc)
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "camera_error",
                "message": str(exc),
            })
            return

        self._run = run
        self._rec_folder = str(Path(cmd["folder"]))
        self._frames_dropped_queue = 0
        self._recording = True
        self._last_disk_check = self._monotonic()
        self._send({"type": "ok", "reply_to": cmd_id})
        self._send({"type": "event", "event": "recording_started", "detail": ""})
        self._writer_thread = threading.Thread(
            target=self._writer_loop, args=(run,), daemon=True, name="CaptureWriterThread"
        )
        self._writer_thread.start()
        with self._rec_lock:
            self._accepting = True

    def _handle_stop_recording(self, cmd_id: int) -> None:
        if not self._recording or self._run is None:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "not_recording",
                "message": "not recording",
            })
            return
        run = self._finish_recording("stop")
        self._send({
            "type": "ok",
            "reply_to": cmd_id,
            "next_segment_index": run.next_segment_index,
            "next_frame_index": run.next_frame_index,
            "segments": list(run.segments),
        })
        self._send({"type": "event", "event": "recording_stopped", "detail": "stop"})

    def _refuse_not_open(self, cmd_id: int) -> bool:
        if self._is_open and self._camera_info is not None and self._applied_settings is not None:
            return False
        self._send({
            "type": "error",
            "reply_to": cmd_id,
            "code": "not_open",
            "message": "camera not open",
        })
        return True

    def _handle_photo(self, cmd_id: int, cmd: dict[str, Any]) -> None:
        if self._refuse_not_open(cmd_id):
            return
        folder = Path(cmd["folder"])
        burst = int(cmd["burst"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with self._stills_lock:
                number = max(next_photo_number(folder), self._photo_reserved.get(str(folder), 0))
                self._photo_reserved[str(folder)] = number + 1
                job = _StillJob(
                    "photo", cmd_id, folder, burst, number=number,
                    names=[f"zwo_photo_{number:03d}_{k}.fits" for k in range(burst)],
                )
                self._still_jobs.append(job)
        except Exception as exc:
            _log.error("Failed to start photo: %s", exc)
            self._send({
                "type": "error", "reply_to": cmd_id, "code": "camera_error", "message": str(exc),
            })

    def _handle_take_darks(self, cmd_id: int, cmd: dict[str, Any]) -> None:
        if self._refuse_not_open(cmd_id):
            return
        if self._recording:
            self._send({
                "type": "error",
                "reply_to": cmd_id,
                "code": "recording",
                "message": "stop the recording before taking Dark Frames",
            })
            return
        job = _StillJob("dark", cmd_id, Path(cmd["folder"]), int(cmd["frames"]))
        with self._stills_lock:
            self._still_jobs.append(job)

    def _feed_stills(self, frame: np.ndarray, arrived: datetime, index: int) -> None:
        """Acquisition thread: hand one frame to every open job; never touches the disk."""
        if not self._still_jobs:
            return
        done: list[_StillJob] = []
        settings = self._applied_settings
        with self._stills_lock:
            for job in list(self._still_jobs):
                if settings is None:
                    break
                if job.kind == "photo":
                    self._photo_names[index] = job.names[len(job.frames)]
                    job.frames.append((frame, arrived, settings))
                    finished = len(job.frames) == job.count
                else:
                    if job.acc is None:
                        job.acc = np.zeros(frame.shape, dtype=np.float64)
                        job.first_utc = arrived
                        job.settings = settings
                    job.acc += frame
                    job.n += 1
                    finished = job.n == job.count
                if finished:
                    self._still_jobs.remove(job)
                    done.append(job)
        for job in done:
            threading.Thread(
                target=self._finish_still, args=(job,), daemon=True, name="CaptureStillWriter"
            ).start()

    def _finish_still(self, job: _StillJob) -> None:
        """Finisher thread: pack and write the job's FITS file(s), then reply and notify."""
        info = self._camera_info
        assert info is not None
        try:
            if job.kind == "photo":
                paths = []
                for name, (frame, arrived, settings) in zip(job.names, job.frames):
                    cards = photo_cards(info, settings, self._camera.temperature_c(), arrived)
                    with open(job.folder / name, "xb") as fh:
                        fh.write(pack_fits(frame, cards))
                    paths.append(str((job.folder / name).resolve()))
                self._send({
                    "type": "event", "event": "photo", "detail": ", ".join(job.names),
                })
                self._send({"type": "ok", "reply_to": job.cmd_id, "files": paths})
            else:
                assert job.acc is not None and job.settings is not None
                assert job.first_utc is not None
                s = job.settings
                mean = (job.acc / job.n).astype(np.float32)
                cards = photo_cards(info, s, self._camera.temperature_c(), job.first_utc)
                cards.append(("NCOMBINE", job.n, "frames averaged"))
                name = dark_file_name(
                    info.serial, s.exposure_us, s.gain, s.bit_depth, s.roi, job.first_utc
                )
                path = write_new_file(job.folder / info.serial / name, pack_fits(mean, cards))
                self._send({"type": "event", "event": "darks_saved", "detail": path.name})
                self._send({"type": "ok", "reply_to": job.cmd_id, "file": str(path.resolve())})
        except Exception as exc:
            _log.error("Failed to write %s: %s", job.kind, exc)
            self._send({
                "type": "error", "reply_to": job.cmd_id, "code": "camera_error",
                "message": str(exc),
            })

    def _fail_stills(self, message: str) -> None:
        """Fail every open job (camera closed, lost or reconfigured under it)."""
        with self._stills_lock:
            jobs, self._still_jobs = self._still_jobs, []
            self._photo_names.clear()
        for job in jobs:
            self._safe_send({
                "type": "error", "reply_to": job.cmd_id, "code": "camera_error",
                "message": message,
            })

    def _finish_recording(self, reason: str) -> RecordingRun:
        """Stop accepting frames, drain the queue, close the segment with ``reason``."""
        run = self._run
        assert run is not None
        with self._rec_lock:
            self._accepting = False
        self._write_queue.put(("stop", reason))
        if self._writer_thread is not None:
            self._writer_thread.join()
            self._writer_thread = None
        self._recording = False
        self._run = None
        return run

    def _writer_loop(self, run: RecordingRun) -> None:
        failed = False
        while True:
            item = self._write_queue.get()
            if isinstance(item, tuple):
                try:
                    run.close(item[1])
                except Exception as exc:
                    _log.error("Failed to close recording: %s", exc)
                return
            if failed:
                continue
            try:
                run.write(item)
            except Exception as exc:
                failed = True
                _log.error("Recording write failed: %s", exc)
                with self._rec_lock:
                    self._accepting = False
                self._send({
                    "type": "event",
                    "event": "recording_stopped",
                    "detail": f"write_error: {exc}",
                })

    def _handle_shutdown(self, cmd_id: int) -> None:
        self._safe_send({"type": "ok", "reply_to": cmd_id})
        self._end_for_exit("shutdown")

    def _format_settings(self) -> dict[str, Any]:
        assert self._applied_settings is not None
        return {
            "exposure_us": self._applied_settings.exposure_us,
            "gain": self._applied_settings.gain,
            "bit_depth": self._applied_settings.bit_depth,
            "roi": {
                "x": self._applied_settings.roi[0],
                "y": self._applied_settings.roi[1],
                "width": self._applied_settings.roi[2],
                "height": self._applied_settings.roi[3],
            },
            "keep_one_in_n": self._keep_one_in_n,
            "offset": self._applied_settings.offset,
            "usb_bandwidth": self._applied_settings.usb_bandwidth,
            "high_speed_mode": self._applied_settings.high_speed_mode,
        }

    def _start_acquisition_thread(self) -> None:
        self._acquisition_stop_event.clear()
        self._acquisition_thread = threading.Thread(
            target=self._acquisition_loop,
            daemon=True,
            name="CaptureAcquisitionThread",
        )
        self._acquisition_thread.start()

    def _stop_stream_for_settings(self) -> None:
        self._acquisition_stop_event.set()
        if self._acquisition_thread and self._acquisition_thread.is_alive():
            self._acquisition_thread.join(timeout=2.0)
        self._camera.stop_stream()

    def _restart_stream_after_settings(self) -> None:
        self._camera.start_stream()
        self._start_acquisition_thread()

    def _close_camera(self) -> None:
        self._is_open = False
        self._fail_stills("camera closed during the capture")
        self._acquisition_stop_event.set()
        if self._acquisition_thread and self._acquisition_thread.is_alive():
            self._acquisition_thread.join(timeout=2.0)
            self._acquisition_thread = None
        try:
            self._camera.stop_stream()
        except Exception:
            pass
        try:
            self._camera.close()
        except Exception:
            pass
        with self._latest_frame_lock:
            self._latest_frame = None

    def _handle_camera_lost(self, reason: str) -> None:
        """Main-loop side of a camera loss; the acquisition thread only reports it."""
        _log.error("Camera lost: %s", reason)
        self._end_recording("camera_lost")
        self._fail_stills(f"camera lost: {reason}")
        self._safe_send({"type": "event", "event": "camera_lost", "detail": reason})
        self._close_camera()

    def _acquisition_loop(self) -> None:
        consecutive_timeouts = 0
        while not self._acquisition_stop_event.is_set():
            if not self._is_open:
                time.sleep(0.01)
                continue

            exposure_us = (
                self._applied_settings.exposure_us
                if self._applied_settings
                else ZWO_EXPOSURE_US_DEFAULT
            )
            timeout_ms = max(2 * (exposure_us // 1000) + 500, CAPTURE_FRAME_TIMEOUT_MIN_MS)

            try:
                frame = self._camera.get_frame(timeout_ms)
            except Exception as exc:  # CameraLost or any SDK failure
                self._lost_queue.put(str(exc))
                break

            if frame is not None:
                consecutive_timeouts = 0
                arrived = utc_from_anchor(
                    self._anchor_utc, self._anchor_perf, time.perf_counter()
                )
                index = self._acquired_frames_total
                self._acquired_frames_total += 1
                with self._latest_frame_lock:
                    self._latest_frame = frame
                self._feed_stills(frame, arrived, index)
                self._offer_to_writer(frame, arrived, index)
            else:
                consecutive_timeouts += 1
                if consecutive_timeouts >= CAPTURE_CAMERA_LOST_TIMEOUTS:
                    self._lost_queue.put("consecutive timeouts")
                    break

    def _offer_to_writer(self, frame: np.ndarray, arrived: datetime, index: int) -> None:
        """Hand a frame to the writer thread; a full queue drops it, never blocks."""
        with self._stills_lock:
            photo = self._photo_names.pop(index, "")
        stamp = self._stamp
        if stamp is None:
            return
        generation, keep, settings = stamp
        if index % keep != 0:
            return
        item = StampedFrame(
            frame, arrived, index, generation, settings, self._cup_position, photo
        )
        with self._rec_lock:
            if not self._accepting:
                return
            try:
                self._write_queue.put_nowait(item)
            except queue.Full:
                self._frames_dropped_queue += 1

    def _send_status(self, now: float) -> None:
        assert self._applied_settings is not None
        elapsed = now - self._last_fps_calc_time
        if elapsed > 0:
            acquired_fps = (self._acquired_frames_total - self._last_fps_calc_frames) / elapsed
        else:
            acquired_fps = 0.0
        self._last_fps_calc_time = now
        self._last_fps_calc_frames = self._acquired_frames_total

        bytes_per_hour = estimate_bytes_per_hour(
            self._applied_settings.roi[2],
            self._applied_settings.roi[3],
            self._applied_settings.bit_depth,
            acquired_fps,
            self._keep_one_in_n,
        )
        run = self._run
        try:
            free_bytes = self._disk_free(self._rec_folder if run is not None else os.getcwd())
        except Exception:
            free_bytes = 0

        self._send({
            "type": "status",
            "acquired_fps": float(acquired_fps),
            "frames_written": run.frames_written if run is not None else 0,
            "frames_dropped_camera": self._camera.dropped_frames(),
            "frames_dropped_queue": self._frames_dropped_queue,
            "recording": run is not None,
            "segment": run.current_segment if run is not None else -1,
            "bytes_per_hour": float(bytes_per_hour),
            "disk_free_bytes": int(free_bytes),
            "sensor_temperature_c": self._camera.temperature_c(),
        })

    def _send_preview(self, frame: np.ndarray) -> None:
        assert self._applied_settings is not None
        assert self._camera_info is not None

        try:
            debayered = debayer_for_display(frame, self._camera_info.bayer_pattern)
            downscaled = downscale_for_display(debayered, CAPTURE_PREVIEW_MAX_WIDTH_PX)
            stretched = stretch_preview(
                downscaled,
                self._applied_settings.bit_depth,
                self._preview_mode,
                self._preview_brightness,
                self._preview_wb_r,
                self._preview_wb_b,
            )
            bgr = cv2.cvtColor(stretched, cv2.COLOR_RGB2BGR)
            success, buf = cv2.imencode(
                ".jpg",
                bgr,
                [int(cv2.IMWRITE_JPEG_QUALITY), CAPTURE_PREVIEW_JPEG_QUALITY],
            )
            if success:
                jpeg_b64 = base64.b64encode(buf.tobytes()).decode("ascii")
                h, w = stretched.shape[:2]
                self._send({
                    "type": "preview",
                    "width": w,
                    "height": h,
                    "roi": {
                        "x": self._applied_settings.roi[0],
                        "y": self._applied_settings.roi[1],
                        "width": self._applied_settings.roi[2],
                        "height": self._applied_settings.roi[3],
                    },
                    "stretch_mode": self._preview_mode,
                    "brightness": float(self._preview_brightness),
                    "jpeg_b64": jpeg_b64,
                })
        except Exception as exc:
            _log.error("Failed to generate preview: %s", exc)


def main(argv: list[str]) -> int:
    """Capture process entry point."""
    protocol_out = sys.stdout.buffer
    sys.stdout = sys.stderr

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.camera != "fake" and (
        args.fake_cameras_empty
        or args.fake_fatal is not None
        or args.fake_no_hello
        or args.fake_open_delay_s != 0.0
        or args.fake_no_frames
        or args.fake_red_scale != 1.0
    ):
        parser.error(
            "--fake-cameras-empty, --fake-fatal, --fake-no-hello, --fake-open-delay-s, "
            "--fake-no-frames and --fake-red-scale need --camera fake"
        )

    send_lock = threading.Lock()

    def send(msg: dict[str, Any]) -> None:
        data = capture_protocol.encode(msg)
        with send_lock:
            protocol_out.write(data)
            protocol_out.flush()

    camera_list: list[str] | None = None
    if args.camera == "zwo":
        if not args.sdk_dll:
            parser.error("--sdk-dll is required when --camera zwo")
        if not os.path.isfile(args.sdk_dll):
            send({"type": "fatal", "message": f"ZWO SDK library not found: {args.sdk_dll}"})
            return 1
        try:
            zwoasi = load_zwo_library(args.sdk_dll)
            camera_list = zwoasi.list_cameras()
        except Exception as exc:
            send({"type": "fatal", "message": str(exc)})
            return 1
        camera: CaptureCamera = ZwoCamera(args.sdk_dll)
    else:
        if args.fake_fatal is not None:
            send({"type": "fatal", "message": args.fake_fatal})
            return 1
        if args.fake_no_hello:
            fd = sys.stdin.fileno()
            while True:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
            return 0
        if args.fake_cameras_empty:
            camera_list = []
        camera = FakeCamera(
            fail_after=args.fake_fail_after,
            open_delay_s=args.fake_open_delay_s,
            no_frames=args.fake_no_frames,
            red_scale=args.fake_red_scale,
        )

    process = CaptureProcess(
        send=send,
        camera=camera,
        camera_list=camera_list,
        heartbeat_timeout_s=args.heartbeat_timeout_s,
        disk_stop_bytes=args.disk_stop_bytes,
        segment_max_bytes=args.segment_max_bytes,
    )

    def stdin_reader() -> None:
        fd = sys.stdin.fileno()
        buf = bytearray()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                process.queue_command({"type": "shutdown", "id": 0})
                break
            buf.extend(chunk)
            while b"\n" in buf:
                pos = buf.index(b"\n")
                line = bytes(buf[: pos + 1])
                del buf[: pos + 1]
                try:
                    msg = capture_protocol.decode(line)
                    process.queue_command(msg)
                except capture_protocol.ProtocolError as exc:
                    reply_to = -1
                    try:
                        raw_obj = json.loads(line.decode("utf-8", errors="replace"))
                        if (
                            isinstance(raw_obj, dict)
                            and isinstance(raw_obj.get("id"), int)
                            and not isinstance(raw_obj.get("id"), bool)
                        ):
                            reply_to = raw_obj["id"]
                    except Exception:
                        pass
                    send({
                        "type": "error",
                        "reply_to": reply_to,
                        "code": "bad_request",
                        "message": str(exc),
                    })

    reader_thread = threading.Thread(target=stdin_reader, daemon=True, name="CaptureStdinReader")
    reader_thread.start()

    return process.run()
