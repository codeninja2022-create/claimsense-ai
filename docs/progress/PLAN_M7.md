# Module 7 plan: real identity with Amazon Cognito

Status: **plan only, awaiting approval.** No Module 7 code is written. Written 2026-12-26.

## 0. Folded in before Module 7 (done, commit `15b0204`, 176 passed, 4 skipped)
- **(a)** `make up` now loads the policy corpus: the compose `setup` service runs `python -m rag.postgres_corpus` after ingest (embeddings default to `fake`, the same as the MCP server).
- **(b)** `run_claim` creates the `run_id` before the dossier load and passes it to the MCP client, so dossier-read audit rows carry it. A refused read returns that id in its error result (no `workflow_runs` row, as before). A takeover of a stuck run by claim only learns the old id inside `begin()`, so those reads carry the new id. Test: every audit row of a run carries its id, including the first `cms.get_claim`.
- **(c)** `claim_agents/coverage.py` no longer imports `rag.search`. `search` is a required argument of `mock_coverage` and `run_coverage`. The tool raises if none was injected, and `default_runners` needs an MCP client or a `fake_search`. `claim_agents/coverage_tool.py` (unused direct path) is deleted. The fake lives in `tests/fake_search.py`. A test fails if any `claim_agents/*.py` imports `rag`.

## 1. First: does the IK AWS account support Cognito token exchange? (do this before any auth code)

**What I can say from AWS's documentation** (read 2026-12-26; I have not run anything on your account):
- Cognito supports RFC 8693 token exchange: grant type `urn:ietf:params:oauth:grant-type:token-exchange` on `POST /oauth2/token`, and an SDK call `GetDerivedToken`.
- It needs a user pool on the **Essentials or Plus** feature plan (not Lite).
- Endpoint use needs a **Managed Login** domain; a classic hosted-UI domain does not work.
- The app client must enable `ALLOW_TOKEN_EXCHANGE_DELEGATION` (we need delegation, so the token carries `act`) and/or `ALLOW_TOKEN_EXCHANGE_IMPERSONATION`.
- The audience must be a registered resource server. Scopes can only be narrowed, never widened.
- With an actor token the issued token carries `act` (documented example: `act.sub` is the calling app client id). It carries no refresh token. Cognito does not issue or check `may_act`.
- The subject and actor tokens must be Cognito tokens from the same pool (or a registered external IdP).
- **The page says token exchange must be enabled for the account, otherwise the call returns `OperationNotEnabledException`.** That is the one thing documentation cannot tell us about the IK account. The only way to find out is to try one exchange.

**Cost (third-party summaries, not AWS's pricing page: confirm before relying):** Essentials is about $0.015 per monthly active user after 10,000 free; Lite about $0.0055 and Plus about $0.02. Five test users cost $0. Machine-to-machine (client credentials) token requests are billed separately; one source says a per-request fee plus an app-client fee, another says the app-client fee was removed. Expect cents for the demo. Delete the throwaway pool afterwards.

**Your 15-minute check (CLI or console; I cannot run `aws` here, it is not installed in this environment):**
1. `aws sts get-caller-identity` and `aws configure get region`: confirm the IK account and the region we will use (token exchange is documented as available in every Cognito region).
2. Create a throwaway pool: `aws cognito-idp create-user-pool --pool-name cs-spike --user-pool-tier ESSENTIALS`. Success means Essentials is allowed on the account.
3. Add a Managed Login domain (`create-user-pool-domain` with managed login version 2), two resource servers (`claimsense-api`, `claimsense-mcp`, one scope each), and two app clients: `spike-user` (can sign in, scope on `claimsense-api`) and `spike-api` (confidential, secret, `client_credentials`, token-exchange delegation enabled). Exact flag names for the two token-exchange flows: check `aws cognito-idp create-user-pool-client help` on your CLI version, because the feature is new and I have not been able to confirm them.
4. Create one user, sign in (admin auth is fine) to get an access token, get an actor token from `spike-api` with client credentials, then `POST /oauth2/token` with `grant_type=urn:ietf:params:oauth:grant-type:token-exchange`, `subject_token`, `subject_token_type=urn:ietf:params:oauth:token-type:access_token`, `actor_token`, `actor_token_type` (same URN style), `audience=claimsense-mcp`.
5. Pass: you get an access token whose payload has `sub` (the user), `aud` (`claimsense-mcp`), and `act`. Fail with `OperationNotEnabledException`: the account is not enabled; open an AWS Support case and use the fallback below meanwhile.
6. Delete the pool. Paste me the decoded payload (not the token) and any error text.

If you would rather I script steps 2 to 5, I can write `scripts/cognito_spike.py` (boto3 plus `requests`) that you run with your own credentials. It prints decoded claims only and deletes the pool in a `finally`. I will not see your credentials.

**Fallback if exchange is not available (or while a Support case is open):** keep Cognito for sign-in and for the API's JWT check, and move only the API-to-MCP hop. The API signs a short-lived (60 s) delegation JWT itself (`sub` = user, `aud` = `claimsense-mcp`, `act.sub` = `claimsense-api`, `iss` = our own issuer), with an RS256 key held by the API (a file in dev, AWS KMS or Secrets Manager later) and published as a JWKS that MCP fetches. The MCP verifier is identical in both cases (issuer, audience, expiry, signature, `act`); only the JWKS URL and issuer change. This is the same pattern with us acting as the token exchange endpoint. It is more code of ours to own and audit, so it is a fallback, not the plan. A weaker option I would not use: a client-credentials token for the API plus a plain header naming the user, because MCP would then trust the API's word about who the user is.

## 2. What Module 7 delivers

### 2.1 Cognito setup (`scripts/cognito_bootstrap.py`, idempotent, run by you)
- User pool on Essentials with Managed Login; password policy; no self sign-up.
- Resource servers: `claimsense-api` (scope `claims`) and `claimsense-mcp` (scope `read`).
- App clients: `claimsense-web` (public, authorization code with PKCE, for Module 8's frontend) and `claimsense-api` (confidential, client credentials plus token-exchange delegation; its secret goes to Secrets Manager, in dev to `.env`).
- Groups `adjusters`, `senior_adjusters`, `siu`, `auditors`.
- Users: `alice` and `bob` (adjusters, same role), `sam` (senior), `siu_sue` (SIU), `audrey` (auditor), matching `data/supplementary/users.csv`. The script writes each user's Cognito `sub` into the `users.cognito_sub` column (a supplementary-data update, not a fixture edit).
- Output: a `.env` fragment (pool id, issuer, JWKS URL, client ids). Secrets are never committed.

### 2.2 API: verify the user (`api/claimsense_api/auth.py`)
- Replace the `X-Dev-User` dependency with `current_user`: take `Authorization: Bearer`, verify signature against the pool's JWKS (cached, refetched on an unknown `kid`), `iss`, `aud`/client id for the API app client, `exp`/`nbf`, and `token_use == "access"`. Reject ID tokens, `alg=none` and anything not RS256.
- Map `cognito:groups` to roles (`adjusters`→`adjuster`, `senior_adjusters`→`senior_adjuster`, `siu`, `auditors`→`auditor`). A user with no known group has no roles and every claim is refused.
- Map `sub` to our `user_id` through `users.cognito_sub` (looked up through MCP, since the API has no client-table access). Unknown `sub` is 401.
- `APP_ENV=local` keeps `X-Dev-User` for tests and local demos; any other value ignores it entirely.

### 2.3 Authorisation before the orchestrator starts
- New route `POST /claims/{claim_id}/recommendation` (the API has no route that runs agents today; the demo needs one). Order: verify JWT, exchange token, call a new MCP tool `authorize_claim` (returns `{"allowed": true}` and no claim data, same AZ-02/AZ-03 rules, audited), and only then call `run_claim`. Refusal and not-found return the same 403 body, no data, and `run_claim` is never called.
- The check is made by the MCP gateway because the API deliberately cannot read `claims` (D-009). The API enforces the order, MCP decides.

### 2.4 RFC 8693 exchange, API to MCP
- `auth/exchange.py`: for each request, the API gets an actor token (its own client-credentials token, cached until near expiry), then calls the Cognito token endpoint with the user's access token as `subject_token`, the actor token, `audience=claimsense-mcp`, and the narrowest scope. Result: a token with `sub` = user, `aud` = MCP, `act` = the API client. Lifetime is an hour at most; the exchange happens once per request and the token is held only in memory for that request.
- `McpClient` takes a `token` instead of `X-Claimsense-User`. `run_claim(..., user_token=...)` passes it through; the orchestrator and the agents never see it.
- `Gateway.resolve_identity` verifies the token: signature (JWKS), `iss`, `aud == claimsense-mcp`, `exp`, `token_use`, **`act.sub` equals the API client id** (so a raw user token, or a token minted for another service, is refused), then maps `sub` to `user_id`, groups to roles, and loads `licensed` from `users`. The existing AZ-01 to AZ-03 rules run unchanged on that identity.
- If a group-derived role and the `users.roles` row disagree, MCP denies and audits (fail closed). One source of truth is the token; the table check is a tripwire for drift.
- Local mode: with `APP_ENV=local`, the current service-token headers still work (tests, CLI `--user`, CI with no AWS). Outside local mode they are refused.

### 2.5 Audit at both ends
- Migration 0007: add `source` (`api` or `mcp`) and `actor` to `audit_events`, and grant `claimsense_app` INSERT only (still append-only, same triggers). The API writes one row per request for allowed and denied (user, route, claim, decision, reason, request id), with no claim content. MCP keeps writing its own rows. `request_id` is the same on both sides, so one request can be followed across them.
- API audit failure fails the request closed (no run starts).

### 2.6 Background sweep
- The startup sweep holds no user token, so it only marks stuck runs `abandoned` (migration 0007 adds the status). It never runs agents.
- When a user later POSTs for that claim with a real token, `store.begin` takes over an `abandoned` or stuck run and resumes from its checkpoints (`resumed=true`), triggered by that user. This replaces Module 6's resume-as-`triggered_by` in the sweep; its tests change to match.

## 3. Files (new / changed)
New: `api/claimsense_api/auth.py`, `auth/exchange.py`, `mcp_server/tokens.py` (JWT verification shared by API and MCP), `scripts/cognito_bootstrap.py`, `db/migrations/0007_audit_source_and_abandoned.sql`, `tests/jwt_fixture.py` (local RSA key and JWKS), `tests/test_auth.py`, `tests/test_token_exchange.py`, `tests/test_audit_both_sides.py`, `docs/progress/AWS_COGNITO_SETUP.md`.
Changed: `mcp_server/gateway.py` (`resolve_identity`, `authorize_claim`), `mcp_server/app.py`, `mcp_server/client.py`, `api/claimsense_api/app.py`, `claim_agents/orchestrator.py`, `claim_agents/workflow_store.py`, `docker-compose.yml`, `.env.example`, `requirements.txt` (`PyJWT[crypto]`, `httpx`), `DECISIONS.md` (D-010), roadmap, checklist, `LATEST.md`.

## 4. Who does what
**You (AWS console or CLI):**
1. The section 1 check, and tell me the result. Everything else waits on it.
2. If it passes: run `scripts/cognito_bootstrap.py` with your credentials (or create the same objects in the console from `AWS_COGNITO_SETUP.md`), set a permanent password for each test user, copy the `.env` fragment, and store the API client secret outside git.
3. If it fails: open the AWS Support case, and approve the fallback.
4. Confirm the region and who may create pools in the IK account.

**Me (code):** everything in section 2, plus the bootstrap script and setup doc, the JWT test fixtures, tests, compose and docs. Tests and CI use a local RSA key and JWKS, so they need no AWS, no network and no cost. One extra test, marked `aws_live` and skipped by default, does a real exchange against the pool once it exists.

## 5. Tests (all offline unless marked)
1. **JWT matrix** (`test_auth.py`): valid token passes; wrong issuer, wrong audience, expired, tampered signature, unknown `kid`, `alg=none`, an ID token, and no group are each refused; groups map to roles.
2. **Exchange and MCP verification** (`test_token_exchange.py`): MCP accepts a correct delegated token; refuses a raw user token (wrong audience), a token without `act`, an `act.sub` that is not the API client, an expired one, and the local service token when `APP_ENV` is not `local`.
3. **Two same-role adjusters** (`test_audit_both_sides.py`): alice POSTs her claim and gets 200 with a recommendation; bob POSTs the same claim and gets 403, byte-identical to an unknown claim. For bob: zero `workflow_runs` rows, zero `agent_outputs` rows, no agent function called (a counting runner), zero `granted` MCP rows for him, one `denied` row at the API and one at MCP, both with bob's `request_id`.
4. **Audit at both ends**: granted and denied requests each leave an API row and an MCP row sharing the request id; a failing API audit write returns 503 and runs no agent.
5. **Sweep**: a stuck run is marked `abandoned` (no agent runs, no MCP call); the next authorised POST resumes it from checkpoints as that user. (Plus `aws_live`, skipped by default: one real exchange.)

## 6. One request traced: bob asks for alice's claim CLM-2024-1800
1. `POST /claims/CLM-2024-1800/recommendation`, `Authorization: Bearer <bob's access token>`.
2. `auth.current_user` verifies signature, issuer, audience, expiry and `token_use`, reads `cognito:groups = [adjusters]`, maps `sub` to `bob`.
3. `exchange.py` trades bob's token plus the API's actor token for an MCP-audience token (`sub`=bob, `act.sub`=API client).
4. The API calls MCP `authorize_claim` with that token. `Gateway.resolve_identity` verifies it and loads bob. AZ-02: the claim is assigned to alice, so refused. MCP writes an audit row (`denied`, `AZ-02 not assigned`, bob, request id R) and returns the REFUSED envelope.
5. The API writes its own audit row (`denied`, bob, route, claim, R) and returns 403 `{"detail": "Claim access refused"}`, the same body as for a claim that does not exist.
6. `run_claim` is never called: no `workflow_runs` row, no `agent_outputs`, no model call, no document or policy read. Alice's identical request passes steps 1 to 4 with `granted`, then step 5 calls `run_claim`, and her dossier reads are audited under the same request id and her run id.

## 7. Decisions to record (D-010)
Cognito groups are the role source and `users.cognito_sub` the identity map; a mismatch with `users.roles` denies. The API's claim check goes through MCP so the API stays without client-data access. The app role gets INSERT-only on `audit_events` with a `source` column. The sweep never runs agents. Local mode is kept for CI. Fallback is a self-signed delegation JWT with the same verifier. Revisit: Module 9 (token lifetime and rate of exchanges), Module 10 (key custody in KMS, Cognito in IaC).

## 8. Open risks
- Account-level enablement of token exchange (section 1).
- Token exchange is new: the CLI and SDK flag names and the exact claims (`iss`, `client_id`, `scope`) in exchanged tokens are not fully documented, so the verifier is written against what the spike prints, not against assumptions.
- The documented `act.sub` is the app client id, which says which service acted but not which instance; fine for audit here.
- Synchronous `POST` runs up to the 120 s run limit in live mode; a background job with polling is a Module 8 concern.
