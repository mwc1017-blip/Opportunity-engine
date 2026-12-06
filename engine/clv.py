"""Closing-line-value and ROI audit for a betting log.

Input CSV columns (header row required):
  date (YYYY-MM-DD), odds_taken, closing_odds, stake, result
Optional: season, sport, market, closing_odds_other_side, odds_format
  odds_format: 'american' or 'decimal' per row (default: auto-detect;
  |value| >= 100 or negative is American, otherwise decimal)
  result: win, loss, push, void, half_win, half_loss

The audit makes no claim the data cannot support. It reports point estimates
with bootstrap intervals and a verdict against fixed thresholds.
"""
from __future__ import annotations

import csv
import json
import random
import statistics
from pathlib import Path

MIN_BETS = 500
BOOTSTRAP = 5000
SEED = 20261206


def to_decimal(v: str | float, fmt: str | None = None) -> float:
    x = float(v)
    if fmt == "decimal" or (fmt is None and 1.0 < x < 100):
        if x <= 1.0:
            raise ValueError(f"decimal odds must be > 1: {v}")
        return x
    if x >= 100:
        return 1 + x / 100
    if x <= -100:
        return 1 + 100 / -x
    raise ValueError(f"cannot read odds {v!r}")


def fair_close(close: float, other: float | None) -> tuple[float, bool]:
    """No-vig closing price when both sides are known; else the raw close (conservative)."""
    if other is None:
        return close, False
    p, q = 1 / close, 1 / other
    return (p + q) / p, True


def profit(stake: float, dec: float, result: str) -> float:
    r = result.strip().lower()
    return {
        "win": stake * (dec - 1),
        "loss": -stake,
        "push": 0.0,
        "void": 0.0,
        "half_win": stake * (dec - 1) / 2,
        "half_loss": -stake / 2,
    }[r]


def load(path: str | Path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for i, r in enumerate(csv.DictReader(fh), 2):
            fmt = (r.get("odds_format") or "").strip().lower() or None
            taken = to_decimal(r["odds_taken"], fmt)
            close = to_decimal(r["closing_odds"], fmt)
            other_raw = (r.get("closing_odds_other_side") or "").strip()
            other = to_decimal(other_raw, fmt) if other_raw else None
            fair, novig = fair_close(close, other)
            stake = float(r["stake"])
            res = r["result"].strip().lower()
            if res in ("void",):
                continue
            rows.append({
                "line": i,
                "date": r["date"],
                "season": (r.get("season") or r["date"][:4]).strip(),
                "sport": (r.get("sport") or "").strip(),
                "market": (r.get("market") or "").strip(),
                "stake": stake,
                "taken": taken,
                "fair_close": fair,
                "novig": novig,
                "clv": taken / fair - 1,
                "profit": profit(stake, taken, res),
            })
    return rows


def _boot(values: list, stat, n=BOOTSTRAP, seed=SEED) -> tuple[float, float]:
    rng = random.Random(seed)
    k = len(values)
    sims = sorted(stat([values[rng.randrange(k)] for _ in range(k)]) for _ in range(n))
    return sims[int(0.025 * n)], sims[int(0.975 * n) - 1]


def _summary(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"bets": 0}
    stake = sum(r["stake"] for r in rows)
    pnl = sum(r["profit"] for r in rows)
    roi = pnl / stake if stake else 0.0
    mean_clv = statistics.fmean(r["clv"] for r in rows)
    out = {
        "bets": n,
        "staked": round(stake, 2),
        "profit": round(pnl, 2),
        "roi": round(roi, 4),
        "mean_clv": round(mean_clv, 4),
        "share_beating_close": round(sum(r["clv"] > 0 for r in rows) / n, 3),
        "novig_share": round(sum(r["novig"] for r in rows) / n, 3),
    }
    if n >= 30:
        lo, hi = _boot(rows, lambda s: sum(r["profit"] for r in s) / max(sum(r["stake"] for r in s), 1e-9))
        out["roi_ci95"] = [round(lo, 4), round(hi, 4)]
        lo, hi = _boot([r["clv"] for r in rows], statistics.fmean)
        out["clv_ci95"] = [round(lo, 4), round(hi, 4)]
    return out


def audit(path: str | Path, holdout_from: str | None = None) -> dict:
    rows = load(path)
    rows.sort(key=lambda r: r["date"])
    res = {"source": str(path), "overall": _summary(rows), "by_season": {}}
    for s in sorted({r["season"] for r in rows}):
        res["by_season"][s] = _summary([r for r in rows if r["season"] == s])
    if holdout_from:
        res["out_of_sample"] = _summary([r for r in rows if r["date"] >= holdout_from])
        res["in_sample"] = _summary([r for r in rows if r["date"] < holdout_from])
    res["verdict"] = verdict(res.get("out_of_sample") or res["overall"], bool(holdout_from))
    return res


def verdict(s: dict, has_holdout: bool) -> dict:
    reasons = []
    if s.get("bets", 0) < MIN_BETS:
        reasons.append(f"only {s.get('bets', 0)} bets; need {MIN_BETS}+ before any conclusion")
    if not has_holdout:
        reasons.append("no out-of-sample window given (--holdout-from); results may include the period the model was tuned on")
    clv_ok = s.get("clv_ci95", [0, 0])[0] > 0
    roi_ok = s.get("roi_ci95", [0, 0])[0] > 0
    if s.get("bets", 0) >= 30:
        reasons.append(f"mean CLV {s['mean_clv']:+.2%}, 95% CI {s['clv_ci95'][0]:+.2%} to {s['clv_ci95'][1]:+.2%}")
        reasons.append(f"ROI {s['roi']:+.2%}, 95% CI {s['roi_ci95'][0]:+.2%} to {s['roi_ci95'][1]:+.2%}")
    if s.get("bets", 0) >= MIN_BETS and has_holdout and clv_ok and roi_ok:
        label = "edge_supported"
    elif s.get("bets", 0) >= MIN_BETS and has_holdout and clv_ok:
        label = "clv_positive_roi_unproven"
    elif s.get("bets", 0) >= MIN_BETS and s.get("clv_ci95", [0, 1])[1] < 0:
        label = "no_edge"
    else:
        label = "insufficient_evidence"
    return {"label": label, "reasons": reasons, "thresholds": {"min_bets": MIN_BETS, "requires_holdout": True, "clv_ci_low_above_zero": True}}


def write(res: dict, out: str | Path):
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(res, indent=2), encoding="utf-8")
