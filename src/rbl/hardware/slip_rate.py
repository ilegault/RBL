"""
slip_rate.py
Offline analysis that turns stroke-test and edge-return CSVs into SlipRate entries.

WHY THIS EXISTS
---------------
Steppers on the slit jaws lose steps consistently by axis, speed and
direction.  Rather than recomputing rates inside the running app, the developer
runs this module offline over bench CSVs and pastes the printed entries into
``rbl.config.slit_calibration.SLIP_RATES`` (ADR 0012 decisions 4 and 5).

Sign convention (binding across the slit-home-drift effort):
  Counts are signed (out positive, in negative).  A positive ``rate`` means
  counts sent by the controller that the jaw did not move, so predicted drift
  is ``sum(counts_sent * rate)``.

Formulas (with true stroke ``S`` in counts, stalled cycles excluded):
  - Stroke test at 1800 cps:
      * out leg (cycle k >= 2): ``forward_stop_k - reverse_stop_{k-1}``,
        rate ``(leg - S) / S``.
      * in leg (cycle k): ``forward_stop_k - reverse_stop_k``,
        rate ``(leg - S) / S``.
  - Edge-return test at pass 900 cps and out 1800 cps (consecutive cycles
    (k-1, k) where neither has empty ``edge_counts`` and ``is_stall`` is false):
      * ``d = stop_k - stop_{k-1}``, ``L = edge_{k-1} + out_counts - stop_k``
        (counts the ``HM`` leg traveled).
      * The out leg adds ``+out_counts * out_rate_1800`` to drift and the
        ``HM`` leg adds ``-L * in_rate_900``, so
        ``d = out_counts * out_rate_1800 - L * in_rate_900``, giving
        ``in_rate_900 = (out_rate_1800 * out_counts - d) / L``.

SCOPE
-----
Pure math and file-reading CLI with no Qt and no Galil driver imports.
"""
import argparse
import csv
import statistics
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from rbl.config import hardware_config as SC
from rbl.config import slit_calibration
from rbl.config.slit_calibration import SlipRate, TrueStroke
from rbl.hardware.stall import is_stall


def stroke_leg_rates(
    rows: list[dict[str, str]],
    stroke_counts: float,
) -> tuple[list[float], list[float]]:
    """Return ``(out_rates, in_rates)`` per non-stalled leg from stroke-test rows."""
    ordered = sorted(rows, key=lambda r: int(r["cycle"]))
    by_cycle: dict[int, dict[str, str]] = {}
    for row in ordered:
        if row.get("stall", "").strip() == "1":
            continue
        by_cycle[int(row["cycle"])] = row

    out_rates: list[float] = []
    in_rates: list[float] = []
    for cycle, row in by_cycle.items():
        fwd_str = row.get("forward_stop_counts", "").strip()
        if not fwd_str:
            continue
        fwd = float(fwd_str)

        if cycle >= 2:
            prev = by_cycle.get(cycle - 1)
            if prev is not None:
                prev_rev_str = prev.get("reverse_stop_counts", "").strip()
                if prev_rev_str:
                    out_leg = fwd - float(prev_rev_str)
                    out_rates.append((out_leg - stroke_counts) / stroke_counts)

        rev_str = row.get("reverse_stop_counts", "").strip()
        if rev_str:
            in_leg = fwd - float(rev_str)
            in_rates.append((in_leg - stroke_counts) / stroke_counts)

    return out_rates, in_rates


def edge_return_in_rates_900(
    rows: list[dict[str, str]],
    out_rate_1800: float,
) -> list[float]:
    """Return per-cycle 900 cps in-rates from edge-return rows with 1800 cps out."""
    filtered = [
        row
        for row in rows
        if row.get("pass_speed_cps", "").strip() == "900"
        and row.get("out_speed_cps", "").strip() == "1800"
    ]
    ordered = sorted(filtered, key=lambda r: int(r["cycle"]))
    by_cycle = {int(row["cycle"]): row for row in ordered}

    rates: list[float] = []
    for cycle, cur in by_cycle.items():
        prev = by_cycle.get(cycle - 1)
        if prev is None:
            continue

        prev_edge_str = prev.get("edge_counts", "").strip()
        cur_edge_str = cur.get("edge_counts", "").strip()
        if not prev_edge_str or not cur_edge_str:
            continue

        prev_stop_str = prev.get("stop_counts", "").strip()
        cur_stop_str = cur.get("stop_counts", "").strip()
        out_counts_str = cur.get("out_counts", "").strip()
        if not prev_stop_str or not cur_stop_str or not out_counts_str:
            continue

        stop_prev = int(prev_stop_str)
        stop_cur = int(cur_stop_str)
        if is_stall(stop_prev, stop_cur):
            continue

        edge_prev = int(prev_edge_str)
        out_counts = int(out_counts_str)
        drift_delta = stop_cur - stop_prev
        hm_counts = edge_prev + out_counts - stop_cur
        rates.append((out_rate_1800 * out_counts - drift_delta) / hm_counts)

    return rates


def rate_entry(
    per_leg_rates: list[float],
    date: str,
    sources: tuple[str, ...],
) -> SlipRate | None:
    """Build a ``SlipRate`` from per-leg rates, or ``None`` when fewer than 2 legs."""
    if len(per_leg_rates) < 2:
        return None
    return SlipRate(
        rate=statistics.mean(per_leg_rates),
        spread=statistics.stdev(per_leg_rates),
        legs=len(per_leg_rates),
        date=date,
        sources=sources,
    )


def format_entry(key: tuple[str, int, str], entry: SlipRate) -> str:
    """Format one ``SLIP_RATES`` dict entry ready to paste into ``slit_calibration``."""
    axis, speed, direction = key
    return (
        f'    ("{axis}", {speed}, "{direction}"): '
        f"SlipRate(rate={entry.rate:.10f}, spread={entry.spread:.10f}, "
        f'legs={entry.legs}, date="{entry.date}", sources={entry.sources!r}),'
    )


def _read_classified_csv(
    path: Path,
) -> tuple[str | None, dict[str, list[dict[str, str]]]]:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        if "forward_stop_counts" in fieldnames:
            kind: str | None = "stroke"
        elif "stop_counts" in fieldnames and "out_counts" in fieldnames:
            kind = "edge"
        else:
            return None, {}
        rows = list(reader)

    by_axis: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        axis = row.get("axis", "").strip()
        if axis:
            by_axis.setdefault(axis, []).append(row)
    return kind, by_axis


def _emit_rate_entry(
    key: tuple[str, int, str],
    rates: list[float],
    sources: set[str],
    date_str: str,
) -> SlipRate | None:
    entry = rate_entry(rates, date_str, tuple(sorted(sources)))
    if entry is not None:
        print(format_entry(key, entry))
    else:
        axis, speed, direction = key
        print(f"# {axis} {speed} {direction}: fewer than 2 legs")
    return entry


def main(
    argv: list[str] | None = None,
    *,
    true_strokes: Mapping[str, TrueStroke] | None = None,
    slip_rates: Mapping[tuple[str, int, str], SlipRate] | None = None,
    today: date | None = None,
) -> int:
    """Read stroke-test and edge-return CSVs and print ``SLIP_RATES`` config entries."""
    parser = argparse.ArgumentParser(
        prog="python -m rbl.hardware.slip_rate",
        description="Compute slit slip-rate config entries from stroke-test and edge-return CSVs.",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Calibration date (YYYY-MM-DD); defaults to today.",
    )
    parser.add_argument("csv_files", nargs="+", metavar="CSV", help="CSV files to analyse.")
    args = parser.parse_args(argv)

    strokes = slit_calibration.TRUE_STROKES if true_strokes is None else true_strokes
    rates_table = slit_calibration.SLIP_RATES if slip_rates is None else slip_rates
    date_str = args.date if args.date is not None else (today or date.today()).isoformat()

    stroke_files: dict[str, list[tuple[str, list[dict[str, str]]]]] = {}
    edge_files: dict[str, list[tuple[str, list[dict[str, str]]]]] = {}
    for raw_path in args.csv_files:
        path = Path(raw_path)
        kind, by_axis = _read_classified_csv(path)
        if kind is None:
            print(f"# skipped {path.name}: not a stroke-test or edge-return CSV")
            continue
        target = stroke_files if kind == "stroke" else edge_files
        for axis, axis_rows in by_axis.items():
            target.setdefault(axis, []).append((path.name, axis_rows))

    for axis in SC.AXIS_LETTERS:
        ax_strokes = stroke_files.get(axis, [])
        ax_edges = edge_files.get(axis, [])
        if not ax_strokes and not ax_edges:
            continue

        out_rate_1800: float | None = None
        if ax_strokes and axis not in strokes:
            print(f"# {axis}: no true stroke in slit_calibration.TRUE_STROKES — 1800 rates skipped")
        else:
            out_rates: list[float] = []
            out_sources: set[str] = set()
            in_rates: list[float] = []
            in_sources: set[str] = set()
            if ax_strokes:
                stroke_counts = strokes[axis].mm * SC.STEPS_PER_MM[axis]
                for name, axis_rows in ax_strokes:
                    file_out, file_in = stroke_leg_rates(axis_rows, stroke_counts)
                    if file_out:
                        out_rates.extend(file_out)
                        out_sources.add(name)
                    if file_in:
                        in_rates.extend(file_in)
                        in_sources.add(name)

            out_entry = _emit_rate_entry((axis, 1800, "out"), out_rates, out_sources, date_str)
            if out_entry is not None:
                out_rate_1800 = out_entry.rate
            _emit_rate_entry((axis, 1800, "in"), in_rates, in_sources, date_str)

        if out_rate_1800 is None:
            existing = rates_table.get((axis, 1800, "out"))
            if existing is not None:
                out_rate_1800 = existing.rate

        if out_rate_1800 is None:
            print(f"# {axis} 900 in: no out rate at 1800 — skipped")
        else:
            rates_900: list[float] = []
            sources_900: set[str] = set()
            for name, axis_rows in ax_edges:
                file_900 = edge_return_in_rates_900(axis_rows, out_rate_1800)
                if file_900:
                    rates_900.extend(file_900)
                    sources_900.add(name)
            _emit_rate_entry((axis, 900, "in"), rates_900, sources_900, date_str)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
