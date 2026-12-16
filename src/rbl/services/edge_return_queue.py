"""
edge_return_queue.py
Pure data model and scheduling rules for the test queue (edge-return and stroke runs).

WHY THIS EXISTS
---------------
An operator builds a test queue mixing edge-return and stroke-test runs and runs
them in sequence.  Keeping the row dataclasses, display formatting, stall
detection on a run's readings, and failed-axis skip rule here — with no Qt or
Galil imports — lets the queue's rules be tested directly without spinning up a
widget or mocking hardware.  The module and ``EdgeReturnQueueRow`` names stay to
keep the rename small.
"""
from collections.abc import Sequence
from dataclasses import dataclass

from rbl.config import hardware_config as SC


@dataclass(frozen=True)
class EdgeReturnQueueRow:
    """One queued edge-return run configuration."""

    axes: str
    approach_speed: int
    out_speed: int | None
    creep_mode: str
    cycles: int
    out_counts: int


@dataclass(frozen=True)
class StrokeQueueRow:
    """One queued stroke-test run configuration."""

    axes: str
    cycles: int


TestQueueRow = EdgeReturnQueueRow | StrokeQueueRow


def _axes_label(axes: str) -> str:
    if len(axes) == 1:
        return f"{axes} — {SC.AXIS_NAMES[axes]}"
    letters = "+".join(axes)
    names = " with ".join(SC.AXIS_NAMES[a] for a in axes)
    return f"{letters} — {names}"


def row_label(row: TestQueueRow) -> str:
    """Format a queue row for display in the queue list and console log."""
    axes_text = _axes_label(row.axes)
    if isinstance(row, StrokeQueueRow):
        return (
            f"{axes_text} · stroke test · "
            f"{SC.STROKE_TEST_SPEED_COUNTS_PER_SEC} cps · {row.cycles} cycles"
        )
    out_text = "at approach" if row.out_speed is None else f"{row.out_speed} cps"
    return (
        f"{axes_text} · {row.approach_speed} cps · out {out_text} · "
        f"{row.creep_mode} · {row.cycles} cycles · {row.out_counts} cts"
    )


def axes_to_run(row: TestQueueRow, failed_axes: set[str]) -> str:
    """Return ``row.axes`` with any axis in ``failed_axes`` removed, preserving order."""
    return "".join(axis for axis in row.axes if axis not in failed_axes)


def run_stalled(readings: Sequence[object]) -> bool:
    """Return True when ``readings`` is non-empty and its last item has a truthy ``stall``."""
    return bool(readings) and bool(getattr(readings[-1], "stall", False))
