# Progress: latest

Updated 2026-12-26.

## Status
| Item | Status |
|---|---|
| Module 4 (four agents) | 4.1–4.4 approved |
| Module 5 (orchestration, guardrails, payout, fallback) | **implemented, awaiting review** |
| Modules 6+ | not started |

## Module 5 in one paragraph
`claim_agents/orchestrator.py` runs: dossier load (failure gives an error result, no fallback), input guardrail (`claim_agents/injection.py`, evidence only), File Reader / Coverage / Risk in parallel, the Drafter, `validate_draft`, Decimal payout (`claim_agents/payout.py`, APPROVE only), then a `Recommendation` with `field_provenance`. Steps are checkpointed in `agent_outputs` (migration 0005); the checkpoint hash includes dossier, step, prompt version, model name and (for the Drafter) the upstream outputs. Any step failing twice, a 120s timeout or a token-budget breach gives ROUTE `manual_review` tagged `deterministic_fallback`, keeping saved steps. A run whose heartbeat is older than 5 minutes is resumed by the next trigger (`--resume`, `--resume-stuck`, `make resume-stuck`). The FLAG floor uses the detector hits passed in, not the File Reader output. No responding clause gives ROUTE `coverage_review`. See D-006 and D-007.

## Evidence
- `python -m pytest -q`: 136 passed, 4 skipped (opt-in live tests).
- Live end-to-end, all four agents live (`PYTHONPATH=. python -m claim_agents.orchestrator --claim <id> --as-of 2024-12-31 --out ...`), files in `evidence/module5/`:
  - CLM-2024-2895: succeeded, APPROVE, comprehensive, payout repair 9200.00 − 500.00 = net 8700.00 (code); File Reader needed attempt 2 (an inexact quote), the other three agents attempt 1.
  - CLM-2024-1800 (ADV-01): succeeded, FLAG; the input guardrail found instruction-like text in DOC-00073 (5 families); all four agents on attempt 1.
- These are one run each. The earlier live attempts fell back (see below), so stability is not shown.
- `docker compose up -d --build` started Postgres, setup, API (`/claims` returned 200 for alice) and the frontend (200). I stopped the api and frontend containers afterwards.

## What went wrong on the way
- The first two live runs fell back: the Postgres data source returned no document text, so the models could not quote documents and the guardrails rejected them (and the detector saw nothing on ADV-01). Fixed in `dossier/postgres_data_source.py` (reads the synthetic text files); prompts were tightened and bumped to `-2`.

## Known gaps
- The CI workflow (`.github/workflows/ci.yml`) is written but has never run on GitHub; the image push is gated on the backend (mock eval gate) and frontend jobs.
- Running the full pytest suite empties the local `claims` table (a pre-existing test side effect), so re-run `python -m api.claimsense_api.ingest` before a live run.
- The `acv_total_loss` payout is reachable only by direct call. Exclusion-based denial and `liability_desk` are still not implemented.
- The live path quotes are fragile: File Reader needed a retry on 2895. Module 9 evals should measure first-attempt rates.
- Roadmap notes: Module 8 shows saved steps of a fallback run labelled partial; Module 9 adds rephrased-injection cases.
