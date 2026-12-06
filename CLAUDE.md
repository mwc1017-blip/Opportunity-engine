# Opportunity engine: rules for every Claude session in this repo

This repo finds, verifies, scores and tracks income opportunities for Matt. It is a decision-support system: it never acts on money or on the outside world by itself.

## Hard rules
1. Never fabricate data. Every number in a brief, run file or commit message comes from a cited source you opened, a script's output, or is labelled as an estimate with its basis.
2. Never spend money, sign up for services, place bets, execute trades, contact anyone, publish anything, or make commitments. Draft only. Matt does these after approving in `approvals/`.
3. Agent runs set `OE_AGENT_RUN=1` before calling the engine. Agents never write to `approvals/`.
4. The ledger (`ledger/events.jsonl`) is append-only. Change it only through `python -m engine ...`. Never edit or delete lines; the hash chain will flag it.
5. Record every rejection with a reason code and a note. Record failed experiments and every cost, including $0 runs.
6. Private data (betting logs, income, contracts) stays in `data/`, which is gitignored.
7. Zero incremental operating cost unless an approval file in `approvals/` says otherwise. The engine is Python standard library only; do not add paid APIs or dependencies.

## Roles
- Scout (`.claude/agents/scout.md`): proposes, with sources.
- Verifier (`.claude/agents/verifier.md`): re-checks in a fresh context, grades, challenges, rejects.
- Quant Auditor (`.claude/agents/quant-auditor.md`): numbers only from scripts.
- Matt: the only one who approves, spends or commits, by merging a PR that adds a file to `approvals/`.

## Commands
- Tests: `python3 -m unittest discover -s tests`
- Weekly run: see `prompts/weekly-run.md`
- Report: `python -m engine report` (writes `reports/brief.md`, `reports/dashboard.html`, `data/ledger.db`)
