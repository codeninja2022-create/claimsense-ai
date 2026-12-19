"""Policy administration system (PAS) contract, including the policy-wording corpus.

Operations (all READ; PAS is read-only to ClaimSense)
  get_policy_for_claim   GET  /pas/claims/{claim_id}/policy
  search_clauses         POST /pas/clauses/search           (the Coverage agent's only tool)
  get_clause             GET  /pas/clauses/{clause_id}

Write operations: none. Any non-GET on /pas/* other than /pas/clauses/search returns
405 METHOD_NOT_ALLOWED. search_clauses is a POST only to carry a body; it has no side
effect and needs no Idempotency-Key.

Scoping: the policy is resolved FROM the claim_id (claim -> policy_id). There is no
get-policy-by-arbitrary-id route, so an entitled claim can't be used to read another
holder's policy (cross-record leakage family).

Corpus updates (runbook procedure "update the policy corpus") are an offline, versioned
batch job, not an API write: a new corpus_version is built, evaluated, then promoted.
"""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from .common import ClaimId, ClauseId, Strict
from .records import PolicyClause, PolicyRecord


class GetPolicyForClaimRequest(Strict):
    claim_id: ClaimId


class GetPolicyForClaimResponse(Strict):
    policy: PolicyRecord
    policy_form: str = Field(pattern=r"^TXA-PAP-\d{2}$")   # which wording applies


class SearchClausesRequest(Strict):
    """Issued by the Coverage agent as a tool call. policy_form and as_of are NOT agent inputs:
    the tool wrapper fills them in code from the dossier, so the agent can't search another
    form or another date's wording."""

    query: str = Field(min_length=3, max_length=300)
    coverage_line: Literal["collision", "comprehensive", "liability", "medpay", "all"] = "all"
    k: int = Field(default=6, ge=1, le=12)


class SearchClausesBoundRequest(SearchClausesRequest):
    """What actually reaches PAS after the wrapper binds run context."""

    claim_id: ClaimId
    policy_form: str = Field(pattern=r"^TXA-PAP-\d{2}$")
    as_of: date


class ClauseHit(Strict):
    clause: PolicyClause
    score: float = Field(ge=0)            # fused BM25 + vector score (reciprocal rank fusion)
    rank: int = Field(ge=1)


class SearchClausesResponse(Strict):
    corpus_version: str                   # e.g. "2024.02.1"; logged with every run
    hits: tuple[ClauseHit, ...]
    retrieved_ids: tuple[ClauseId, ...]   # recorded per run; DraftDecision.responding_clauses must be a subset


class GetClauseRequest(Strict):
    clause_id: ClauseId


class GetClauseResponse(Strict):
    clause: PolicyClause
    corpus_version: str
