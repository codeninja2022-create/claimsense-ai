# Typed contracts for the three client systems

**How they are exposed:** every operation below is a tool on the one ClaimSense **MCP server** (the governed door, `docs/02_ARCHITECTURE.md` §2). The tool name equals the operation name. Each tool's input and output schema is the Pydantic model listed here. Agents get only `search_clauses`; every other tool is called by code.

The Pydantic v2 models in `contracts/` are the source of truth. JSON Schema is exported to `schemas/` by `python -m scripts.export_schemas` (37 schemas, committed, and diffed in CI so contract changes are visible in review). Every model inherits `Strict`: `extra="forbid"` and frozen.

## Operation inventory

| System | Operation | Kind | Request → Response | Idempotency |
|---|---|---|---|---|
| CMS | `get_claim` | read | `GetClaimRequest` → `GetClaimResponse` (incl. `claim_version`) | n/a |
| CMS | `get_claim_history` | read | `GetClaimHistoryRequest` → `GetClaimHistoryResponse` (minimal `ClaimHistoryItem`s) | n/a |
| CMS | `list_assigned_claims` | read | context only → `ListAssignedClaimsResponse` | n/a |
| CMS | `submit_recommendation` | **write** | `SubmitRecommendationRequest` → `SubmitRecommendationResponse` | W1–W7 + key `rec-{claim_id}-{run_id}`, `expected_claim_version`, supersede only before a decision |
| CMS | `record_adjuster_decision` | **write** | `RecordAdjusterDecisionRequest` → `RecordAdjusterDecisionResponse` | W1–W7 + key `dec-{recommendation_id}`, one immutable decision per recommendation |
| PAS | `get_policy_for_claim` | read | `GetPolicyForClaimRequest` → `GetPolicyForClaimResponse` | n/a |
| PAS | `search_clauses` | read (POST body) | `SearchClausesRequest` (agent) → `SearchClausesBoundRequest` (code adds form, date, claim) → `SearchClausesResponse` | n/a, no side effect |
| PAS | `get_clause` | read | `GetClauseRequest` → `GetClauseResponse` | n/a |
| PAS | any other write | — | 405 `METHOD_NOT_ALLOWED` | PAS is read-only to ClaimSense |
| DMS | `list_documents` | read | `ListDocumentsRequest` → `ListDocumentsResponse` | n/a |
| DMS | `get_document_text` | read | `GetDocumentTextRequest` → `GetDocumentTextResponse` (`text_is_untrusted=True`) | n/a |
| DMS | `request_documents` | **write** | `RequestDocumentsRequest` → `RequestDocumentsResponse` | W1–W7 + D1–D4: at most one open request per (claim, type); only types code lists as missing |
| Audit (ours) | append event | write | `AuditEvent` | `event_id` (UUIDv7) as key; a duplicate with the same body is a no-op, a different body raises an alarm |

## Idempotency rules (all writes)
- **W1** The `Idempotency-Key` header is mandatory. Missing → 422.
- **W2** Store `(scope, key) → (sha256(canonical body), response)` for 30 days, in DynamoDB with a conditional put.
- **W3** Same key and same body: return the stored response with `replayed=true`. No side effect.
- **W4** Same key and different body: 409 `IDEMPOTENCY_CONFLICT`. No side effect.
- **W5** Same key while the first request is still in flight: 409 `IDEMPOTENCY_IN_FLIGHT`, retryable.
- **W6** Scope is `(user_id, operation)`, so keys never collide across users or operations.
- **W7** 5xx responses are not stored, so a retry re-executes. Only success and validation results are stored.

Natural keys sit on top of W1–W7 and protect against a client that generates a fresh key on every retry. A second recommendation for the same `(claim_id, run_id)`, a second decision on a recommendation, or a second open request for the same document type returns the existing resource (`status="unchanged"`) or 409. It never creates a duplicate.

The reference implementation is `contracts/idempotency.py`, with tests in `tests/test_idempotency.py` (6 passing): replay, conflict, missing key, per-user scope, failed handler not stored, and TTL expiry.

## Invariants the contracts encode
1. **No auto-decision path.** `Recommendation.requires_adjuster_confirmation` is `Literal[True]`. `submit_recommendation` never changes `claim_status`. Only `record_adjuster_decision`, from a licensed and entitled human, does.
2. **No model-authored money.** `DraftDecision` has no money fields. `PayoutComputation` is `provenance=code`.
3. **Fallback can't impersonate the model.** A `Recommendation` with `generated_by=deterministic_fallback` must be ROUTE to `manual_review` with zero judgments. Pydantic rejects anything else.
4. **Every judgment has evidence.** `Judgment.citations` has `min_length=1`. Clause and document citations require a quote.
5. **Refusals leak nothing.** 403 `REFUSED` covers both not-entitled and not-found, with an identical `ErrorEnvelope` and no claim fields.
6. **Scoped addressing.** Policies and documents are reached through their claim, so no route takes a bare `policy_id` or document ID from the caller.
