# Run file formats

## Scout run: `runs/YYYY-MM-DD-scout.json`

```json
{
  "run_id": "2026-12-06-scout",
  "started_at": "2026-12-06T02:00:00+00:00",
  "model": "claude-...",
  "categories_searched": ["micro_saas", "public_datasets"],
  "queries": ["search terms actually used"],
  "cost": {"cash_usd": 0, "basis": "included in existing Claude plan", "tokens_estimate": null},
  "opportunities": [
    {
      "key": "lowercase-slug",
      "title": "Short name",
      "category": "one of the categories in .claude/agents/scout.md",
      "track": "A | B | C",
      "income_type": "active | semi_passive | automated",
      "legality_status": "clear | needs_review | prohibited",
      "legality_note": "Required unless clear.",
      "new_information": "Only when re-proposing something similar to an existing entry.",
      "summary": "Two or three sentences.",
      "hypothesis": "What must be true for this to pay.",
      "contrarian_angle": "Optional: why the conventional view may be wrong for Matt.",
      "kill_test": "Cheapest observation that would prove it wrong.",
      "first_experiment": {"description": "Smallest practical test", "cost_usd": 0, "hours": 3, "success_metric": "...", "kill_threshold": "..."},
      "estimates_basis": "How the dollar and time inputs were estimated.",
      "inputs": {
        "income_conservative_usd": 0, "income_base_usd": 15000, "income_upside_usd": 60000,
        "operating_cost_usd_per_year": 600, "capital_usd": 0,
        "setup_hours": 40, "maintenance_hours_per_month": 10,
        "automation": 3, "scalability": 4, "months_to_first_revenue": 4, "max_loss_usd": 200,
        "competition": 3,
        "downside_flags": ["platform dependency"],
        "support": {"income": "assumption", "hours": "assumption", "months_to_first_revenue": "assumption", "max_loss": ["lowercase-slug#e2"]}
      },
      "evidence": [
        {"id": "lowercase-slug#e1", "url": "https://...", "kind": "demand", "claim": "The specific claim this page supports."}
      ]
    }
  ]
}
```

`kind` is one of: demand, edge, pricing, market_size, competition, regulation, context. Scales for the 1-5 inputs are in `config/scoring.json`.

## Verifier run: `runs/YYYY-MM-DD-verify.json`

```json
{
  "run_id": "2026-12-06-verify",
  "started_at": "...",
  "model": "claude-...",
  "verifies_run": "2026-12-06-scout",
  "cost": {"cash_usd": 0, "basis": "included in existing Claude plan"},
  "blind": true,
  "new_evidence": [
    {"opportunity": "lowercase-slug", "id": "lowercase-slug#v1", "url": "https://a-source-the-scout-did-not-cite", "kind": "competition",
     "claim": "What it shows", "fetched": true, "retrieved_at": "...", "quote_found": "exact words", "supports_claim": "yes", "tier": "B", "notes": ""}
  ],
  "blind_estimates": {
    "lowercase-slug": {"income_base_usd": 8000, "setup_hours": 60, "maintenance_hours_per_month": 12, "notes": "What the estimate rests on"}
  },
  "checks": [
    {"opportunity": "lowercase-slug", "evidence_id": "lowercase-slug#e1", "fetched": true,
     "retrieved_at": "2026-12-06T02:30:00Z", "quote_found": "exact words from the page",
     "supports_claim": "yes", "tier": "B", "notes": ""}
  ],
  "assessments": [
    {"opportunity": "lowercase-slug", "recommended_stage": "research_candidate",
     "challenges": "Strongest case against.",
     "adjusted_inputs": {"income_base_usd": 9000}, "adjustment_reason": "Only one hard signal.",
     "classification": {"track": "C", "income_type": "semi_passive", "legality_status": "needs_review", "legality_note": "..."},
     "reject": null}
  ]
}
```

`reject`, when used: `{"reason": "<code from config/scoring.json>", "note": "why"}`.
