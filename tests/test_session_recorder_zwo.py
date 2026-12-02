"""
test_session_recorder_zwo.py
Tests for SessionRecorder driving the ZWO camera (Seam B).
"""
from __future__ import annotations

import csv
import json
import logging
import os
import signal
import struct
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from rbl.capture.camera import FAKE_MODEL, FAKE_SERIAL
from rbl.config import paths, zwo_settings_store
from rbl.hardware.camera_source import CameraSource
from rbl.services.capture_client import CaptureClient
from rbl.services.session_recorder import SessionRecorder
from tests.qt_wait import wait_until


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def capture_client(qapp):
    c = CaptureClient()
    yield c
    c.shutdown()


def test_zwo_video_in_a_session(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    capture_client.start("fake")
    rec = SessionRecorder(lambda: {"beamline_v": 1.0}, cam, capture=capture_client)

    rec.set_camera_kind("zwo")
    assert rec.camera_kind() == "zwo"

    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    rec.set_zwo_settings(
        roi={"x": 0, "y": 0, "width": 64, "height": 32},
        exposure_us=10000,
    )
    assert wait_until(lambda: rec.state()["zwo_settings"].get("roi", {}).get("width") == 64)
    assert rec.state()["zwo_settings"]["roi"]["width"] == 64

    assert rec.start()
    session_folder = Path(rec.state()["folder"])

    # First video run
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    assert wait_until(lambda: False, 2.0) or True  # wait 2 s spinning processEvents
    time.sleep(2.0)
    qapp.processEvents()

    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])

    # Second video run in same session
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    time.sleep(1.0)
    qapp.processEvents()
    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])

    rec.stop()

    zwo_dir = session_folder / "zwo"
    assert (zwo_dir / "segment_000.ser").is_file()
    assert (zwo_dir / "segment_001.ser").is_file()
    assert (zwo_dir / "frames.csv").is_file()

    events_path = session_folder / "events.csv"
    assert events_path.is_file()
    with open(events_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        events = [row["event"] for row in reader]

    assert "video_started" in events
    assert "zwo_recording_started" in events
    assert "zwo_segment_opened" in events
    assert "zwo_recording_stopped" in events
    assert "video_stopped" in events

    manifest_path = session_folder / "session.json"
    assert manifest_path.is_file()
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert "zwo" in manifest
    assert manifest["zwo"]["camera"]["serial"] == "FAKE0001"
    assert "segment_000.ser" in manifest["zwo"]["segments"]
    assert "segment_001.ser" in manifest["zwo"]["segments"]
    assert rec.state()["zwo_settings"]["roi"]["width"] == 64


def test_zwo_photo_writes_fits_and_sidecar(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    capture_client.start("fake")
    rec = SessionRecorder(lambda: {"beamline_v": 2.5}, cam, capture=capture_client)

    rec.set_camera_kind("zwo")
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    photos_taken: list[str] = []
    rec.photo_taken.connect(photos_taken.append)

    assert rec.start()
    session_folder = Path(rec.state()["folder"])

    assert rec.take_photo() is None
    assert wait_until(lambda: len(photos_taken) > 0)

    rec.stop()

    fits_file = session_folder / "photos" / "zwo_photo_000_0.fits"
    sidecar_file = session_folder / "photos" / "zwo_photo_000_0.json"
    assert fits_file.is_file()
    assert sidecar_file.is_file()

    with open(sidecar_file, "r", encoding="utf-8") as f:
        sidecar = json.load(f)
    assert sidecar.get("camera") == "zwo"
    assert "beamline" in sidecar
    assert sidecar["beamline"].get("beamline_v") == 2.5

    events_path = session_folder / "events.csv"
    with open(events_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        photo_events = [row for row in reader if row["event"] == "photo"]
    assert len(photo_events) == 1
    assert photos_taken[0] == str(fits_file.resolve())


def test_capture_death_keeps_csv(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    pids: list[int] = []
    capture_client.hello.connect(lambda msg: pids.append(msg["pid"]))
    capture_client.start("fake")
    assert wait_until(lambda: len(pids) > 0)
    child_pid = pids[0]

    rec = SessionRecorder(lambda: {"beamline_v": 3.0}, cam, capture=capture_client)
    rec.set_csv_interval_s(1)
    rec.set_camera_kind("zwo")
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    statuses: list[tuple[str, str]] = []
    rec.status.connect(lambda msg, role: statuses.append((msg, role)))

    assert rec.start()
    session_folder = Path(rec.state()["folder"])
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])

    # Kill child from outside
    os.kill(child_pid, signal.SIGTERM)

    assert wait_until(lambda: not rec.state()["zwo_recording"])
    assert not rec.state()["zwo_recording"]

    # CSV continues growing over next 3 seconds
    initial_rows = rec.state()["csv_rows"]
    end_time = time.monotonic() + 3.0
    while time.monotonic() < end_time:
        qapp.processEvents()
        time.sleep(0.05)
    final_rows = rec.state()["csv_rows"]
    assert final_rows > initial_rows

    rec.stop()

    events_path = session_folder / "events.csv"
    with open(events_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        events = [row["event"] for row in reader]
    assert "zwo_capture_lost" in events

    warn_msgs = [msg for msg, role in statuses if role == "warn"]
    assert any("ZWO camera lost — continuing CSV only" in msg for msg in warn_msgs)


def test_switching_kind_is_refused_while_video_runs(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    capture_client.start("fake")
    rec = SessionRecorder(lambda: {}, cam, capture=capture_client)

    rec.set_camera_kind("zwo")
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    assert rec.start()
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])

    statuses: list[tuple[str, str]] = []
    rec.status.connect(lambda msg, role: statuses.append((msg, role)))

    rec.set_camera_kind("usb")
    assert rec.camera_kind() == "zwo"
    assert any(
        msg == "Stop video before switching cameras" and role == "warn"
        for msg, role in statuses
    )

    rec.stop_video()
    rec.stop()

    # With no capture, set_camera_kind("zwo") leaves "usb"
    rec_no_cap = SessionRecorder(lambda: {}, cam, capture=None)
    assert rec_no_cap.camera_kind() == "usb"
    rec_no_cap.set_camera_kind("zwo")
    assert rec_no_cap.camera_kind() == "usb"


def test_settings_persist_across_recorders(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    capture_client.start("fake")
    rec1 = SessionRecorder(lambda: {}, cam, capture=capture_client)
    rec1.set_camera_kind("zwo")
    rec1.connect_zwo()
    assert wait_until(lambda: rec1.state()["zwo_open"])

    rec1.set_zwo_settings(gain=150)
    assert wait_until(lambda: rec1.state()["zwo_settings"].get("gain") == 150)
    rec1.disconnect_zwo()

    # Second recorder + new client
    client2 = CaptureClient()
    try:
        client2.start("fake")
        rec2 = SessionRecorder(lambda: {}, cam, capture=client2)
        rec2.set_camera_kind("zwo")
        rec2.connect_zwo()
        assert wait_until(lambda: rec2.state()["zwo_open"])
        assert wait_until(lambda: rec2.state()["zwo_settings"].get("gain") == 150)
        assert rec2.state()["zwo_settings"]["gain"] == 150
    finally:
        client2.shutdown()


def test_usb_only_session_has_no_zwo_block(tmp_path, monkeypatch, qapp):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    cam = CameraSource()
    rec = SessionRecorder(lambda: {}, cam, capture=None)
    assert rec.state()["camera_kind"] == "usb"

    assert rec.start()
    session_folder = Path(rec.state()["folder"])
    rec.stop()

    manifest_path = session_folder / "session.json"
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    assert "zwo" not in manifest
    assert rec.state()["camera_kind"] == "usb"


def _open_fake_zwo(tmp_path, monkeypatch, capture_client):
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(tmp_path / "logs"))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")
    capture_client.start("fake")
    rec = SessionRecorder(lambda: {"beamline_v": 1.0}, CameraSource(), capture=capture_client)
    rec.set_camera_kind("zwo")
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(rec.state()["zwo_settings"]))
    return rec


def _confirmed_roi(rec):
    r = rec.state()["zwo_settings"].get("roi") or {}
    return (r.get("x"), r.get("y"), r.get("width"), r.get("height"))


FULL_SENSOR = (0, 0, 1920, 1080)


def test_last_roi_follows_confirmed_rois(tmp_path, monkeypatch, qapp, capture_client):
    from rbl.config import zwo_settings_store

    rec = _open_fake_zwo(tmp_path, monkeypatch, capture_client)
    assert wait_until(lambda: _confirmed_roi(rec) == FULL_SENSOR)
    assert rec.state()["zwo_last_roi"] is None

    rec.set_zwo_settings(roi={"x": 64, "y": 32, "width": 640, "height": 480})
    assert wait_until(lambda: _confirmed_roi(rec) != FULL_SENSOR)
    confirmed = _confirmed_roi(rec)
    assert rec.state()["zwo_last_roi"] == dict(
        zip(("x", "y", "width", "height"), confirmed))

    rec.set_zwo_settings(roi={"x": 0, "y": 0, "width": 1920, "height": 1080})
    assert wait_until(lambda: _confirmed_roi(rec) == FULL_SENSOR)
    assert rec.state()["zwo_last_roi"] == dict(
        zip(("x", "y", "width", "height"), confirmed))
    assert zwo_settings_store.load_settings()[0].last_roi == confirmed


def test_swap_returns_to_the_exact_roi(tmp_path, monkeypatch, qapp, capture_client):
    rec = _open_fake_zwo(tmp_path, monkeypatch, capture_client)
    assert wait_until(lambda: _confirmed_roi(rec) == FULL_SENSOR)
    assert rec.swap_zwo_roi() == -1  # full sensor, nothing remembered

    rec.set_zwo_settings(roi={"x": 64, "y": 32, "width": 640, "height": 480})
    assert wait_until(lambda: _confirmed_roi(rec) != FULL_SENSOR)
    earlier = _confirmed_roi(rec)
    rec.set_zwo_settings(roi={"x": 0, "y": 0, "width": 1920, "height": 1080})
    assert wait_until(lambda: _confirmed_roi(rec) == FULL_SENSOR)

    assert rec.swap_zwo_roi() >= 0
    assert wait_until(lambda: _confirmed_roi(rec) == earlier)
    assert rec.swap_zwo_roi() >= 0
    assert wait_until(lambda: _confirmed_roi(rec) == FULL_SENSOR)


def test_roi_is_locked_while_recording(tmp_path, monkeypatch, qapp, capture_client):
    rec = _open_fake_zwo(tmp_path, monkeypatch, capture_client)
    statuses: list[tuple[str, str]] = []
    rec.status.connect(lambda msg, role: statuses.append((msg, role)))
    before = _confirmed_roi(rec)

    assert rec.start()
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])

    assert rec.set_zwo_settings(roi={"x": 64, "y": 32, "width": 640, "height": 480}) == -1
    assert rec.swap_zwo_roi() == -1
    assert ("Cannot change the ROI while video is recording", "warn") in statuses
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert _confirmed_roi(rec) == before

    assert rec.set_zwo_settings(gain=120) >= 0
    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()


# ---- camera message and opening flag (ticket 102) --------------------------


def _zwo_recorder(qapp, client):
    """A recorder in ZWO mode on a real client, plus a list of (message, level) states."""
    rec = SessionRecorder(lambda: {}, CameraSource(), capture=client)
    rec.set_camera_kind("zwo")
    history: list[tuple[str, str]] = []
    rec.state_changed.connect(
        lambda: history.append(
            (rec.state()["camera_message"], rec.state()["camera_message_level"])
        )
    )
    return rec, history


def _message(rec) -> tuple[str, str]:
    st = rec.state()
    return st["camera_message"], st["camera_message_level"]


def test_missing_dll_open_shows_both_stages(qapp, capture_client, monkeypatch, tmp_path):
    monkeypatch.setenv("RBL_ZWO_SDK_DLL", str(tmp_path / "nope" / "ASICamera2.dll"))
    rec, history = _zwo_recorder(qapp, capture_client)

    rec.connect_zwo()

    assert ("Starting Capture Process…", "neutral") in history
    faults = [i for i, (text, level) in enumerate(history)
              if level == "fault" and text.startswith("ZWO SDK library not found")]
    assert faults, history
    assert history.index(("Starting Capture Process…", "neutral")) < faults[-1]
    assert _message(rec)[1] == "fault"
    assert rec.state()["zwo_opening"] is False


def test_open_on_a_running_child(qapp, capture_client):
    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    assert wait_until(capture_client.is_ready)

    rec.connect_zwo()

    assert _message(rec) == ("Opening camera…", "neutral")
    assert rec.state()["zwo_opening"] is True
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert _message(rec) == (f"Opened {FAKE_MODEL} {FAKE_SERIAL}", "ok")
    assert rec.state()["zwo_opening"] is False


def test_open_timeout_then_late_open(qapp):
    client = CaptureClient(open_reply_timeout_s=0.3)
    try:
        client.start("fake", extra_args=["--fake-open-delay-s", "1.5"])
        rec, _ = _zwo_recorder(qapp, client)
        assert wait_until(client.is_ready)

        rec.connect_zwo()

        warning = ("No reply to open after 0.3 s — the camera may be stalled on USB", "warn")
        assert wait_until(lambda: _message(rec) == warning, 5.0)
        assert rec.state()["zwo_opening"] is False
        assert wait_until(lambda: rec.state()["zwo_open"], 10.0)
        assert _message(rec) == (f"Opened {FAKE_MODEL} {FAKE_SERIAL}", "ok")
    finally:
        client.shutdown()


def test_second_connect_while_opening_sends_no_second_open(qapp, capture_client):
    capture_client.start("fake", extra_args=["--fake-open-delay-s", "1.0"])
    rec, _ = _zwo_recorder(qapp, capture_client)
    assert wait_until(capture_client.is_ready)
    opened: list[dict] = []
    capture_client.opened.connect(opened.append)

    rec.connect_zwo()
    rec.connect_zwo()

    assert wait_until(lambda: rec.state()["zwo_open"], 10.0)
    wait_until(lambda: False, 1.5)
    assert len(opened) == 1


def test_capture_errors_and_disconnect(qapp, capture_client):
    # (a) a Capture Process that sees no camera: fault, and no open is ever answered.
    empty = CaptureClient()
    try:
        empty.start("fake", extra_args=["--fake-cameras-empty"])
        rec, _ = _zwo_recorder(qapp, empty)
        opened: list[dict] = []
        empty.opened.connect(opened.append)
        rec.connect_zwo()
        assert wait_until(
            lambda: _message(rec) == ("No ZWO camera detected on USB", "fault"), 10.0)
        wait_until(lambda: False, 0.5)
        assert opened == []
        assert rec.state()["zwo_opening"] is False
    finally:
        empty.shutdown()

    # (b) disconnecting an opened camera clears the line.
    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    rec.disconnect_zwo()
    assert _message(rec) == ("", "neutral")
    assert rec.state()["zwo_opening"] is False


def test_take_darks_announces_progress_then_the_saved_path(
    tmp_path, monkeypatch, qapp, capture_client, caplog
):
    logs_dir = tmp_path / "logs"
    darks_dir = tmp_path / "zwo_darks"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", darks_dir)

    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    with caplog.at_level(logging.INFO, logger="rbl.services.session_recorder"):
        cmd_id = rec.take_darks(2)
        assert cmd_id >= 0
        assert rec.state()["camera_message"] == "Taking 2 Dark Frames…"
        assert rec.state()["camera_message_level"] == "neutral"

        prefix = "Dark Frame saved: "
        assert wait_until(lambda: rec.state()["camera_message"].startswith(prefix), 10.0)
        text, level = _message(rec)
        assert level == "ok"
        saved_path = Path(text[len(prefix):])
        assert saved_path.suffix == ".fits"
        assert saved_path.is_file()
        assert saved_path.is_relative_to(darks_dir)

    assert any(r.levelname == "INFO" and r.message == text for r in caplog.records)


def test_dark_frames_that_cannot_be_written_say_why(
    tmp_path, monkeypatch, qapp, capture_client, caplog
):
    logs_dir = tmp_path / "logs"
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    darks_dir = blocker / "darks"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", darks_dir)

    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    with caplog.at_level(logging.WARNING, logger="rbl.services.session_recorder"):
        cmd_id = rec.take_darks(1)
        assert cmd_id >= 0

        prefix = "Dark Frames not saved: "
        assert wait_until(lambda: rec.state()["camera_message"].startswith(prefix), 10.0)
        text, level = _message(rec)
        assert level == "warn"
        assert len(text) > len(prefix)

    assert any(r.levelname == "WARNING" and r.message == text for r in caplog.records)


def test_take_photo_announces_the_saved_file_names(
    tmp_path, monkeypatch, qapp, capture_client, caplog
):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])

    with caplog.at_level(logging.INFO, logger="rbl.services.session_recorder"):
        rec.take_photo(1)

        prefix = "Photo saved: "
        assert wait_until(lambda: rec.state()["camera_message"].startswith(prefix), 10.0)
        text, level = _message(rec)
        assert level == "ok"
        file_name = text[len(prefix):].strip()
        expected_path = logs_dir / "photos" / file_name
        assert expected_path.is_file()

    assert any(
        r.levelname == "INFO"
        and r.message.startswith(prefix)
        and str(expected_path) in r.message
        for r in caplog.records
    )


def _read_ser_frames(path: Path) -> list[np.ndarray]:
    data = path.read_bytes()
    (_id, _lu, _color, _little, width, height, depth, count) = struct.unpack_from("<14s7i", data, 0)
    assert depth == 16
    size = width * height * 2
    return [
        np.frombuffer(data, dtype="<u2", count=width * height, offset=178 + i * size)
        .reshape(height, width)
        for i in range(count)
    ]


def _fake_frame_red_scaled(k: int, width: int, height: int, red_scale: float) -> np.ndarray:
    x = np.arange(width, dtype=np.int64)
    y = np.arange(height, dtype=np.int64).reshape(-1, 1)
    frame = (((k * 7 + x + 3 * y) % 4096) << 4).astype(np.uint16)
    max_val = np.iinfo(frame.dtype).max
    frame[0::2, 0::2] = np.clip(
        frame[0::2, 0::2].astype(np.float64) * red_scale, 0, max_val
    ).astype(frame.dtype)
    return frame


def _k_of_red_scaled(frame: np.ndarray) -> int:
    # Pixel (0, 1) is a green site, unaffected by red_scale.
    pixel = int(frame[0, 1]) >> 4
    for k in range(4096):
        if (k * 7 + 1) % 4096 == pixel:
            return k
    raise AssertionError("no matching k")


def test_auto_exposure_applies_the_suggestion_as_a_recorded_setting(
    tmp_path, monkeypatch, qapp, capture_client
):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    capture_client.start("fake")
    rec, _ = _zwo_recorder(qapp, capture_client)
    previews: list[object] = []
    rec.zwo_preview.connect(lambda *args: previews.append(args))
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(previews), 10.0)

    cmd_id = rec.auto_zwo_exposure()
    assert cmd_id >= 0
    assert wait_until(lambda: rec.state()["zwo_settings"].get("exposure_us") == 5000, 10.0)
    assert rec.state()["camera_message"] == "Auto exposure: 5 ms"

    # During a running ZWO video, auto_zwo_exposure ends segment 0 and starts segment 1.
    rec.set_zwo_settings(exposure_us=20000)
    assert wait_until(lambda: rec.state()["zwo_settings"].get("exposure_us") == 20000)

    assert rec.start()
    session_folder = Path(rec.state()["folder"])
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    time.sleep(0.5)
    qapp.processEvents()

    assert rec.auto_zwo_exposure() >= 0
    assert wait_until(lambda: rec.state()["zwo_settings"].get("exposure_us") == 5000, 10.0)
    time.sleep(0.5)
    qapp.processEvents()

    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()

    zwo_dir = session_folder / "zwo"
    assert (zwo_dir / "segment_001.ser").is_file()
    seg1_meta = json.loads((zwo_dir / "segment_001.json").read_text(encoding="utf-8"))
    assert seg1_meta["settings"]["exposure_us"] == 5000


def test_auto_white_balance_tints_the_preview_and_persists(
    tmp_path, monkeypatch, qapp, capture_client
):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    capture_client.start("fake", extra_args=["--fake-red-scale", "0.5"])
    rec, _ = _zwo_recorder(qapp, capture_client)
    previews: list[object] = []
    rec.zwo_preview.connect(lambda *args: previews.append(args))
    rec.connect_zwo()
    assert wait_until(lambda: rec.state()["zwo_open"])
    assert wait_until(lambda: bool(previews), 10.0)

    cmd_id = rec.auto_zwo_white_balance()
    assert cmd_id >= 0
    assert wait_until(
        lambda: abs(rec.state()["zwo_settings"].get("wb_r", 0.0) - 2.0) <= 0.05, 10.0
    )
    assert rec.state()["camera_message"].startswith("Auto white balance: R \u00d72.0")
    saved_wb_r = rec.state()["zwo_settings"]["wb_r"]

    # Recorded frames remain raw (equal to FakeCamera with red_scale=0.5) whatever the WB.
    rec.set_zwo_settings(roi={"x": 0, "y": 0, "width": 64, "height": 32})
    assert wait_until(lambda: rec.state()["zwo_settings"].get("roi", {}).get("width") == 64)
    assert rec.start()
    session_folder = Path(rec.state()["folder"])
    assert rec.start_video()
    assert wait_until(lambda: rec.state()["zwo_recording"])
    time.sleep(0.5)
    qapp.processEvents()
    rec.stop_video()
    assert wait_until(lambda: not rec.state()["zwo_recording"])
    rec.stop()

    frames = _read_ser_frames(session_folder / "zwo" / "segment_000.ser")
    assert len(frames) >= 1
    k0 = _k_of_red_scaled(frames[0])
    for i, frame in enumerate(frames):
        np.testing.assert_array_equal(frame, _fake_frame_red_scaled(k0 + i, 64, 32, 0.5))

    # A new SessionRecorder built on the same settings store reads the same wb_r.
    rec.disconnect_zwo()
    client2 = CaptureClient()
    try:
        client2.start("fake", extra_args=["--fake-red-scale", "0.5"])
        rec2, _ = _zwo_recorder(qapp, client2)
        rec2.connect_zwo()
        assert wait_until(lambda: rec2.state()["zwo_open"])
        assert wait_until(lambda: "wb_r" in rec2.state()["zwo_settings"])
        assert rec2.state()["zwo_settings"]["wb_r"] == pytest.approx(saved_wb_r)

        rec2.reset_zwo_white_balance()
        assert rec2.state()["zwo_settings"]["wb_r"] == 1.0
        assert rec2.state()["zwo_settings"]["wb_b"] == 1.0
        stored, warnings = zwo_settings_store.load_settings()
        assert warnings == []
        assert stored.wb_r == 1.0
        assert stored.wb_b == 1.0
    finally:
        client2.shutdown()


def test_auto_requests_on_a_closed_camera_say_so(tmp_path, monkeypatch, qapp, capture_client):
    logs_dir = tmp_path / "logs"
    monkeypatch.setattr("rbl.services.session_recorder._logs_dir", lambda: str(logs_dir))
    monkeypatch.setattr(paths, "ZWO_DARKS_DIR", tmp_path / "zwo_darks")

    rec, _ = _zwo_recorder(qapp, capture_client)
    assert rec.auto_zwo_exposure() == -1
    text, level = _message(rec)
    assert "open" in text.lower()
    assert level == "warn"

    assert rec.auto_zwo_white_balance() == -1
    text2, level2 = _message(rec)
    assert "open" in text2.lower()
    assert level2 == "warn"
