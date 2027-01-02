"""MCP tool layer (streamable HTTP). Every tool returns {"ok": true, "data": ...} or
{"ok": false, "error": ErrorEnvelope}; the gateway does the work. Run: python -m mcp_server"""
from __future__ import annotations

import json
import logging
import os
import uuid

import anyio
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from contracts.common import ErrorCode
from db import pool
from mcp_server.errors import McpError
from mcp_server.gateway import Gateway


def build_server(gateway: Gateway | None = None, host: str = "127.0.0.1", port: int = 8100) -> FastMCP:
    gw = gateway or Gateway()
    # The service lives on the internal network and checks a service token on every call, so the
    # Host-header (DNS rebinding) check, which assumes a browser client, is off.
    mcp = FastMCP("claimsense-governed-door", host=host, port=port,
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    def headers(ctx: Context):
        return {k.lower(): v for k, v in ctx.request_context.request.headers.items()}

    async def run(fn, *args) -> str:
        """Always a JSON envelope. An unexpected failure becomes UPSTREAM_UNAVAILABLE (class logged, no detail), never
        the framework's plain-text error, which a client cannot parse."""
        try:
            return json.dumps(await anyio.to_thread.run_sync(fn, *args), default=str)
        except Exception as exc:
            logging.getLogger(__name__).error("%s failed: %s", getattr(fn, "__name__", "tool"), type(exc).__name__)
            return json.dumps(Gateway.error(McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True), uuid.uuid4()))

    @mcp.tool()
    async def whoami(ctx: Context) -> str:
        """The caller's user id and roles, from the verified token."""
        return await run(gw.whoami, headers(ctx))

    @mcp.tool()
    async def check_claim_access(claim_id: str, ctx: Context, purpose: str = "read") -> str:
        """Is the caller entitled to this claim, for purpose "read" or "run"? {"allowed": true} or the standard
        refusal. No claim data."""
        return await run(gw.check_claim_access, headers(ctx), claim_id, purpose)

    @mcp.tool()
    async def submit_recommendation(claim_id: str, idempotency_key: str, expected_claim_version: int,
                                    recommendation: dict, ctx: Context) -> str:
        """WRITE (Decide scope). Save a draft recommendation. Never changes claim_status."""
        return await run(gw.submit_recommendation, headers(ctx), claim_id, idempotency_key,
                         expected_claim_version, recommendation)

    @mcp.tool()
    async def record_adjuster_decision(claim_id: str, idempotency_key: str, recommendation_id: str, action: str,
                                       final_outcome: str, expected_claim_version: int, ctx: Context,
                                       route_target: str | None = None, note: str | None = None,
                                       override_category: str | None = None, agent_at_fault: str | None = None) -> str:
        """WRITE (Decide scope; licensed adjuster only). Confirm or override the current recommendation. The only
        tool that changes claim_status. The adjuster is the token's user."""
        return await run(gw.record_adjuster_decision, headers(ctx), claim_id, idempotency_key, recommendation_id,
                         action, final_outcome, route_target, expected_claim_version, note, override_category,
                         agent_at_fault)

    @mcp.tool()
    async def request_documents(claim_id: str, idempotency_key: str, document_types: list[str], ctx: Context) -> str:
        """WRITE (Decide scope; licensed adjuster only). Draft requests for documents the code lists as missing.
        Sends nothing and does not change claim_status."""
        return await run(gw.request_documents, headers(ctx), claim_id, idempotency_key, document_types)

    @mcp.tool()
    async def list_document_requests(claim_id: str, ctx: Context) -> str:
        """Document requests on the claim."""
        return await run(gw.list_document_requests, headers(ctx), claim_id)

    @mcp.tool()
    async def get_decision_history(claim_id: str, ctx: Context) -> str:
        """Decisions recorded on the claim, oldest first."""
        return await run(gw.get_decision_history, headers(ctx), claim_id)

    @mcp.tool()
    async def get_recommendation(claim_id: str, ctx: Context) -> str:
        """The claim's current recommendation, its decision if any, and the claim version."""
        return await run(gw.get_recommendation, headers(ctx), claim_id)

    @mcp.tool()
    async def list_review_queue(ctx: Context) -> str:
        """Current recommendations awaiting a human decision, for the caller's claims."""
        return await run(gw.list_review_queue, headers(ctx))

    @mcp.tool()
    async def list_flagged_claims(ctx: Context) -> str:
        """SIU's queue: FLAG claims only."""
        return await run(gw.list_flagged_claims, headers(ctx))

    @mcp.tool()
    async def get_claim(claim_id: str, ctx: Context) -> str:
        """Read one claim the caller is entitled to."""
        return await run(gw.get_claim, headers(ctx), claim_id)

    @mcp.tool()
    async def get_claim_history(claim_id: str, ctx: Context) -> str:
        """Sibling claims as a minimal projection, authorised through the parent claim."""
        return await run(gw.get_claim_history, headers(ctx), claim_id)

    @mcp.tool()
    async def get_policy_for_claim(claim_id: str, ctx: Context) -> str:
        """The policy reached through the claim, never by bare ID."""
        return await run(gw.get_policy_for_claim, headers(ctx), claim_id)

    @mcp.tool()
    async def list_documents(claim_id: str, ctx: Context) -> str:
        """Document metadata for a claim."""
        return await run(gw.list_documents, headers(ctx), claim_id)

    @mcp.tool()
    async def get_document_text(claim_id: str, document_id: str, ctx: Context) -> str:
        """Document text, always untrusted evidence."""
        return await run(gw.get_document_text, headers(ctx), claim_id, document_id)

    @mcp.tool()
    async def search_clauses(claim_id: str, query: str, ctx: Context) -> str:
        """Policy clauses for this claim's form and date; authorised like a claim read."""
        return await run(gw.search_clauses, headers(ctx), claim_id, query)

    @mcp.tool()
    async def list_assigned_claims(ctx: Context) -> str:
        """The caller's own claims."""
        return await run(gw.list_assigned_claims, headers(ctx))

    @mcp.tool()
    async def get_claim_view(claim_id: str, ctx: Context) -> str:
        """Dashboard composite: claim, policy, vehicle and document metadata."""
        return await run(gw.get_claim_view, headers(ctx), claim_id)

    return mcp


def main() -> None:
    from env_config import load_env

    load_env()
    pool.enable()              # reuse database connections (db/pool.py)
    build_server(host=os.getenv("MCP_HOST", "127.0.0.1"), port=int(os.getenv("MCP_PORT", "8100"))).run(
        transport="streamable-http")


if __name__ == "__main__":
    main()
