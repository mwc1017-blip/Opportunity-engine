"""Command line: python -m engine <command> ...

Commands
  ingest-scout FILE             add a Scout run (opportunities + evidence)
  ingest-verify FILE            add a Verifier run (checks, independent sources, blind estimates, assessments)
  ingest-calibration FILE       re-annotate existing opportunities for a new scoring version
  redact SCOUT_FILE OUT         strip the Scout's numbers for blind verification
  calibration-report RUN_ID     before/after ranks, weight sensitivity, verifier independence
  independence                  verifier independence metrics per run
  score [KEY]                   print reproducible scores
  report                        write reports/brief.md, reports/dashboard.html, data/ledger.db
  check                         verify the hash chain and print pipeline counts
  rejections [--json]           rejection log, for the Scout to read before proposing
  known-keys                    every key already in the ledger, any stage
  reject KEY REASON NOTE        human rejection with a reason code
  revive KEY REASON             bring a rejected opportunity back to speculative
  decide KEY APPROVAL_FILE      record Matt's decision from a committed approvals/ file
  log-cost USD CATEGORY NOTE [--approval FILE] [--key KEY]
  log-time HOURS NOTE [--key KEY]
  experiment-start KEY ID DESCRIPTION BUDGET KILL_CRITERIA
  experiment-finish KEY ID OUTCOME REVENUE COST NOTES
  clv-audit CSV [--holdout-from YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import sys

from . import analysis, clv, ops, report
from . import events as E
from .scoring import load_config, score
from .state import evidence_list, fold


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engine", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest-scout").add_argument("file")
    sub.add_parser("ingest-verify").add_argument("file")
    sub.add_parser("ingest-calibration").add_argument("file")
    p = sub.add_parser("redact"); p.add_argument("src"); p.add_argument("dst")
    sub.add_parser("calibration-report").add_argument("run_id")
    sub.add_parser("independence")
    sub.add_parser("score").add_argument("key", nargs="?")
    sub.add_parser("report")
    sub.add_parser("check")
    p = sub.add_parser("rejections"); p.add_argument("--json", action="store_true")
    sub.add_parser("known-keys")
    p = sub.add_parser("reject"); p.add_argument("key"); p.add_argument("reason"); p.add_argument("note")
    p = sub.add_parser("revive"); p.add_argument("key"); p.add_argument("reason")
    p = sub.add_parser("decide"); p.add_argument("key"); p.add_argument("approval_file")
    p = sub.add_parser("log-cost"); p.add_argument("usd", type=float); p.add_argument("category"); p.add_argument("note"); p.add_argument("--approval"); p.add_argument("--key")
    p = sub.add_parser("log-time"); p.add_argument("hours", type=float); p.add_argument("note"); p.add_argument("--key")
    p = sub.add_parser("experiment-start"); [p.add_argument(a) for a in ("key", "id", "description")]; p.add_argument("budget", type=float); p.add_argument("kill_criteria")
    p = sub.add_parser("experiment-finish"); [p.add_argument(a) for a in ("key", "id", "outcome")]; p.add_argument("revenue", type=float); p.add_argument("cost", type=float); p.add_argument("notes")
    p = sub.add_parser("clv-audit"); p.add_argument("csv"); p.add_argument("--holdout-from"); p.add_argument("--out", default=str(E.root() / "data" / "clv_audit.json"))
    a = ap.parse_args(argv)

    try:
        if a.cmd == "ingest-scout":
            print(json.dumps(ops.ingest_scout(ops.load_json(a.file)), indent=2))
        elif a.cmd == "ingest-verify":
            print(json.dumps(ops.ingest_verification(ops.load_json(a.file)), indent=2))
        elif a.cmd == "ingest-calibration":
            print(json.dumps(ops.ingest_calibration(ops.load_json(a.file)), indent=2))
        elif a.cmd == "redact":
            red = analysis.redact_run(a.src, a.dst)
            print(f"wrote {a.dst}: {len(red['opportunities'])} opportunities, Scout estimates removed")
        elif a.cmd == "calibration-report":
            d = analysis.calibration_report(a.run_id)
            print(f"wrote reports/calibration.md and reports/calibration.json · top-3 changed in {d['sensitivity']['top3_changed_in']} of {d['sensitivity']['scenarios']} weight scenarios")
        elif a.cmd == "independence":
            print(json.dumps(analysis.independence(), indent=2))
        elif a.cmd == "score":
            cfg = load_config()
            st = fold(E.read_events())
            for k, o in sorted(st["opps"].items()):
                if a.key and k != a.key:
                    continue
                s = score(o["inputs"], evidence_list(o), cfg)
                print(json.dumps({"key": k, "stage": o["stage"], **s}))
        elif a.cmd == "report":
            r = report.write_all()
            print(f"wrote reports/brief.md, reports/dashboard.html, data/ledger.db · {r['chain_msg']}")
        elif a.cmd == "check":
            evs = E.read_events()
            ok, msg = E.verify_chain(evs)
            st = fold(evs)
            counts = {}
            for o in st["opps"].values():
                counts[o["stage"]] = counts.get(o["stage"], 0) + 1
            print(json.dumps({"chain_ok": ok, "detail": msg, "stages": counts}, indent=2))
            return 0 if ok else 2
        elif a.cmd == "rejections":
            st = fold(E.read_events())
            rows = [{"key": o["key"], "title": o["title"], "category": o["category"], **{k: o["rejection"].get(k) for k in ("reason", "note", "actor", "ts")}}
                    for o in st["opps"].values() if o["stage"] == "rejected"]
            if a.json:
                print(json.dumps(rows, indent=2))
            else:
                for r in rows:
                    print(f"{r['key']} [{r['category']}] {r['reason']}: {r['note']}")
        elif a.cmd == "known-keys":
            st = fold(E.read_events())
            for k, o in sorted(st["opps"].items()):
                print(f"{k}\t{o['stage']}\t{o['title']}")
        elif a.cmd == "reject":
            ops.reject(a.key, a.reason, a.note)
        elif a.cmd == "revive":
            ops.revive(a.key, a.reason)
        elif a.cmd == "decide":
            print(ops.record_decision(a.key, a.approval_file))
        elif a.cmd == "log-cost":
            ops.log_cost(a.usd, a.category, a.note, a.approval, a.key)
        elif a.cmd == "log-time":
            ops.log_time(a.hours, a.note, a.key)
        elif a.cmd == "experiment-start":
            ops.start_experiment(a.key, a.id, a.description, a.budget, a.kill_criteria)
        elif a.cmd == "experiment-finish":
            ops.finish_experiment(a.key, a.id, a.outcome, a.revenue, a.cost, a.notes)
        elif a.cmd == "clv-audit":
            res = clv.audit(a.csv, a.holdout_from)
            clv.write(res, a.out)
            print(json.dumps(res["verdict"], indent=2))
    except E.LedgerError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
