"""Pure tests for the edge-return queue model and rules."""
from rbl.hardware.edge_return import EdgeReturnReading
from rbl.services.edge_return_queue import (
    EdgeReturnQueueRow,
    axes_to_run,
    row_label,
    run_stalled,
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


def test_run_stalled_reads_the_last_reading():
    assert run_stalled([]) is False
    assert run_stalled([
        EdgeReturnReading(1000, 1020),
        EdgeReturnReading(3000, 3000, stall=True),
    ]) is True
    assert run_stalled([
        EdgeReturnReading(3000, 3000, stall=True),
        EdgeReturnReading(1000, 1020, stall=False),
    ]) is False

    class Plain:
        pass

    assert run_stalled([Plain(), Plain()]) is False


def test_a_stroke_row_has_its_own_label():
    from rbl.services.edge_return_queue import StrokeQueueRow

    assert (
        row_label(StrokeQueueRow("AC", 10))
        == "A+C — X+ with Y+ · stroke test · 1800 cps · 10 cycles"
    )
    assert (
        row_label(StrokeQueueRow("A", 3))
        == "A — X+ · stroke test · 1800 cps · 3 cycles"
    )
    assert axes_to_run(StrokeQueueRow("BD", 5), {"B"}) == "D"
    assert axes_to_run(StrokeQueueRow("BD", 5), {"B", "D"}) == ""
