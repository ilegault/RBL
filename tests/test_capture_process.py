"""
Acceptance tests for the ZWO Capture Process skeleton running on a fake camera.

WHY THIS EXISTS
---------------
ADR 0008 establishes that the ZWO camera is owned entirely by an external child
process (the Capture Process). The application controls it over a standard input/output
JSON contract. These tests exercise the child process from the outside, verifying
launch, protocol framing, absence of Qt, fake camera streaming, preview generation,
status reporting, settings snapping and reporting, and heartbeat lifecycle.
"""
from __future__ import annotations

import base64
import json
import os
import struct
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from rbl.hardware.capture_protocol import check_hello
from tests.capture_child import CaptureChild


@pytest.fixture
def capture_child(tmp_path: Path):
    children: list[CaptureChild] = []

    def _spawn(**kwargs) -> CaptureChild:
        child = CaptureChild(cwd=tmp_path, **kwargs)
        children.append(child)
        return child

    yield _spawn
    for c in children:
        c.kill()


def test_hello_first_and_stdout_is_only_protocol(capture_child) -> None:
    child: CaptureChild = capture_child()
    # Wait for hello
    hello = child.wait_for("hello", timeout=10.0)
    check_hello(hello)

    # First raw stdout line must decode to hello
    assert len(child.raw_stdout_lines) >= 1

    # Send open, set, preview
    rep_open = child.request({"type": "open", "camera_index": 0})
    assert rep_open["type"] == "ok"

    rep_set = child.request({"type": "set", "exposure_us": 10000})
    assert rep_set["type"] == "ok"

    rep_preview = child.request({"type": "preview", "mode": "auto", "brightness": 1.0})
    assert rep_preview["type"] == "ok"

    # Wait 3 s for status/preview traffic
    time.sleep(3.0)

    # Shut down cleanly
    rep_shut = child.request({"type": "shutdown"})
    assert rep_shut["type"] == "ok"
    child.wait_exit(timeout=10.0)

    # Every stdout line decoded without ProtocolError
    assert len(child.raw_stdout_lines) == len(child.all_messages)

    # The stderr lines contain camera opened: Fake ASI FAKE0001
    assert any("camera opened: Fake ASI FAKE0001" in line for line in child.stderr_lines)


def test_no_qt_is_loaded(capture_child) -> None:
    child: CaptureChild = capture_child(python_args=["-X", "importtime"])
    hello = child.wait_for("hello", timeout=10.0)
    check_hello(hello)

    rep_shut = child.request({"type": "shutdown"})
    assert rep_shut["type"] == "ok"
    code = child.wait_exit(timeout=10.0)
    assert code == 0

    assert not any("PySide6" in line for line in child.stderr_lines)


def test_open_status_and_preview(capture_child) -> None:
    child: CaptureChild = capture_child()
    child.wait_for("hello", timeout=10.0)

    rep = child.request({"type": "open", "camera_index": 0})
    assert rep["type"] == "ok"
    assert rep["model"] == "Fake ASI"
    assert rep["serial"] == "FAKE0001"
    assert rep["sensor_width"] == 1920
    assert rep["bayer_pattern"] == "RG"

    controls = rep["controls"]
    for k in ("Exposure", "Gain", "Offset", "BandWidth"):
        assert k in controls
        assert set(controls[k].keys()) >= {"min", "max", "default"}

    settings = rep["settings"]
    assert settings["exposure_us"] == 20000
    assert settings["gain"] == 100
    assert settings["bit_depth"] == 16
    assert settings["roi"] == {"x": 0, "y": 0, "width": 1920, "height": 1080}

    # Status arrives with every D2 field
    status = child.wait_for("status", timeout=10.0)
    expected_status_fields = {
        "acquired_fps",
        "frames_written",
        "frames_dropped_camera",
        "frames_dropped_queue",
        "recording",
        "segment",
        "bytes_per_hour",
        "disk_free_bytes",
        "sensor_temperature_c",
    }
    assert expected_status_fields.issubset(status.keys())

    # Preview arrives
    prev = child.wait_for("preview", timeout=10.0)
    assert prev["width"] <= 960
    jpeg_bytes = base64.b64decode(prev["jpeg_b64"])
    img = cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None
    h, w = img.shape[:2]
    assert w == prev["width"]
    assert h == prev["height"]

    child.request({"type": "shutdown"})
    child.wait_exit(timeout=10.0)


def test_set_snaps_and_reports_changes(capture_child) -> None:
    child: CaptureChild = capture_child()
    child.wait_for("hello", timeout=10.0)

    # set before open -> error not_open
    err = child.request({"type": "set", "exposure_us": 5000})
    assert err["type"] == "error"
    assert err["code"] == "not_open"

    child.request({"type": "open", "camera_index": 0})

    # set with roi {x: 1, y: 1, width: 101, height: 51} and exposure_us: 5000
    rep = child.request({
        "type": "set",
        "roi": {"x": 1, "y": 1, "width": 101, "height": 51},
        "exposure_us": 5000,
    })
    assert rep["type"] == "ok"
    assert rep["settings"]["roi"] == {"x": 0, "y": 0, "width": 96, "height": 50}
    assert rep["settings"]["exposure_us"] == 5000

    # Wait for events: settings_changed
    exp_evt = child.wait_for(
        "event",
        timeout=10.0,
        predicate=lambda m: (
            m.get("event") == "settings_changed"
            and "exposure_us: 20000 -> 5000" in m.get("detail", "")
        ),
    )
    assert exp_evt is not None

    roi_evt = child.wait_for(
        "event",
        timeout=10.0,
        predicate=lambda m: (
            m.get("event") == "settings_changed"
            and "roi: 0,0,1920,1080 -> 0,0,96,50" in m.get("detail", "")
        ),
    )
    assert roi_evt is not None

    # Next preview has roi width 96
    prev = child.wait_for(
        "preview",
        timeout=10.0,
        predicate=lambda m: m.get("roi", {}).get("width") == 96,
    )
    assert prev["roi"]["width"] == 96

    child.request({"type": "shutdown"})
    child.wait_exit(timeout=10.0)


def test_heartbeat_keeps_alive_and_its_loss_ends_the_process(capture_child) -> None:
    # 1. With --heartbeat-timeout-s 2, sending heartbeat every 0.5 s keeps child running for 5 s
    child1: CaptureChild = capture_child(extra_args=["--heartbeat-timeout-s", "2"])
    child1.wait_for("hello", timeout=10.0)

    start = time.monotonic()
    while time.monotonic() - start < 5.0:
        child1.send({"type": "heartbeat", "id": 0})
        time.sleep(0.5)

    assert child1.proc.poll() is None, "Child exited early while receiving heartbeats"

    # Then with stdin kept open and no more messages, exits 0 within 10 s
    code1 = child1.wait_exit(timeout=10.0)
    assert code1 == 0

    # 2. A second child whose stdin is closed exits 0 within 10 s
    child2: CaptureChild = capture_child(extra_args=["--heartbeat-timeout-s", "2"])
    child2.wait_for("hello", timeout=10.0)
    child2.close_stdin()
    code2 = child2.wait_exit(timeout=10.0)
    assert code2 == 0

    # 3. shutdown replies ok and the child exits 0 within 10 s
    child3: CaptureChild = capture_child(extra_args=["--heartbeat-timeout-s", "2"])
    child3.wait_for("hello", timeout=10.0)
    rep = child3.request({"type": "shutdown"})
    assert rep["type"] == "ok"
    code3 = child3.wait_exit(timeout=10.0)
    assert code3 == 0


# --- Recording (ticket 66) ---
# Every frame written is compared pixel for pixel with the formula FakeCamera uses;
# SER is parsed here with struct, never with rbl.hardware.ser_format.

W, H = 64, 32
ROI = {"x": 0, "y": 0, "width": W, "height": H}


@pytest.fixture
def child(tmp_path: Path):
    c = CaptureChild(cwd=tmp_path)
    c.wait_for("hello", timeout=10.0)
    yield c
    c.kill()


def _open(c: CaptureChild) -> None:
    assert c.request({"type": "open", "camera_index": 0})["type"] == "ok"
    rep = c.request({"type": "set", "roi": ROI, "exposure_us": 10000})
    assert rep["type"] == "ok"
    assert rep["settings"]["roi"] == ROI


def _start(c: CaptureChild, folder: Path, seg: int = 0, frame: int = 0) -> dict[str, Any]:
    return c.request({
        "type": "start_recording",
        "folder": str(folder),
        "session_t0_utc": "2026-01-01T00:00:00Z",
        "first_segment_index": seg,
        "first_frame_index": frame,
    })


def _expected(k: int) -> np.ndarray:
    x = np.arange(W, dtype=np.int64)
    y = np.arange(H, dtype=np.int64).reshape(-1, 1)
    return (((k * 7 + x + 3 * y) % 4096) << 4).astype(np.uint16)


def _k_of(frame: np.ndarray) -> int:
    pixel = int(frame[0, 0]) >> 4
    for k in range(4096):  # 7 is odd, so k -> (k*7) % 4096 is invertible
        if (k * 7) % 4096 == pixel:
            return k
    raise AssertionError("no k")


def read_ser(path: Path) -> tuple[dict[str, Any], list[np.ndarray], list[int]]:
    data = path.read_bytes()
    (file_id, _lu, color, little, width, height, depth, count) = struct.unpack_from(
        "<14s7i", data, 0
    )
    assert file_id == b"LUCAM-RECORDER"
    assert depth == 16
    size = width * height * 2
    frames = [
        np.frombuffer(data, dtype="<u2", count=width * height, offset=178 + i * size)
        .reshape(height, width)
        for i in range(count)
    ]
    trailer_at = 178 + count * size
    assert len(data) == trailer_at + 8 * count
    stamps = list(struct.unpack_from(f"<{count}q", data, trailer_at))
    return {"count": count, "color": color, "little": little}, frames, stamps


def read_log(path: Path) -> tuple[list[str], list[list[str]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    comments = [ln for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if not ln.startswith("#")]
    assert body[0] == (
        "frame_index,wall_utc,t_rel_s,segment,segment_frame,cup_position,"
        "alumina_position,photo"
    )
    return comments, [ln.split(",") for ln in body[1:]]


def _check_frames(frames: list[np.ndarray]) -> list[int]:
    ks = [_k_of(f) for f in frames]
    for f, k in zip(frames, ks):
        assert np.array_equal(f, _expected(k))
    return ks


def _events(c: CaptureChild) -> list[dict[str, Any]]:
    with c._lock:
        return [m for m in c.all_messages if m.get("type") == "event"]


def test_recording_writes_ser_frame_log_and_settings_record(child, tmp_path) -> None:
    _open(child)
    assert _start(child, tmp_path)["type"] == "ok"
    time.sleep(2.0)
    stop = child.request({"type": "stop_recording"})
    assert stop["type"] == "ok"

    zwo = tmp_path / "zwo"
    assert sorted(p.name for p in zwo.glob("segment_*.ser")) == ["segment_000.ser"]
    head, frames, stamps = read_ser(zwo / "segment_000.ser")
    assert head["count"] == len(frames) > 10
    # See ser_format.py BYTE ORDER FLAG: readers expect 0 for little-endian.
    assert head["color"] == 8 and head["little"] == 0
    _check_frames(frames)
    assert stamps == sorted(stamps)

    comments, rows = read_log(zwo / "frames.csv")
    assert len(comments) == 3
    assert len(rows) == len(frames)
    assert [int(r[4]) for r in rows] == list(range(len(rows)))
    assert [int(r[0]) for r in rows] == list(range(len(rows)))
    assert {r[3] for r in rows} == {"0"}

    rec = json.loads((zwo / "segment_000.json").read_text(encoding="utf-8"))
    assert rec["closed_reason"] == "stop"
    assert rec["frames"] == len(rows)
    assert rec["settings"]["roi"] == ROI
    assert rec["focus_preset"] is None
    assert not list(zwo.glob("*.part"))

    assert stop["next_segment_index"] == 1
    assert stop["next_frame_index"] == len(rows)
    assert stop["segments"] == ["segment_000.ser"]

    names = [e["event"] for e in _events(child)]
    wanted = ["recording_started", "segment_opened", "segment_closed", "recording_stopped"]
    positions = [names.index(n) for n in wanted]
    assert positions == sorted(positions)


def test_settings_change_mid_recording_starts_a_segment(child, tmp_path) -> None:
    _open(child)
    _start(child, tmp_path)
    time.sleep(1.0)
    assert child.request({"type": "set", "exposure_us": 12000})["type"] == "ok"
    time.sleep(1.0)
    child.request({"type": "stop_recording"})

    zwo = tmp_path / "zwo"
    assert sorted(p.name for p in zwo.glob("segment_*.ser")) == [
        "segment_000.ser",
        "segment_001.ser",
    ]
    rec0 = json.loads((zwo / "segment_000.json").read_text(encoding="utf-8"))
    rec1 = json.loads((zwo / "segment_001.json").read_text(encoding="utf-8"))
    assert rec0["settings"]["exposure_us"] == 10000
    assert rec1["settings"]["exposure_us"] == 12000
    assert rec0["closed_reason"] == "settings_change"
    assert rec1["closed_reason"] == "stop"

    _, rows = read_log(zwo / "frames.csv")
    segs = [int(r[3]) for r in rows]
    assert segs == sorted(segs) and set(segs) == {0, 1}
    for n in (0, 1):
        _, frames, _ = read_ser(zwo / f"segment_{n:03d}.ser")
        _check_frames(frames)
    details = [e["detail"] for e in _events(child) if e["event"] == "settings_changed"]
    assert "exposure_us: 10000 -> 12000" in details


def test_keep_one_in_three(child, tmp_path) -> None:
    _open(child)
    assert child.request({"type": "set", "keep_one_in_n": 3})["type"] == "ok"
    _start(child, tmp_path)
    time.sleep(2.0)
    child.request({"type": "stop_recording"})

    _, frames, _ = read_ser(tmp_path / "zwo" / "segment_000.ser")
    ks = _check_frames(frames)
    assert len(ks) > 3
    assert all(k % 3 == 0 for k in ks)
    assert [b - a for a, b in zip(ks, ks[1:])] == [3] * (len(ks) - 1)
    rec = json.loads((tmp_path / "zwo" / "segment_000.json").read_text(encoding="utf-8"))
    assert rec["frames_dropped_queue"] == 0
    assert rec["settings"]["keep_one_in_n"] == 3


def test_second_run_continues_numbering(child, tmp_path) -> None:
    _open(child)
    _start(child, tmp_path)
    time.sleep(1.0)
    first = child.request({"type": "stop_recording"})
    _start(child, tmp_path, first["next_segment_index"], first["next_frame_index"])
    time.sleep(1.0)
    second = child.request({"type": "stop_recording"})

    zwo = tmp_path / "zwo"
    assert second["segments"] == ["segment_001.ser"]
    assert (zwo / "segment_001.ser").exists()
    text = (zwo / "frames.csv").read_text(encoding="utf-8")
    assert text.count("frame_index,wall_utc") == 1
    _, rows = read_log(zwo / "frames.csv")
    assert [int(r[0]) for r in rows] == list(range(len(rows)))
    assert second["next_frame_index"] == len(rows)
    assert {r[3] for r in rows} == {"0", "1"}


def test_beamline_cup_position_lands_in_the_frame_log(child, tmp_path) -> None:
    assert _start(child, tmp_path)["code"] == "not_open"
    _open(child)
    assert child.request({"type": "stop_recording"})["code"] == "not_recording"
    _start(child, tmp_path)
    time.sleep(0.5)
    for label in ("IN", "OUT"):
        rep = child.request(
            {"type": "beamline", "cup_position": label, "alumina_position": ""}
        )
        assert rep["type"] == "ok"
        time.sleep(0.5)
    assert _start(child, tmp_path)["code"] == "already_recording"
    assert child.request({"type": "close"})["code"] == "recording"
    child.request({"type": "stop_recording"})

    _, rows = read_log(tmp_path / "zwo" / "frames.csv")
    cups = [r[5] for r in rows]
    assert cups[0] == "UNKNOWN"
    first_in = cups.index("IN")
    first_out = cups.index("OUT")
    assert set(cups[:first_in]) == {"UNKNOWN"}
    assert set(cups[first_in:first_out]) == {"IN"}
    assert set(cups[first_out:]) == {"OUT"}


def read_fits(path: Path) -> tuple[dict[str, Any], np.ndarray]:
    """Minimal FITS primary-HDU reader (uint16 via BZERO, or float32)."""
    raw = path.read_bytes()
    assert len(raw) % 2880 == 0
    cards: dict[str, Any] = {}
    pos = 0
    while True:
        card = raw[pos : pos + 80].decode("ascii")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            break
        if card[8:10] == "= ":
            val = card[10:].split(" / ")[0].strip()
            if val.startswith("'"):
                cards[key] = val.strip("'").rstrip()
            elif val in ("T", "F"):
                cards[key] = val == "T"
            else:
                cards[key] = float(val) if any(c in val for c in ".eE") else int(val)
    data_at = ((pos + 2879) // 2880) * 2880
    w, h = cards["NAXIS1"], cards["NAXIS2"]
    if cards["BITPIX"] == 16:
        arr = np.frombuffer(raw, dtype=">i2", count=w * h, offset=data_at)
        arr = (arr.astype(np.int32) + int(cards["BZERO"])).astype(np.uint16)
    else:
        assert cards["BITPIX"] == -32
        arr = np.frombuffer(raw, dtype=">f4", count=w * h, offset=data_at).astype(np.float32)
    return cards, arr.reshape(h, w)


def _photo(c: CaptureChild, folder: Path, burst: int) -> dict[str, Any]:
    return c.request({"type": "photo", "folder": str(folder), "burst": burst})


def test_photo_burst_during_recording(child, tmp_path) -> None:
    _open(child)
    assert child.request({"type": "set", "keep_one_in_n": 3})["type"] == "ok"
    _start(child, tmp_path)
    time.sleep(0.5)
    photos = tmp_path / "photos"
    rep = _photo(child, photos, 3)
    assert rep["type"] == "ok"
    names = [f"zwo_photo_000_{k}.fits" for k in range(3)]
    assert [Path(f).name for f in rep["files"]] == names
    assert all(Path(f).is_absolute() for f in rep["files"])
    time.sleep(0.5)
    child.request({"type": "stop_recording"})

    ks = []
    for n in names:
        cards, data = read_fits(photos / n)
        assert np.array_equal(data, _expected(_k_of(data)))
        ks.append(_k_of(data))
        assert cards["EXPTIME"] == 0.01
        assert cards["XOFFSET"] == 0
        assert cards["BAYERPAT"] == "RG"
    assert ks[1] == ks[0] + 1 and ks[2] == ks[0] + 2  # keep 1 in N was ignored

    zwo = tmp_path / "zwo"
    assert [p.name for p in zwo.glob("segment_*.ser")] == ["segment_000.ser"]
    _, frames, _ = read_ser(zwo / "segment_000.ser")
    _, rows = read_log(zwo / "frames.csv")
    by_k = {_k_of(f): r[7] for f, r in zip(frames, rows)}
    named = {k: n for k, n in by_k.items() if n}
    assert named  # a burst of three consecutive k always contains a multiple of 3
    for k, n in by_k.items():
        if k in ks:
            assert n == names[ks.index(k)]
        else:
            assert n == ""
    assert any(e["event"] == "photo" and e["detail"] == ", ".join(names) for e in _events(child))


def test_photo_numbering_continues(child, tmp_path) -> None:
    _open(child)
    photos = tmp_path / "photos"
    first = _photo(child, photos, 1)
    assert Path(first["files"][0]).name == "zwo_photo_000_0.fits"
    second = _photo(child, photos, 1)
    assert Path(second["files"][0]).name == "zwo_photo_001_0.fits"
    keep = photos / "zwo_photo_000_0.fits"
    before = (keep.read_bytes(), os.stat(keep).st_mtime_ns)

    (photos / "zwo_photo_007_0.fits").write_bytes(b"x")
    third = _photo(child, photos, 2)
    assert [Path(f).name for f in third["files"]] == [
        "zwo_photo_008_0.fits",
        "zwo_photo_008_1.fits",
    ]
    assert (keep.read_bytes(), os.stat(keep).st_mtime_ns) == before
    assert (photos / "zwo_photo_007_0.fits").read_bytes() == b"x"


def test_take_darks(child, tmp_path) -> None:
    _open(child)
    _start(child, tmp_path)
    assert child.request({"type": "take_darks", "folder": str(tmp_path / "d"), "frames": 4})[
        "code"
    ] == "recording"
    child.request({"type": "stop_recording"})

    rep = child.request({"type": "take_darks", "folder": str(tmp_path / "d"), "frames": 4})
    assert rep["type"] == "ok"
    path = Path(rep["file"])
    assert path.is_absolute()
    assert path.parent == tmp_path / "d" / "FAKE0001"
    assert path.name.startswith("dark_exp10000us_gain100_raw16_x0y0w64h32_")
    cards, data = read_fits(path)
    assert data.dtype == np.float32 and cards["NCOMBINE"] == 4
    matched = False
    for k0 in range(4096):
        mean = np.mean([_expected(k0 + i).astype(np.float64) for i in range(4)], axis=0)
        if np.allclose(data, mean, atol=1e-3):
            matched = True
            break
    assert matched
    assert any(e["event"] == "darks_saved" and e["detail"] == path.name for e in _events(child))


def test_stills_need_an_open_camera(child, tmp_path) -> None:
    assert _photo(child, tmp_path / "p", 1)["code"] == "not_open"
    rep = child.request({"type": "take_darks", "folder": str(tmp_path / "d"), "frames": 2})
    assert rep["code"] == "not_open"


# --- How a recording ends (ticket 67) ---


def _record_dir_files(tmp_path: Path) -> tuple[Path, list[Path]]:
    zwo = tmp_path / "zwo"
    return zwo, sorted(zwo.glob("segment_*.ser"))


def _records(zwo: Path) -> list[dict[str, Any]]:
    return [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(zwo.glob("segment_*.json"))
    ]


def test_size_limit_rolls_segments(tmp_path) -> None:
    limit = 178 + 10 * W * H * 2
    c = CaptureChild(cwd=tmp_path, extra_args=["--segment-max-bytes", str(limit)])
    try:
        c.wait_for("hello", timeout=10.0)
        _open(c)
        assert _start(c, tmp_path)["type"] == "ok"
        time.sleep(2.0)
        assert c.request({"type": "stop_recording"})["type"] == "ok"
        zwo, sers = _record_dir_files(tmp_path)
        assert len(sers) >= 3
        total = 0
        for s in sers:
            assert s.stat().st_size <= limit
            head, frames, _ = read_ser(s)
            assert head["count"] == len(frames) > 0
            total += len(frames)
        recs = _records(zwo)
        assert [r["closed_reason"] for r in recs[:-1]] == ["size_limit"] * (len(recs) - 1)
        assert recs[-1]["closed_reason"] == "stop"
        _, rows = read_log(zwo / "frames.csv")
        assert [int(r[0]) for r in rows] == list(range(total))
    finally:
        c.kill()


def test_low_disk_refuses_to_start(tmp_path) -> None:
    c = CaptureChild(cwd=tmp_path, extra_args=["--disk-stop-bytes", str(10**18)])
    try:
        c.wait_for("hello", timeout=10.0)
        _open(c)
        rep = _start(c, tmp_path)
        assert rep["type"] == "error" and rep["code"] == "low_disk"
        assert not list((tmp_path / "zwo").glob("segment_*.ser"))
    finally:
        c.kill()


def test_camera_lost_leaves_a_readable_recording(tmp_path) -> None:
    c = CaptureChild(cwd=tmp_path, extra_args=["--fake-fail-after", "40"])
    try:
        c.wait_for("hello", timeout=10.0)
        _open(c)
        assert _start(c, tmp_path)["type"] == "ok"
        c.wait_for("event", timeout=15.0, predicate=lambda m: m["event"] == "camera_lost")
        c.wait_for("event", timeout=5.0, predicate=lambda m: m["event"] == "recording_stopped")
        zwo = tmp_path / "zwo"
        assert _records(zwo)[-1]["closed_reason"] == "camera_lost"
        head, frames, _ = read_ser(zwo / "segment_000.ser")
        _, rows = read_log(zwo / "frames.csv")
        assert head["count"] == len(frames) == len(rows) > 0
        assert c.request({"type": "set", "exposure_us": 12000})["code"] == "not_open"
        assert c.proc.poll() is None
    finally:
        c.kill()


@pytest.mark.parametrize("how", ["heartbeat", "shutdown"])
def test_heartbeat_loss_closes_files_and_exits(tmp_path, how) -> None:
    c = CaptureChild(cwd=tmp_path, extra_args=["--heartbeat-timeout-s", "2"])
    try:
        c.wait_for("hello", timeout=10.0)
        _open(c)
        assert _start(c, tmp_path)["type"] == "ok"
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            c.send({"type": "heartbeat", "id": 0})
            time.sleep(0.3)
        if how == "shutdown":
            assert c.request({"type": "shutdown"})["type"] == "ok"
        assert c.wait_exit(timeout=10.0) == 0
        zwo = tmp_path / "zwo"
        want = "heartbeat_lost" if how == "heartbeat" else "shutdown"
        assert _records(zwo)[-1]["closed_reason"] == want
        head, frames, _ = read_ser(zwo / "segment_000.ser")
        _, rows = read_log(zwo / "frames.csv")
        assert head["count"] == len(frames) == len(rows) > 0
    finally:
        c.kill()


def test_killed_process_keeps_counted_frames(tmp_path) -> None:
    c = CaptureChild(cwd=tmp_path)
    try:
        c.wait_for("hello", timeout=10.0)
        _open(c)
        assert _start(c, tmp_path)["type"] == "ok"
        end = time.monotonic() + 5.5
        while time.monotonic() < end:
            c.send({"type": "heartbeat", "id": 0})
            time.sleep(0.5)
        c.kill()
        data = (tmp_path / "zwo" / "segment_000.ser").read_bytes()
        count = struct.unpack_from("<i", data, 38)[0]
        assert count > 0
        size = W * H * 2
        assert len(data) >= 178 + count * size
        for i in range(count):
            f = np.frombuffer(data, dtype="<u2", count=W * H, offset=178 + i * size)
            f = f.reshape(H, W)
            assert np.array_equal(f, _expected(_k_of(f)))
    finally:
        c.kill()


# --- Ticket 98: fake-camera seams for Open failure cases ---


def test_fake_cameras_empty_sends_an_empty_hello(capture_child) -> None:
    child: CaptureChild = capture_child(extra_args=["--fake-cameras-empty"])
    hello = child.wait_for("hello", timeout=10.0)
    assert hello.get("cameras") == []
    check_hello(hello)


def test_fake_fatal_is_the_only_line_and_exits_1(capture_child) -> None:
    child: CaptureChild = capture_child(
        extra_args=["--fake-fatal", "zwoasi.init failed: bad DLL"]
    )
    code = child.wait_exit(timeout=10.0)
    assert code == 1
    assert child.all_messages == [{"type": "fatal", "message": "zwoasi.init failed: bad DLL"}]


def test_fake_no_hello_waits_for_stdin_to_close(capture_child) -> None:
    child: CaptureChild = capture_child(extra_args=["--fake-no-hello"])
    time.sleep(1.0)
    assert len(child.all_messages) == 0
    assert child.proc.poll() is None
    child.close_stdin()
    code = child.wait_exit(timeout=10.0)
    assert code == 0
    assert len(child.all_messages) == 0


def test_fake_open_delay_delays_the_open_reply(capture_child) -> None:
    child: CaptureChild = capture_child(extra_args=["--fake-open-delay-s", "1.0"])
    child.wait_for("hello", timeout=10.0)
    t0 = time.monotonic()
    rep = child.request({"type": "open", "camera_index": 0})
    dt = time.monotonic() - t0
    assert rep["type"] == "ok"
    assert dt >= 1.0


@pytest.mark.parametrize(
    "flag",
    [
        ["--fake-cameras-empty"],
        ["--fake-fatal", "zwoasi.init failed: bad DLL"],
        ["--fake-no-hello"],
        ["--fake-open-delay-s", "1.0"],
        ["--fake-no-frames"],
        ["--fake-red-scale", "0.5"],
    ],
)
def test_fake_flags_need_the_fake_camera(capture_child, tmp_path: Path, flag: list[str]) -> None:
    dll_path = tmp_path / "x.dll"
    child: CaptureChild = capture_child(
        extra_args=["--camera", "zwo", "--sdk-dll", str(dll_path), *flag]
    )
    code = child.wait_exit(timeout=10.0)
    assert code == 2
    assert len(child.raw_stdout_lines) == 0
    stderr_text = "\n".join(child.stderr_lines)
    assert "need --camera fake" in stderr_text


def test_auto_exposure_suggests_without_applying(child) -> None:
    from rbl.hardware.auto_adjust import suggest_exposure_us

    assert child.request({"type": "open", "camera_index": 0})["type"] == "ok"
    child.wait_for("preview", timeout=10.0)

    rep = child.request({"type": "auto_exposure"})
    assert rep["type"] == "ok"
    assert rep["exposure_us"] == 5000

    x = np.arange(1920, dtype=np.int64)
    y = np.arange(1080, dtype=np.int64).reshape(-1, 1)
    frame0 = (((x + 3 * y) % 4096) << 4).astype(np.uint16)
    assert rep["exposure_us"] == suggest_exposure_us(frame0, 16, 20000, 32, 2_000_000_000)

    set_rep = child.request({"type": "set", "keep_one_in_n": 1})
    assert set_rep["type"] == "ok"
    assert set_rep["settings"]["exposure_us"] == 20000


def test_auto_white_balance_reads_the_frames_colour(capture_child) -> None:
    child: CaptureChild = capture_child(extra_args=["--fake-red-scale", "0.5"])
    child.wait_for("hello", timeout=10.0)
    assert child.request({"type": "open", "camera_index": 0})["type"] == "ok"
    child.wait_for("preview", timeout=10.0)

    rep = child.request({"type": "auto_white_balance"})
    assert rep["type"] == "ok"
    assert abs(rep["wb_r"] - 2.0) <= 0.05
    assert abs(rep["wb_b"] - 1.0) <= 0.05


def test_auto_commands_refuse_before_open_and_before_a_frame(capture_child) -> None:
    child_unopened: CaptureChild = capture_child()
    child_unopened.wait_for("hello", timeout=10.0)
    for cmd_type in ("auto_exposure", "auto_white_balance"):
        rep = child_unopened.request({"type": cmd_type})
        assert rep["type"] == "error"
        assert rep["code"] == "not_open"

    child_no_frames: CaptureChild = capture_child(extra_args=["--fake-no-frames"])
    child_no_frames.wait_for("hello", timeout=10.0)
    assert child_no_frames.request({"type": "open", "camera_index": 0})["type"] == "ok"
    for cmd_type in ("auto_exposure", "auto_white_balance"):
        rep = child_no_frames.request({"type": cmd_type})
        assert rep["type"] == "error"
        assert rep["code"] == "no_frame"


def test_preview_white_balance_tints_only_the_preview(child, tmp_path: Path) -> None:
    _open(child)

    def _mean_rb(preview_msg: dict[str, Any]) -> tuple[float, float]:
        jpg = base64.b64decode(preview_msg["jpeg_b64"])
        bgr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        assert bgr is not None
        return float(bgr[..., 2].mean()), float(bgr[..., 0].mean())

    def _next_preview_after() -> dict[str, Any]:
        with child._lock:
            seen = sum(1 for m in child.all_messages if m.get("type") == "preview")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with child._lock:
                previews = [m for m in child.all_messages if m.get("type") == "preview"]
            if len(previews) > seen:
                return previews[-1]
            time.sleep(0.05)
        raise TimeoutError("no new preview arrived")

    rep_tint = child.request(
        {"type": "preview", "mode": "linear", "brightness": 1.0, "wb_r": 4.0, "wb_b": 0.25}
    )
    assert rep_tint["type"] == "ok"
    tinted = _next_preview_after()
    r_tinted, b_tinted = _mean_rb(tinted)
    assert r_tinted >= 2.0 * b_tinted

    rep_neutral = child.request(
        {"type": "preview", "mode": "linear", "brightness": 1.0, "wb_r": 1.0, "wb_b": 1.0}
    )
    assert rep_neutral["type"] == "ok"
    neutral = _next_preview_after()
    r_neut, b_neut = _mean_rb(neutral)
    assert 0.8 <= (r_neut / b_neut) <= 1.25

    assert _start(child, tmp_path)["type"] == "ok"
    time.sleep(1.5)
    stop = child.request({"type": "stop_recording"})
    assert stop["type"] == "ok"
    _, frames, _ = read_ser(tmp_path / "zwo" / "segment_000.ser")
    assert len(frames) > 0
    _check_frames(frames)

