"""Pure tests for the edge-return queue model and rules."""
from rbl.services.edge_return_queue import (
    EdgeReturnQueueRow,
    axes_to_run,
    row_label,
)


def test_axes_to_run_leaves_out_failed_axes():
    row_b = EdgeReturnQueueRow(
        axes="B",
        approach_speed=58,
        out_speed=1800,
        creep_mode="sweep",
        cycles=10,
        out_counts=2000,
    )
    assert axes_to_run(row_b, {"B"}) == ""
    assert axes_to_run(row_b, set()) == "B"

    row_ac = EdgeReturnQueueRow(
        axes="AC",
        approach_speed=58,
        out_speed=1800,
        creep_mode="sweep",
        cycles=10,
        out_counts=2000,
    )
    assert axes_to_run(row_ac, {"C"}) == "A"

    assert (
        row_label(row_b)
        == "B — X- · 58 cps · out 1800 cps · sweep · 10 cycles · 2000 cts"
    )
    row_approach = EdgeReturnQueueRow(
        axes="B",
        approach_speed=58,
        out_speed=None,
        creep_mode="sweep",
        cycles=10,
        out_counts=2000,
    )
    assert "out at approach" in row_label(row_approach)
