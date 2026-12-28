"""Write tools and the extra reads they need, as a mixin of Gateway (mcp_server/gateway.py).

Every write: identify -> token has the `decide` scope -> entitled to the claim (code) -> licensed (code) ->
idempotency (durable) -> ONE transaction holding the change, its audit row and the stored receipt. Having the
scope is necessary, never sufficient. The agent pipeline's token only ever has `read`."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg
from pydantic import ValidationError

from contracts.claims_system import SubmitRecommendationRequest
from contracts.common import ErrorCode
from contracts.decision import Recommendation
from contracts.idempotency import IdempotencyError
from mcp_server.errors import McpError
from mcp_server.idempotency import PostgresIdempotencyStore

CLAIM_ID = re.compile(r"^CLM-\d{4}-\d{4}$")
WRITER_ROLES = ("adjuster", "senior_adjuster")


def _uuid(value):
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def receipt(key: str, resource_id: str, version: int, status: str, first_seen: datetime | None = None) -> dict:
    return {"idempotency_key": key, "resource_id": resource_id, "resource_version": version, "replayed": False,
            "first_seen_at": (first_seen or datetime.now(timezone.utc)).isoformat(), "status": status}


class WriteTools:
    # ---- access ----
    def is_flagged(self, claim_id: str) -> bool:
        """A FLAG claim: the latest human decision is FLAG, or (no decision yet) the current recommendation is."""
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                "SELECT COALESCE((SELECT d.final_outcome FROM adjuster_decisions d WHERE d.claim_id = %s "
                "ORDER BY d.decided_at DESC LIMIT 1), "
                "(SELECT r.outcome FROM recommendations r WHERE r.claim_id = %s AND r.status = 'current')) = 'FLAG'",
                (claim_id, claim_id)).fetchone()
        return bool(row and row[0])

    # ---- the gate every write goes through ----
    def write(self, headers, action: str, claim_id: str, operation: str, key: str | None, body: dict,
              handler: Callable[[psycopg.Connection, Any, dict], dict]):
        """`handler(conn, identity, ctx)` does the change inside the idempotent transaction and returns the response
        dict. It may set ctx["reason"], ctx["outcome"], ctx["below_floor"] for the audit row written in the same
        transaction. It raises McpError for refusals and conflicts (the transaction rolls back)."""
        request_id = _uuid(headers.get("x-request-id")) or uuid.uuid4()
        resource = f"claim/{claim_id}" if CLAIM_ID.match(claim_id or "") else "claim/invalid"
        try:
            identity = self.resolve_identity(headers)
        except McpError as exc:
            self.audit(None, request_id, action, resource, "denied", exc.reason)
            return self.error(exc, request_id)
        try:
            self.require_scope(identity, "decide", request_id, action, resource)
            if resource == "claim/invalid":
                self.audit(identity, request_id, action, resource, "denied", "VALIDATION claim id")
                raise McpError(ErrorCode.VALIDATION)
            allowed, reason = self.authorize_claim(identity, claim_id, purpose="write")
            if not allowed:
                self.audit(identity, request_id, action, resource, "denied", reason)
                raise McpError(ErrorCode.REFUSED)
            if not identity.licensed or not set(WRITER_ROLES) & set(identity.roles):
                self.audit(identity, request_id, action, resource, "denied", "AZ-06 not a licensed adjuster")
                raise McpError(ErrorCode.REFUSED)
            ctx: dict = {}

            def in_transaction(conn):
                response = handler(conn, identity, ctx)
                self.audit_in(conn, identity, request_id, action, resource, "granted",
                              ctx.get("reason", reason), ctx.get("outcome"), ctx.get("below_floor"))
                return response

            try:
                response, replayed = PostgresIdempotencyStore(self.dsn).execute(
                    user_id=identity.user_id, operation=operation, key=key, body=body, handler=in_transaction)
            except IdempotencyError as exc:
                self.audit(identity, request_id, action, resource, "denied", f"{exc.code.value}")
                raise McpError(exc.code, retryable=exc.code is ErrorCode.IDEMPOTENCY_IN_FLIGHT,
                               reason=exc.code.value) from None
            except McpError as exc:
                self.audit(identity, request_id, action, resource, "denied", exc.reason or exc.code.value)
                raise
            except psycopg.OperationalError as exc:
                raise McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True, reason="database") from exc
            if replayed:
                response = json.loads(json.dumps(response))
                response["receipt"]["replayed"] = True
                self.audit(identity, request_id, action, resource, "granted", "replay of a stored response")
            return {"ok": True, "data": response}
        except McpError as exc:
            return self.error(exc, request_id)

    def audit_in(self, conn, identity, request_id, action, resource, decision, reason, outcome=None, below_floor=None):
        """The audit row of a write, inside the same transaction as the write (no change without its row)."""
        conn.execute(
            "INSERT INTO audit_events (event_id, request_id, run_id, user_id, roles, action, resource, decision, "
            "reason, source, actor, outcome, below_floor) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'mcp',%s,%s,%s)",
            (uuid.uuid4(), request_id, identity.run_id, identity.user_id, list(identity.roles), action, resource,
             decision, reason[:120], identity.actor, outcome, below_floor))

    # ---- submit_recommendation ----
    def submit_recommendation(self, headers, claim_id, idempotency_key, expected_claim_version, recommendation):
        body = {"claim_id": claim_id, "expected_claim_version": expected_claim_version,
                "recommendation": recommendation}

        def handler(conn, identity, ctx):
            try:
                request = SubmitRecommendationRequest(
                    idempotency_key=idempotency_key or "x" * 16, claim_id=claim_id,
                    run_id=recommendation.get("run_id"), expected_claim_version=expected_claim_version,
                    recommendation=Recommendation.model_validate(recommendation))
            except (ValidationError, ValueError, TypeError, AttributeError):
                raise McpError(ErrorCode.VALIDATION, reason="VALIDATION recommendation") from None
            rec = request.recommendation
            ctx["outcome"] = rec.outcome.value
            existing = conn.execute("SELECT recommendation_id, supersedes FROM recommendations "
                                    "WHERE claim_id = %s AND run_id = %s", (claim_id, request.run_id)).fetchone()
            if existing:                                           # natural key (claim, run): never a duplicate
                ctx["reason"] = "unchanged: recommendation already saved for this run"
                return {"receipt": receipt(idempotency_key, str(existing[0]), 1, "unchanged"),
                        "recommendation_id": str(existing[0]), "supersedes": str(existing[1]) if existing[1] else None}
            version = conn.execute("SELECT row_version FROM claims WHERE claim_id = %s FOR UPDATE",
                                   (claim_id,)).fetchone()[0]
            current = conn.execute("SELECT recommendation_id FROM recommendations WHERE claim_id = %s "
                                   "AND status = 'current' FOR UPDATE", (claim_id,)).fetchone()
            if current and conn.execute("SELECT 1 FROM adjuster_decisions WHERE recommendation_id = %s",
                                        (current[0],)).fetchone():
                raise McpError(ErrorCode.STATE_CONFLICT, reason="STATE_CONFLICT already decided")
            if version != expected_claim_version:
                raise McpError(ErrorCode.VERSION_CONFLICT, reason="VERSION_CONFLICT stale claim version")
            if current:
                conn.execute("UPDATE recommendations SET status = 'superseded' WHERE recommendation_id = %s",
                             (current[0],))
            rid = uuid.uuid4()
            conn.execute(
                "INSERT INTO recommendations (recommendation_id, claim_id, run_id, payload, outcome, route_target, "
                "generated_by, supersedes, submitted_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (rid, claim_id, request.run_id, json.dumps(rec.model_dump(mode="json")), rec.outcome.value,
                 rec.route_target.value if rec.route_target else None, rec.generated_by.value,
                 current[0] if current else None, identity.user_id))
            ctx["reason"] = "recommendation saved (draft; claim_status unchanged)"
            return {"receipt": receipt(idempotency_key, str(rid), 1, "created"), "recommendation_id": str(rid),
                    "supersedes": str(current[0]) if current else None}

        return self.write(headers, "cms.submit_recommendation", claim_id, "submit_recommendation",
                          idempotency_key, body, handler)

    # ---- reads for the review screen ----
    def get_recommendation(self, headers, claim_id):
        def fetch(i):
            with psycopg.connect(self.dsn) as conn:
                claim = conn.execute("SELECT row_version, claim_status FROM claims WHERE claim_id = %s",
                                     (claim_id,)).fetchone()
                rec = conn.execute(
                    "SELECT recommendation_id, payload, status, submitted_by, created_at FROM recommendations "
                    "WHERE claim_id = %s AND status = 'current'", (claim_id,)).fetchone()
                decision = conn.execute(
                    "SELECT decision_id, action, final_outcome, route_target, note, override_category, agent_at_fault, "
                    "below_floor, new_claim_status, adjuster_id, decided_at FROM adjuster_decisions "
                    "WHERE recommendation_id = %s", (rec[0],)).fetchone() if rec else None
            keys = ("decision_id", "action", "final_outcome", "route_target", "note", "override_category",
                    "agent_at_fault", "below_floor", "new_claim_status", "adjuster_id", "decided_at")
            return {
                "claim_version": claim[0], "claim_status": claim[1],
                "recommendation": None if rec is None else {
                    "recommendation_id": str(rec[0]), "payload": rec[1], "status": rec[2], "submitted_by": rec[3],
                    "created_at": rec[4].isoformat()},
                "decision": None if decision is None else {k: (str(v) if k in ("decision_id", "decided_at") else v)
                                                           for k, v in zip(keys, decision)}}
        return self.call(headers, "cms.get_recommendation", claim_id, fetch)

    def list_review_queue(self, headers):
        def fetch(i):
            everyone = "senior_adjuster" in i.roles
            with psycopg.connect(self.dsn) as conn:
                rows = conn.execute(
                    "SELECT r.claim_id, r.recommendation_id, r.outcome, r.route_target, r.generated_by, r.created_at, "
                    "c.claim_status, c.row_version FROM recommendations r JOIN claims c USING (claim_id) "
                    "WHERE r.status = 'current' AND NOT EXISTS (SELECT 1 FROM adjuster_decisions d "
                    "WHERE d.recommendation_id = r.recommendation_id) AND (%s OR c.assigned_adjuster = %s) "
                    "ORDER BY r.created_at", (everyone, i.user_id)).fetchall()
            keys = ("claim_id", "recommendation_id", "outcome", "route_target", "generated_by", "created_at",
                    "claim_status", "claim_version")
            return [{**dict(zip(keys, r)), "recommendation_id": str(r[1]), "created_at": r[5].isoformat(),
                     "partial": r[4] == "deterministic_fallback"} for r in rows]
        return self.call(headers, "cms.list_review_queue", None, fetch)

    def list_flagged_claims(self, headers):
        """SIU's queue (AZ-04): FLAG claims only."""
        def fetch(i):
            with psycopg.connect(self.dsn) as conn:
                rows = conn.execute("SELECT claim_id, incident_date, incident_type, claim_status FROM claims "
                                    "ORDER BY incident_date DESC, claim_id").fetchall()
            return [{"claim_id": r[0], "incident_date": r[1].isoformat(), "incident_type": r[2], "claim_status": r[3]}
                    for r in rows if self.is_flagged(r[0])]
        return self.call(headers, "cms.list_flagged_claims", None, fetch, roles=("siu",))
