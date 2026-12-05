"""Fit the cost model to a shop's own past quotes.

    python -m openquote.calibrate quotes.csv [--config my.yaml] [--write fitted.yaml]

quotes.csv has one row per past job you actually quoted or invoiced:

    file,material,qty,finish,price
    bracket.step,Aluminum 6061,10,As machined,38.50
    plate.stl,Mild steel 1018,1,As machined,210.00

`price` is the unit price (per part) you charged. `finish` and `stl_unit` are optional
columns. Paths are relative to the CSV. Use 5-10 jobs that cover your usual mix.

What it does: it finds the one number, `machining.time_scale`, that makes the model's
machining time match your real prices best. Material, setup and programming costs stay
as you set them; only machine minutes are rescaled. If your quotes can't be matched by
one scale (the spread is large), the model's shape is off for your work, not just its
speed. Fix rates or add jobs, and treat the result with suspicion.
"""
from __future__ import annotations

import argparse
import copy
import csv
import os
import statistics
import sys
from dataclasses import dataclass, field

import yaml

from .geometry import analyze
from .pricing import load_config, quote, validate_config


@dataclass
class Row:
    label: str
    geo: object
    material: str
    qty: int
    finish: str
    price: float


@dataclass
class Fit:
    time_scale: float
    mape_before: float
    mape_after: float
    per_row: list = field(default_factory=list)   # (label, target, before, after, implied_scale)
    warnings: list = field(default_factory=list)


def _unit(row: Row, cfg: dict, scale: float) -> float:
    c = copy.deepcopy(cfg)
    c["machining"]["time_scale"] = scale
    return quote(row.geo, row.material, row.qty, row.finish, c).unit_price


def fit_time_scale(rows: list, cfg: dict) -> Fit:
    """Pure function: rows with geometry already loaded. Unit price is linear in the
    time scale, so each row implies one scale; the fit is the median (robust to a bad row)."""
    cfg = validate_config(cfg)
    base = cfg["machining"]["time_scale"]
    warnings, implied, usable = [], {}, []
    for r in rows:
        u1, u2 = _unit(r, cfg, 1.0), _unit(r, cfg, 2.0)
        slope, fixed = u2 - u1, u1 - (u2 - u1)
        if slope < 0.05:
            warnings.append(f"{r.label}: machining is almost none of this price, so it can't inform the fit.")
            continue
        s = (r.price - fixed) / slope
        if s <= 0:
            warnings.append(f"{r.label}: the model's fixed costs (material, setup, programming) alone exceed "
                            f"your price of {r.price:.2f}. Check setup_cost, programmer rate and min_material_charge.")
            continue
        implied[r.label] = s
        usable.append(r)
    if len(usable) < 3:
        raise ValueError("Need at least 3 usable quotes to calibrate (5-10 is better).")
    if len(usable) < 5:
        warnings.append("Fewer than 5 quotes: the fit is a rough guide only.")

    scale = min(max(statistics.median(implied.values()), 0.2), 5.0)
    vals = sorted(implied.values())
    if vals[-1] / max(vals[0], 1e-9) > 2.5:
        warnings.append(f"Your quotes imply machining-time scales from {vals[0]:.2f} to {vals[-1]:.2f}. One number "
                        "can't fix that: the model is mis-pricing some part types (check which rows are far off).")

    per_row = []
    for r in usable:
        before, after = _unit(r, cfg, base), _unit(r, cfg, scale)
        per_row.append((r.label, r.price, before, after, implied[r.label]))
    mape = lambda i: sum(abs(x[i] - x[1]) / x[1] for x in per_row) / len(per_row) * 100
    return Fit(round(scale, 3), mape(2), mape(3), per_row, warnings)


def load_rows(csv_path: str) -> list:
    base_dir = os.path.dirname(os.path.abspath(csv_path))
    rows = []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for i, rec in enumerate(csv.DictReader(f), start=2):
            try:
                path = os.path.join(base_dir, rec["file"].strip())
                with open(path, "rb") as fh:
                    geo = analyze(fh.read(), path, (rec.get("stl_unit") or "mm").strip())
                rows.append(Row(rec["file"].strip(), geo, rec["material"].strip(), int(rec["qty"]),
                                (rec.get("finish") or "As machined").strip(), float(rec["price"])))
            except (KeyError, ValueError, OSError) as e:
                raise SystemExit(f"quotes.csv line {i}: {e}")
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fit machining.time_scale to your past quotes.")
    ap.add_argument("csv")
    ap.add_argument("--config", help="cost model YAML (default: built-in)")
    ap.add_argument("--write", help="write a copy of the config with the fitted time_scale")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    try:
        fit = fit_time_scale(load_rows(a.csv), cfg)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"{'job':28} {'your price':>10} {'model now':>10} {'fitted':>10}")
    for label, target, before, after, _ in fit.per_row:
        print(f"{label[:28]:28} {target:>10.2f} {before:>10.2f} {after:>10.2f}")
    print(f"\nAverage error: {fit.mape_before:.0f}% -> {fit.mape_after:.0f}%")
    print(f"Fitted setting:  machining.time_scale: {fit.time_scale}")
    for w in fit.warnings:
        print(f"warning: {w}")
    if a.write:
        out = copy.deepcopy(cfg)
        out["machining"]["time_scale"] = fit.time_scale
        with open(a.write, "w", encoding="utf-8") as f:
            yaml.safe_dump(out, f, sort_keys=False, allow_unicode=True)
        print(f"Wrote {a.write} (comments are not preserved; copy the time_scale line if you prefer).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
