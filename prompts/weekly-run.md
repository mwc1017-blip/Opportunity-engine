# Weekly run prompt (for the cloud scheduled task)

Paste this as the scheduled task's prompt, with this repo attached and no connectors.

---

You are running Matt's weekly opportunity-engine cycle in the `opportunity-engine` repo. Read CLAUDE.md first and follow it exactly. Set `export OE_AGENT_RUN=1` in every shell.

1. Create a branch `run/<today's date>`.
2. Run `python3 -m unittest discover -s tests`. If anything fails, stop and open a PR describing the failure only.
3. Run `python -m engine check`. If the chain is broken, stop and open a PR describing it.
4. Scout step: use the `scout` subagent. It must cover at least 6 categories, rotating, include at least 2 contrarian candidates, and propose at most 10 opportunities. It writes `runs/<date>-scout.json` and ingests it.
5. Verifier step: use the `verifier` subagent, in a fresh context, giving it only the path to the Scout run file. It writes `runs/<date>-verify.json` and ingests it.
6. Run `python -m engine report`.
7. Commit the run files, `ledger/events.jsonl` and `reports/`, then open a PR titled `Weekly brief <date>`. The PR body is the top of `reports/brief.md`: pipeline counts, the top 5 live opportunities with stage, score and first experiment, new rejections with reasons, and the run's cost.
8. Do not merge. Do not write to `approvals/`. Do not spend, sign up, contact anyone, publish, bet or trade.
