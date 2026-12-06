"""Append-only, hash-chained event log.

The ledger's source of truth is ledger/events.jsonl. Every event carries the
hash of the previous event, so any edit to history breaks the chain and
`verify_chain` reports where. Git history is the second audit layer.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def root() -> Path:
    return Path(os.environ.get("OE_ROOT", DEFAULT_ROOT))


def ledger_path() -> Path:
    return root() / "ledger" / "events.jsonl"

ACTORS = {"scout", "verifier", "quant", "human", "system"}
EVENT_TYPES = {
    "run.recorded",
    "opportunity.proposed",
    "opportunity.annotated",
    "estimate.blind",
    "evidence.added",
    "evidence.checked",
    "inputs.adjusted",
    "stage.changed",
    "opportunity.rejected",
    "opportunity.revived",
    "decision.recorded",
    "experiment.started",
    "experiment.finished",
    "cost.logged",
    "time.logged",
    "note.added",
}
GENESIS = "0" * 64


class LedgerError(ValueError):
    """Raised when an event would break a ledger rule."""


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read_events(path: Path | None = None) -> list[dict]:
    path = path or ledger_path()
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _hash(body: dict) -> str:
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def verify_chain(events: list[dict]) -> tuple[bool, str]:
    prev = GENESIS
    for i, ev in enumerate(events):
        body = {k: v for k, v in ev.items() if k != "hash"}
        if ev.get("prev") != prev:
            return False, f"event {i} (seq {ev.get('seq')}): prev hash does not match"
        if _hash(body) != ev.get("hash"):
            return False, f"event {i} (seq {ev.get('seq')}): content hash mismatch (edited?)"
        if ev.get("seq") != i + 1:
            return False, f"event {i}: sequence gap"
        prev = ev["hash"]
    return True, f"{len(events)} events, chain intact"


def append(etype: str, actor: str, run_id: str, payload: dict, path: Path | None = None, ts: str | None = None) -> dict:
    if etype not in EVENT_TYPES:
        raise LedgerError(f"unknown event type {etype}")
    if actor not in ACTORS:
        raise LedgerError(f"unknown actor {actor}")
    path = path or ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    events = read_events(path)
    ok, msg = verify_chain(events)
    if not ok:
        raise LedgerError(f"refusing to append to a broken chain: {msg}")
    prev = events[-1]["hash"] if events else GENESIS
    body = {
        "seq": len(events) + 1,
        "ts": ts or now_iso(),
        "type": etype,
        "actor": actor,
        "run_id": run_id,
        "payload": payload,
        "prev": prev,
    }
    ev = dict(body, hash=_hash(body))
    with path.open("a", encoding="utf-8") as fh:
        fh.write(_canonical(ev) + "\n")
    return ev
