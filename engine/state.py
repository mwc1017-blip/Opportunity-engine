"""Fold the event log into current state, and apply the stage gates."""
from __future__ import annotations

from urllib.parse import urlparse

from .scoring import evidence_level, gates, missing_inputs

STAGES = ["speculative", "research_candidate", "validated", "execution_ready"]
TERMINAL = {"rejected"}


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    host = host.split("@")[-1].split(":")[0]
    parts = host.split(".")
    if host.startswith("www."):
        host = host[4:]
        parts = host.split(".")
    # crude registrable domain: keep last 2 labels, or 3 for short ccTLD pairs
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "gov", "ac", "org"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def fold(events: list[dict]) -> dict:
    st = {"opps": {}, "runs": {}, "costs": [], "time": [], "decisions": [], "notes": []}
    for ev in events:
        t, p = ev["type"], ev["payload"]
        if t == "run.recorded":
            st["runs"][ev["run_id"]] = dict(p, ts=ev["ts"], actor=ev["actor"])
        elif t == "opportunity.proposed":
            o = dict(p)
            o.update(
                proposed_by_run=ev["run_id"],
                proposed_at=ev["ts"],
                stage=None,
                stage_history=[],
                evidence={},
                adjustments=[],
                rejection=None,
                rejection_history=[],
                decisions=[],
                experiments=[],
                assessments=[],
                classification={},
                blind_estimates=[],
            )
            st["opps"][p["key"]] = o
        elif t == "evidence.added":
            o = st["opps"][p["opportunity"]]
            e = dict(p, domain=domain_of(p["url"]), added_by_run=ev["run_id"], check=None)
            e.setdefault("origin", ev["actor"] if ev["actor"] in ("scout", "verifier") else "scout")
            o["evidence"][p["id"]] = e
        elif t == "evidence.checked":
            o = st["opps"][p["opportunity"]]
            o["evidence"][p["evidence_id"]]["check"] = dict(p, run_id=ev["run_id"], ts=ev["ts"])
        elif t == "opportunity.annotated":
            o = st["opps"][p["opportunity"]]
            for f in ("track", "income_type", "legality_status", "legality_note"):
                if f in p:
                    o["classification"][f] = p[f]
            if p.get("first_experiment"):
                o["first_experiment"] = p["first_experiment"]
            o.setdefault("annotations", []).append(dict(p, actor=ev["actor"], run_id=ev["run_id"], ts=ev["ts"]))
        elif t == "estimate.blind":
            st["opps"][p["opportunity"]]["blind_estimates"].append(dict(p, run_id=ev["run_id"], ts=ev["ts"]))
        elif t == "inputs.adjusted":
            o = st["opps"][p["opportunity"]]
            o["inputs"] = dict(o["inputs"], **p["changes"])
            o["adjustments"].append(dict(p, actor=ev["actor"], run_id=ev["run_id"], ts=ev["ts"]))
        elif t == "stage.changed":
            o = st["opps"][p["opportunity"]]
            o["stage_history"].append({"from": o["stage"], "to": p["to"], "reason": p.get("reason"), "actor": ev["actor"], "ts": ev["ts"]})
            o["stage"] = p["to"]
            if p.get("assessment"):
                o["assessments"].append(p["assessment"])
        elif t == "opportunity.rejected":
            o = st["opps"][p["opportunity"]]
            o["rejection"] = dict(p, actor=ev["actor"], run_id=ev["run_id"], ts=ev["ts"], stage_at_rejection=o["stage"])
            o["rejection_history"].append(o["rejection"])
            o["stage_history"].append({"from": o["stage"], "to": "rejected", "reason": p["reason"], "actor": ev["actor"], "ts": ev["ts"]})
            o["stage"] = "rejected"
        elif t == "opportunity.revived":
            o = st["opps"][p["opportunity"]]
            o["rejection"] = None
            o["stage_history"].append({"from": "rejected", "to": "speculative", "reason": p.get("reason"), "actor": ev["actor"], "ts": ev["ts"]})
            o["stage"] = "speculative"
        elif t == "decision.recorded":
            st["decisions"].append(dict(p, ts=ev["ts"]))
            if p.get("opportunity") in st["opps"]:
                st["opps"][p["opportunity"]]["decisions"].append(dict(p, ts=ev["ts"]))
        elif t == "experiment.started":
            o = st["opps"][p["opportunity"]]
            o["experiments"].append(dict(p, started=ev["ts"], status="running"))
        elif t == "experiment.finished":
            o = st["opps"][p["opportunity"]]
            for x in o["experiments"]:
                if x["id"] == p["id"]:
                    x.update(p, finished=ev["ts"], status="finished")
        elif t == "cost.logged":
            st["costs"].append(dict(p, ts=ev["ts"], run_id=ev["run_id"], actor=ev["actor"]))
        elif t == "time.logged":
            st["time"].append(dict(p, ts=ev["ts"]))
        elif t == "note.added":
            st["notes"].append(dict(p, ts=ev["ts"], actor=ev["actor"]))
    return st


def evidence_list(opp: dict) -> list[dict]:
    return list(opp["evidence"].values())


def verified_evidence(opp: dict) -> list[dict]:
    return [e for e in evidence_list(opp) if e.get("check") and e["check"].get("verified")]


def eligible_stage(opp: dict, cfg: dict) -> str:
    """Highest stage the evidence and gates support automatically. execution_ready always needs a human."""
    sg = cfg["stage_gates"]
    ev = evidence_list(opp)
    ver = verified_evidence(opp)
    g = gates(opp, ev, cfg)
    if not g["qualified"]:
        return "speculative"
    rc = sg["research_candidate"]
    if len(ver) < rc["min_verified_evidence"] or missing_inputs(opp["inputs"]) or (rc.get("requires_experiment") and not g["experiment"]["pass"]):
        return "speculative"
    if (opp.get("classification") or {}).get("legality_status", "needs_review") != "clear":
        return "research_candidate"
    v = sg["validated"]
    domains = {e["domain"] for e in ver}
    has_demand = any(e.get("kind") in ("demand", "edge") and e["check"].get("supports_claim") == "yes" for e in ver)
    independent = any(e.get("origin") == "verifier" for e in ver)
    if (len(ver) >= v["min_verified_evidence"] and len(domains) >= v["min_distinct_domains"]
            and (has_demand or not v["requires_demand_or_edge_evidence"])
            and (independent or not v.get("requires_independent_source"))
            and evidence_level(ev) >= v["min_evidence_level"]):
        return "validated"
    return "research_candidate"


def lower_stage(a: str, b: str) -> str:
    return a if STAGES.index(a) <= STAGES.index(b) else b
