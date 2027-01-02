"""Who is calling the API, and the API's own audit rows.

Order for a request with a bearer token: verify it (signature, issuer, tenant, audience = API, scope claims,
expiry) -> trade it for an MCP token (on-behalf-of) -> ask MCP who that is (`whoami`) -> the route asks MCP
whether the user may touch the claim -> only then does anything run. Local mode (APP_ENV=local) still accepts
X-Dev-User for tests and demos."""
from __future__ import annotations

import logging
import os
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated, Callable

import psycopg
from fastapi import Depends, Header, HTTPException, Request

from auth.entra import EntraConfig, EntraVerifier, TokenError
from auth.obo import OboError, OboExchanger
from contracts.common import ErrorCode
from db import pool
from db.migrate import database_dsn
from mcp_server.client import McpClient
from mcp_server.errors import McpError

logger = logging.getLogger(__name__)
CLAIM_ID = re.compile(r"^CLM-\d{4}-\d{4}$")


@dataclass
class ApiAuth:
    config: EntraConfig
    verifier: EntraVerifier                 # audience = the API app
    exchange: Callable[..., str]            # (user token, scope "read" | "decide") -> MCP token (on-behalf-of)


_default: ApiAuth | None = None


def api_auth() -> ApiAuth | None:
    """The configured Entra pieces, or None when Entra is not configured. Tests override this dependency."""
    global _default
    if _default is None:
        config = EntraConfig.from_env()
        if config is not None:
            _default = ApiAuth(config, EntraVerifier(config, config.api_client_id), OboExchanger(config))
    return _default


@dataclass
class Principal:
    user_id: str
    roles: tuple[str, ...]
    request_id: str
    mcp_token: str | None = None            # READ-scoped, in memory for this request only; never logged or stored
    _bearer: str | None = None              # the user's API token, kept only to ask for a write token on demand
    _exchange: Callable[..., str] | None = None

    def __repr__(self) -> str:
        return f"Principal(user_id={self.user_id!r}, roles={self.roles!r})"

    def client(self) -> McpClient:
        """Read-only client: the one passed to the agent pipeline."""
        return McpClient(self.user_id, user_token=self.mcp_token, request_id=self.request_id)

    def write_client(self) -> McpClient:
        """Write client (Decide scope). Used by API route handlers only; never handed to run_claim or an agent."""
        if self._exchange is None or self._bearer is None:     # local mode: the separate write service token
            return McpClient(self.user_id, request_id=self.request_id, write=True)
        return McpClient(self.user_id, user_token=self._exchange(self._bearer, "decide"), request_id=self.request_id)


def audit(request_id: str, user_id: str, roles, action: str, resource: str, decision: str, reason: str,
          run_id: str | None = None) -> None:
    """One append-only row per API decision, allowed or denied. Fails closed: no row, no request."""
    try:
        with pool.connect(database_dsn()) as conn:
            conn.execute(
                "INSERT INTO audit_events (event_id, request_id, run_id, user_id, roles, action, resource, "
                "decision, reason, source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'api')",
                (uuid.uuid4(), request_id, run_id, user_id, list(roles), action, resource, decision, reason[:120]))
    except psycopg.Error as exc:
        logger.error("api audit write failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable") from exc


def resource_for(request: Request) -> str:
    claim_id = request.path_params.get("claim_id")
    if claim_id is None:
        return "claims/assigned"
    return f"claim/{claim_id}" if CLAIM_ID.match(claim_id) else "claim/invalid"


def deny_unauthenticated(request: Request, request_id: str, reason: str):
    audit(request_id, "anonymous", [], "api.authenticate", resource_for(request), "denied", reason)
    raise HTTPException(status_code=401, detail="Authentication required")


@contextmanager
def step(request: Request, name: str):
    """Record how long one step of this request took; the middleware reports them in the Server-Timing header."""
    started = time.perf_counter()
    try:
        yield
    finally:
        timings = getattr(request.state, "timings", None)
        if timings is not None:
            timings.append((name, (time.perf_counter() - started) * 1000))


def current_principal(
    request: Request,
    entra: Annotated[ApiAuth | None, Depends(api_auth)],
    authorization: Annotated[str | None, Header()] = None,
    x_dev_user: Annotated[str | None, Header(alias="X-Dev-User")] = None,
) -> Principal:
    request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
    bearer = (authorization or "").removeprefix("Bearer ").strip()
    if bearer and bearer.count(".") == 2 and entra is not None:
        try:
            # only our UI app (claimsense-web) may call the API: azp must be its client id. If it is not
            # configured, nobody passes (fail closed).
            with step(request, "verify"):
                entra.verifier.verify(bearer, required_scope=entra.config.api_scope_name,
                                      required_azp=entra.config.web_client_id or "web-client-not-configured")
        except TokenError as exc:
            deny_unauthenticated(request, request_id, f"AZ-01 {exc.reason}")
        try:
            with step(request, "obo"):
                mcp_token = entra.exchange(bearer, "read")
        except OboError as exc:
            logger.error("on-behalf-of exchange failed: %s", exc.reason)
            audit(request_id, "anonymous", [], "api.authenticate", resource_for(request), "denied",
                  f"obo failed {exc.reason}")
            raise HTTPException(status_code=503, detail="Service temporarily unavailable") from exc
        try:
            with step(request, "whoami"):
                who = McpClient(None, user_token=mcp_token, request_id=request_id).call("whoami")
        except McpError as exc:
            if exc.code is ErrorCode.UPSTREAM_UNAVAILABLE:
                raise HTTPException(status_code=503, detail="Service temporarily unavailable") from exc
            deny_unauthenticated(request, request_id, f"AZ-01 mcp {exc.code.value}")
        return Principal(who["user_id"], tuple(who["roles"]), request_id, mcp_token, bearer, entra.exchange)
    # local mode only: the dev header (APP_ENV=local, localhost)
    if x_dev_user and os.getenv("APP_ENV", "local") == "local" and request.url.hostname in {"localhost", "127.0.0.1", "::1"}:
        return Principal(x_dev_user, (), request_id, None)
    deny_unauthenticated(request, request_id, "AZ-01 no valid identity")
