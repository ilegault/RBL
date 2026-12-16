"""
edge_return_queue.py
Pure data model and scheduling rules for the edge-return test queue.

WHY THIS EXISTS
---------------
An operator builds an edge-return queue of axis/speed/creep configurations and
runs them in sequence.  Keeping the row dataclass, display formatting, stall
detection on a run's readings, and failed-axis skip rule here — with no Qt or
Galil imports — lets the queue's rules be tested directly without spinning up a
widget or mocking hardware.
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


def row_label(row: EdgeReturnQueueRow) -> str:
    """Format a queue row for display in the queue list and console log."""
    if len(row.axes) == 1:
        axes_text = f"{row.axes} — {SC.AXIS_NAMES[row.axes]}"
    else:
        letters = "+".join(row.axes)
        names = " with ".join(SC.AXIS_NAMES[a] for a in row.axes)
        axes_text = f"{letters} — {names}"
    out_text = "at approach" if row.out_speed is None else f"{row.out_speed} cps"
    return (
        f"{axes_text} · {row.approach_speed} cps · out {out_text} · "
        f"{row.creep_mode} · {row.cycles} cycles · {row.out_counts} cts"
    )


def axes_to_run(row: EdgeReturnQueueRow, failed_axes: set[str]) -> str:
    """Return ``row.axes`` with any axis in ``failed_axes`` removed, preserving order."""
    return "".join(axis for axis in row.axes if axis not in failed_axes)


def run_stalled(readings: Sequence[object]) -> bool:
    """Return True when ``readings`` is non-empty and its last item has a truthy ``stall``."""
    return bool(readings) and bool(getattr(readings[-1], "stall", False))
