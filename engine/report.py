"""Readable outputs: Markdown brief, static HTML dashboard, SQLite export."""
from __future__ import annotations

import html
import json
import sqlite3
from collections import Counter
from pathlib import Path

from . import events as E
from .scoring import gates, load_config, normalize_inputs, score
from .state import STAGES, eligible_stage, evidence_list, fold, verified_evidence

STAGE_LABEL = {"speculative": "Speculative", "research_candidate": "Research candidate", "validated": "Validated",
               "execution_ready": "Execution-ready", "rejected": "Rejected"}
TRACK_LABEL = {"A": "A · Income acceleration", "B": "B · Automated income", "C": "C · Experimental", None: "Unclassified"}
TYPE_LABEL = {"active": "Active", "semi_passive": "Semi-passive", "automated": "Automated", None: "?"}


def _touched_by(events: list[dict], run_ids: set[str]) -> set[str]:
    out = set()
    for e in events:
        if e["run_id"] in run_ids:
            p = e["payload"]
            k = p.get("opportunity") or (p.get("key") if e["type"] == "opportunity.proposed" else None)
            if k:
                out.add(k)
    return out


def build(path: Path | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    events = E.read_events(path)
    ok, chain_msg = E.verify_chain(events)
    st = fold(events)
    agent_runs = [r for r, v in st["runs"].items() if v.get("actor") in ("scout", "verifier")]
    last_runs = set(agent_runs[-2:]) if agent_runs else set()
    touched = _touched_by(events, last_runs)
    rows = []
    for o in st["opps"].values():
        ev = evidence_list(o)
        s = score(o["inputs"], ev, cfg)
        g = gates(o, ev, cfg)
        cl = o.get("classification") or {}
        rows.append({
            "key": o["key"], "title": o["title"], "category": o["category"], "stage": o["stage"],
            "track": cl.get("track"), "income_type": cl.get("income_type"), "legality": cl.get("legality_status"),
            "summary": o["summary"], "hypothesis": o["hypothesis"], "kill_test": o["kill_test"],
            "contrarian_angle": o.get("contrarian_angle"), "first_experiment": o.get("first_experiment") or {},
            "inputs": normalize_inputs(o["inputs"]), "estimates_basis": o["estimates_basis"], "score": s, "gates": g,
            "evidence_total": len(o["evidence"]), "evidence_verified": len(verified_evidence(o)),
            "independent_sources": sum(1 for e in verified_evidence(o) if e.get("origin") == "verifier"),
            "evidence": ev, "rejection": o["rejection"], "eligible": eligible_stage(o, cfg) if o["stage"] != "rejected" else None,
            "assessments": o["assessments"], "adjustments": o["adjustments"], "experiments": o["experiments"],
            "blind": o.get("blind_estimates", []), "new_this_run": o["key"] in touched,
        })
    live = [r for r in rows if r["stage"] != "rejected"]
    qualified = sorted([r for r in live if r["gates"]["qualified"]], key=lambda r: (-(r["score"].get("score") or 0), r["key"]))
    unqualified = [r for r in live if not r["gates"]["qualified"]]
    rejected = [r for r in rows if r["stage"] == "rejected"]
    return {
        "generated": E.now_iso(), "chain_ok": ok, "chain_msg": chain_msg, "config": cfg,
        "counts": Counter(r["stage"] for r in rows), "track_counts": Counter(r["track"] for r in live),
        "overall": qualified, "by_track": {t: [r for r in qualified if r["track"] == t] for t in ("A", "B", "C")},
        "unqualified": unqualified, "rejected": rejected, "live": live,
        "rejection_reasons": Counter(r["rejection"]["reason"] for r in rejected),
        "runs": st["runs"], "costs": st["costs"], "cash_total": sum(c.get("cash_usd", 0) for c in st["costs"]),
        "hours_total": sum(t["hours"] for t in st["time"]), "experiments": [x for r in rows for x in r["experiments"]],
        "events": len(events), "last_runs": sorted(last_runs),
    }


def _m(v):
    return "n/a" if v is None else (f"-${-v:,.0f}" if v < 0 else f"${v:,.0f}")


def _flags(r):
    u = r["score"].get("unsupported", [])
    return ", ".join(u) if u else "none"


def _table_md(rows):
    L = ["| # | Opportunity | Track | Type | Stage | Score | Income scored | $/hour yr 1 | Setup h | Maint. h/mo | $0 test | Unsupported |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for i, r in enumerate(rows, 1):
        s, x = r["score"], r["inputs"]
        cap = f" (x{s.get('income_multiplier')})" if s.get("capped") else ""
        L.append(f"| {i} | {r['title']}{' · NEW' if r['new_this_run'] else ''} | {r['track'] or '?'} | {TYPE_LABEL[r['income_type']]} | {STAGE_LABEL[r['stage']]} | {s.get('score')}{cap} | {_m(s.get('income_scored_usd'))} | {_m(s.get('return_per_hour_usd'))} | {x.get('setup_hours')} | {x.get('maintenance_hours_per_month')} | {'yes' if r['gates']['zero_cost_test'] else 'NO'} | {_flags(r)} |")
    return L


def markdown(r: dict, clv: dict | None = None) -> str:
    cfg = r["config"]
    L = ["# Opportunity brief", "", f"Generated {r['generated']} · ledger {r['chain_msg']} · scoring config v{cfg['version']} ({cfg.get('status', '')})", ""]
    L += ["Scores are 0-100 under calibration weights. Income is net of operating expenses. **Unsupported** lists estimates not backed by a verified source; they are guesses until tested. No probabilities or expected values are used.", ""]
    L += ["## Pipeline", "", "| Stage | Count |", "| --- | --- |"] + [f"| {STAGE_LABEL[s]} | {r['counts'].get(s, 0)} |" for s in STAGES + ["rejected"]] + [""]
    L += ["## Overall ranking (qualified only)", ""] + _table_md(r["overall"]) + [""]
    for t in ("A", "B", "C"):
        L += [f"## Track {TRACK_LABEL[t]}", ""]
        L += (_table_md(r["by_track"][t]) if r["by_track"][t] else ["No qualified opportunities yet."]) + [""]
    if r["unqualified"]:
        L += ["## Not qualified (failed a gate, not ranked whatever the score)", "", "| Opportunity | Track | Failed gate | Note |", "| --- | --- | --- | --- |"]
        for x in r["unqualified"]:
            for gname in ("evidence", "legality", "risk"):
                if not x["gates"][gname]["pass"]:
                    L.append(f"| {x['title']} | {x['track'] or '?'} | {gname} | {x['gates'][gname]['note']} |")
        L.append("")
    L += ["## Details: new or changed this run", ""]
    fresh = [x for x in r["live"] if x["new_this_run"]]
    for x in sorted(fresh, key=lambda x: (x["track"] or "Z", -(x["score"].get("score") or 0))):
        s, i, fe, g = x["score"], x["inputs"], x["first_experiment"], x["gates"]
        L += [f"### {x['title']}", "", f"**Track {x['track']}** · {TYPE_LABEL[x['income_type']]} income · {STAGE_LABEL[x['stage']]} (gates allow {STAGE_LABEL[x['eligible']]}) · score {s.get('score')}" + (f", reduced from {s.get('raw_score')} by the income floor (x{s.get('income_multiplier')})" if s.get("capped") else ""), "", x["summary"], ""]
        L.append(f"- **Income, net of operating costs (estimates):** conservative {_m(i.get('income_conservative_usd'))}, base {_m(i.get('income_base_usd'))}, upside {_m(i.get('income_upside_usd'))}; operating costs {_m(i.get('operating_cost_usd_per_year'))}/yr; capital {_m(i.get('capital_usd'))}; worst loss {_m(i.get('max_loss_usd'))}")
        L.append(f"- **Time:** {i.get('setup_hours')} setup hours, {i.get('maintenance_hours_per_month')} maintenance hours a month; first revenue in about {i.get('months_to_first_revenue')} months")
        L.append(f"- **Unsupported estimates:** {_flags(x)}")
        L.append(f"- **Estimate basis:** {x['estimates_basis']}")
        if x.get("contrarian_angle"):
            L.append(f"- **Contrarian angle:** {x['contrarian_angle']}")
        L.append(f"- **Smallest experiment:** {fe.get('description')} Cost {_m(fe.get('cost_usd', 0))}, about {fe.get('hours', '?')} h. Success: {fe.get('success_metric')}. Kill: {fe.get('kill_threshold') or x['kill_test']}")
        L.append(f"- **Gates:** " + "; ".join(f"{k} {'pass' if g[k]['pass'] else 'FAIL'} ({g[k]['note']})" for k in ("evidence", "legality", "risk", "experiment")))
        for b in x["blind"]:
            L.append(f"- **Blind verifier estimate:** base {_m(b.get('income_base_usd'))}, {b.get('setup_hours')} setup h, {b.get('maintenance_hours_per_month')} h/mo. {b.get('notes', '')}")
        for a in x["assessments"][-1:]:
            if a.get("challenges"):
                L.append(f"- **Verifier challenge:** {a['challenges']}")
        L.append("- **Evidence:**")
        for e in x["evidence"]:
            ck = e.get("check")
            mark = "unchecked" if not ck else ("verified, tier " + ck["tier"] if ck["verified"] else f"not verified ({ck.get('supports_claim')})")
            who = "found by Verifier" if e.get("origin") == "verifier" else "Scout"
            L.append(f"    - [{e['domain']}]({e['url']}) · {e['kind']} · {who} · {mark}: {e['claim']}")
        L.append("")
    stale = [x for x in r["live"] if not x["new_this_run"]]
    if stale:
        L += ["## Unchanged since earlier runs (not re-surfaced)", "", "These have no new information this run. Full details are in earlier briefs and the dashboard.", "",
              "| Opportunity | Track | Stage | Score |", "| --- | --- | --- | --- |"]
        L += [f"| {x['title']} | {x['track']} | {STAGE_LABEL[x['stage']]} | {x['score'].get('score')} |" for x in stale] + [""]
    L += ["## Rejected opportunities", ""]
    if r["rejected"]:
        L += ["| Opportunity | Track | Reason | Note | By |", "| --- | --- | --- | --- | --- |"]
        L += [f"| {x['title']} | {x['track'] or '?'} | {x['rejection']['reason']} | {x['rejection'].get('note', '')} | {x['rejection']['actor']} |" for x in r["rejected"]]
        L += ["", "Reasons so far: " + ", ".join(f"{k} {v}" for k, v in r["rejection_reasons"].most_common()), ""]
    L += ["## Costs and time", "", f"Cash spent to date: **${r['cash_total']:,.2f}**. Hours logged by Matt: **{r['hours_total']:.1f}**. Runs: {len(r['runs'])}.", "",
          "| Run | Actor | Cash | Basis |", "| --- | --- | --- | --- |"]
    L += [f"| {c['run_id']} | {c['actor']} | ${c.get('cash_usd', 0):,.2f} | {c.get('basis', '')} |" for c in r["costs"]] + [""]
    if r["experiments"]:
        L += ["## Experiments, including failures", "", "| Opportunity | Experiment | Status | Outcome | Revenue | Cost |", "| --- | --- | --- | --- | --- | --- |"]
        L += [f"| {x['opportunity']} | {x['description']} | {x['status']} | {x.get('outcome', '')} | {_m(x.get('revenue_usd'))} | {_m(x.get('cost_usd'))} |" for x in r["experiments"]] + [""]
    if clv:
        L += ["## Betting audit", "", f"Verdict: **{clv['verdict']['label']}**"] + [f"- {x}" for x in clv["verdict"]["reasons"]] + [""]
    return "\n".join(L) + "\n"


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#f4f3ef,#15171a);--panel:light-dark(#fff,#1e2125);--ink:light-dark(#1b1c1e,#e9e9e6);--mute:light-dark(#62656b,#a2a6ad);--rule:light-dark(#dedcd5,#33373d);--acc:#2f63c9;--A:#2f63c9;--B:#1f8a5b;--C:#b5552a}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px max(4vw,14px)}h1{font-size:26px;margin:0 0 4px;line-height:1.1}h2{font-size:18px;margin:30px 0 8px}
.meta{color:var(--mute);font-size:13px}.tiles{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}
.tile{background:var(--panel);border:1px solid var(--rule);border-radius:8px;padding:10px 14px;min-width:118px}.tile b{display:block;font-size:22px}
.scroll{overflow-x:auto;border:1px solid var(--rule);border-radius:8px;background:var(--panel)}
table{border-collapse:collapse;width:100%}th,td{padding:6px 8px;border-bottom:1px solid var(--rule);text-align:left;vertical-align:top;font-size:13px}
th{font-weight:600;white-space:nowrap}td.n{text-align:right;white-space:nowrap}
.bar{display:inline-block;height:7px;border-radius:4px;background:var(--acc);vertical-align:middle;margin-left:6px}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;border:1px solid var(--rule);white-space:nowrap}
.tA{color:var(--A);border-color:var(--A)}.tB{color:var(--B);border-color:var(--B)}.tC{color:var(--C);border-color:var(--C)}
.warn{color:#b42318}.ok{color:#1a7f37}.new{font-size:11px;font-weight:700;color:var(--acc);margin-left:4px}
details{background:var(--panel);border:1px solid var(--rule);border-radius:8px;padding:8px 12px;margin:8px 0}summary{cursor:pointer;font-weight:600}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}.tabs button{font:inherit;font-size:13px;padding:6px 12px;min-height:36px;border-radius:18px;border:1px solid var(--rule);background:var(--panel);color:var(--ink);cursor:pointer}
.tabs button[aria-pressed=true]{background:var(--ink);color:var(--bg)}
"""


def _row_html(i, x):
    h = html.escape
    s, g, inp = x["score"], x["gates"], x["inputs"]
    sc = s.get("score") or 0
    cap = f" <span class='meta'>(x{s.get('income_multiplier')})</span>" if s.get("capped") else ""
    uns = ", ".join(s.get("unsupported", [])) or "none"
    return (f"<tr data-track='{x['track']}'><td class='n'>{i}</td><td><b>{h(x['title'])}</b>{'<span class=new>NEW</span>' if x['new_this_run'] else ''}<br><span class='meta'>{h(x['category'])}</span></td>"
            f"<td><span class='pill t{x['track']}'>{x['track']}</span></td><td>{TYPE_LABEL[x['income_type']]}</td><td>{STAGE_LABEL[x['stage']]}</td>"
            f"<td class='n'>{sc}{cap}<br><span class='bar' style='width:{sc * 0.6:.0f}px'></span></td>"
            f"<td class='n'>{_m(inp.get('income_conservative_usd'))} / {_m(inp.get('income_base_usd'))} / {_m(inp.get('income_upside_usd'))}</td>"
            f"<td class='n'>{_m(s.get('return_per_hour_usd'))}</td><td class='n'>{inp.get('setup_hours')} / {inp.get('maintenance_hours_per_month')}</td>"
            f"<td>{'<span class=ok>$0</span>' if g['zero_cost_test'] else '<span class=warn>needs approval</span>'}</td><td class='{'warn' if uns != 'none' else ''}'>{h(uns)}</td></tr>")


def dashboard(r: dict, clv: dict | None = None, extra_html: str = "") -> str:
    h = html.escape
    cfg = r["config"]
    o = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Opportunity engine</title><style>{CSS}</style></head><body><main>"]
    o.append(f"<h1>Opportunity engine</h1><div class='meta'>Generated {h(r['generated'])} · ledger <span class='{'ok' if r['chain_ok'] else 'warn'}'>{h(r['chain_msg'])}</span> · scoring v{h(cfg['version'])}: {h(cfg.get('status', ''))}</div>")
    o.append("<div class='tiles'>" + "".join(f"<div class='tile'><b>{r['counts'].get(s, 0)}</b>{STAGE_LABEL[s]}</div>" for s in STAGES + ["rejected"]))
    o.append("".join(f"<div class='tile'><b>{len(r['by_track'][t])}</b>Qualified, track {t}</div>" for t in "ABC"))
    o.append(f"<div class='tile'><b>${r['cash_total']:,.0f}</b>Cash spent</div></div>")
    o.append("<h2>Rankings</h2><p class='meta'>Qualified opportunities only. Income is conservative / base / upside, net of operating costs; all are estimates. Hours are setup / maintenance per month. Unsupported lists estimates not backed by a verified source.</p>")
    o.append("<div class='tabs' role='group' aria-label='Track filter'>" + "".join(f"<button data-f='{k}' aria-pressed='{'true' if k == 'all' else 'false'}'>{lab}</button>" for k, lab in (("all", "Overall"), ("A", TRACK_LABEL["A"]), ("B", TRACK_LABEL["B"]), ("C", TRACK_LABEL["C"]))) + "</div>")
    o.append("<div class='scroll'><table id='rank'><tr><th>#</th><th>Opportunity</th><th>Track</th><th>Type</th><th>Stage</th><th>Score</th><th>Income $/yr</th><th>$/hour yr 1</th><th>Hours</th><th>Test</th><th>Unsupported</th></tr>")
    o += [_row_html(i, x) for i, x in enumerate(r["overall"], 1)]
    o.append("</table></div>")
    if r["unqualified"]:
        o.append("<h2>Not qualified</h2><p class='meta'>Failed an evidence, legality or risk gate, so not ranked whatever the score.</p><div class='scroll'><table><tr><th>Opportunity</th><th>Track</th><th>Failed gate</th><th>Note</th><th>Score if it qualified</th></tr>")
        for x in r["unqualified"]:
            for gname in ("evidence", "legality", "risk"):
                if not x["gates"][gname]["pass"]:
                    o.append(f"<tr><td>{h(x['title'])}</td><td><span class='pill t{x['track']}'>{x['track']}</span></td><td>{gname}</td><td>{h(x['gates'][gname]['note'])}</td><td class='n'>{x['score'].get('score')}</td></tr>")
        o.append("</table></div>")
    o.append(extra_html)
    o.append("<h2>Details</h2>")
    for x in sorted(r["live"], key=lambda x: (not x["new_this_run"], x["track"] or "Z", -(x["score"].get("score") or 0))):
        s, i, fe, g = x["score"], x["inputs"], x["first_experiment"], x["gates"]
        crit = "".join(f"<tr><td>{h(k)}</td><td class='n'>{v}/5</td><td>{cfg['criteria'][k]['weight']:.0%}</td></tr>" for k, v in s.get("criteria", {}).items())
        ev = "".join(f"<li><a href='{h(e['url'])}'>{h(e['domain'])}</a> · {h(e['kind'])} · {'Verifier-found' if e.get('origin') == 'verifier' else 'Scout'} · "
                     f"{'unchecked' if not e.get('check') else ('verified, tier ' + e['check']['tier'] if e['check']['verified'] else 'not verified')}: {h(e['claim'])}"
                     + (f"<br><span class='meta'>Quote: “{h(e['check'].get('quote_found') or '')}”</span>" if e.get('check') and e['check'].get('quote_found') else "") + "</li>" for e in x["evidence"])
        chal = "".join(f"<p><b>Verifier challenge:</b> {h(a['challenges'])}</p>" for a in x["assessments"][-1:] if a.get("challenges"))
        blind = "".join(f"<p><b>Blind estimate:</b> base {_m(b.get('income_base_usd'))}, {b.get('setup_hours')} setup h, {b.get('maintenance_hours_per_month')} h/mo. {h(b.get('notes', ''))}</p>" for b in x["blind"])
        gl = " · ".join(f"{k}: <span class='{'ok' if g[k]['pass'] else 'warn'}'>{'pass' if g[k]['pass'] else 'FAIL'}</span>" for k in ("evidence", "legality", "risk", "experiment"))
        o.append(f"<details><summary><span class='pill t{x['track']}'>{x['track']}</span> {h(x['title'])} · {STAGE_LABEL[x['stage']]} · {s.get('score')}{' · NEW' if x['new_this_run'] else ''}</summary>"
                 f"<p>{h(x['summary'])}</p><p><b>Hypothesis:</b> {h(x['hypothesis'])}</p>" + (f"<p><b>Contrarian angle:</b> {h(x['contrarian_angle'])}</p>" if x.get('contrarian_angle') else "")
                 + f"<p><b>Income (estimates, net):</b> {_m(i.get('income_conservative_usd'))} / {_m(i.get('income_base_usd'))} / {_m(i.get('income_upside_usd'))}; operating costs {_m(i.get('operating_cost_usd_per_year'))}/yr; capital {_m(i.get('capital_usd'))}; worst loss {_m(i.get('max_loss_usd'))}. "
                 f"<b>Time:</b> {i.get('setup_hours')} setup h + {i.get('maintenance_hours_per_month')} h/month. <b>Unsupported:</b> <span class='warn'>{h(', '.join(s.get('unsupported', [])) or 'none')}</span></p>"
                 f"<p><b>Estimate basis:</b> {h(x['estimates_basis'])}</p>"
                 f"<p><b>Smallest experiment:</b> {h(fe.get('description', ''))} Cost {_m(fe.get('cost_usd', 0))}. Success: {h(str(fe.get('success_metric', '')))}. Kill: {h(str(fe.get('kill_threshold') or x['kill_test']))}</p>"
                 f"<p><b>Gates:</b> {gl}</p>{blind}{chal}<div class='scroll'><table><tr><th>Criterion</th><th>Score</th><th>Weight</th></tr>{crit}</table></div><ul>{ev}</ul></details>")
    o.append("<h2>Rejected, with reasons</h2>")
    if r["rejected"]:
        o.append("<div class='scroll'><table><tr><th>Opportunity</th><th>Track</th><th>Reason</th><th>Note</th><th>By</th></tr>")
        o += [f"<tr><td>{h(x['title'])}</td><td>{x['track'] or '?'}</td><td>{h(x['rejection']['reason'])}</td><td>{h(x['rejection'].get('note', ''))}</td><td>{h(x['rejection']['actor'])}</td></tr>" for x in r["rejected"]]
        o.append("</table></div>")
    o.append("<h2>Cost ledger</h2><div class='scroll'><table><tr><th>Run</th><th>Actor</th><th>Cash</th><th>Basis</th></tr>")
    o += [f"<tr><td>{h(c['run_id'])}</td><td>{h(c['actor'])}</td><td class='n'>${c.get('cash_usd', 0):,.2f}</td><td>{h(c.get('basis', ''))}</td></tr>" for c in r["costs"]]
    o.append("</table></div>")
    if clv:
        o.append(f"<h2>Betting audit</h2><p><b>{h(clv['verdict']['label'])}</b></p><ul>" + "".join(f"<li>{h(x)}</li>" for x in clv["verdict"]["reasons"]) + "</ul>")
    o.append("""</main><script>{const bs=document.querySelectorAll('.tabs button');const rows=document.querySelectorAll('#rank tr[data-track]');
bs.forEach(b=>b.addEventListener('click',()=>{bs.forEach(x=>x.setAttribute('aria-pressed',x===b));let n=0;rows.forEach(r=>{const show=b.dataset.f==='all'||r.dataset.track===b.dataset.f;r.style.display=show?'':'none';if(show){n++;r.cells[0].textContent=n}})}));}</script></body></html>""")
    return "".join(o)


def export_sqlite(r: dict, db: Path):
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.executescript("""
    create table opportunities(key text primary key, title text, category text, track text, income_type text, stage text, qualified int, score real,
      income_conservative_usd real, income_base_usd real, income_upside_usd real, setup_hours real, maintenance_hours_per_month real, unsupported text);
    create table evidence(id text primary key, opportunity text, url text, domain text, kind text, origin text, claim text, verified int, tier text, supports text, quote text);
    create table rejections(opportunity text, reason text, note text, actor text, ts text);
    create table costs(run_id text, actor text, cash_usd real, basis text, ts text);
    """)
    for x in r["live"] + r["rejected"]:
        s, i = x["score"], x["inputs"]
        con.execute("insert into opportunities values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (x["key"], x["title"], x["category"], x["track"], x["income_type"], x["stage"], int(x["gates"]["qualified"]), s.get("score"),
                    i.get("income_conservative_usd"), i.get("income_base_usd"), i.get("income_upside_usd"), i.get("setup_hours"), i.get("maintenance_hours_per_month"), ",".join(s.get("unsupported", []))))
        for e in x["evidence"]:
            ck = e.get("check") or {}
            con.execute("insert into evidence values(?,?,?,?,?,?,?,?,?,?,?)", (e["id"], x["key"], e["url"], e["domain"], e["kind"], e.get("origin"), e["claim"], int(bool(ck.get("verified"))), ck.get("tier"), ck.get("supports_claim"), ck.get("quote_found")))
        if x["rejection"]:
            j = x["rejection"]
            con.execute("insert into rejections values(?,?,?,?,?)", (x["key"], j["reason"], j.get("note"), j["actor"], j["ts"]))
    for c in r["costs"]:
        con.execute("insert into costs values(?,?,?,?,?)", (c["run_id"], c["actor"], c.get("cash_usd", 0), c.get("basis"), c["ts"]))
    con.commit()
    con.close()


def write_all(out_dir: Path | None = None, path: Path | None = None, extra_html: str = "") -> dict:
    out_dir = out_dir or E.root() / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    r = build(path)
    clv_file = E.root() / "data" / "clv_audit.json"
    clv = json.loads(clv_file.read_text()) if clv_file.exists() else None
    cal_file = out_dir / "calibration.json"
    if not extra_html and cal_file.exists():
        from .analysis import calibration_html
        extra_html = calibration_html(json.loads(cal_file.read_text()))
    (out_dir / "brief.md").write_text(markdown(r, clv), encoding="utf-8")
    (out_dir / "dashboard.html").write_text(dashboard(r, clv, extra_html), encoding="utf-8")
    export_sqlite(r, E.root() / "data" / "ledger.db")
    return r
