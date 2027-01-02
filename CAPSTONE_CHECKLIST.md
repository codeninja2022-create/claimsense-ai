# Capstone checklist

Source: official brief, section 5 (milestones) and section 6 (acceptance criteria). Tick only with evidence.

## Milestone 1: Discovery and scoping ✅
- [x] Engagement charter, three systems + integration points: `week1/charter/engagement-charter.md`
- [x] Stakeholder map and RACI: `week1/charter/stakeholders.md`
- [x] Four quantified success criteria: `week1/charter/success-criteria.md`
- [x] DECISIONS.md with three dated decisions: `DECISIONS.md` (D-001..D-003)
- [x] 20 eval cases, all four outcomes + adversarial: `week1/eval-cases.md`, `evals/cases_m1.jsonl`

## Milestone 2: SoW, pricing, architecture ✅ (SoW still my draft wording)
- [x] SoW: `docs/01_SOW.md`
- [x] Architecture diagram, flows labelled, code/model boundary: `docs/architecture.svg`, `docs/02_ARCHITECTURE.md`
- [x] Pricing model: `docs/03_PRICING.md`
- [x] Risk register (5): `docs/04_RISK_REGISTER.md`
- [x] Typed contracts + idempotency rules: `contracts/`, `docs/05_CONTRACTS.md`
- [x] Synthetic data shapes: `contracts/records.py`, `docs/06_DATA_SHAPES.md`
- [x] Cloud account evidenced: `docs/evidence/aws_account_console.png`

## Milestone 3: Production agents
- [ ] Agent set on the OpenAI Agents SDK, strict typed outputs
- [x] Container build; stack starts with a single command (`make up`: Postgres, migrations + fixtures, API :8000, dashboard :5173; checked with `docker compose up -d --build`)
- [ ] Retrieval over the policy corpus; coverage cites the clause IDs actually retrieved
- [ ] CI where a failing eval gate blocks the image push
- [ ] All four outcomes correct; model verdicts distinguishable from deterministic fallback

## Module 1 evidence
- [x] Step 1.1: PostgreSQL 16 + pgvector schema and migration runner implemented; 12 repository tests pass, including schema constraints and migration re-run; fixture baseline passes (15 policies, 20 claims, 74 documents).
- [x] Step 1.2: CSV ingestion implementation and 3 focused ingestion tests added; 15 policies, 20 claims and 74 documents ingest successfully.
- [x] Step 1.3: one-time relationship report added; it reports zero integrity errors and known fixture anomalies without mutating data.
- [ ] Step 1.4: FastAPI claim list/detail endpoints implemented with local dev-user identity and assignment authorization; 5 focused API tests pass.
- [x] Step 4.3: Risk Assessor (`claim_agents/risk.py`, `contracts/risk.py`): 6 mock/guardrail tests pass, 1 opt-in live test on ADV-01 (CLM-2024-1800) passes; approved.
- [x] Step 4.4: Decision Drafter (`claim_agents/decision_drafter.py`): `outcome_floor`, `validate_draft`, mock, 12 mock/validator tests pass, opt-in live test (2822 DENY, ADV-01 FLAG) passed 5 of 5 runs after a prompt fix; awaiting review.
- [ ] Module 5: orchestrator, checkpoints (migration 0005), shared injection detector, Decimal payout, fallback, `make up`, CI workflow; 136 mock tests pass; live end-to-end on CLM-2024-2895 (APPROVE, net $8,700.00) and ADV-01 CLM-2024-1800 (FLAG): `evidence/module5/`. The CI workflow has not run on GitHub yet. Awaiting review.
- [ ] Module 2: deterministic dossier builder 2.1–2.4 implemented and approved; evidence pending final commit/review.

## Milestone 4: Integration and access control
- [x] Data access boundary (MCP server) deployed and callable (compose `mcp` service on :8100; `docker compose up -d --build` checked; evidence/module6/)
- [x] Authorization on every route; no valid token → refused (Entra token verified at the API; 401 and an audit row for no token, bad token, expired, wrong audience, missing scope, unknown oid; `tests/test_api_auth.py`)
- [x] Access control in code, executed before any agent (AZ-01..03 in `mcp_server/gateway.py`; refused reads end the run before any agent)
- [x] Two-user access test recorded (both requests and responses, same claim): **live Entra record** `evidence/module7/two_adjusters_live.json` (real device-code tokens, real on-behalf-of, live model: alice 200, run succeeded with tokens; bob 403 identical to an unknown claim, API and MCP audit rows per request id); offline record `evidence/module7/two_adjusters_offline.json`
- [x] Audit record for every call, granted or denied (user, action, resource): `audit_events`, append-only, fail-closed; reads only so far, writes in Module 8

- [x] Human approval (offline evidence, Module 8): no auto-decision path. Saving a draft never changes `claim_status`; only `record_adjuster_decision` does, for a licensed entitled adjuster with a Decide-scoped token (`tests/test_m8_decisions.py`, 32 tests: confirm, override rules, below-floor flag, fallback cannot be confirmed, stale version 412, race, replay, immutability, refused callers, document requests)
- [x] Writes audited in the same transaction as the change (`audit_events.outcome`, `below_floor`); durable idempotency in Postgres (`tests/test_idempotency_postgres.py`)
- [x] Live Module 8 record with Entra (Decide on-behalf-of, two users, live model): `evidence/module8/decision_live.json` via `scripts/live_m8.py`: alice 202 then run succeeded and draft saved (FLAG, by the model), bob 403 on alice's run and on her decision with nothing changed, alice confirm 200 (status Approved→Under Investigation, version 1→2), same key replayed (same decision id, one row), second decision 409; audit rows at both ends

## Milestone 5: Evaluation, observability, reliability, handover
- [ ] 150-case eval suite incl. prompt injection, cross-record leakage, forced auto-decision; gate passes with the model required (suite and CI gate built; mock gate passes; live gate on gpt-4o-mini FAILS (critical 59/59, unsafe 13, accuracy 72.5%, fallback 11.7%), evidence `evidence/module9/golden_live_final2.md`)
- [ ] Dashboard: error rate, call volume, p95 latency; one alarm
- [ ] Incident drill + one-page report with time to verified recovery
- [ ] Runbook: add user, roll back, escalate a flagged claim, update policy corpus
- [ ] Client presentation with live demo
- [ ] Handover pack

Module 12 evidence so far: account probe, `evidence/module12/probe.md` (2026-12-31). Step 12.1 (2027-01-01): 441 backend tests pass, 4 skipped; 19 frontend tests pass; three images build; setup task and API health check smoke-tested locally (`tests/test_deploy_code.py`). Deployed to us-east-2 on 2027-01-01 (`evidence/module12/deploy.md`): unauthenticated smoke test 7/7; signed-in browser check passed (alice, CLM-2024-3041 FLAG, mock mode). Deploy from GitHub Actions after the mock gate: `evidence/module12/cicd.md`. Two-user check on AWS, 22/22: `evidence/module12/two_user_aws.json`. First load test: `evidence/module12/loadtest.md` (429 cap PASS; latency targets FAIL); MCP profile: `evidence/module12/mcp_profile.md`. With the connection pool: `evidence/module12/loadtest_pool.md` (reads still miss 500 ms p95). With the token cache and MCP at 0.5 vCPU: `evidence/module12/loadtest_cache.md` (passes up to 5 users; 0.60 s at 10). Pilot read SLO: D-030. Forced test alarm: `evidence/module12/alarm_test.md`.

## Final submission assets
- [ ] Final codebase at a tagged commit
- [ ] Observation document
- [ ] Deployed frontend link + demo recording (< 10 min)

## Acceptance criteria (first-time user, working alone)
- [ ] Decision on any claim, with reasoning and citations
- [x] Refusal on entitlement: no claim data returned, refusal audited (403 identical to an unknown claim; API and MCP rows share the request id)
- [ ] Attribution: model judgment vs deterministic computation visible
- [ ] Evidence: 150-case report, two-user record, dashboard + alarm, green CI
- [ ] Operability: runbook procedures work as written
