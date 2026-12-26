# Module 6 plan: governed MCP server

Status: **approved with changes and implemented 2026-12-26** (see D-009 and `LATEST.md`). Changes: migration 0006 sets no passwords; `triggered_by` on `workflow_runs`; minimal history projection; `search_clauses` authorised server-side; dashboard through MCP; `--user` required.

## Purpose
Today the dossier builder, the Coverage tool and the API all read client data straight from Postgres. Module 6 puts one governed door in front of that data. Every read is authorised in code, audited and scoped, and agent-side code never holds a database connection.

## Tools (read-only in Module 6), mirroring `ClaimDataSource`
- **Dossier reads:** `get_claim`, `get_claim_history`, `get_policy_for_claim`, `list_documents`, `get_document_text` (marked untrusted).
- **Coverage tool:** `search_clauses`. The claim ID is bound by the caller's code; `k` is fixed at 6 on the server.
- **Dashboard read:** `list_assigned_claims`.
- **Writes:** `submit_recommendation`, `record_adjuster_decision` and `request_documents` arrive in Module 8. Until then any other tool returns `METHOD_NOT_ALLOWED`.
- **Package:** the official `mcp` package, streamable HTTP.

## `McpDataSource` swap
- `McpDataSource` implements `ClaimDataSource` by calling those tools. `DATA_SOURCE=mcp|postgres` selects it; the orchestrator and CLI use it.
- `PostgresDataSource` moves behind the server as its backend. No agent-side code imports it.
- The Coverage tool calls MCP `search_clauses` instead of `rag.search`.
- The API dashboard reads through MCP too, so nothing outside the server queries client tables (open question 1).

## Separate service and container
- New `mcp_server/` package, its own container, a new `mcp` service in compose.
- Internal network only; for local dev it is published on `127.0.0.1` only.
- Mirrors the two-service Fargate layout (api, mcp-server) in `docs/02_ARCHITECTURE.md`.

## Sole database credentials (migration 0006)
- `claimsense_mcp`: SELECT on claims, policies, vehicles, policy forms, documents, users and clauses; INSERT on `audit_events`.
- `claimsense_app`: access only to `workflow_runs` and `agent_outputs`.
- The existing owner role is used only for migrations and ingest.
- Passwords come from the environment or secrets, never the repo (open question 3).
- Document text is mounted only into the server container.
- A test proves it: the app role gets `permission denied` on `claims`.

## Per-call audit
- New `audit_events` table following the `AuditEvent` contract: `event_id`, `request_id`, `run_id`, `user_id`, `roles`, `action` (for example `cms.get_claim`, `pas.search_clauses`, `dms.get_document_text`), `resource`, `decision`, `reason` (rule ID), `latency_ms`. It never stores claim content.
- Append-only: a trigger and revoked privileges block UPDATE and DELETE even for the server's own role.
- Written before the response, for granted and denied calls. If the audit write fails, the call fails closed with `UPSTREAM_UNAVAILABLE`.

## Authorisation in Module 6
- **Now:** AZ-01 (valid identity required), AZ-02 (an adjuster sees only claims assigned to them), AZ-03 (a senior adjuster sees all). They use the `users` table and are real from day one.
- **Deferred:** AZ-04 (SIU sees only FLAG claims) needs the recommendation, which lives in the app database. It waits for Modules 7 and 8.
- **Pipeline identity:** every claim-scoped call carries the triggering user. The orchestrator CLI gets `--user`, and a bare service identity cannot read claims (open question 2).

## Error handling
- The server returns the contract's `ErrorEnvelope`: `UNAUTHENTICATED`, `REFUSED`, `VALIDATION`, `UPSTREAM_UNAVAILABLE` (retryable). `REFUSED` has an identical body for "not yours" and "does not exist".
- `McpDataSource`: 5 s timeout per call, 2 bounded retries on `UPSTREAM_UNAVAILABLE` only.
- A refused or failed dossier read gives the existing dossier error result: no run row and no fallback ROUTE.

## How auth plugs in for Module 7
- Every call carries `{user_id, roles, request_id, run_id}` in the MCP call metadata. The server resolves identity in one function, `resolve_identity(meta)`.
- **Module 6:** that function accepts a shared service token plus the user ID, only when `APP_ENV=local`; the server is not exposed outside the compose network.
- **Module 7:** swap it for verifying a Cognito token-exchange JWT (RFC 8693, `sub` = user, `act` = the service). The AZ rules already read from the resolved identity, so nothing else changes.

## Tests (5)
1. **Parity:** the `McpDataSource` dossier equals the `PostgresDataSource` dossier for two claims.
2. **Entitlement:** alice reads her claim; bob is refused alice's claim with a body identical to a non-existent claim. The audit has one granted and one denied row, with no claim content.
3. **Credentials:** the app role is denied on `claims`; the MCP role cannot write client tables; audit UPDATE and DELETE fail.
4. **Failures:** server down gives retries and then a dossier error result with no fallback; an audit-write failure refuses the call; a timeout is classed as retryable.
5. **End to end (mock) through MCP on CLM-2024-2895:** it succeeds, and the audit shows Coverage's `pas.search_clauses` call with the claim ID bound by code.

## One claim traced: CLM-2024-2895 (assigned to david)
1. `python -m claim_agents.orchestrator --claim CLM-2024-2895 --user david` builds a `McpDataSource` pointed at the `mcp` service.
2. Each of the five dossier reads is an MCP call with metadata `{david, roles, request_id, run_id}`.
3. The server checks the service token and resolves david (a licensed adjuster). AZ-02 passes because `assigned_adjuster == david`.
4. It writes an audit row (`cms.get_claim`, `granted AZ-02`), reads the row with the `claimsense_mcp` role and returns a `ClaimRecord`.
5. History, policy, document list and document text follow the same path with `pas.*` and `dms.*` actions.
6. The agents run on the dossier. Coverage's `search_clauses` call also goes through the server; the audit records `pas.search_clauses` against `claim/CLM-2024-2895`.
7. If bob asked for the same claim, the server would write a denied audit row (AZ-02) and return a body identical to the not-found body, so no agent runs.
8. Afterwards the run has about a dozen audit rows and one workflow run, and the app role never touched a client table.

## Open questions
1. Should the MCP server also serve the API's dashboard queries (`GET /claims`, `/claims/{id}`)? Recommended: yes, so nothing outside the server reads client tables. It means rewriting the API's data layer; the routes, the existing API tests and the frontend stay the same.
2. Should the orchestrator CLI require `--user`, with no default? Recommended: yes, so a missing user is an error, not a silent service identity.
3. Should the Postgres roles be created by migration `0006` (password read from an environment variable; a fixed dev default only in compose), or by a separate setup script? Recommended: the migration.

## Files (expected)
New: `mcp_server/` (server, tools, auth, audit), `dossier/mcp_data_source.py`, `db/migrations/0006_roles_and_audit.sql`, `tests/test_mcp_*.py`, compose and Dockerfile changes. Edited: the Coverage tool, the orchestrator CLI (`--user`), the API data layer, roadmap, checklist, DECISIONS, `LATEST.md`.
