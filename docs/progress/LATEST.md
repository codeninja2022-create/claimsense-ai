# Progress: latest

Updated 2026-12-27.

## Status
| Item | Status |
|---|---|
| Modules 1–6 | done / approved |
| Module 7 (Entra ID auth, on-behalf-of, audit at both ends) | **built and tested offline; awaiting review** |
| Modules 8+ | not started |

## Module 7 in one paragraph
The API verifies the user's Entra v2 token, trades it (MSAL on-behalf-of) for an MCP-only token, and MCP verifies that token itself: issuer, tenant, audience = MCP, scope `Read` (case-insensitive, name from config), `azp` = the API app, `oid` mapped to `users.idp_oid`, roles from the `roles` claim, drift against `users.roles` refused. New `POST /claims/{id}/recommendation?as_of=` asks MCP `check_claim_access` first; a refusal is a 403 identical to an unknown claim, with no run, no checkpoint and no model call. The API writes its own audit rows (allowed and denied, including 401s); MCP writes its rows with `actor` = the API app; both carry the request id. The sweep only marks stuck runs `abandoned`; the next authorised request takes the run over from its checkpoints. See D-011, D-012, `docs/progress/PLAN_M7.md` and `ENTRA_SETUP.md`.

## Folded in first (commit `15b0204`)
`make up` loads the policy corpus; `run_id` exists before the dossier load; Coverage searches only through MCP (fakes injected in tests and mock mode).

## Evidence
- `python -m pytest -q`: **221 passed, 4 skipped** (was 176 before Module 7). Run once at a time.
- `tests/test_auth.py` (13): verifier matrix: valid; wrong issuer, tenant, audience; expired; bad signature; v1 token; no oid; garbage; `alg=none`; missing scope; wrong `azp`; unknown roles; config and scope names from env.
- `tests/test_mcp_tokens.py` (14): MCP accepts a delegated token and the audit row names the acting app; bob is refused alice's claim and audited; nine bad-token cases are UNAUTHENTICATED (API-audience token, wrong or missing `azp`, missing scope, expired, no role, role drift, unknown oid, garbage); the local service token is refused outside local mode; senior reads any claim, SIU and auditor do not; refused and unknown claims are indistinguishable.
- `tests/test_api_auth.py` (11): **two same-role adjusters on the same claim**: alice 200, bob 403 identical to an unknown claim; one agent run started (alice's), none for bob, no `workflow_runs` row for bob, no granted MCP read for bob; one denied API row and one denied MCP row share bob's request id; no token appears in the logs. Seven unauthenticated cases are 401 with an audit row each and no run; an API audit failure fails closed; SIU and auditor are refused; sweep abandons, next request resumes with reused checkpoints.
- `evidence/module7/two_adjusters_live.json` (live Entra, mock pipeline): alice 200; bob 403 with the same body as an unknown claim (403); no token 401; per request, the API row and MCP rows share the request id (bob: whoami granted, check_access denied `AZ-02 not assigned`, api.recommend denied); `run_claim` was called only for alice; 0 runs, 0 checkpoints and 0 granted reads for bob. No token or object id in the file. Along the way bob's Entra role on claimsense-mcp was wrong (auditor); fixed in the portal.
- `evidence/module7/two_adjusters_offline.json`: the 200/403 demo with its audit rows. **It is offline evidence**: tokens signed with a local test key and the Entra exchange faked, so it proves our code paths, not Entra.
- Live Entra spike (`scripts/entra_spike.py`, run by Dhanya): alice passed. User token: v2 issuer, `aud` = API client id, `scp` claims, `roles` ["adjuster"], `oid`. OBO token: `aud` = MCP client id, `azp` = API client id, same `oid`, `roles` ["adjuster"]. Token lifetime about 84 minutes; the OBO result includes a refresh token. The MCP scope is named `Read`, so scope comparison is case-insensitive and the names come from config.

## Honest notes
- **sam's spike passed** (all 11 lines). One finding: the API app's role value for sam is `senior-adjuster` (hyphen) while the MCP app's is `senior_adjuster`. The verifier now treats `-` as `_` (test added); the cleaner fix is to rename the API app's role value in the portal. Lifetimes: user token 86 min, OBO 75 min, OBO result has a refresh token (kept in memory only). The SIU and auditor role values are still unconfirmed (override with `ENTRA_ROLE_MAP` if they differ).
- **Live two-user run: PASS** (run by Dhanya, `scripts/live_two_adjusters.py --mock`). Mode was **mock**, so the pipeline ran through the real API and MCP but no model was called for anyone: the "no model call for bob" proof is therefore trivial in this record (alice's run shows 4 steps, 0 tokens). A live-model rerun (drop `--mock`) was attempted on 2026-12-27 and **did not complete**: alice's run fell back (`deterministic_fallback`, ROUTE) because every model call returned HTTP 429, the OpenAI project's enforced spend limit (steps file_reader, coverage and risk all failed with 0 tokens). The access-control results in that run were the same (alice 200, bob 403 identical to an unknown claim, no token 401, nothing started for bob), but it is not a model-backed record, so it was not committed. The rerun needs the OpenAI spend limit raised. Alice's run was `succeeded` (outcome FLAG on ADV-01, search_clauses row present), not a fallback. Hardening added: the API requires `azp` = the claimsense-web client id.
- Tokens are never stored or logged (a test checks the logs), but MSAL keeps its token cache in process memory while the API runs, including the refresh token.
- The synchronous POST can take up to the 120 s run limit (Module 12 note: ALB idle timeout or make it async).
- API audit rows for unauthenticated requests are written for every attempt, which an anonymous caller could use to grow the table; rate limiting is a Module 12 item.
- Compose: MCP no longer gets the whole `.env` (it must not see the API client secret). `docker compose config` validates, but I did not bring the stack up for this module.
- Every API response now returns `X-Request-Id` (also on 401 and 403), the same id as the API audit row (test added); before, the id was only in the audit table.
- CI for `dfb0a8c` (GitHub Actions run 52171067107): backend (54 s), frontend (13 s) and image (34 s) all passed.
