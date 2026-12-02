"""
Tests for Capture Process heartbeat silence counting (ticket 181).

WHY THIS EXISTS
---------------
PR 245's first CI run failed because a paused Capture Process counted the
pause as heartbeat silence and ended itself while heartbeats were already
waiting. These tests verify that only time spent listening between main-loop
passes counts toward heartbeat silence, capped at one heartbeat interval per
pass.
"""
from __future__ import annotations

import logging
import threading
import time

from rbl.capture.camera import FakeCamera
from rbl.capture.process import CaptureProcess


class _Clock:
    def __init__(self, initial: float = 0.0) -> None:
        self.t = initial

    def __call__(self) -> float:
        return self.t


def _wait_for_hello(sent: list[dict], timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if any(m.get("type") == "hello" for m in list(sent)):
            return
        time.sleep(0.02)
    raise AssertionError("hello message did not appear within timeout")


def test_a_listening_gap_counts_at_most_one_second() -> None:
    from rbl.capture.process import counted_silence_s

    assert counted_silence_s(0.02) == 0.02
    assert counted_silence_s(1.0) == 1.0
    assert counted_silence_s(30.0) == 1.0
    assert counted_silence_s(-0.5) == 0.0


def test_a_pause_before_the_loop_starts_is_not_heartbeat_silence(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="rbl.capture")
    clock = _Clock(0.0)
    sent: list[dict] = []
    proc = CaptureProcess(
        send=sent.append,
        camera=FakeCamera(),
        monotonic=clock,
        heartbeat_timeout_s=10.0,
    )
    clock.t = 30.0
    t = threading.Thread(target=proc.run, daemon=True)
    t.start()
    try:
        _wait_for_hello(sent)
        time.sleep(0.5)
        assert t.is_alive()
        assert "Heartbeat timed out" not in caplog.text
    finally:
        proc.queue_command({"type": "shutdown", "id": 9})
        t.join(timeout=10.0)


def test_a_pause_while_listening_counts_one_second_and_silence_still_ends_it(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="rbl.capture")
    clock = _Clock(0.0)
    sent: list[dict] = []
    proc = CaptureProcess(
        send=sent.append,
        camera=FakeCamera(),
        monotonic=clock,
        heartbeat_timeout_s=10.0,
    )
    t = threading.Thread(target=proc.run, daemon=True)
    t.start()
    try:
        _wait_for_hello(sent)
        clock.t += 30.0
        time.sleep(0.3)
        assert t.is_alive()

        for _ in range(32):
            clock.t += 0.25
            time.sleep(0.05)

        assert t.is_alive()
        assert "Heartbeat timed out" not in caplog.text

        deadline = time.monotonic() + 10.0
        while t.is_alive() and time.monotonic() < deadline:
            clock.t += 0.25
            time.sleep(0.05)

        assert not t.is_alive()
        assert "Heartbeat timed out (10.0 s)" in caplog.text
    finally:
        proc.queue_command({"type": "shutdown", "id": 9})
        t.join(timeout=10.0)
