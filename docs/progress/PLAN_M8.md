# Module 8 plan: human approval, write-back, durable idempotency, concurrency

Status: **plan revised 2026-12-27 with your answers to D1 to D6; awaiting approval.** No Module 8 code is written.

## 0. What changed from the first draft
- D1: `ROUTE` + `documents_outstanding` maps to a new status **Pending Documents**.
- D2: every override carries a **category + note** (+ optional "which agent was wrong"); overrides **below the code floor** are flagged on top of that.
- D3: writes also need a **`Decide` scope** in the MCP token; the agent pipeline's token is read-only.
- D5: **real MSAL browser sign-in** in this module; production builds contain no dev picker.
- New: **SIU sees only FLAG claims (AZ-04)**; a **`request_documents`** tool; the recommendation button becomes **asynchronous** (202 plus polling); **partial agent outputs** on fallback are stored with the recommendation and labelled.
- Your portal steps are in section 9.

## 1. What this module is for (one claim)
CLM-2024-1800 (ADV-01, assigned to alice). Today alice gets FLAG back and nothing is saved. After Module 8:
1. She clicks "Draft recommendation". The API answers at once (202) and the screen shows the four agents finishing. The result is **saved** as a draft and appears in her **review queue**.
2. She reads facts, judgments and citations, then **confirms** FLAG or **overrides** it (category, note, optionally the agent at fault). Only that act moves `claim_status` (a confirmed FLAG gives `Under Investigation`).
3. A retried click, two people clicking at once, or a crash mid-way leaves the claim changed **once**, with complete history.
Only a licensed, entitled human changes `claim_status`. The model, the agent pipeline and the sweep never do.

## 2. Terms (defined once)
- **Idempotency key**: a client-chosen id sent with a write. Same key and same body twice returns the first answer and changes nothing twice.
- **Natural key**: a business rule that stops a duplicate even if the client invents a new key (one recommendation per claim and run, one decision per recommendation, one open document request per claim and type).
- **Optimistic concurrency**: a write says "I read version N"; if the claim is no longer at N it is refused (412), not overwritten.
- **Immutable history**: rows that can be added but never changed or deleted.
- **Scope**: a permission inside the token. `Read` lets a token read; `Decide` lets it write. Having the scope is necessary, never sufficient: the user must still be licensed and entitled.
- **Floor**: the least strict outcome the code allows (from `outcome_floor`). Choosing something less strict than the floor is "below the floor".

## 3. Design

### 3.1 Writes go through the governed door, with two locks
Writes are MCP tools only (D-006): the API and the agents have no database access to client tables. Lock 1, database: the `claimsense_mcp` role gets **column-level** grants only: `UPDATE (claim_status, row_version) ON claims`, `INSERT` on the new tables, `UPDATE` on `idempotency_keys`, `recommendations(status)` and `document_requests(state)`. The app role gets none of it. Lock 2, token: every write tool requires the **`Decide`** scope and every read tool requires **`Read`**; the gateway holds an explicit tool-to-scope table and refuses (REFUSED, audited as `AZ-05 scope`) a mismatch.

Two tokens, two jobs:
- **Pipeline token (`Read` only)**: obtained by on-behalf-of exchange for scope `Read`; the only token passed to `run_claim`, the orchestrator and the agents. A test proves a pipeline client calling any write tool is refused.
- **Write token (`Decide`)**: obtained by a second exchange for scope `Decide`; held by the API route handlers only, used for `submit_recommendation`, `record_adjuster_decision` and `request_documents`, never passed into the pipeline. In local mode the same split uses two service tokens (`MCP_SERVICE_TOKEN` for read, `MCP_WRITE_TOKEN` for write).
One `Decide` scope covers all three writes (simple; I can split it into `Write` and `Decide` later if you want draft writes separated from decisions).

### 3.2 New tables (migration 0008)
- `claims.claim_status` check widened to add **`Pending Documents`** (the five existing values stay; legacy CSV values untouched).
- `recommendations`: `recommendation_id` pk, `claim_id`, `run_id`, `payload jsonb` (full `Recommendation`, including `floor_outcome`, `floor_route_target` and `partial_outputs`), `outcome`, `route_target`, `generated_by`, `status` (`current` / `superseded`), `supersedes`, `submitted_by`, `created_at`. Unique `(claim_id, run_id)`; at most one `current` per claim.
- `adjuster_decisions` (**immutable**: UPDATE, DELETE, TRUNCATE blocked by triggers, like `audit_events`): `decision_id` pk, `claim_id`, `recommendation_id` **unique**, `adjuster_id`, `action`, `final_outcome`, `route_target`, `note`, `override_category`, `agent_at_fault`, `below_floor`, `claim_version_before`, `claim_version_after`, `new_claim_status`, `decided_at`.
- `document_requests`: `request_id`, `claim_id`, `document_type`, `state` (`draft`/`released`/`fulfilled`/`cancelled`), `requested_by`, `created_at`. Unique `(claim_id, document_type)` where state is open.
- `idempotency_keys`: pk `(user_id, operation, key)`, `body_hash`, `state`, `response jsonb`, `first_seen_at`. Rules W1 to W7 from `docs/05_CONTRACTS.md` (30-day expiry; replay with `replayed=true`; other body 409 `IDEMPOTENCY_CONFLICT`; in flight 409 `IDEMPOTENCY_IN_FLIGHT`; 5xx not stored). An in-flight row older than 120 s counts as dead, so a crash cannot block a key forever. Same interface as the in-memory reference; DynamoDB is a Module 12 swap.

Contract additions (code-provenance, set by `build_recommendation`): `Recommendation.floor_outcome`, `floor_route_target`, and `partial_outputs` (only when `generated_by` is the fallback: the saved agent outputs, each `{step, status, output|error_class}`; raw provider error text is reduced to a class name so no URLs or ids leak). New enums: `OverrideCategory` = `missed_fraud_signal | wrong_coverage | documents_insufficient | other`; `AgentName` = `file_reader | coverage | risk | drafter | none`.

### 3.3 Outcome to claim status (D1)
| Final outcome | `claim_status` |
|---|---|
| APPROVE | Approved |
| DENY | Denied |
| FLAG | Under Investigation |
| ROUTE with `documents_outstanding` | **Pending Documents** |
| ROUTE with any other target | Escalated |
A ROUTE decision must name its route target; other outcomes must not.

### 3.4 MCP write tools (identify, authorise, then write and audit **in one transaction**)
- **`submit_recommendation`** (+ `Idempotency-Key`, `expected_claim_version`). Called by the API after a run finishes. Entitlement to the claim; natural key `(claim_id, run_id)` (a repeat returns the existing one, `unchanged`); a newer run supersedes the current one only while no decision exists, else 409. **Never touches `claim_status`.** Re-checks ids match and `requires_adjuster_confirmation` is true. Fallback recommendations are saved too, with their partial outputs.
- **`record_adjuster_decision`** (+ `Idempotency-Key`, `expected_claim_version`). Checks in this order, each failure refused with the standard envelope and an audit row:
  1. token has `Decide`; caller entitled to the claim; role adjuster or senior_adjuster; **`users.licensed` is true**; `adjuster_id` is the token's user, never taken from the body;
  2. `recommendation_id` is the claim's **current** recommendation, else 409;
  3. no decision exists for it, else 409 `STATE_CONFLICT`;
  4. **confirm**: must equal the recommendation's outcome and route target, and is **refused for a fallback recommendation** (D6: an adjuster must override with an outcome of their own);
     **override**: must change outcome or route target; needs `override_category`, a note of at least 30 characters, and optionally `agent_at_fault`; else 422;
  5. **below the floor**: rank APPROVE < ROUTE < FLAG < DENY (ROUTE targets are equal rank). A final outcome of lower rank than `floor_outcome` is stored with `below_floor = true`, written into the audit row and shown on the screen (D2). It is allowed; it is never silent;
  6. override to APPROVE: the payout is **recomputed in code** from the stored facts and coverage line; if it cannot be computed the request is 422 (D4); the model supplies no money;
  7. `UPDATE claims SET claim_status = …, row_version = row_version + 1 WHERE claim_id = … AND row_version = expected`; zero rows is 412 `VERSION_CONFLICT` and nothing is written;
  8. decision row, audit row and the stored idempotency response are inserted in the **same transaction**: never a status change without all three.
- **`request_documents`** (+ `Idempotency-Key`; rules D1 to D4 from `contracts/document_store.py`). For ROUTE/`documents_outstanding` claims: the adjuster picks from the types the **code** lists as missing (`ComputedFacts.documents_missing`); anything else is 409. One open request per claim and type (a new key for an open type returns the existing request, `unchanged`). Requests are created as **draft**; ClaimSense never contacts the claimant. Does not change `claim_status` (the status comes only from a decision). Needs `Decide`, a licensed entitled adjuster. SIU and auditors cannot call it.
- Reads (`Read`): `list_review_queue`, `get_recommendation`, `get_decision_history`, `list_document_requests`, `list_flagged_claims`.

### 3.5 SIU sees only FLAG claims (AZ-04)
The gateway's access check becomes `check_claim_access(claim_id, purpose)`, with `purpose` = `read` or `run`:
- adjuster: own assigned claims (read or run); senior_adjuster: all claims (read or run) (unchanged);
- **siu**: **read only**, and only for claims whose current recommendation outcome is FLAG, or whose latest decision's final outcome is FLAG (status `Under Investigation`). Any other claim is REFUSED exactly like a missing claim. SIU cannot run, decide or request documents;
- auditor: still refused on claims in this module (audit viewing is a later concern).
`list_flagged_claims` gives SIU its queue. This replaces "AZ-04 not implemented". The audit reason for an SIU grant is `AZ-04 siu flag claim`.

### 3.6 Recommendation button: asynchronous (decision, with the reason)
A live run takes up to 120 s, and the ALB default idle timeout is 60 s; a button that blocks that long also hides progress and ties up a server thread. So:
- `POST /claims/{id}/recommendation?as_of=` does only the fast part inline: verify the user, check access (`purpose=run`), load the dossier and create the run row (`run_claim` is split into **start** and **finish**), then returns **202** with `run_id` and `Location: /runs/{run_id}`. If a run for that claim is already running it returns 202 with that run's id.
- The finish half runs as a background task in the API process under the user's `Read` pipeline token, then, if it produced a recommendation, calls `submit_recommendation` with the `Decide` token. The two tokens live only in that task's memory and die with it.
- `GET /runs/{run_id}` (same entitlement as the claim, same 403 as an unknown run) returns `status` (`running` / `succeeded` / `fallback` / `abandoned` / `error`), per-step progress from `agent_outputs`, and, when done, the `recommendation_id`. The screen polls every 2 s, survives a page reload (the run id is in the URL), and says "interrupted, press Retry" for an abandoned run (the next authorised request resumes it from its checkpoints, as in Module 7).
- Bounded cost: at most `MAX_CONCURRENT_RUNS` (default 4) at once; more get 429 with `Retry-After`. If the API restarts mid-run the sweep abandons it; nothing is lost but the in-flight tokens.
- This supersedes the Module 12 roadmap note about the ALB timeout; I will update that note. The Module 7 tests that expected a synchronous 200 are changed to poll.

### 3.7 Partial agent outputs on fallback (labelled)
A fallback recommendation (ROUTE `manual_review`, `deterministic_fallback`) is saved with `partial_outputs`. The screen shows it under a banner **"Partial: fallback run, not a decision"** with each saved agent output labelled by step and status (`ok` outputs shown, `failed` steps shown with their error class only). It can only be overridden, never confirmed (D6).

### 3.8 API
`POST /claims/{id}/recommendation` (202), `GET /runs/{id}`, `GET /review-queue`, `GET /claims/{id}/recommendation`, `GET /claims/{id}/history`, `POST /claims/{id}/decision` (required `Idempotency-Key` header, missing gives 422), `POST /claims/{id}/document-requests` (same header), `GET /siu/claims`. Errors: 401, 403 (identical to unknown), 409, 412, 422, 429, 503; every response keeps `X-Request-Id`. CORS exposes `Idempotency-Key` handling and `X-Request-Id`.

### 3.9 Frontend: real sign-in and the review screen
- **MSAL browser sign-in** (`@azure/msal-browser`, authorization code with PKCE, sessionStorage cache, silent token refresh), scope `api://<API client id>/claims`, bearer token on every call. The client ids and tenant id are public identifiers and go in `VITE_ENTRA_*` variables; **no secret is ever in the browser**.
- **No dev picker in production**: the picker and the `X-Dev-User` header exist only behind `import.meta.env.DEV && VITE_AUTH_MODE=dev`; a production build tree-shakes them out and a test builds the bundle and fails if the string `X-Dev-User` is in it. Compose runs the frontend as a production build whenever `APP_ENV` is not `local`.
- Screens: review queue; recommendation panel (outcome, facts, judgments, citations, payout, provenance labels, below-floor warning, the partial banner on fallbacks); confirm and override form (category, note, optional agent at fault, claim version shown); request-documents panel for `documents_outstanding`; run progress with polling; history; SIU sees a read-only flagged list. A fresh `Idempotency-Key` per form open, reused on retry; conflict messages ("this claim changed, reload").
- Honest limit: Vitest covers components with a mocked MSAL; the real browser sign-in is exercised by you (and by the live evidence run), not by CI.

## 4. Steps (small commits, one at a time)
| Step | Scope | Acceptance |
|---|---|---|
| 8.1 | migration 0008, contracts (status, enums, floor fields, partial outputs), schema re-export, grants | tables exist; decisions cannot be changed even by the owner; two `current` recommendations impossible; app role cannot write them; MCP role cannot write other columns of `claims` |
| 8.2 | `PostgresIdempotencyStore` | the 6 reference tests pass against Postgres; two threads with one key give one execution; a dead in-flight row is retaken after 120 s |
| 8.3 | `Decide` scope end to end: gateway tool-to-scope table, dual on-behalf-of exchange, local-mode write token | read token calling a write tool is refused and audited; decide token calling a read tool is refused; the pipeline can only get the read token |
| 8.4 | `submit_recommendation`, `list_review_queue`, fallback with partial outputs, SIU purpose-aware access and `list_flagged_claims` | saved once per run; newer run supersedes; status unchanged; SIU sees FLAG claims only and cannot run or write |
| 8.5 | `record_adjuster_decision`, `get_decision_history` | cases in section 5 |
| 8.6 | `request_documents`, `list_document_requests` | only code-listed missing types; one open per type; draft state |
| 8.7 | run split, async 202 + `GET /runs`, API routes and error mapping | polling shows progress; reload mid-run works; 429 over the cap; Module 7 API tests updated |
| 8.8 | frontend: MSAL, review screen, no dev picker in prod | Vitest states; production bundle has no `X-Dev-User` |
| 8.9 | demo, evidence, docs | `evidence/module8/` (section 8) |

## 5. Tests (the module's acceptance; positive, negative, edge, failure)
1. **Confirm**: alice confirms FLAG on CLM-2024-1800: decision row, status `Under Investigation`, version +1, one audit row with `outcome=FLAG`, receipt `created`. A confirmed ROUTE/`documents_outstanding` gives `Pending Documents`; other ROUTE targets `Escalated`.
2. **Override**: category + note (30+ chars) stored; missing category, a short note, a no-change "override", ROUTE without a target are each 422; `agent_at_fault` optional; an override below the floor sets `below_floor` and says so in the audit row; override to APPROVE gets a code-computed payout, or 422 if none can be computed.
3. **Entitlement and licence**: bob (same role, not assigned) refused identically to an unknown claim; an unlicensed adjuster, SIU and auditor refused; a body `adjuster_id` that is not the caller is ignored or refused; all audited, nothing written.
4. **Scopes**: a `Read`-only token is refused by all three write tools (audited `AZ-05 scope`); a `Decide`-only token is refused by reads; the pipeline's client cannot write; a test lists every registered tool and fails if one has no scope.
5. **Duplicates**: same key and body replays the receipt (`replayed=true`) with no second write; same key and another body 409 `IDEMPOTENCY_CONFLICT`; a **new key** on an already-decided recommendation 409 `STATE_CONFLICT`; missing key 422; same for `submit_recommendation` and `request_documents`.
6. **Concurrency**: two adjusters decide the same recommendation at once with different keys: exactly one succeeds; a stale `expected_claim_version` is 412 and the claim is unchanged.
7. **Interrupted workflow**: process dies after the status commit but before the response: retry with the same key returns the original receipt; a run dies mid-pipeline: the sweep abandons it and the next request resumes it and submits one recommendation; a failing audit or idempotency write rolls the whole decision back.
8. **Immutability and history**: UPDATE, DELETE, TRUNCATE on decisions fail for every role; history lists recommendations and decisions in order.
9. **No auto-decision**: only `record_adjuster_decision` can change `claim_status`; every other tool and the sweep are exercised and the status is unchanged.
10. **SIU (AZ-04)**: siu_sue reads a FLAG claim and gets the same refusal as a missing claim on a non-FLAG claim; cannot POST a run, decision or document request; the queue lists FLAG claims only.
11. **Documents**: only types the code lists as missing; a second request for an open type returns the existing one; requests are `draft`; no claimant contact.
12. **Async run**: POST returns 202 with a run id before the pipeline finishes; polling reaches `succeeded` and exposes the `recommendation_id`; a second POST while running returns the same run id; the 5th concurrent run gets 429; a fallback shows `partial_outputs` and `confirm` on it is refused.
13. **Frontend**: confirm, override and conflict states render; the partial banner shows on a fallback; the production bundle contains no `X-Dev-User`.

## 6. One request traced: alice confirms FLAG on CLM-2024-1800
1. The browser (signed in as alice by MSAL) sends `POST /claims/CLM-2024-1800/decision`, `Idempotency-Key: dec-<recommendation_id>`, `action=confirm`, `final_outcome=FLAG`, `expected_claim_version=1`.
2. The API verifies alice's token (signature, issuer, audience, `claims` scope, `azp` = the web app), exchanges it for a **`Decide`** MCP token, and forwards to MCP `record_adjuster_decision`; `X-Request-Id: R` is returned in the response.
3. MCP verifies the token (audience MCP, scope `Decide`, `azp` = the API), maps `oid` to alice (adjuster, licensed), authorises the claim (AZ-02), then in one transaction: claims the idempotency key (`in_flight`), checks the recommendation is current, undecided and not a fallback, checks confirm equals FLAG, runs `UPDATE claims … WHERE row_version = 1`, inserts the immutable decision, writes audit row `granted` (R, actor = API, `outcome=FLAG`), and stores the receipt with the key as `done`.
4. Response: `receipt{created, replayed:false}`, `new_claim_status: Under Investigation`. The browser times out and resends the same key: MCP returns the stored receipt with `replayed:true`; the table still has one decision. Bob sending the same gets 403 with nothing written; the agent pipeline's `Read` token trying the same tool is refused as `AZ-05 scope`.

## 7. Assumptions I made (tell me if any is wrong)
- One `Decide` scope covers all three write tools (3.1).
- "Below the floor" uses the rank APPROVE < ROUTE < FLAG < DENY (3.4 step 5).
- Category + note are required on **every** override, not only below-floor ones (simpler and gives Module 9 and 11 a clean human-feedback signal).
- SIU can read FLAG claims but cannot request documents or decide (3.5).
- `MAX_CONCURRENT_RUNS` defaults to 4 (3.6).

## 8. Evidence to produce (`evidence/module8/`)
`confirm_and_override.json` (both paths, with below-floor and category), `duplicates_and_concurrency.json`, `interrupted_recovery.json`, `scopes_and_siu.json` (read token refused on writes, SIU refusals), `async_run.json` (202, polling, fallback with partial outputs), and a **live Entra run** (alice confirms or overrides her claim from the real browser, bob and an unlicensed/SIU user refused, no token in any file). The browser sign-in is yours to run; I give exact steps.

## 9. Your portal steps (Microsoft Entra admin centre)
Needed before the live parts (steps A to D block 8.3 and 8.8 live checks; offline tests need none of them):
- **A. `claimsense-mcp` → Expose an API → Add a scope** named `Decide` (admin and user consent display text: "Record claim decisions and drafts"; state Enabled; consent by admins only).
- **B. `claimsense-api` → API permissions → Add a permission → claimsense-mcp → Delegated → `Decide`**, then **Grant admin consent** (it already has `Read`).
- **C. `claimsense-web` → Authentication → Add a platform → Single-page application**, redirect URI `http://localhost:5173` only (Entra rejects `http://127.0.0.1:...` for a SPA: only https or `http://localhost` is allowed; the frontend must always be opened at `localhost`, and its MSAL `redirectUri` is `http://localhost:5173`) (add the deployed URL in Module 12). Leave "Allow public client flows" on only if you still want the device-code scripts. No implicit-grant boxes.
- **D. Confirm `claimsense-web` → API permissions → `claimsense-api` `claims` has admin consent**, so alice and bob never see a consent prompt in the browser.
- **E. Tidy (recommended)**: rename the API app role value `senior-adjuster` to `senior_adjuster`; confirm `siu` and `auditor` role values on both apps; keep siu_sue and audrey assigned on both apps.
- **F. `.env` additions** (names only here): `ENTRA_MCP_WRITE_SCOPE=Decide` (optional, default `Decide`), `MCP_WRITE_TOKEN` (local mode), and for the frontend `VITE_AUTH_MODE`, `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_WEB_CLIENT_ID`, `VITE_ENTRA_API_SCOPE` (public identifiers; no secrets).
- For the live run: keep the OpenAI key in `.env` only (no `setx`), and sign in as alice and bob in separate private windows.

## 10. Risks
- The new write grants are the largest security change so far; the first tests in 8.1 pin exactly what the MCP role can write, and test 4 pins the scope table.
- Splitting `run_claim` and running it in the background touches the code every earlier module depends on; I will keep the CLI path (`python -m claim_agents.orchestrator`) unchanged and run the full suite after each commit.
- Browser sign-in is the least testable part offline (see 3.9).
- The Postgres idempotency table stands in for DynamoDB until Module 12.
- Background runs live in the API process: a restart loses in-flight work (the sweep and the next request recover it), which is acceptable here and a Module 12 topic (a queue).
