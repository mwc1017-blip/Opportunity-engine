"""Scoring v2 (calibration). Same inputs + same config = same score, always.

Changes from v1, all requested by Matt on 2026-12-06:
- his calibration weights (income 25, evidence 20, automation 15, return on time 15,
  scalability 10, downside 10, time to revenue 5);
- setup hours separate from monthly maintenance hours;
- conservative / base / upside income, net of operating expenses; an unsupported base case scores one level lower;
- no probabilities or expected values: they were unsupported guesses;
- an income floor multiplier so small-income ideas cannot rank high on low effort alone;
- explicit flags for every estimate not backed by a verified source;
- qualification gates (evidence, legality, risk, experiment) applied regardless of score.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .events import root

REQUIRED_INPUTS = [
    "income_conservative_usd",
    "income_base_usd",
    "income_upside_usd",
    "operating_cost_usd_per_year",
    "capital_usd",
    "setup_hours",
    "maintenance_hours_per_month",
    "automation",
    "scalability",
    "months_to_first_revenue",
    "max_loss_usd",
]
SUPPORTED_ESTIMATES = ("income", "hours", "months_to_first_revenue", "max_loss")
INCOME_TYPES = ("active", "semi_passive", "automated")
TRACKS = ("A", "B", "C")
LEGALITY = ("clear", "needs_review", "prohibited")


def load_config(path: Path | None = None) -> dict:
    path = path or root() / "config" / "scoring.json"
    return json.loads(Path(path).read_text(encoding="utf-8"))


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


def normalize_inputs(inputs: dict) -> dict:
    """Map v1 fields onto v2 names without overwriting anything already in v2 form."""
    out = dict(inputs)
    legacy = {"income_conservative_usd": "net_income_low_usd", "income_base_usd": "net_income_base_usd", "income_upside_usd": "net_income_high_usd",
              "operating_cost_usd_per_year": "ongoing_cost_usd_per_year"}
    for new, old in legacy.items():
        if out.get(new) is None and out.get(old) is not None:
            out[new] = out[old]
    if out.get("operating_cost_usd_per_year") is None and "net_income_base_usd" in inputs:
        out["operating_cost_usd_per_year"] = 0
    if out.get("maintenance_hours_per_month") is None and out.get("hours_per_week") is not None:
        out["maintenance_hours_per_month"] = round(out["hours_per_week"] * 52 / 12, 1)
    return out


def missing_inputs(inputs: dict) -> list[str]:
    i = normalize_inputs(inputs)
    return [k for k in REQUIRED_INPUTS if i.get(k) is None]


def validate_inputs(inputs: dict) -> list[str]:
    i = normalize_inputs(inputs)
    errs = []
    for k in ("automation", "scalability", "demand_signal", "competition"):
        v = i.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 5):
            errs.append(f"{k} must be an integer 1-5, got {v!r}")
    for k in ("income_conservative_usd", "income_base_usd", "income_upside_usd"):
        v = i.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
            errs.append(f"{k} must be a number, got {v!r}")
    for k in ("operating_cost_usd_per_year", "capital_usd", "setup_hours", "maintenance_hours_per_month", "months_to_first_revenue", "max_loss_usd"):
        v = i.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            errs.append(f"{k} must be a number >= 0, got {v!r}")
    lo, base, hi = (i.get(k) for k in ("income_conservative_usd", "income_base_usd", "income_upside_usd"))
    if None not in (lo, base, hi) and not lo <= base <= hi:
        errs.append("income must satisfy conservative <= base <= upside")
    sup = i.get("support")
    if sup is not None:
        if not isinstance(sup, dict):
            errs.append("support must map estimate names to 'assumption' or a list of evidence ids")
        else:
            for k, v in sup.items():
                if k not in SUPPORTED_ESTIMATES:
                    errs.append(f"support key {k!r} must be one of {SUPPORTED_ESTIMATES}")
                if v != "assumption" and not (isinstance(v, list) and v and all(isinstance(x, str) for x in v)):
                    errs.append(f"support[{k}] must be 'assumption' or a non-empty list of evidence ids")
    return errs


def unsupported_estimates(inputs: dict, evidence: list[dict]) -> list[str]:
    """Estimates not backed by at least one verified source. Missing support counts as unsupported."""
    sup = (inputs or {}).get("support") or {}
    verified = {e["id"] for e in evidence if e.get("check") and e["check"].get("verified")}
    out = []
    for k in SUPPORTED_ESTIMATES:
        v = sup.get(k, "assumption")
        if v == "assumption" or not any(x in verified for x in v):
            out.append(k)
    return out


def _criterion(spec: dict, value) -> int:
    kind = spec["kind"]
    if kind == "direct":
        return int(value)
    t = spec["thresholds"]
    if kind == "threshold_up":
        return 1 + sum(1 for x in t if value >= x)
    if kind == "threshold_down":
        return 5 - sum(1 for x in t if value > x)
    raise ValueError(kind)


def evidence_level(evidence: list[dict]) -> int:
    """1-5 from verifier records only. Scout claims never count until checked."""
    good = [e for e in evidence if e.get("check") and e["check"].get("verified")]
    if not good:
        return 1
    if any(e["check"].get("tier") == "A" and e["check"].get("supports_claim") == "yes" for e in good):
        return 5
    domains = {e.get("domain") for e in good}
    if len(domains) < 2:
        return 2
    strong_demand = any(
        e.get("kind") in ("demand", "edge") and e["check"].get("supports_claim") == "yes" and e["check"].get("tier") in ("A", "B")
        for e in good
    )
    independent = any(e.get("origin") == "verifier" for e in good)
    return 4 if strong_demand and independent else 3


# v1 name kept so older callers keep working
confidence_level = evidence_level


def year_one_hours(i: dict) -> float:
    return (i.get("setup_hours") or 0) + 12 * (i.get("maintenance_hours_per_month") or 0)


def score(inputs: dict, evidence: list[dict], cfg: dict) -> dict:
    i = normalize_inputs(inputs)
    missing = missing_inputs(i)
    base = {"config_version": cfg["version"], "config_hash": config_hash(cfg)}
    if missing:
        return dict(base, complete=False, missing=missing)
    crit = cfg["criteria"]
    flags = unsupported_estimates(i, evidence)
    income_used = i["income_base_usd"]
    hours = max(year_one_hours(i), 1.0)
    roi = income_used / hours
    income_level = _criterion(crit["net_income"], income_used)
    if "income" in flags:
        income_level = max(1, income_level - cfg["unsupported_income_penalty_levels"])
    scores = {
        "net_income": income_level,
        "evidence": evidence_level(evidence),
        "automation": _criterion(crit["automation"], i["automation"]),
        "time_roi": _criterion(crit["time_roi"], roi),
        "scalability": _criterion(crit["scalability"], i["scalability"]),
        "downside": _criterion(crit["downside"], i["max_loss_usd"]),
        "time_to_revenue": _criterion(crit["time_to_revenue"], i["months_to_first_revenue"]),
    }
    if i.get("downside_flags"):
        scores["downside"] = min(scores["downside"], 2)
    weighted = sum(crit[k]["weight"] * v for k, v in scores.items())
    raw = round(weighted / 5 * 100, 1)
    mult = cfg["income_floor"]["multiplier_by_income_level"][str(scores["net_income"])]
    final = round(raw * mult, 1)
    return dict(
        base,
        complete=True,
        criteria=scores,
        weighted=round(weighted, 3),
        raw_score=raw,
        income_multiplier=mult,
        capped=mult < 1,
        score=final,
        income_scored_usd=income_used,
        income_scored_basis="base, one level down: not backed by a verified source" if "income" in flags else "base, backed by a verified source",
        return_per_hour_usd=round(roi, 2),
        year_one_hours=round(hours, 1),
        unsupported=flags,
    )


def gates(opp: dict, evidence: list[dict], cfg: dict) -> dict:
    """Qualification gates, applied regardless of numerical score."""
    i = normalize_inputs(opp.get("inputs", {}))
    cls = opp.get("classification") or {}
    verified = [e for e in evidence if e.get("check") and e["check"].get("verified")]
    legal = cls.get("legality_status", "needs_review")
    fe = opp.get("first_experiment") or {}
    max_loss = i.get("max_loss_usd") or 0
    risk_limit = cfg["gates"]["risk"]["max_loss_usd"]
    out = {
        "evidence": {"pass": bool(verified), "note": f"{len(verified)} verified supporting source(s)"},
        "legality": {"pass": legal != "prohibited", "note": legal + (f": {cls.get('legality_note')}" if cls.get("legality_note") else "")},
        "risk": {"pass": max_loss <= risk_limit, "note": f"worst loss ${max_loss:,.0f} vs ${risk_limit:,.0f} limit" + ("; flags: " + "; ".join(i["downside_flags"]) if i.get("downside_flags") else "")},
        "experiment": {"pass": bool(fe.get("description") and fe.get("success_metric") and (fe.get("kill_threshold") or opp.get("kill_test"))),
                       "note": "smallest experiment defined" if fe else "no experiment defined"},
    }
    out["qualified"] = all(out[g]["pass"] for g in ("evidence", "legality", "risk"))
    out["needs_approval_before_test"] = bool((fe.get("cost_usd") or 0) > 0 or (i.get("capital_usd") or 0) > 0)
    out["zero_cost_test"] = bool(fe) and (fe.get("cost_usd") or 0) == 0
    return out
