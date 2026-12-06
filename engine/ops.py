"""Ledger operations. Every rule the engine promises is enforced here, in code."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from . import events as E
from .scoring import INCOME_TYPES, LEGALITY, TRACKS, load_config, missing_inputs, normalize_inputs, validate_inputs
from .state import STAGES, eligible_stage, fold, lower_stage

VALID_KINDS = {"demand", "edge", "pricing", "market_size", "competition", "regulation", "context"}
VALID_SUPPORT = {"yes", "partial", "no"}
VALID_TIERS = {"A", "B", "C", "D"}


class RuleViolation(E.LedgerError):
    pass


def current_state(path: Path | None = None) -> dict:
    return fold(E.read_events(path))


STOPWORDS = {"a", "an", "the", "and", "or", "for", "of", "to", "in", "on", "with", "by", "from", "at", "as", "s", "matt"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


def similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def near_duplicates(title: str, summary: str, opps: dict, threshold: float) -> list[tuple[str, float]]:
    out = []
    for k, o in opps.items():
        sim = max(similarity(title, o["title"]), similarity(title + " " + summary, o["title"] + " " + o.get("summary", "")))
        if sim >= threshold:
            out.append((k, round(sim, 2)))
    return sorted(out, key=lambda x: -x[1])


def _slug_ok(key: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", key))


# ---------------------------------------------------------------- scout intake
def validate_scout_run(run: dict) -> list[str]:
    errs = []
    for k in ("run_id", "started_at", "categories_searched", "opportunities", "cost"):
        if k not in run:
            errs.append(f"run missing {k}")
    if errs:
        return errs
    keys = set()
    for o in run["opportunities"]:
        key = o.get("key", "?")
        if not _slug_ok(key):
            errs.append(f"{key}: key must be a lowercase slug")
        if key in keys:
            errs.append(f"{key}: duplicate key in run")
        keys.add(key)
        for f in ("title", "category", "summary", "hypothesis", "kill_test", "inputs", "estimates_basis", "evidence"):
            if not o.get(f):
                errs.append(f"{key}: missing {f}")
        errs += [f"{key}: {e}" for e in validate_inputs(o.get("inputs", {}))]
        miss = missing_inputs(o.get("inputs", {}))
        if miss:
            errs.append(f"{key}: missing inputs {miss}")
        if "support" not in o.get("inputs", {}):
            errs.append(f"{key}: inputs.support must say which estimates are backed by evidence ids and which are assumptions")
        if o.get("track") not in TRACKS:
            errs.append(f"{key}: track must be one of {TRACKS}")
        if o.get("income_type") not in INCOME_TYPES:
            errs.append(f"{key}: income_type must be one of {INCOME_TYPES}")
        if o.get("legality_status") not in LEGALITY:
            errs.append(f"{key}: legality_status must be one of {LEGALITY}")
        fe = o.get("first_experiment") or {}
        for f in ("description", "success_metric", "kill_threshold"):
            if not fe.get(f):
                errs.append(f"{key}: first_experiment.{f} required (smallest practical experiment)")
        if "cost_usd" not in fe:
            errs.append(f"{key}: first_experiment.cost_usd required (0 for a free test)")
        for ev in o.get("evidence", []):
            if not ev.get("url", "").startswith(("http://", "https://")):
                errs.append(f"{key}: evidence {ev.get('id')} needs an http(s) url")
            if ev.get("kind") not in VALID_KINDS:
                errs.append(f"{key}: evidence {ev.get('id')} kind must be one of {sorted(VALID_KINDS)}")
            if not ev.get("claim"):
                errs.append(f"{key}: evidence {ev.get('id')} needs the claim it supports")
    if run["cost"].get("cash_usd", 0) > 0:
        errs.append("a scout run may not record cash spend; log it with an approval instead")
    return errs


def ingest_scout(run: dict, path: Path | None = None) -> dict:
    errs = validate_scout_run(run)
    if errs:
        raise RuleViolation("scout run rejected:\n  " + "\n  ".join(errs))
    st = current_state(path)
    if run["run_id"] in st["runs"]:
        raise RuleViolation(f"run {run['run_id']} already ingested")
    rid = run["run_id"]
    meta = {k: v for k, v in run.items() if k != "opportunities"}
    meta["proposed"] = [o["key"] for o in run["opportunities"]]
    E.append("run.recorded", "scout", rid, meta, path)
    cfg = load_config()
    added, skipped = [], []
    for o in run["opportunities"]:
        sims = [x for x in near_duplicates(o["title"], o["summary"], st["opps"], cfg["near_duplicate_jaccard"]) if x[0] != o["key"]]
        if sims and not (o.get("new_information") or "").strip():
            skipped.append({"key": o["key"], "near_duplicate_of": sims[0][0], "similarity": sims[0][1]})
            E.append("note.added", "system", rid, {"opportunity": None, "note": f"{o['key']} skipped: near-duplicate of {sims[0][0]} (similarity {sims[0][1]}) with no new_information"}, path)
            continue
        if o["key"] in st["opps"]:
            prev = st["opps"][o["key"]]
            skipped.append({"key": o["key"], "existing_stage": prev["stage"],
                            "rejection": (prev["rejection"] or {}).get("reason")})
            E.append("note.added", "system", rid, {"opportunity": o["key"], "note": "duplicate proposal skipped; revive explicitly with new evidence"}, path)
            continue
        body = {k: v for k, v in o.items() if k not in ("evidence", "track", "income_type", "legality_status", "legality_note")}
        E.append("opportunity.proposed", "scout", rid, body, path)
        E.append("opportunity.annotated", "scout", rid, {"opportunity": o["key"], **{f: o[f] for f in ("track", "income_type", "legality_status", "legality_note") if f in o}}, path)
        for i, ev in enumerate(o["evidence"], 1):
            eid = ev.get("id") or f"{o['key']}#e{i}"
            E.append("evidence.added", "scout", rid, dict(ev, id=eid, opportunity=o["key"], origin="scout"), path)
        E.append("stage.changed", "system", rid, {"opportunity": o["key"], "to": "speculative", "reason": "proposed by scout; unverified"}, path)
        added.append(o["key"])
    c = run["cost"]
    E.append("cost.logged", "system", rid, {"category": "agent_run", "cash_usd": c.get("cash_usd", 0),
             "basis": c.get("basis", ""), "tokens_estimate": c.get("tokens_estimate"), "opportunity": None}, path)
    return {"added": added, "skipped": skipped}


# ---------------------------------------------------------------- verifier intake
def _check_errors(c: dict, label: str) -> list[str]:
    errs = []
    if c.get("supports_claim") not in VALID_SUPPORT:
        errs.append(f"{label}: supports_claim must be yes/partial/no")
    if c.get("tier") not in VALID_TIERS:
        errs.append(f"{label}: tier must be A-D")
    if c.get("fetched") and c.get("supports_claim") in ("yes", "partial") and not (c.get("quote_found") or "").strip():
        errs.append(f"{label}: a supporting check must record the exact quote found")
    if not c.get("retrieved_at"):
        errs.append(f"{label}: retrieved_at required")
    return errs


def ingest_verification(ver: dict, path: Path | None = None, cfg: dict | None = None) -> dict:
    """Verifier intake.

    checks          re-checks of Scout evidence
    new_evidence    sources the Verifier found itself (origin=verifier); these are what make
                    verification independent of the Scout's source selection
    blind_estimates the Verifier's own income and hours estimates, made from a redacted run
                    file that hides the Scout's numbers; the engine keeps the lower income
    assessments     challenges, conservative input adjustments, reclassification, stage, rejection
    """
    cfg = cfg or load_config()
    st = current_state(path)
    rid = ver["run_id"]
    if rid in st["runs"]:
        raise RuleViolation(f"run {rid} already ingested")
    errs = []
    for c in ver.get("checks", []):
        o = st["opps"].get(c.get("opportunity"))
        if not o:
            errs.append(f"unknown opportunity {c.get('opportunity')}")
            continue
        ev = o["evidence"].get(c.get("evidence_id"))
        if not ev:
            errs.append(f"unknown evidence {c.get('evidence_id')}")
            continue
        errs += _check_errors(c, c["evidence_id"])
    known_urls = {e["url"] for o in st["opps"].values() for e in o["evidence"].values()}
    for n in ver.get("new_evidence", []):
        if n.get("opportunity") not in st["opps"]:
            errs.append(f"new evidence for unknown opportunity {n.get('opportunity')}")
            continue
        if not n.get("url", "").startswith(("http://", "https://")) or n.get("kind") not in VALID_KINDS or not n.get("claim"):
            errs.append(f"new evidence {n.get('id')}: needs url, kind and claim")
        if n.get("url") in known_urls:
            errs.append(f"new evidence {n.get('id')}: url already in the ledger, so it is not independent; add it as a check instead")
        if not n.get("fetched"):
            errs.append(f"new evidence {n.get('id')}: the Verifier must have opened it")
        errs += _check_errors(n, n.get("id", "?"))
    for k, b in (ver.get("blind_estimates") or {}).items():
        if k not in st["opps"]:
            errs.append(f"blind estimate for unknown opportunity {k}")
        for f in ("income_base_usd", "setup_hours", "maintenance_hours_per_month"):
            if not isinstance(b.get(f), (int, float)) or isinstance(b.get(f), bool):
                errs.append(f"blind estimate {k}: {f} must be a number")
    for a in ver.get("assessments", []):
        if a.get("opportunity") not in st["opps"]:
            errs.append(f"assessment for unknown opportunity {a.get('opportunity')}")
            continue
        if a.get("reject") and a["reject"].get("reason") not in cfg["rejection_reasons"]:
            errs.append(f"{a['opportunity']}: unknown rejection reason {a['reject'].get('reason')}")
        if a.get("recommended_stage") and a["recommended_stage"] not in STAGES[:3]:
            errs.append(f"{a['opportunity']}: verifier may recommend at most 'validated'")
        if a.get("adjusted_inputs"):
            errs += [f"{a['opportunity']}: {e}" for e in validate_inputs(a["adjusted_inputs"])]
        cl = a.get("classification") or {}
        if cl.get("track") and cl["track"] not in TRACKS or cl.get("income_type") and cl["income_type"] not in INCOME_TYPES or cl.get("legality_status") and cl["legality_status"] not in LEGALITY:
            errs.append(f"{a['opportunity']}: invalid classification {cl}")
    if errs:
        raise RuleViolation("verification rejected:\n  " + "\n  ".join(errs))

    E.append("run.recorded", "verifier", rid, {k: v for k, v in ver.items() if k not in ("checks", "assessments", "new_evidence", "blind_estimates")}, path)
    for c in ver.get("checks", []):
        verified = bool(c.get("fetched")) and c["supports_claim"] in ("yes", "partial") and c["tier"] != "D"
        E.append("evidence.checked", "verifier", rid, dict(c, verified=verified), path)
    for n in ver.get("new_evidence", []):
        E.append("evidence.added", "verifier", rid, {k: n[k] for k in ("id", "opportunity", "url", "kind", "claim")} | {"origin": "verifier"}, path)
        verified = n["supports_claim"] in ("yes", "partial") and n["tier"] != "D"
        E.append("evidence.checked", "verifier", rid, {"opportunity": n["opportunity"], "evidence_id": n["id"], "fetched": True, "retrieved_at": n["retrieved_at"],
                 "quote_found": n.get("quote_found", ""), "supports_claim": n["supports_claim"], "tier": n["tier"], "notes": n.get("notes", ""), "verified": verified}, path)
    for k, b in (ver.get("blind_estimates") or {}).items():
        E.append("estimate.blind", "verifier", rid, dict(b, opportunity=k), path)
        cur = normalize_inputs(current_state(path)["opps"][k]["inputs"])
        changes = {}
        if b["income_base_usd"] < cur.get("income_base_usd", float("inf")):
            changes["income_base_usd"] = b["income_base_usd"]
            if cur.get("income_conservative_usd", 0) > b["income_base_usd"]:
                changes["income_conservative_usd"] = b["income_base_usd"]
        for f in ("setup_hours", "maintenance_hours_per_month"):
            if b[f] > cur.get(f, 0):
                changes[f] = b[f]
        if changes:
            E.append("inputs.adjusted", "verifier", rid, {"opportunity": k, "changes": changes, "reason": "blind verifier estimate more conservative than Scout's; engine keeps the conservative value"}, path)
    results = {}
    for a in ver.get("assessments", []):
        key = a["opportunity"]
        if a.get("classification"):
            E.append("opportunity.annotated", "verifier", rid, {"opportunity": key, **a["classification"]}, path)
        if a.get("adjusted_inputs"):
            E.append("inputs.adjusted", "verifier", rid, {"opportunity": key, "changes": a["adjusted_inputs"], "reason": a.get("adjustment_reason", "")}, path)
        if a.get("reject"):
            E.append("opportunity.rejected", "verifier", rid, {"opportunity": key, **a["reject"], "challenges": a.get("challenges")}, path)
            results[key] = "rejected"
            continue
        opp = current_state(path)["opps"][key]
        if opp["stage"] == "rejected":
            results[key] = "rejected"
            continue
        allowed = eligible_stage(opp, cfg)
        target = lower_stage(a.get("recommended_stage", "validated"), allowed)
        if target != opp["stage"]:
            E.append("stage.changed", "system", rid, {"opportunity": key, "to": target,
                     "reason": f"verifier recommended {a.get('recommended_stage')}; gates allow {allowed}",
                     "assessment": {"challenges": a.get("challenges"), "run_id": rid}}, path)
        else:
            E.append("note.added", "verifier", rid, {"opportunity": key, "note": a.get("challenges", "")}, path)
            if a.get("challenges"):
                E.append("stage.changed", "system", rid, {"opportunity": key, "to": target, "reason": "unchanged after verification", "assessment": {"challenges": a.get("challenges"), "run_id": rid}}, path)
        results[key] = target
    cost = ver.get("cost", {})
    E.append("cost.logged", "system", rid, {"category": "agent_run", "cash_usd": cost.get("cash_usd", 0),
             "basis": cost.get("basis", ""), "tokens_estimate": cost.get("tokens_estimate"), "opportunity": None}, path)
    return results


# ---------------------------------------------------------------- calibration
def ingest_calibration(cal: dict, path: Path | None = None, cfg: dict | None = None) -> dict:
    """Re-annotate existing opportunities under a new scoring version.

    Calibration may add new required fields, reclassify, define experiments and make
    estimates more conservative. It may never raise an income estimate or lower an
    hours estimate: those need new evidence through a Scout or Verifier run.
    """
    cfg = cfg or load_config()
    st = current_state(path)
    rid = cal["run_id"]
    if rid in st["runs"]:
        raise RuleViolation(f"run {rid} already ingested")
    errs = []
    for u in cal["updates"]:
        o = st["opps"].get(u["opportunity"])
        if not o:
            errs.append(f"unknown opportunity {u['opportunity']}")
            continue
        cur = normalize_inputs(o["inputs"])
        new = normalize_inputs(dict(o["inputs"], **u.get("inputs", {})))
        errs += [f"{u['opportunity']}: {e}" for e in validate_inputs(new)]
        for f in ("income_conservative_usd", "income_base_usd", "income_upside_usd"):
            if f in u.get("inputs", {}) and cur.get(f) is not None and u["inputs"][f] > cur[f]:
                errs.append(f"{u['opportunity']}: calibration may not raise {f}")
        for f in ("setup_hours", "maintenance_hours_per_month", "max_loss_usd", "operating_cost_usd_per_year"):
            if f in u.get("inputs", {}) and cur.get(f) is not None and u["inputs"][f] < cur[f]:
                errs.append(f"{u['opportunity']}: calibration may not lower {f}")
        cl = u.get("classification", {})
        if cl.get("track") not in TRACKS or cl.get("income_type") not in INCOME_TYPES or cl.get("legality_status") not in LEGALITY:
            errs.append(f"{u['opportunity']}: classification needs track, income_type and legality_status")
    if errs:
        raise RuleViolation("calibration rejected:\n  " + "\n  ".join(errs))
    E.append("run.recorded", "scout", rid, {k: v for k, v in cal.items() if k != "updates"}, path)
    for u in cal["updates"]:
        payload = {"opportunity": u["opportunity"], **u["classification"]}
        if u.get("first_experiment"):
            payload["first_experiment"] = u["first_experiment"]
        E.append("opportunity.annotated", "scout", rid, payload, path)
        if u.get("inputs"):
            E.append("inputs.adjusted", "scout", rid, {"opportunity": u["opportunity"], "changes": u["inputs"], "reason": u.get("reason", "calibration to scoring v2")}, path)
    E.append("cost.logged", "system", rid, {"category": "calibration", "cash_usd": 0, "basis": cal.get("cost_basis", "included in existing Claude plan"), "opportunity": None}, path)
    return {"updated": [u["opportunity"] for u in cal["updates"]]}


# ---------------------------------------------------------------- human gate
APPROVAL_FIELDS = ("Opportunity", "Decision", "Approved by", "Spend limit USD")


def parse_approval(file: Path) -> dict:
    text = Path(file).read_text(encoding="utf-8")
    out = {}
    for f in APPROVAL_FIELDS + ("Scope",):
        m = re.search(rf"^{re.escape(f)}:\s*(.+)$", text, re.M)
        if m:
            out[f] = m.group(1).strip()
    return out


def _git_committed(file: Path) -> bool:
    if os.environ.get("OE_SKIP_GIT_CHECK") == "1":
        return True
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%H", "--", str(file)], cwd=E.root(), capture_output=True, text=True, timeout=10)
        return bool(r.stdout.strip())
    except Exception:
        return False


def check_approval(file: str | Path, key: str | None) -> dict:
    if os.environ.get("OE_AGENT_RUN") == "1":
        raise RuleViolation("agent runs cannot record human approvals")
    p = Path(file)
    if not p.is_absolute():
        p = E.root() / p
    if not p.exists() or E.root() / "approvals" not in p.parents:
        raise RuleViolation(f"approval file must exist under approvals/: {file}")
    a = parse_approval(p)
    missing = [f for f in APPROVAL_FIELDS if f not in a]
    if missing:
        raise RuleViolation(f"approval file missing fields: {missing}")
    if key and a["Opportunity"] != key:
        raise RuleViolation(f"approval file is for {a['Opportunity']}, not {key}")
    if a["Decision"].lower() not in ("approve", "reject", "defer"):
        raise RuleViolation("Decision must be approve, reject or defer")
    if not _git_committed(p):
        raise RuleViolation("approval file must be committed to git (merged by Matt) before it counts")
    a["file"] = str(p.relative_to(E.root()))
    return a


def record_decision(key: str, approval_file: str, path: Path | None = None, cfg: dict | None = None) -> str:
    cfg = cfg or load_config()
    st = current_state(path)
    opp = st["opps"].get(key)
    if not opp:
        raise RuleViolation(f"unknown opportunity {key}")
    a = check_approval(approval_file, key)
    E.append("decision.recorded", "human", "human", {"opportunity": key, "decision": a["Decision"].lower(),
             "approved_by": a["Approved by"], "spend_limit_usd": float(a["Spend limit USD"]), "scope": a.get("Scope", ""), "file": a["file"]}, path)
    d = a["Decision"].lower()
    if d == "reject":
        E.append("opportunity.rejected", "human", "human", {"opportunity": key, "reason": "other", "note": f"rejected by {a['Approved by']} ({a['file']})"}, path)
        return "rejected"
    if d == "approve":
        if opp["stage"] != "validated":
            raise RuleViolation(f"{key} is {opp['stage']}; only validated opportunities can become execution_ready")
        if not opp.get("first_experiment"):
            raise RuleViolation(f"{key} has no first_experiment plan")
        E.append("stage.changed", "human", "human", {"opportunity": key, "to": "execution_ready", "reason": f"approved in {a['file']}"}, path)
        return "execution_ready"
    return opp["stage"]


def reject(key: str, reason: str, note: str, actor: str = "human", run_id: str = "manual", path: Path | None = None, cfg: dict | None = None):
    cfg = cfg or load_config()
    if reason not in cfg["rejection_reasons"]:
        raise RuleViolation(f"reason must be one of {cfg['rejection_reasons']}")
    if not note.strip():
        raise RuleViolation("a rejection needs a note explaining why")
    st = current_state(path)
    if key not in st["opps"]:
        raise RuleViolation(f"unknown opportunity {key}")
    return E.append("opportunity.rejected", actor, run_id, {"opportunity": key, "reason": reason, "note": note}, path)


def revive(key: str, reason: str, path: Path | None = None):
    st = current_state(path)
    if st["opps"].get(key, {}).get("stage") != "rejected":
        raise RuleViolation(f"{key} is not rejected")
    return E.append("opportunity.revived", "human", "manual", {"opportunity": key, "reason": reason}, path)


def log_cost(cash_usd: float, category: str, note: str, approval_file: str | None = None, key: str | None = None, path: Path | None = None):
    if cash_usd > 0:
        if not approval_file:
            raise RuleViolation("any cash spend needs an approval file")
        a = check_approval(approval_file, key)
        if a["Decision"].lower() != "approve":
            raise RuleViolation("approval file does not approve spending")
        if cash_usd > float(a["Spend limit USD"]):
            raise RuleViolation(f"spend ${cash_usd} exceeds approved limit ${a['Spend limit USD']}")
    return E.append("cost.logged", "human", "manual", {"category": category, "cash_usd": cash_usd, "basis": note, "opportunity": key, "approval": approval_file}, path)


def log_time(hours: float, note: str, key: str | None = None, path: Path | None = None):
    return E.append("time.logged", "human", "manual", {"hours": hours, "note": note, "opportunity": key}, path)


def start_experiment(key: str, exp_id: str, description: str, budget_usd: float, kill_criteria: str, path: Path | None = None):
    st = current_state(path)
    if st["opps"].get(key, {}).get("stage") != "execution_ready":
        raise RuleViolation("experiments start only on execution_ready opportunities")
    return E.append("experiment.started", "human", "manual", {"opportunity": key, "id": exp_id, "description": description, "budget_usd": budget_usd, "kill_criteria": kill_criteria}, path)


def finish_experiment(key: str, exp_id: str, outcome: str, revenue_usd: float, cost_usd: float, notes: str, path: Path | None = None):
    if outcome not in ("success", "failure", "inconclusive"):
        raise RuleViolation("outcome must be success, failure or inconclusive")
    return E.append("experiment.finished", "human", "manual", {"opportunity": key, "id": exp_id, "outcome": outcome, "revenue_usd": revenue_usd, "cost_usd": cost_usd, "notes": notes}, path)


def load_json(file: str | Path) -> dict:
    return json.loads(Path(file).read_text(encoding="utf-8"))
