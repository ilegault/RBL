"""
rest_tracker.py
Pure per-axis rest-pause tracker for Galil slit axes (ADR 0013 decision 1).

WHY THIS EXISTS
---------------
On 2026-12-18 axis D stalled on an out leg that started a fraction of a second
after a hard reverse-limit stop, grinding for ~55,400 counts. Automated routines
already rest for ``SC.REST_PAUSE_S`` (2.0 s) between commands (PR #281), but an
operator could still click Move or Jog on either the Stepper Motors tab or the
Overview right after a stop. Keeping this tracker pure Python with an injected
clock and no Qt lets the rest pause be verified without a poll thread, a
``QApplication``, or real time, while ``Beamline`` enforces it in one place so
no screen can bypass it.
"""
from collections.abc import Callable


class RestTracker:
    """Track when each slit axis last came to rest and how much pause remains."""

    def __init__(self, pause_s: float, clock: Callable[[], float]) -> None:
        self._pause_s = float(pause_s)
        self._clock = clock
        self._prev: dict[str, tuple[bool, int]] = {}
        self._rest_started: dict[str, float] = {}

    def observe(self, axis: str, moving: bool, pos: int) -> None:
        """Update pause state from one poll observation of ``axis``."""
        prev = self._prev.get(axis)
        self._prev[axis] = (moving, pos)
        if moving:
            self._rest_started.pop(axis, None)
            return
        if prev is None:
            return
        prev_moving, prev_pos = prev
        if prev_moving or pos != prev_pos:
            self._rest_started[axis] = self._clock()

    def remaining_s(self, axis: str) -> float:
        """Seconds remaining in ``axis``'s rest pause, or 0.0 when rested."""
        started = self._rest_started.get(axis)
        if started is None:
            return 0.0
        return max(0.0, self._pause_s - (self._clock() - started))

    def fraction(self, axis: str) -> float:
        """Progress through the rest pause: 0.0 just stopped, 1.0 rested."""
        if self._pause_s <= 0.0:
            return 1.0
        return max(0.0, min(1.0, 1.0 - self.remaining_s(axis) / self._pause_s))

    def forget(self) -> None:
        """Clear all history (e.g. on disconnect) so every axis counts as rested."""
        self._prev.clear()
        self._rest_started.clear()
