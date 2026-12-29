# Progress: latest

Updated 2026-12-27.

## Status
| Item | Status |
|---|---|
| Modules 1–6 | done / approved |
| Module 7 (Entra ID auth, on-behalf-of, audit at both ends) | **done** (live Entra run with the model: PASS) |
| Module 8 (human approval, write-back, idempotency, concurrency) | **done** (304 backend + 14 frontend tests, CI green, live Entra run PASS, browser sign-in works) |
| Module 9 (offline evals, CI gate) | built (150 cases, mock + live runners, CI gate); mock gate green, live gate FAIL on gpt-4o-mini, known gaps in `BASELINE_M9.md` |
| Modules 9+ | not started |

## Module 8 in one paragraph
A recommendation is only a draft: saving it never changes `claim_status`. `record_adjuster_decision` is the one writer. It needs the `Decide` scope (the pipeline only ever holds `Read`; the API makes a second on-behalf-of exchange for writes), a licensed adjuster or senior adjuster entitled to the claim, a matching expected claim version, and for an override a category and a note of at least 30 characters. One transaction holds the status change, the immutable decision row, the audit row and the stored idempotency receipt. Overrides below the code floor are allowed but flagged; an override to APPROVE gets a code-computed payout; a fallback draft can only be overridden. SIU reads FLAG claims only. `request_documents` drafts requests for types the code lists as missing (sends nothing). The recommendation route is now asynchronous (202, poll `/runs/{id}`, 429 when four runs are active). See D-013 and `PLAN_M8.md`.

Steps: 8.1 schema (migration 0008) · 8.2 Postgres idempotency · 8.3 Decide scope · 8.4 write framework, `submit_recommendation`, review queue, SIU, floor and partial outputs (migration 0009) · 8.5 `record_adjuster_decision` and history · 8.6 `request_documents` · 8.7 async run and API routes · 8.8 frontend: Microsoft sign-in (MSAL, `http://localhost:5173`), review screen, dev picker only in `npm run dev` with `VITE_AUTH_MODE=dev` · 8.9 live checks: `scripts/live_m8.py` **PASS** (`evidence/module8/decision_live.json`; live Entra, live model; verified from the file).

### Module 8 evidence so far
- `python -m pytest -q`: **300 passed, 5 skipped** (before the last small test change; the frontend suite is separate). New files: `test_m8_schema` (8), `test_idempotency_postgres` (8), `test_scopes` (6), `test_m8_recommendations` (17), `test_m8_decisions` (32), `test_m8_api` (8). Module 7 API tests now poll the run.
- `npm test` (vitest): 6 passed. `npm run build`: passes.
- Live (Entra + model, scripted): Decide on-behalf-of works; two-user decision flow passes (see the checklist line). Browser sign-in (8.8) confirmed by Dhanya (the cross-origin error was portal propagation after removing the `http://localhost` desktop redirect). Review screen labels the claims-system status separately from the draft.
- Found live: the dev database was unmigrated, and a database error inside an MCP tool came back as plain text (fixed: always a JSON envelope, test added); run errors now name their cause.

## Module 7 in one paragraph
The API verifies the user's Entra v2 token, trades it (MSAL on-behalf-of) for an MCP-only token, and MCP verifies that token itself: issuer, tenant, audience = MCP, scope `Read` (case-insensitive, name from config), `azp` = the API app, `oid` mapped to `users.idp_oid`, roles from the `roles` claim, drift against `users.roles` refused. New `POST /claims/{id}/recommendation?as_of=` asks MCP `check_claim_access` first; a refusal is a 403 identical to an unknown claim, with no run, no checkpoint and no model call. The API writes its own audit rows (allowed and denied, including 401s); MCP writes its rows with `actor` = the API app; both carry the request id. The sweep only marks stuck runs `abandoned`; the next authorised request takes the run over from its checkpoints. See D-011, D-012, `docs/progress/PLAN_M7.md` and `ENTRA_SETUP.md`.

## Folded in first (commit `15b0204`)
`make up` loads the policy corpus; `run_id` exists before the dossier load; Coverage searches only through MCP (fakes injected in tests and mock mode).

## Evidence
- `python -m pytest -q`: **221 passed, 4 skipped** (was 176 before Module 7). Run once at a time.
- `tests/test_auth.py` (13): verifier matrix: valid; wrong issuer, tenant, audience; expired; bad signature; v1 token; no oid; garbage; `alg=none`; missing scope; wrong `azp`; unknown roles; config and scope names from env.
- `tests/test_mcp_tokens.py` (14): MCP accepts a delegated token and the audit row names the acting app; bob is refused alice's claim and audited; nine bad-token cases are UNAUTHENTICATED (API-audience token, wrong or missing `azp`, missing scope, expired, no role, role drift, unknown oid, garbage); the local service token is refused outside local mode; senior reads any claim, SIU and auditor do not; refused and unknown claims are indistinguishable.
- `tests/test_api_auth.py` (11): **two same-role adjusters on the same claim**: alice 200, bob 403 identical to an unknown claim; one agent run started (alice's), none for bob, no `workflow_runs` row for bob, no granted MCP read for bob; one denied API row and one denied MCP row share bob's request id; no token appears in the logs. Seven unauthenticated cases are 401 with an audit row each and no run; an API audit failure fails closed; SIU and auditor are refused; sweep abandons, next request resumes with reused checkpoints.
- `evidence/module7/two_adjusters_live.json` (**live Entra, live model**, run by Dhanya with `scripts/live_two_adjusters.py`): alice 200, run `succeeded`, outcome FLAG, generated by the model, 4 agent steps and 16,496 tokens (file_reader needed attempt 2), `search_clauses` and the dossier reads audited under her run id; bob 403 with the same body as an unknown claim (403); no token 401; per request the API row and the MCP rows share the request id; `run_claim` was called only for alice; 0 runs, 0 checkpoints, 0 granted reads and no model call for bob. Verified from the file and the `workflow_runs`/`agent_outputs` rows. No token or object id in the file. Along the way bob's Entra role on claimsense-mcp was wrong (auditor); fixed in the portal. This replaces the earlier mock-pipeline record.
- `evidence/module7/two_adjusters_offline.json`: the 200/403 demo with its audit rows. **It is offline evidence**: tokens signed with a local test key and the Entra exchange faked, so it proves our code paths, not Entra.
- Live Entra spike (`scripts/entra_spike.py`, run by Dhanya): alice passed. User token: v2 issuer, `aud` = API client id, `scp` claims, `roles` ["adjuster"], `oid`. OBO token: `aud` = MCP client id, `azp` = API client id, same `oid`, `roles` ["adjuster"]. Token lifetime about 84 minutes; the OBO result includes a refresh token. The MCP scope is named `Read`, so scope comparison is case-insensitive and the names come from config.

## Honest notes
- **sam's spike passed** (all 11 lines). One finding: the API app's role value for sam is `senior-adjuster` (hyphen) while the MCP app's is `senior_adjuster`. The verifier now treats `-` as `_` (test added); the cleaner fix is to rename the API app's role value in the portal. Lifetimes: user token 86 min, OBO 75 min, OBO result has a refresh token (kept in memory only). The SIU and auditor role values are still unconfirmed (override with `ENTRA_ROLE_MAP` if they differ).
- **Live two-user run: PASS, with the model.** Two earlier attempts did not count: the first used `--mock` (no model ran, so the no-model proof was trivial), the second fell back because every model call returned HTTP 429. Cause: an old OpenAI key saved with `setx` overrode `.env` (`load_dotenv` does not override existing variables). Removed, and a README note added: never `setx` keys. Hardening added: the API requires `azp` = the claimsense-web client id.
- Tokens are never stored or logged (a test checks the logs), but MSAL keeps its token cache in process memory while the API runs, including the refresh token.
- The POST was synchronous in Module 7; it is asynchronous from Module 8 (`scripts/live_two_adjusters.py` still expects the old 200; use `scripts/live_m8.py`).
- API audit rows for unauthenticated requests are written for every attempt, which an anonymous caller could use to grow the table; rate limiting is a Module 12 item.
- Compose: MCP no longer gets the whole `.env` (it must not see the API client secret). `docker compose config` validates, but I did not bring the stack up for this module.
- Every API response now returns `X-Request-Id` (also on 401 and 403), the same id as the API audit row (test added); before, the id was only in the audit table.
- CI for `dfb0a8c` (GitHub Actions run 52171067107): backend (54 s), frontend (13 s) and image (34 s) all passed.
