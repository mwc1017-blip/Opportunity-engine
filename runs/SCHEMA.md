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
      "summary": "Two or three sentences.",
      "hypothesis": "What must be true for this to pay.",
      "contrarian_angle": "Optional: why the conventional view may be wrong for Matt.",
      "kill_test": "Cheapest observation that would prove it wrong.",
      "first_experiment": {"description": "...", "cost_usd": 0, "hours": 3, "success_metric": "..."},
      "estimates_basis": "How the dollar and time inputs were estimated.",
      "inputs": {
        "net_income_low_usd": 0, "net_income_base_usd": 15000, "net_income_high_usd": 60000,
        "demand_signal": 3, "capital_usd": 0, "hours_per_week": 4, "automation": 2,
        "months_to_first_revenue": 4, "scalability": 2, "competition": 3, "max_loss_usd": 200,
        "p_success": 0.25, "setup_hours": 20, "ongoing_cost_usd_per_year": 0,
        "downside_flags": ["employment contract: outside work clause"]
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
  "checks": [
    {"opportunity": "lowercase-slug", "evidence_id": "lowercase-slug#e1", "fetched": true,
     "retrieved_at": "2026-12-06T02:30:00Z", "quote_found": "exact words from the page",
     "supports_claim": "yes", "tier": "B", "notes": ""}
  ],
  "assessments": [
    {"opportunity": "lowercase-slug", "recommended_stage": "research_candidate",
     "challenges": "Strongest case against.",
     "adjusted_inputs": {"demand_signal": 2}, "adjustment_reason": "Only one hard signal.",
     "reject": null}
  ]
}
```

`reject`, when used: `{"reason": "<code from config/scoring.json>", "note": "why"}`.
