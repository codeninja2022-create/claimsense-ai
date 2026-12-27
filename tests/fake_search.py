"""Test-side stand-in for the MCP `search_clauses` tool (sync, same shape: {"hits": [...]}).

Agent code never imports the retriever. Tests and mock mode inject this instead of a client.
"""
from __future__ import annotations

from rag.search import search_clauses


def fake_search(claim_id: str, query: str) -> dict:
    return search_clauses(claim_id, query, k=6)


async def fake_search_async(claim_id: str, query: str) -> dict:
    return fake_search(claim_id, query)
