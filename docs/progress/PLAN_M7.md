# Module 7 plan: real identity with Microsoft Entra ID (revised 2026-12-27)

Status: **approved and built 2026-12-27** (see D-012 and `LATEST.md`). Revised after the Cognito check: Cognito is blocked on the IK AWS account, so Module 7 uses **Microsoft Entra ID** with the OAuth 2.0 on-behalf-of (OBO) flow. The spike script `scripts/entra_spike.py` comes first. See D-011.

## 0. Folded in before Module 7 (done, commit `15b0204`, 176 passed, 4 skipped)
- **(a)** `make up` loads the policy corpus (compose `setup` runs `python -m rag.postgres_corpus`).
- **(b)** `run_claim` creates `run_id` before the dossier load, so dossier-read audit rows carry it.
- **(c)** Coverage no longer imports `rag.search`; search is injected (MCP in real runs, `tests/fake_search.py` in tests and mock mode).

## 1. What changed from the Cognito plan, and what did not
| | Cognito plan | Entra plan |
|---|---|---|
| Delegation | RFC 8693 token exchange, `act` claim | OBO: `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer`, `requested_token_use=on_behalf_of` (Microsoft's own flow, not RFC 8693). No `act` claim: **`azp` names the acting service** |
| Roles | `cognito:groups` | app roles in the **`roles` claim** |
| User identity | `sub` | **`oid`** (the user's object id in the tenant; `sub` is per-application in Entra, so we do not use it) |
| Keys | pool JWKS | tenant JWKS `https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys` |
| Issuer | pool URL | `https://login.microsoftonline.com/<tenant>/v2.0` (token version 2) |
| Setup | bootstrap script creates objects | **done by you in the portal**; no AWS in the auth path |
| Fallback | self-signed JWT | none needed; local mode stays for CI |

Unchanged: the verified-user check before the orchestrator starts, 403 with no data and no agent run, audit at the API and at MCP, the sweep that only marks runs `abandoned`, local mode for tests, the demo, the 5 tests, `POST /claims/{id}/recommendation`.

## 2. What you set up (recorded here without any IDs)
- Apps: `claimsense-mcp` (scope `read`, 4 app roles), `claimsense-api` (scope `claims`, 4 app roles, client secret, delegated permission to MCP `read` with admin consent), `claimsense-web` (public client, delegated permission to API `claims`). Token version 2 on API and MCP.
- Users: `alice`, `bob` (adjuster), `sam` (senior_adjuster), `siu_sue` (siu), `audrey` (auditor), each assigned on both the API and MCP apps.
- `.env`: `ENTRA_TENANT_ID`, `ENTRA_WEB_CLIENT_ID`, `ENTRA_API_CLIENT_ID`, `ENTRA_API_CLIENT_SECRET`, `ENTRA_MCP_CLIENT_ID`. Never committed; `.env.example` gets the names only.

## 3. First: the spike (`scripts/entra_spike.py`)
Run before any auth code: `pip install msal python-dotenv`, then `python scripts/entra_spike.py` (optional `--login-hint alice@<tenant>`).
1. Device-code sign-in as a test user through `claimsense-web` for the API scope. You open the printed URL, enter the code, sign in.
2. One OBO exchange as `claimsense-api` (MSAL `acquire_token_on_behalf_of`) for the MCP `read` scope.
3. It prints only the decoded claims of both tokens, plus a PASS/FAIL checklist: v2 issuer, `aud` of each token (API client id, then MCP client id), `scp`, `roles` present, `oid` present and the same in both, **`azp` on the OBO token equals the API client id**.
4. Run it once as `alice` and once as `sam` and send me both outputs (claims only, no tokens). I will write the verifier against what the tokens actually contain.

What I expect to learn or to break (each is printed with a hint): "Allow public client flows" must be Yes on `claimsense-web` (AADSTS7000218); consent for web to API and for API to MCP (AADSTS65001); user assignment (AADSTS50105); whether `roles` appears in the OBO token for MCP (it should, because the user is assigned on MCP); whether `aud` is the client id GUID (version 2) rather than an `api://` URI.

## 4. Design (after the spike passes)

### 4.1 Shared verifier (`auth/entra.py`)
Used by the API and by MCP, parameterised by the expected audience.
- Fetch and cache the tenant JWKS (refetch once on an unknown `kid`). RS256 only. Reject `alg=none`.
- Check `iss == https://login.microsoftonline.com/<tid>/v2.0`, `tid` equals our tenant, `aud` equals the expected client id, `exp`/`nbf` with 60 s leeway, `ver == "2.0"`.
- Return typed claims: `oid`, `roles`, `scp`, `azp`, `name`.
- Role names come from the `roles` claim and map to our four roles by an explicit table (the app role values you chose; I will read them from the spike). Unknown or missing roles mean no roles, so every claim is refused.

### 4.2 API (`api/claimsense_api/auth.py`)
- `current_user` replaces `X-Dev-User` outside local mode: verify the bearer token (audience = API client id, `scp` contains `claims`), then map `oid` to our `user_id` through the `users` table (via an MCP tool, because the API has no client-table access, D-009). Unknown `oid` is 401.
- `APP_ENV=local` keeps `X-Dev-User` for tests and local demos; any other value ignores it.

### 4.3 Authorise before the orchestrator starts
- New route `POST /claims/{claim_id}/recommendation` (the API has no agent-running route today). Order: verify the user token, run OBO for the MCP audience, call a new MCP tool `authorize_claim` (returns `{"allowed": true}` only, same AZ-02/AZ-03 rules, audited), and only then call `run_claim`. Refused or unknown claim returns the same 403 body, no data, `run_claim` never called.
- The API enforces the order; MCP decides, so the API still has no client-data credentials.

### 4.4 OBO (`auth/obo.py`)
- MSAL `ConfidentialClientApplication` for `claimsense-api`; `acquire_token_on_behalf_of(user_assertion=<bearer>, scopes=[api://<mcp>/read])`, run in a worker thread (MSAL is blocking). The token lives in memory for the request only; MSAL's cache is keyed by user, so two users never share a token. No refresh token is stored.
- `McpClient` takes the token instead of `X-Claimsense-User`; `run_claim(..., user_token=...)` passes it through; the agents never see it.

### 4.5 MCP (`Gateway.resolve_identity`)
- Verify with 4.1 for audience = MCP client id, plus: **`azp == ENTRA_API_CLIENT_ID`** (a token obtained by any other app, including `claimsense-web` directly, is refused), `scp` contains `read`, then `oid` to `user_id`, `roles` to roles, `licensed` from `users`.
- If the roles claim and `users.roles` disagree, MCP denies and audits (fail closed). The token is the source of truth; the table is a drift tripwire.
- Local mode: with `APP_ENV=local`, the current service-token headers still work (tests, CLI `--user`, CI with no cloud). Outside local mode they are refused.

### 4.6 Audit at both ends
Same as before: migration 0007 adds `source` (`api` or `mcp`) and `actor` (the `azp`) to `audit_events`, gives `claimsense_app` INSERT only, and renames `users.cognito_sub` to `idp_oid`. The API writes one row per request, allowed or denied, with the same `request_id` MCP uses. An API audit failure fails the request closed.

### 4.7 Mapping `oid` to users
`oid` values are tenant data, so they do not go into git. You put `user_id,oid` rows in a gitignored `data/supplementary/entra_oids.local.csv` (the spike prints each user's `oid`; or `az ad user show`), and ingest writes them to `users.idp_oid`. No file means no Entra login works, which fails closed.

### 4.8 Background sweep
Unchanged: the sweep holds no user token, so it marks stuck runs `abandoned` and never runs agents. The next authorised POST for that claim takes the run over and resumes from checkpoints as that user. Module 6's resume-as-`triggered_by` is replaced and its tests change with it.

## 5. Files
New: `scripts/entra_spike.py` (done), `auth/entra.py`, `auth/obo.py`, `api/claimsense_api/auth.py`, `db/migrations/0007_audit_source_idp_abandoned.sql`, `tests/jwt_fixture.py` (local RSA key, JWKS, Entra-shaped tokens), `tests/test_auth.py`, `tests/test_obo.py`, `tests/test_audit_both_sides.py`, `docs/progress/ENTRA_SETUP.md` (the portal steps you did, no IDs).
Changed: `mcp_server/gateway.py`, `app.py`, `client.py`; `api/claimsense_api/app.py`, `ingest.py`; `claim_agents/orchestrator.py`, `workflow_store.py`; `docker-compose.yml`, `.env.example` (names only), `requirements.txt` (`msal`, `PyJWT[crypto]`), `DECISIONS.md`, roadmap, checklist, `LATEST.md`, `CLAUDE.md` stack line, `docs/02_ARCHITECTURE.md`.

## 6. Who does what
**You:** run the spike twice and send me the claims; confirm each user's `oid` into the local CSV; keep the secret in `.env`; for the deployed environment (Module 12) the secret moves to Secrets Manager.
**Me:** everything in section 4, the setup doc, fixtures, tests, compose and docs. Tests and CI use a local RSA key and a local JWKS that serve Entra-shaped tokens, so they need no tenant, no network and no cost. One extra test marked `entra_live`, skipped by default, runs a real OBO using your `.env`.

## 7. Tests (offline unless marked)
1. **Token verification matrix:** a valid token passes; wrong issuer, wrong tenant, wrong audience, expired, tampered signature, unknown `kid`, `alg=none` and a missing `roles` claim are each refused; roles map correctly.
2. **OBO and MCP checks:** MCP accepts a delegated token whose `azp` is the API; refuses a token with the API audience (wrong `aud`), `azp` of another app, a missing `scp`, an expired token, and the local service token when `APP_ENV` is not `local`.
3. **Two same-role adjusters:** alice POSTs her claim and gets 200 with a recommendation; bob POSTs the same claim and gets 403, byte-identical to an unknown claim. For bob: zero `workflow_runs`, zero `agent_outputs`, no agent function called (counting runner), no `granted` MCP rows for him, one `denied` row at the API and one at MCP with the same `request_id`.
4. **Audit at both ends:** allowed and denied requests each leave an API row and an MCP row sharing the request id; a failing API audit write returns 503 and runs no agent.
5. **Sweep:** a stuck run is marked `abandoned` with no agent run and no MCP call; the next authorised POST resumes it from checkpoints. (Plus `entra_live`, skipped by default.)

## 8. One request traced: bob asks for alice's claim CLM-2024-1800
1. `POST /claims/CLM-2024-1800/recommendation` with bob's access token for the API.
2. `auth.current_user` verifies signature (tenant JWKS), issuer, audience, expiry and `scp`, reads `roles=[adjuster]`, maps bob's `oid` to `bob`.
3. `obo.py` exchanges bob's token for an MCP token (`oid`=bob, `aud`=MCP, `azp`=API).
4. The API calls MCP `authorize_claim`. `resolve_identity` verifies the token, checks `azp`, loads bob. AZ-02: the claim is assigned to alice, so refused. MCP writes a `denied` audit row (bob, request id R, actor = API) and returns REFUSED.
5. The API writes its own `denied` row (same R) and returns 403 `{"detail": "Claim access refused"}`, the same body as for a claim that does not exist.
6. `run_claim` is never called: no run row, no checkpoint, no model call, no document or clause read. Alice's identical request passes steps 1 to 4 as `granted`, then step 5 calls `run_claim`, and her dossier reads are audited under R and her run id.

## 9. Decisions and risks
- D-011 (recorded): Entra ID replaces Cognito. Why: Cognito token exchange is not available on the IK account; Entra OBO is mature. Cost: a second cloud tenant, a client secret to manage, and no `act` claim (`azp` instead).
- Risks: the spike may show claims differing from the plan (it prints a checklist so we find out before coding); OBO needs consent set up exactly (hints are built into the spike); `roles` in the OBO token depends on assignment on the MCP app; assigning users directly works on a Free tenant, while group-based assignment is, as far as I know, a paid feature, so we stay with per-user assignment (confirm in your tenant); a client secret expires (set a calendar reminder; rotate before Module 12); a synchronous live POST can take 120 s (Module 12 note: ALB idle timeout or make it async).
