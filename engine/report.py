"""Readable outputs: a Markdown brief, a static HTML dashboard and a SQLite export."""
from __future__ import annotations

import html
import json
import sqlite3
from collections import Counter
from pathlib import Path

from . import events as E
from .scoring import load_config, score
from .state import STAGES, eligible_stage, evidence_list, fold, verified_evidence

STAGE_LABEL = {
    "speculative": "Speculative",
    "research_candidate": "Research candidate",
    "validated": "Validated",
    "execution_ready": "Execution-ready",
    "rejected": "Rejected",
}


def build(path: Path | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    events = E.read_events(path)
    ok, chain_msg = E.verify_chain(events)
    st = fold(events)
    rows = []
    for o in st["opps"].values():
        s = score(o["inputs"], evidence_list(o), cfg)
        ver = verified_evidence(o)
        rows.append({
            "key": o["key"], "title": o["title"], "category": o["category"], "stage": o["stage"],
            "summary": o["summary"], "hypothesis": o["hypothesis"], "kill_test": o["kill_test"],
            "contrarian_angle": o.get("contrarian_angle"), "first_experiment": o.get("first_experiment"),
            "inputs": o["inputs"], "estimates_basis": o["estimates_basis"], "score": s,
            "evidence_total": len(o["evidence"]), "evidence_verified": len(ver),
            "evidence": evidence_list(o), "rejection": o["rejection"], "eligible": eligible_stage(o, cfg) if o["stage"] != "rejected" else None,
            "assessments": o["assessments"], "adjustments": o["adjustments"], "experiments": o["experiments"],
        })
    live = [r for r in rows if r["stage"] != "rejected"]
    live.sort(key=lambda r: (-STAGES.index(r["stage"]), -(r["score"].get("score") or 0)))
    rejected = [r for r in rows if r["stage"] == "rejected"]
    cash = sum(c.get("cash_usd", 0) for c in st["costs"])
    exps = [x for r in rows for x in r["experiments"]]
    return {
        "generated": E.now_iso(), "chain_ok": ok, "chain_msg": chain_msg, "config": {"version": cfg["version"]},
        "counts": Counter(r["stage"] for r in rows), "live": live, "rejected": rejected,
        "rejection_reasons": Counter(r["rejection"]["reason"] for r in rejected),
        "rejection_by_category": Counter(r["category"] for r in rejected),
        "runs": st["runs"], "costs": st["costs"], "cash_total": cash,
        "hours_total": sum(t["hours"] for t in st["time"]), "decisions": st["decisions"],
        "experiments": exps, "events": len(events),
    }


def _money(v):
    if v is None:
        return "n/a"
    return f"${v:,.0f}"


def markdown(r: dict, clv: dict | None = None) -> str:
    L = [f"# Opportunity brief", "", f"Generated {r['generated']} · ledger {r['chain_msg']} · scoring config v{r['config']['version']}", ""]
    L.append("## Pipeline")
    L.append("")
    L.append("| Stage | Count |\n| --- | --- |")
    for s in STAGES + ["rejected"]:
        L.append(f"| {STAGE_LABEL[s]} | {r['counts'].get(s, 0)} |")
    L.append("")
    L.append("## Live opportunities, ranked")
    L.append("")
    L.append("Score is 0-100 and already discounted for evidence confidence. Dollar figures are Scout estimates adjusted by the Verifier, not results.")
    L.append("")
    L.append("| # | Opportunity | Category | Stage | Score | Asymmetric | Confidence | Verified evidence | Base net $/yr (est.) | EV/hour (est.) |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for i, o in enumerate(r["live"], 1):
        s = o["score"]
        L.append(f"| {i} | {o['title']} | {o['category']} | {STAGE_LABEL[o['stage']]} | {s.get('score', 'incomplete')} | {'yes' if s.get('asymmetric') else 'no'} | {s.get('criteria', {}).get('confidence', '-')}/5 | {o['evidence_verified']}/{o['evidence_total']} | {_money(o['inputs'].get('net_income_base_usd'))} | {_money(s.get('ev_per_hour_usd'))} |")
    L.append("")
    for o in r["live"]:
        s = o["score"]
        L.append(f"### {o['title']}")
        L.append("")
        L.append(f"**Stage:** {STAGE_LABEL[o['stage']]} (evidence supports up to {STAGE_LABEL[o['eligible']]}). **Score:** {s.get('score')}.")
        L.append("")
        L.append(o["summary"])
        L.append("")
        L.append(f"- **Hypothesis:** {o['hypothesis']}")
        if o.get("contrarian_angle"):
            L.append(f"- **Contrarian angle:** {o['contrarian_angle']}")
        L.append(f"- **Kill test:** {o['kill_test']}")
        fe = o.get("first_experiment") or {}
        if fe:
            L.append(f"- **First experiment:** {fe.get('description')} (cash ${fe.get('cost_usd', 0):,.0f}, about {fe.get('hours', '?')} h; success = {fe.get('success_metric')})")
        L.append(f"- **Estimate basis:** {o['estimates_basis']}")
        if s.get("complete"):
            c = s["criteria"]
            L.append(f"- **Criteria (1-5):** income {c['net_income']}, demand {c['demand']}, capital {c['capital']}, time {c['time']}, automation {c['automation']}, time-to-revenue {c['time_to_revenue']}, scalability {c['scalability']}, competition {c['competition']}, downside {c['downside']}, confidence {c['confidence']}")
        for a in o["assessments"]:
            if a.get("challenges"):
                L.append(f"- **Verifier challenge:** {a['challenges']}")
        for ad in o["adjustments"]:
            L.append(f"- **Verifier adjusted:** {', '.join(f'{k}={v}' for k, v in ad['changes'].items())}. {ad.get('reason', '')}")
        L.append("- **Evidence:**")
        for e in o["evidence"]:
            ck = e.get("check")
            mark = "unchecked" if not ck else ("verified, tier " + ck["tier"] if ck["verified"] else f"not verified ({ck.get('supports_claim')})")
            L.append(f"    - [{e['domain']}]({e['url']}) · {e['kind']} · {mark}: {e['claim']}")
        L.append("")
    L.append("## Rejected opportunities")
    L.append("")
    if r["rejected"]:
        L.append("| Opportunity | Category | Reason | Note | By |\n| --- | --- | --- | --- | --- |")
        for o in r["rejected"]:
            j = o["rejection"]
            L.append(f"| {o['title']} | {o['category']} | {j['reason']} | {j.get('note', '')} | {j['actor']} |")
        L.append("")
        L.append("Reasons so far: " + ", ".join(f"{k} {v}" for k, v in r["rejection_reasons"].most_common()))
    else:
        L.append("None yet.")
    L.append("")
    L.append("## Costs and time")
    L.append("")
    L.append(f"Cash spent to date: **${r['cash_total']:,.2f}**. Hours logged by Matt: **{r['hours_total']:.1f}**. Agent runs: {len(r['runs'])}.")
    L.append("")
    L.append("| Run | Actor | Cash | Basis |\n| --- | --- | --- | --- |")
    for c in r["costs"]:
        L.append(f"| {c['run_id']} | {c['actor']} | ${c.get('cash_usd', 0):,.2f} | {c.get('basis', '')} |")
    L.append("")
    if r["experiments"]:
        L.append("## Experiments, including failures")
        L.append("")
        L.append("| Opportunity | Experiment | Status | Outcome | Revenue | Cost |\n| --- | --- | --- | --- | --- | --- |")
        for x in r["experiments"]:
            L.append(f"| {x['opportunity']} | {x['description']} | {x['status']} | {x.get('outcome', '')} | {_money(x.get('revenue_usd'))} | {_money(x.get('cost_usd'))} |")
        L.append("")
    if clv:
        v = clv["verdict"]
        L.append("## Betting audit")
        L.append("")
        L.append(f"Verdict: **{v['label']}**")
        for x in v["reasons"]:
            L.append(f"- {x}")
        L.append("")
    return "\n".join(L) + "\n"


CSS = """
body{font:14px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;background:#f6f6f4;color:#1d1d1b}
main{max-width:1100px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px} h2{font-size:17px;margin:28px 0 8px}
.meta{color:#666;font-size:12px}
.tiles{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}
.tile{background:#fff;border:1px solid #ddd;border-radius:8px;padding:10px 14px;min-width:120px}
.tile b{display:block;font-size:22px}
table{border-collapse:collapse;width:100%;background:#fff;border:1px solid #ddd;border-radius:8px;overflow:hidden}
th,td{padding:6px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top;font-size:13px}
th{background:#fafafa;font-weight:600}
.bar{display:inline-block;height:8px;background:#3b6fd6;border-radius:4px;vertical-align:middle}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#eee}
.s-validated{background:#dff3e4}.s-execution_ready{background:#cfe3ff}.s-research_candidate{background:#fff3cd}.s-rejected{background:#f8d7da}
details{background:#fff;border:1px solid #ddd;border-radius:8px;padding:8px 12px;margin:8px 0}
summary{cursor:pointer;font-weight:600}
.ok{color:#1a7f37}.bad{color:#b42318}
"""


def dashboard(r: dict, clv: dict | None = None) -> str:
    h = html.escape
    out = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Opportunity engine</title><style>{CSS}</style></head><body><main>"]
    chain = f"<span class='{'ok' if r['chain_ok'] else 'bad'}'>{h(r['chain_msg'])}</span>"
    out.append(f"<h1>Opportunity engine</h1><div class='meta'>Generated {h(r['generated'])} · ledger {chain} · scoring config v{h(r['config']['version'])}</div>")
    out.append("<div class='tiles'>")
    for s in STAGES + ["rejected"]:
        out.append(f"<div class='tile'><b>{r['counts'].get(s, 0)}</b>{STAGE_LABEL[s]}</div>")
    out.append(f"<div class='tile'><b>${r['cash_total']:,.0f}</b>Cash spent</div><div class='tile'><b>{len(r['runs'])}</b>Agent runs</div></div>")
    out.append("<h2>Live opportunities</h2><p class='meta'>Score 0-100, discounted for evidence confidence. Dollar values are estimates, not results.</p>")
    out.append("<table><tr><th>#</th><th>Opportunity</th><th>Stage</th><th>Score</th><th>Asym.</th><th>Conf.</th><th>Evidence</th><th>Base net $/yr (est.)</th><th>Capital</th><th>Hrs/wk</th></tr>")
    for i, o in enumerate(r["live"], 1):
        s = o["score"]
        sc = s.get("score") or 0
        out.append(f"<tr><td>{i}</td><td><b>{h(o['title'])}</b><br><span class='meta'>{h(o['category'])}</span></td><td><span class='pill s-{o['stage']}'>{STAGE_LABEL[o['stage']]}</span></td>"
                   f"<td>{sc}<br><span class='bar' style='width:{sc:.0f}px'></span></td><td>{'yes' if s.get('asymmetric') else 'no'}</td><td>{s.get('criteria', {}).get('confidence', '-')}/5</td>"
                   f"<td>{o['evidence_verified']}/{o['evidence_total']} verified</td><td>{_money(o['inputs'].get('net_income_base_usd'))}</td><td>{_money(o['inputs'].get('capital_usd'))}</td><td>{o['inputs'].get('hours_per_week')}</td></tr>")
    out.append("</table>")
    for o in r["live"]:
        s = o["score"]
        c = s.get("criteria", {})
        crit = "".join(f"<tr><td>{h(k)}</td><td>{v}/5 <span class='bar' style='width:{v * 16}px'></span></td></tr>" for k, v in c.items())
        ev = "".join(
            f"<li><a href='{h(e['url'])}'>{h(e['domain'])}</a> · {h(e['kind'])} · "
            f"{'unchecked' if not e.get('check') else ('verified, tier ' + e['check']['tier'] if e['check']['verified'] else 'not verified')}: {h(e['claim'])}"
            + (f"<br><span class='meta'>Quote: “{h(e['check'].get('quote_found') or '')}”</span>" if e.get('check') and e['check'].get('quote_found') else "")
            + "</li>"
            for e in o["evidence"])
        ch = "".join(f"<p><b>Verifier:</b> {h(a['challenges'])}</p>" for a in o["assessments"] if a.get("challenges"))
        fe = o.get("first_experiment") or {}
        out.append(f"<details><summary>{h(o['title'])} · {STAGE_LABEL[o['stage']]} · {s.get('score')}</summary><p>{h(o['summary'])}</p>"
                   f"<p><b>Hypothesis:</b> {h(o['hypothesis'])}</p>"
                   + (f"<p><b>Contrarian angle:</b> {h(o['contrarian_angle'])}</p>" if o.get('contrarian_angle') else "")
                   + f"<p><b>Kill test:</b> {h(o['kill_test'])}</p>"
                   + (f"<p><b>First experiment:</b> {h(fe.get('description', ''))} (cash ${fe.get('cost_usd', 0):,.0f}; success = {h(str(fe.get('success_metric', '')))})</p>" if fe else "")
                   + f"<p><b>Estimate basis:</b> {h(o['estimates_basis'])}</p>{ch}<table>{crit}</table><ul>{ev}</ul></details>")
    out.append("<h2>Rejected, with reasons</h2>")
    if r["rejected"]:
        out.append("<table><tr><th>Opportunity</th><th>Category</th><th>Reason</th><th>Note</th><th>By</th></tr>")
        for o in r["rejected"]:
            j = o["rejection"]
            out.append(f"<tr><td>{h(o['title'])}</td><td>{h(o['category'])}</td><td>{h(j['reason'])}</td><td>{h(j.get('note', ''))}</td><td>{h(j['actor'])}</td></tr>")
        out.append("</table>")
    else:
        out.append("<p>None yet.</p>")
    out.append("<h2>Cost ledger</h2><table><tr><th>Run</th><th>Actor</th><th>Cash</th><th>Basis</th></tr>")
    for c in r["costs"]:
        out.append(f"<tr><td>{h(c['run_id'])}</td><td>{h(c['actor'])}</td><td>${c.get('cash_usd', 0):,.2f}</td><td>{h(c.get('basis', ''))}</td></tr>")
    out.append("</table>")
    if clv:
        v = clv["verdict"]
        out.append(f"<h2>Betting audit</h2><p><b>{h(v['label'])}</b></p><ul>" + "".join(f"<li>{h(x)}</li>" for x in v["reasons"]) + "</ul>")
    out.append("</main></body></html>")
    return "".join(out)


def export_sqlite(r: dict, db: Path):
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.executescript("""
    create table opportunities(key text primary key, title text, category text, stage text, score real, asymmetric int,
      confidence int, net_income_base_usd real, capital_usd real, hours_per_week real, ev_per_hour_usd real, evidence_verified int, evidence_total int);
    create table evidence(id text primary key, opportunity text, url text, domain text, kind text, claim text, verified int, tier text, supports text, quote text);
    create table rejections(opportunity text, reason text, note text, actor text, ts text);
    create table costs(run_id text, actor text, cash_usd real, basis text, ts text);
    """)
    for o in r["live"] + r["rejected"]:
        s = o["score"]
        con.execute("insert into opportunities values(?,?,?,?,?,?,?,?,?,?,?,?,?)", (o["key"], o["title"], o["category"], o["stage"], s.get("score"), int(bool(s.get("asymmetric"))),
                    s.get("criteria", {}).get("confidence"), o["inputs"].get("net_income_base_usd"), o["inputs"].get("capital_usd"), o["inputs"].get("hours_per_week"), s.get("ev_per_hour_usd"),
                    o["evidence_verified"], o["evidence_total"]))
        for e in o["evidence"]:
            ck = e.get("check") or {}
            con.execute("insert into evidence values(?,?,?,?,?,?,?,?,?,?)", (e["id"], o["key"], e["url"], e["domain"], e["kind"], e["claim"], int(bool(ck.get("verified"))), ck.get("tier"), ck.get("supports_claim"), ck.get("quote_found")))
        if o["rejection"]:
            j = o["rejection"]
            con.execute("insert into rejections values(?,?,?,?,?)", (o["key"], j["reason"], j.get("note"), j["actor"], j["ts"]))
    for c in r["costs"]:
        con.execute("insert into costs values(?,?,?,?,?)", (c["run_id"], c["actor"], c.get("cash_usd", 0), c.get("basis"), c["ts"]))
    con.commit()
    con.close()


def write_all(out_dir: Path | None = None, path: Path | None = None) -> dict:
    out_dir = out_dir or E.root() / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    r = build(path)
    clv_file = E.root() / "data" / "clv_audit.json"
    clv = json.loads(clv_file.read_text()) if clv_file.exists() else None
    (out_dir / "brief.md").write_text(markdown(r, clv), encoding="utf-8")
    (out_dir / "dashboard.html").write_text(dashboard(r, clv), encoding="utf-8")
    export_sqlite(r, E.root() / "data" / "ledger.db")
    return r
