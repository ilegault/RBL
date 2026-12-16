# 200: Slip-rate analysis

**Status:** done

**Runner:** any

**Auto-merge:** yes

**Blocked by:** 199 (`SlipRate`, `TrueStroke`, the config tables, the sign convention)

**Spec:** `.scratch/slit-home-drift/spec.md` (user stories 29, 30, 31, 32; Implementation Decisions: "Slip-rate analysis")
**Binding:** `docs/adr/0012-slits-homed-once-drift-measured-not-gated.md` (decisions 4 and 5), `docs/adr/0001-tests-first-and-no-muted-failures.md`

**Read first:** `src/rbl/config/slit_calibration.py` and `src/rbl/hardware/estimated_drift.py` (ticket 199: the sign convention in its ticket text is binding here), `src/rbl/hardware/edge_return.py` (pure analysis to copy), `src/rbl/hardware/stall.py`, `src/rbl/services/edge_return_writer.py` (`CSV_COLUMNS`: the edge-return file this reads). The stroke-test CSV columns are fixed by ticket 197: `axis, slit, speed_cps, cycle, forward_stop_counts, forward_stop_code, reverse_stop_counts, reverse_stop_code, stall, paired_axis, cycle_end_time, run_end_reason` (`stall` is `"1"` or `"0"`, and a missing value is an empty cell). This ticket does not import ticket 197's writer.

## What to build

Glossary terms: **Slip rate**, **True stroke**, **Stroke test**, **Edge-return test**, **Stall** (`CONTEXT.md`).

The developer runs this himself, reads the output, and pastes it into `slit_calibration.SLIP_RATES`. The app never recomputes a rate.

New `src/rbl/hardware/slip_rate.py`. Pure functions, plus a `main` that reads files and prints. The module docstring states the formulas and the sign convention.

1. `def stroke_leg_rates(rows: list[dict[str, str]], stroke_counts: float) -> tuple[list[float], list[float]]` takes one stroke-test file's rows (as `csv.DictReader` gives them) and returns `(out_rates, in_rates)`, per leg. Rows are ordered by `int(cycle)`. A row whose `stall` is `"1"` is left out, along with any leg that uses it.
   - **out** leg for cycle k ≥ 2: `forward_stop_k - reverse_stop_{k-1}`, rate `(leg - S) / S`.
   - **in** leg for cycle k: `forward_stop_k - reverse_stop_k` (rows with an empty reverse cell have none), rate `(leg - S) / S`.
2. `def edge_return_in_rates_900(rows: list[dict[str, str]], out_rate_1800: float) -> list[float]` takes one edge-return file's rows and uses only rows with `pass_speed_cps == "900"` and `out_speed_cps == "1800"`. For each consecutive pair of cycles (k-1, k) where neither has an empty `edge_counts` and `is_stall(stop_{k-1}, stop_k)` is false:
   `d = stop_k - stop_{k-1}`, `L = edge_{k-1} + out_counts - stop_k` (the counts the HM leg traveled), rate `= (out_rate_1800 * out_counts - d) / L`.
   This follows from the sign convention: the out leg adds `out_counts * out_rate` to the drift, and the HM leg adds `-L * in_rate`, so `d = out_counts * out_rate - L * in_rate`. The spec's prose wrote `(d - out_rate * out_counts) / L`, which is the same quantity with the opposite sign. This formula is the binding one. The release-edge creep's few counts are ignored.
3. `def rate_entry(per_leg_rates: list[float], date: str, sources: tuple[str, ...]) -> SlipRate | None`: `None` when fewer than 2 legs. Otherwise `SlipRate(rate=mean, spread=statistics.stdev, legs=len, date=date, sources=sources)`.
4. `def format_entry(key: tuple[str, int, str], entry: SlipRate) -> str` returns exactly `f'    ("{a}", {speed}, "{d}"): SlipRate(rate={entry.rate:.10f}, spread={entry.spread:.10f}, legs={entry.legs}, date="{entry.date}", sources={entry.sources!r}),'`.
5. `def main(argv: list[str] | None = None, *, true_strokes=None, slip_rates=None, today: date | None = None) -> int`, run as `python -m rbl.hardware.slip_rate [--date YYYY-MM-DD] CSV [CSV ...]` (`true_strokes` and `slip_rates` default to the `slit_calibration` tables; `--date` defaults to `today`). Each file is classified by its header: it is a stroke-test file if it has `forward_stop_counts`, an edge-return file if it has `stop_counts` and `out_counts`, else it prints `# skipped {name}: not a stroke-test or edge-return CSV`. The axis comes from the `axis` column. For each axis in `SC.AXIS_LETTERS` and each key in the order `(1800, "out")`, `(1800, "in")`, `(900, "in")`, it prints one `format_entry` line, or one comment line:
   - `# {axis}: no true stroke in slit_calibration.TRUE_STROKES — 1800 rates skipped` (once per axis, when its stroke files exist but its true stroke does not)
   - `# {axis} {speed} {dir}: fewer than 2 legs`
   - `# {axis} 900 in: no out rate at 1800 — skipped`. The 900 rate uses the out rate at 1800 computed in this run, or else the one in `slip_rates`.

   `sources` are the sorted basenames of the files that gave at least one leg to that entry. It returns 0. Axes with no files print nothing.

## Acceptance criteria

- [x] Test `test_stroke_legs_give_signed_rates_and_skip_stalls` in `tests/test_slip_rate.py` (new file): with `S = 12600.0` and rows (cycle, forward, reverse, stall) `(1, 12600, 0, 0)`, `(2, 12613, 1, 0)`, `(3, 12614, 2, 0)`, `(4, 17614, "", 1)`, the out rates are `approx([13/12600, 13/12600])` and the in rates are `approx([0.0, 12/12600, 12/12600])`. `rate_entry` of the in rates has `rate == approx(8/12600)`, `spread == approx((12/12600) / sqrt(3))` and `legs == 3`.
- [x] Test `test_edge_return_in_rate_at_900` in `tests/test_slip_rate.py`: rows at pass 900 and out 1800 with `out_counts` 2000 and (cycle, stop, edge) `(1, -12, 6)`, `(2, -15, 4)`, `(3, -17, 3)`, with `out_rate_1800 = 0.001`, give `approx([5/2021, 4/2021])`. Adding a fourth cycle `(4, -5017, 2)` (a stall jump) adds no rate. Rows at pass speed 600 are ignored.
- [x] Test `test_rate_entry_needs_two_legs` in `tests/test_slip_rate.py`: `rate_entry([0.001], "2026-12-20", ("a.csv",)) is None`. `format_entry(("A", 1800, "out"), SlipRate(0.0010317460317, 0.0, 2, "2026-12-20", ("s.csv",)))` equals `'    ("A", 1800, "out"): SlipRate(rate=0.0010317460, spread=0.0000000000, legs=2, date="2026-12-20", sources=(\'s.csv\',)),'`.
- [x] Test `test_main_prints_config_entries_for_real_csv_files` in `tests/test_slip_rate.py`: the rows from the first two criteria, written to `tmp_path` as `stroke_test_A_x.csv` and `edge_return_A_y.csv` with the full column lists, plus a third CSV with an unrelated header, run with `main([...paths], true_strokes={"A": TrueStroke(12600 / SC.STEPS_PER_MM["A"], "2026-12-20", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))}, slip_rates={}, today=date(2026, 12, 20))` (stdout captured with `capsys`). It returns 0 and prints, in order: the skip line for the third file, then entries for A `1800 out`, `1800 in` and `900 in`. The `900 in` line equals `format_entry(("A", 900, "in"), rate_entry(edge_return_in_rates_900(<the edge rows>, 13 / 12600), "2026-12-20", ("edge_return_A_y.csv",)))`, which proves it used the out rate from the same run. The two 1800 lines' `sources` are `('stroke_test_A_x.csv',)`.
- [x] Test `test_main_says_why_a_rate_is_missing` in `tests/test_slip_rate.py`: with `true_strokes={}`, the same stroke file prints `# A: no true stroke in slit_calibration.TRUE_STROKES — 1800 rates skipped` and `# A 900 in: no out rate at 1800 — skipped`.

**What tests may fake:** nothing beyond `tmp_path` and `capsys`. Pure functions and real CSV files.

**Out of scope:** writing to `slit_calibration.py` (the developer pastes); partial strokes; any widget; any queue-level summary file.

## Gate

```
ruff check .
python scripts/check_tests_first.py
python tools/type_gate.py
pytest --tb=short -q -n auto --dist loadfile --max-worker-restart=0 tests/test_slip_rate.py
```

Run pytest on the touched test files only (implement-ticket-parallel, section 4). CI runs the full suite on the PR.

## Comments

- **2026-12-16 (done):** Built `src/rbl/hardware/slip_rate.py` (`stroke_leg_rates`, `edge_return_in_rates_900`, `rate_entry`, `format_entry`, `main`) with pure and CLI tests in `tests/test_slip_rate.py` (PR #274).
  - Criterion 1 proved by `test_stroke_legs_give_signed_rates_and_skip_stalls`
  - Criterion 2 proved by `test_edge_return_in_rate_at_900`
  - Criterion 3 proved by `test_rate_entry_needs_two_legs`
  - Criterion 4 proved by `test_main_prints_config_entries_for_real_csv_files`
  - Criterion 5 proved by `test_main_says_why_a_rate_is_missing`
  - Additional coverage of `--date` and fallback to `slip_rates` in `test_main_uses_date_flag_and_existing_slip_rate_for_900`.
