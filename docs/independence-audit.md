# Was run 1's verification independent? Partly.

Audit date: 2026-12-06. Subject: Verifier run `2026-12-06-verify` against Scout run `2026-12-06-scout`.

**Verdict: independent in judgment, not in source selection or framing.** The Verifier re-checked every source in a fresh context and made real corrections, but it only looked where the Scout pointed, it saw the Scout's numbers before judging them, and its task prompt contained a hint from the person who had written the Scout run.

| Test | Run 1 result | Independent? |
| --- | --- | --- |
| Separate context from the Scout | Yes: a fresh subagent with no access to the Scout's conversation | Yes |
| Re-opened sources itself | 18 of 18 Scout sources re-fetched, exact quotes recorded | Yes |
| Found sources the Scout did not choose | 0 of 18 checks; no new sources recorded | **No** |
| Estimated before seeing the Scout's numbers | No: it read the full Scout file, including income estimates, before judging | **No** (anchoring risk) |
| Task prompt free of the orchestrator's findings | No: the prompt said "pay attention to time-sensitive facts (for example program end dates)". The orchestrator had already read Kalshi's end date while researching. The Kalshi rejection may have been prompted, not discovered. | **No** |
| Different model from the Scout | No: both runs used the same model family | Partly; correlated blind spots likely |
| Corrections went one way | All 18 adjusted fields moved in the conservative direction; 3 rejections | Consistent with skepticism, but a Verifier that only re-reads can only subtract, not discover |

## What changed in the engine

1. **Blind pass.** `python -m engine redact` writes a copy of the Scout run with every number and the Scout's reasoning removed. The Verifier makes its own income and hours estimates from that copy first. The engine keeps whichever estimate is more conservative and records both (`estimate.blind` events), so divergence is visible.
2. **Independent sources are recorded and required.** Verifier-found sources are stored with `origin: verifier`. A URL the Scout already cited is refused as "new". Evidence level 4 and the `validated` stage now require at least one verified source the Verifier found on its own.
3. **Fixed verifier prompt.** `prompts/verifier-task.md` is used verbatim. The orchestrator fills in file paths only, with no hints about what to look for.
4. **Measured every run.** `python -m engine independence` reports, per Verifier run, whether it saw the Scout's estimates, how many sources it found independently, blind estimates, adjustments and rejections.

## What is still not independent

- Scout and Verifier are the same model family, so they share training-data blind spots. A different model for the Verifier (configured in `.claude/agents/verifier.md`) reduces this but does not remove it.
- Both rely on web search, which favors well-indexed sources such as vendor marketing and large publishers.
- Real independence comes from Matt's own data and from experiments with real customers. Only those can produce tier-A evidence.
