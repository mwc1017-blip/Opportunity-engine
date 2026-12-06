"""FROZEN v1 scoring (2026-12-06), kept only to reproduce the pre-calibration ranking. Do not edit.

The config hash is returned with every score so a score can be traced to the
exact rules that produced it.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .events import root

REQUIRED_INPUTS = [
    "net_income_low_usd",
    "net_income_base_usd",
    "net_income_high_usd",
    "demand_signal",
    "capital_usd",
    "hours_per_week",
    "automation",
    "months_to_first_revenue",
    "scalability",
    "competition",
    "max_loss_usd",
]
DIRECT_RANGE = (1, 5)


def load_config(path: Path | None = None) -> dict:
    path = path or root() / "config" / "scoring_v1.json"
    return json.loads(Path(path).read_text(encoding="utf-8"))


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:12]


def missing_inputs(inputs: dict) -> list[str]:
    return [k for k in REQUIRED_INPUTS if inputs.get(k) is None]


def validate_inputs(inputs: dict) -> list[str]:
    errs = []
    for k in ("demand_signal", "automation", "scalability", "competition"):
        v = inputs.get(k)
        if v is not None and (not isinstance(v, int) or not DIRECT_RANGE[0] <= v <= DIRECT_RANGE[1]):
            errs.append(f"{k} must be an integer 1-5, got {v!r}")
    for k in ("net_income_low_usd", "net_income_base_usd", "net_income_high_usd"):
        v = inputs.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
            errs.append(f"{k} must be a number, got {v!r}")
    for k in ("capital_usd", "hours_per_week", "months_to_first_revenue", "max_loss_usd"):
        v = inputs.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            errs.append(f"{k} must be a number >= 0, got {v!r}")
    lo, base, hi = (inputs.get(k) for k in ("net_income_low_usd", "net_income_base_usd", "net_income_high_usd"))
    if None not in (lo, base, hi) and not lo <= base <= hi:
        errs.append("net income must satisfy low <= base <= high")
    p = inputs.get("p_success")
    if p is not None and not 0 <= p <= 1:
        errs.append("p_success must be between 0 and 1")
    return errs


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


def confidence_level(evidence: list[dict]) -> int:
    """1-5 from verifier records only. Scout claims never count until checked."""
    good = [e for e in evidence if e.get("check") and e["check"].get("verified")]
    if not good:
        return 1
    if any(e["check"].get("tier") == "A" and e["check"].get("supports_claim") == "yes" for e in good):
        return 5
    domains = {e.get("domain") for e in good}
    level = 2 if len(domains) < 2 else 3
    strong_demand = any(
        e.get("kind") in ("demand", "edge") and e["check"].get("supports_claim") == "yes" and e["check"].get("tier") in ("A", "B")
        for e in good
    )
    if level == 3 and strong_demand:
        level = 4
    return level


def score(inputs: dict, evidence: list[dict], cfg: dict) -> dict:
    missing = missing_inputs(inputs)
    if missing:
        return {"complete": False, "missing": missing, "config_version": cfg["version"], "config_hash": config_hash(cfg)}
    crit = cfg["criteria"]
    values = {
        "net_income": inputs["net_income_base_usd"],
        "demand": inputs["demand_signal"],
        "capital": inputs["capital_usd"],
        "time": inputs["hours_per_week"],
        "automation": inputs["automation"],
        "time_to_revenue": inputs["months_to_first_revenue"],
        "scalability": inputs["scalability"],
        "competition": inputs["competition"],
        "downside": inputs["max_loss_usd"],
    }
    scores = {name: _criterion(crit[name], v) for name, v in values.items()}
    if inputs.get("downside_flags"):
        scores["downside"] = min(scores["downside"], 2)
    scores["confidence"] = confidence_level(evidence)

    groups = {}
    for g, spec in cfg["groups"].items():
        groups[g] = sum(scores[c] for c in spec["criteria"]) / len(spec["criteria"])
    composite = sum(cfg["groups"][g]["weight"] * v for g, v in groups.items())
    m = cfg["confidence_multiplier"]
    multiplier = m["base"] + m["per_point"] * scores["confidence"]
    final = round(composite * multiplier / 5 * 100, 1)

    rule = cfg["asymmetry_rule"]["min"]
    asymmetric = all(scores[k] >= v for k, v in rule.items())

    p = inputs.get("p_success")
    annual_cost = inputs.get("ongoing_cost_usd_per_year", 0) or 0
    hours_year1 = inputs["hours_per_week"] * 48 + (inputs.get("setup_hours") or 0)
    ev = None if p is None else round(p * inputs["net_income_base_usd"] - annual_cost, 0)
    ev_per_hour = None if ev is None or hours_year1 <= 0 else round(ev / hours_year1, 2)

    return {
        "complete": True,
        "criteria": scores,
        "groups": {k: round(v, 2) for k, v in groups.items()},
        "composite": round(composite, 2),
        "confidence_multiplier": round(multiplier, 2),
        "score": final,
        "asymmetric": asymmetric,
        "expected_value_usd": ev,
        "ev_per_hour_usd": ev_per_hour,
        "config_version": cfg["version"],
        "config_hash": config_hash(cfg),
    }
