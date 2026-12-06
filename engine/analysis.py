"""Calibration and QA analyses: before/after rankings, weight sensitivity, verifier independence."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import events as E
from . import scoring as S2
from . import scoring_v1 as S1
from .state import evidence_list, fold


def _rank(rows: list[dict], key: str) -> dict[str, int]:
    ordered = sorted(rows, key=lambda r: (-(r[key] if r[key] is not None else -1), r["key"]))
    return {r["key"]: i + 1 for i, r in enumerate(ordered)}


def before_after(calibration_run: str, path: Path | None = None) -> list[dict]:
    evs = E.read_events(path)
    cut = next((i for i, e in enumerate(evs) if e["run_id"] == calibration_run), len(evs))
    before = fold(evs[:cut])
    after = fold(evs)
    cfg1 = S1.load_config()
    cfg2 = S2.load_config()
    rows = []
    for k, o in after["opps"].items():
        ob = before["opps"].get(k)
        s1 = S1.score(ob["inputs"], evidence_list(ob), cfg1) if ob else {}
        s2 = S2.score(o["inputs"], evidence_list(o), cfg2)
        g = S2.gates(o, evidence_list(o), cfg2)
        rows.append({
            "key": k, "title": o["title"], "track": o.get("classification", {}).get("track"),
            "stage_before": ob["stage"] if ob else None, "stage_after": o["stage"],
            "v1": s1.get("score"), "v2": s2.get("score"), "v2_raw": s2.get("raw_score"), "capped": s2.get("capped"),
            "qualified": g["qualified"] and o["stage"] != "rejected", "unsupported": s2.get("unsupported", []),
        })
    live_v1 = [r for r in rows if r["stage_before"] != "rejected"]
    live_v2 = [r for r in rows if r["qualified"]]
    r1, r2 = _rank(live_v1, "v1"), _rank(live_v2, "v2")
    for r in rows:
        r["rank_v1"] = r1.get(r["key"])
        r["rank_v2"] = r2.get(r["key"])
    return sorted(rows, key=lambda r: (r["rank_v2"] is None, r["rank_v2"] or 99, r["rank_v1"] or 99))


def sensitivity(step: float = 0.05, path: Path | None = None) -> dict:
    """Shift each weight by +/- step (renormalised) and report how far each rank moves."""
    st = fold(E.read_events(path))
    cfg = S2.load_config()
    live = {k: o for k, o in st["opps"].items() if o["stage"] != "rejected" and S2.gates(o, evidence_list(o), cfg)["qualified"]}

    def ranks(c):
        rows = [{"key": k, "s": S2.score(o["inputs"], evidence_list(o), c).get("score")} for k, o in live.items()]
        return _rank(rows, "s")

    base = ranks(cfg)
    shifts = {k: 0 for k in live}
    top3_changes = 0
    scenarios = 0
    for name in cfg["criteria"]:
        for sign in (1, -1):
            c = copy.deepcopy(cfg)
            w = c["criteria"][name]["weight"] + sign * step
            if w <= 0:
                continue
            c["criteria"][name]["weight"] = w
            total = sum(v["weight"] for v in c["criteria"].values())
            for v in c["criteria"].values():
                v["weight"] /= total
            r = ranks(c)
            scenarios += 1
            for k in live:
                shifts[k] = max(shifts[k], abs(r[k] - base[k]))
            if {k for k, v in r.items() if v <= 3} != {k for k, v in base.items() if v <= 3}:
                top3_changes += 1
    return {"step": step, "scenarios": scenarios, "base_rank": base, "max_rank_shift": shifts, "top3_changed_in": top3_changes}


def independence(path: Path | None = None) -> list[dict]:
    evs = E.read_events(path)
    st = fold(evs)
    out = []
    for rid, run in st["runs"].items():
        if run.get("actor") != "verifier":
            continue
        checks = [e for e in evs if e["run_id"] == rid and e["type"] == "evidence.checked"]
        added = [e for e in evs if e["run_id"] == rid and e["type"] == "evidence.added"]
        adj = [e for e in evs if e["run_id"] == rid and e["type"] == "inputs.adjusted"]
        blind = [e for e in evs if e["run_id"] == rid and e["type"] == "estimate.blind"]
        rej = [e for e in evs if e["run_id"] == rid and e["type"] == "opportunity.rejected"]
        down = sum(len(a["payload"]["changes"]) for a in adj)
        out.append({
            "run_id": rid,
            "saw_scout_estimates": not run.get("blind", False),
            "evidence_rechecked": len(checks) - len(added),
            "evidence_found_independently": len(added),
            "blind_estimates": len(blind),
            "conservative_adjustments": down,
            "rejections": len(rej),
            "share_independent_sources": round(len(added) / max(len(checks), 1), 2),
        })
    return out


def redact_run(src: str | Path, dst: str | Path) -> dict:
    """Strip the Scout's numbers and reasoning so a Verifier can estimate blind."""
    run = json.loads(Path(src).read_text(encoding="utf-8"))
    keep = ("key", "title", "category", "track", "summary", "evidence", "first_experiment")
    red = {"run_id": run["run_id"], "redacted_for_blind_verification": True,
           "opportunities": [{k: o[k] for k in keep if k in o} for o in run["opportunities"]]}
    for o in red["opportunities"]:
        o["evidence"] = [{k: e[k] for k in ("id", "url", "kind", "claim")} for e in o["evidence"]]
        if o.get("first_experiment"):
            o["first_experiment"] = {k: v for k, v in o["first_experiment"].items() if k in ("description", "success_metric", "kill_threshold")}
    Path(dst).write_text(json.dumps(red, indent=2), encoding="utf-8")
    return red


def calibration_report(calibration_run: str, out_dir: Path | None = None, path: Path | None = None) -> dict:
    out_dir = out_dir or E.root() / "reports"
    rows = before_after(calibration_run, path)
    sens = sensitivity(path=path)
    ind = independence(path)
    data = {"calibration_run": calibration_run, "generated": E.now_iso(), "rows": rows, "sensitivity": sens, "independence": ind,
            "config_v1": S1.config_hash(S1.load_config()), "config_v2": S2.config_hash(S2.load_config())}
    (out_dir / "calibration.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    L = [f"# Calibration report: {calibration_run}", "", f"Generated {data['generated']}. v1 config hash {data['config_v1']}, v2 config hash {data['config_v2']}.", "",
         "## Before and after rankings", "",
         "v1 ranks every non-rejected opportunity. v2 ranks only opportunities that pass the evidence, legality and risk gates.", "",
         "| Opportunity | Track | v1 rank | v1 score | v2 rank | v2 score | Income floor applied | Stage before | Stage after | Unsupported in v2 |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        L.append(f"| {r['title']} | {r['track'] or '?'} | {r['rank_v1'] or '-'} | {r['v1'] if r['v1'] is not None else '-'} | {r['rank_v2'] or '-'} | {r['v2']} | {'yes' if r['capped'] else ''} | {r['stage_before'] or 'new'} | {r['stage_after']} | {', '.join(r['unsupported']) or 'none'} |")
    L += ["", "## Weight sensitivity", "", f"Each of the 7 weights moved by +/-{sens['step']:.0%} and the rest renormalised: {sens['scenarios']} scenarios. The top 3 changed membership in {sens['top3_changed_in']} of them.", "",
          "| Opportunity | Base rank | Largest rank move |", "| --- | --- | --- |"]
    for k, v in sorted(sens["base_rank"].items(), key=lambda x: x[1]):
        L.append(f"| {k} | {v} | {sens['max_rank_shift'][k]} |")
    L += ["", "## Verifier independence", "", "| Verifier run | Saw Scout's estimates | Scout sources re-checked | Sources found independently | Share independent | Blind estimates | Fields adjusted | Rejections |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for i in ind:
        L.append(f"| {i['run_id']} | {'yes' if i['saw_scout_estimates'] else 'no'} | {i['evidence_rechecked']} | {i['evidence_found_independently']} | {i['share_independent_sources']:.0%} | {i['blind_estimates']} | {i['conservative_adjustments']} | {i['rejections']} |")
    (out_dir / "calibration.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return data


def calibration_html(data: dict) -> str:
    import html as H
    h = H.escape
    o = ["<h2>Calibration: before and after</h2><p class='meta'>v1 ranked every live opportunity; v2 ranks only those passing the gates. Scores are not comparable across versions; ranks are.</p>",
         "<div class='scroll'><table><tr><th>Opportunity</th><th>Track</th><th>v1 rank</th><th>v1</th><th>v2 rank</th><th>v2</th><th>Stage before → after</th></tr>"]
    for r in data["rows"]:
        o.append(f"<tr><td>{h(r['title'])}</td><td>{r['track'] or '?'}</td><td class='n'>{r['rank_v1'] or '-'}</td><td class='n'>{r['v1'] if r['v1'] is not None else '-'}</td><td class='n'>{r['rank_v2'] or '-'}</td><td class='n'>{r['v2']}{' (floor)' if r['capped'] else ''}</td><td>{h(str(r['stage_before'] or 'new'))} → {h(r['stage_after'])}</td></tr>")
    o.append("</table></div>")
    s = data["sensitivity"]
    o.append(f"<p class='meta'>Weight sensitivity: {s['scenarios']} scenarios (each weight ±{s['step']:.0%}); top-3 membership changed in {s['top3_changed_in']}.</p>")
    o.append("<h2>Verifier independence</h2><div class='scroll'><table><tr><th>Run</th><th>Saw Scout estimates</th><th>Re-checked</th><th>Found independently</th><th>Blind estimates</th><th>Rejections</th></tr>")
    for i in data["independence"]:
        o.append(f"<tr><td>{h(i['run_id'])}</td><td>{'yes' if i['saw_scout_estimates'] else 'no'}</td><td class='n'>{i['evidence_rechecked']}</td><td class='n'>{i['evidence_found_independently']}</td><td class='n'>{i['blind_estimates']}</td><td class='n'>{i['rejections']}</td></tr>")
    o.append("</table></div>")
    return "".join(o)
