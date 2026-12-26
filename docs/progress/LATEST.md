# Progress: latest

Updated 2026-12-26.

## Status
| Item | Status |
|---|---|
| Modules 1–5 | done / approved |
| Module 6 (governed MCP server, reads) | **implemented, awaiting review** |
| Modules 7+ | not started |

## Module 6 in one paragraph
`mcp_server/` is a separate service (streamable HTTP, its own container) and the only reader of client data. Tools: get_claim, get_claim_history (minimal projection, authorised via the parent claim), get_policy_for_claim, list_documents, get_document_text, search_clauses (authorised server-side, `k` fixed at 6), list_assigned_claims and get_claim_view (dashboard composite). Each call: identify, authorise (AZ-01/02/03), write an append-only `audit_events` row (fail closed), then read. `McpDataSource` and the Coverage tool call it; the API dashboard calls it too. Migration 0006 creates two roles with no passwords (`claimsense_mcp`: client tables; `claimsense_app`: workflow tables only); `scripts/set_role_passwords.py` sets them. `--user` is required, `workflow_runs.triggered_by` stores it, and the startup sweep resumes as that user. See D-009 and `docs/progress/PLAN_M6.md`.

## Evidence
- `python -m pytest -q`: 172 passed, 4 skipped (separate test database, run alone).
- `tests/test_mcp.py`: the dossier through MCP equals the direct-database dossier (two claims); every claim-scoped tool, including `search_clauses`, refuses a non-assignee with a body identical to a non-existent claim; senior adjuster reads all, auditor/SIU/unknown user do not; wrong token is unauthenticated and audited as anonymous; history items have exactly five fields; validation and unreachable-server errors; an audit failure fails closed and returns no data.
- `tests/test_roles_and_audit_table.py`: the migration sets no password; the app role gets permission denied on claims, policies, documents, clauses and audit; the MCP role cannot write client tables or touch workflow tables; audit UPDATE, DELETE and TRUNCATE fail for the MCP role and the owner.
- `tests/test_mcp_orchestrator.py`: a mock run through MCP audits every read including Coverage's search (carrying the run id); a refused or unreachable read is an error result with no run row and no fallback; the sweep resumes a stuck run as its `triggered_by` user and leaves a run with no user alone.
- Compose stack (`docker compose up -d --build`): postgres, setup, mcp, api, frontend. Through the API, alice got 200 on her claim; bob got 403 with an identical body for alice's claim and a non-existent claim; inside the `api` container, the app role could read `workflow_runs` and got `InsufficientPrivilege` on `claims`.
- Live runs through the door (all four agents live, `--user david` and `--user alice`; files in `evidence/module6/`): CLM-2024-2895 APPROVE, net $8,700.00 (File Reader and Drafter each needed attempt 2); ADV-01 CLM-2024-1800 FLAG (all attempts 1). `audit_events` shows the granted reads per user.

## Honest notes
- Earlier test failures and 10-minute hangs were my own: two pytest processes sharing one test database deadlocked. Run the suite once at a time.
- The live Drafter needed a retry on 2895 this time (it chose ROUTE below the APPROVE floor, and the guardrail corrected it); live variance remains a Module 9 measurement.
- Authorisation is real only on the MCP reads. The API routes still use the dev header until Module 7; AZ-04 (SIU), writes and idempotency come with Modules 7 and 8.
- Audit rows carry no `latency_ms` and dossier-read rows carry no `run_id` (see D-009).
- Policy corpus loading (`make corpus-db`) is still a separate step; `make up` does not load clauses.
- The CI workflow runs the suite with the same conftest (it creates and migrates `claimsense_test` and sets role passwords); GitHub Actions run 52016026576 for `ce4a0c2` passed: backend (46 s), frontend (20 s) and image (33 s).
