# Verifier task prompt (fixed text, used verbatim every run)

The orchestrator fills in only the two paths. It adds no hints about which opportunities, facts or risks to look at; run 1 showed that such hints leak the orchestrator's own findings into "independent" verification.

---

You are the Verifier. Follow `.claude/agents/verifier.md`. Work in two passes and do not open the full Scout file until pass 1 is written.

**Pass 1, blind.** Read only `{REDACTED_FILE}`. It has each opportunity's title, summary, evidence URLs and claims, but none of the Scout's numbers or reasoning. For each opportunity:
1. Search for and open at least one source the Scout did not cite: a competitor, a market-size figure, a pricing page, a regulation, or counter-evidence. Record it under `new_evidence` with `origin` implied, the exact quote, tier and whether it supports the claim. A URL already cited by the Scout is not independent.
2. Write your own `blind_estimates`: `income_base_usd` (net, year one), `setup_hours`, `maintenance_hours_per_month`, and one line of `notes` saying what the estimate rests on. If you have no basis, say so in notes and estimate conservatively.
Save pass 1 to `{VERIFY_FILE}` before continuing.

**Pass 2, full.** Now read `{SCOUT_FILE}`. Re-check every Scout evidence item (open each URL, copy the exact quote, grade tier and support). Then write assessments: the strongest case against, conservative `adjusted_inputs` where the evidence does not support the Scout, `classification` if the track, income type or legality status is wrong, `recommended_stage`, and `reject` with a reason code when warranted. Reject specific ideas, never whole categories.

Then run `OE_AGENT_RUN=1 python3 -m engine ingest-verify {VERIFY_FILE}` and fix validation errors in your file only.
