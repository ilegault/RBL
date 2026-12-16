"""
estimated_drift.py
Pure accumulator tracking how far a slit jaw has drifted from commanded zero.

WHY THIS EXISTS
---------------
Between homes, each slit move loses (or gains) a consistent fraction of its
commanded counts depending on axis, speed and direction.  Once calibrated slip
rates exist in ``rbl.config.slit_calibration``, summing
``counts_sent * rate`` over every completed move since the last zero predicts
the jaw's current drift without waiting for the next home (ADR 0012 decision 6).

Any state where the prediction cannot be backed up—before the first zero, after
a stall or unexpected motion, at any non-default speed other than a home, or when
a needed slip rate is missing—makes the estimate unknown (``None``) until the
next ``reset()``.  Travel since the last zero is always accumulated by
``(speed_cps, direction)`` so the homing log records what the axis actually did.

SCOPE
-----
Pure math with no Qt and no Galil driver imports.
"""
from collections.abc import Mapping
from dataclasses import dataclass

from rbl.config import hardware_config as SC
from rbl.config.slit_calibration import SlipRate


@dataclass(frozen=True)
class DriftEstimate:
    """Predicted jaw drift from commanded zero and its linear spread, in counts."""

    counts: float
    spread_counts: float


class EstimatedDrift:
    """Per-axis accumulator for estimated drift and per-bucket travel."""

    def __init__(
        self,
        axis: str,
        rates: Mapping[tuple[str, int, str], SlipRate],
    ) -> None:
        self._axis = axis
        self._rates = rates
        self._known = False
        self._drift = 0.0
        self._spread = 0.0
        self._travel: dict[tuple[int, str], int] = {}

    def reset(self) -> None:
        """Zero the drift, spread and travel at a home or user zero."""
        self._known = True
        self._drift = 0.0
        self._spread = 0.0
        self._travel.clear()

    def invalidate(self) -> None:
        """Mark the drift unknown until the next reset, keeping recorded travel."""
        self._known = False

    def feed(self, counts_sent: int, speed_cps: int) -> None:
        """Record a completed motion of signed ``counts_sent`` at ``speed_cps``."""
        if counts_sent == 0:
            return

        direction = "out" if counts_sent > 0 else "in"
        bucket = (speed_cps, direction)
        self._travel[bucket] = self._travel.get(bucket, 0) + abs(counts_sent)

        if not self._known:
            return
        if speed_cps != SC.DEFAULT_SPEED_COUNTS_PER_SEC:
            self._known = False
            return

        rate = self._rates.get((self._axis, speed_cps, direction))
        if rate is None:
            self._known = False
            return

        self._drift += counts_sent * rate.rate
        self._spread += abs(counts_sent) * rate.spread

    def estimate(self) -> DriftEstimate | None:
        """Return the current drift estimate, or ``None`` if unknown."""
        if not self._known:
            return None
        return DriftEstimate(self._drift, self._spread)

    def travel(self) -> dict[tuple[int, str], int]:
        """Return a copy of accumulated absolute counts keyed by ``(speed, direction)``."""
        return dict(self._travel)


def format_travel(travel: Mapping[tuple[int, str], int]) -> str:
    """Format travel buckets as ``'<speed> <direction> <counts>; ...'``."""
    items = sorted(
        travel.items(),
        key=lambda item: (-item[0][0], 0 if item[0][1] == "out" else 1, item[0][1]),
    )
    return "; ".join(f"{speed} {direction} {counts}" for (speed, direction), counts in items)
