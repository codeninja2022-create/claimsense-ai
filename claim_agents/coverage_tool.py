from __future__ import annotations

from rag.search import search_clauses


def claim_bound_search(claim_id: str, query: str, k: int = 6):
    return search_clauses(claim_id, query, k=k)
