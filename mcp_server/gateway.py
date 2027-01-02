"""Authorisation, audit and data access for every tool call. The MCP tool layer is a thin wrapper.

Order for a claim-scoped call: identify -> authorise (code) -> audit (before anything is returned;
if the audit write fails the call fails closed) -> read."""
from __future__ import annotations

import hmac
import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg

from auth.entra import EntraConfig, EntraVerifier, TokenError
from contracts.common import ErrorCode, ErrorEnvelope
from db import pool
from db.roles import role_dsn
from dossier.postgres_data_source import DOCUMENT_ROOT, PostgresDataSource
from mcp_server.errors import MESSAGES, McpError
from mcp_server.writes import DecisionTools, DocumentTools, WriteTools

logger = logging.getLogger(__name__)
CLAIM_ID = re.compile(r"^CLM-\d{4}-\d{4}$")
DOCUMENT_ID = re.compile(r"^DOC-\d{5}$")
SEARCH_K = 6          # fixed server-side; callers cannot ask for more
MAX_QUERY = 300


# Every tool and the scope its token must carry. Reads need "read"; the three writes need "decide".
# A test fails if a registered tool is missing here. The pipeline's token only ever has "read".
TOOL_SCOPES = {
    "whoami": "read", "check_claim_access": "read", "get_claim": "read", "get_claim_history": "read",
    "get_policy_for_claim": "read", "list_documents": "read", "get_document_text": "read",
    "search_clauses": "read", "list_assigned_claims": "read", "get_claim_view": "read",
    "get_recommendation": "read", "list_review_queue": "read", "list_flagged_claims": "read",
    "get_decision_history": "read",
    "submit_recommendation": "decide", "record_adjuster_decision": "decide",
    "request_documents": "decide", "list_document_requests": "read",
}


@dataclass(frozen=True)
class Identity:
    user_id: str
    roles: tuple[str, ...]
    licensed: bool
    request_id: uuid.UUID
    run_id: uuid.UUID | None
    actor: str | None = None        # the acting application (the token's azp); None in local mode
    scopes: frozenset[str] = frozenset({"read"})   # "read" and/or "decide" (writes); see TOOL_SCOPES


def _uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class Gateway(WriteTools, DecisionTools, DocumentTools):
    def __init__(self, dsn: str | None = None, token: str | None = None,
                 document_root: Path | None = None, app_env: str | None = None,
                 verifier: EntraVerifier | None = None, config: EntraConfig | None = None,
                 write_token: str | None = None):
        self.dsn = dsn or role_dsn("mcp")
        self.config = config or (verifier.config if verifier else EntraConfig.from_env())
        self.verifier = verifier or (EntraVerifier(self.config, self.config.mcp_client_id) if self.config else None)
        self.token = token if token is not None else os.getenv("MCP_SERVICE_TOKEN", "")
        self.write_token = write_token if write_token is not None else os.getenv("MCP_WRITE_TOKEN", "")   # local mode
        self.document_root = document_root
        self.app_env = app_env
        self.backend = PostgresDataSource(dsn=self.dsn)

    # ---- identity: an Entra on-behalf-of token, or (APP_ENV=local only) the service token + user header ----
    def resolve_identity(self, headers) -> Identity:
        env = self.app_env or os.getenv("APP_ENV", "local")
        request_id = _uuid(headers.get("x-request-id")) or uuid.uuid4()
        run_id = _uuid(headers.get("x-run-id"))
        presented = (headers.get("authorization") or "").removeprefix("Bearer ").strip()
        user_id = headers.get("x-claimsense-user")
        local_scopes = None
        if env == "local" and user_id and presented:
            if self.token and hmac.compare_digest(presented, self.token):
                local_scopes = frozenset({"read"})
            elif self.write_token and hmac.compare_digest(presented, self.write_token):
                local_scopes = frozenset({"decide"})
        if local_scopes is not None:
            with pool.connect(self.dsn) as conn:
                row = conn.execute("SELECT roles, licensed FROM users WHERE user_id = %s", (user_id,)).fetchone()
            if row is None:
                raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 unknown user")
            return Identity(user_id, tuple(row[0]), row[1], request_id, run_id, scopes=local_scopes)
        if self.verifier is None or presented.count(".") != 2:
            raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 no valid identity")
        return self._identity_from_token(presented, request_id, run_id)

    def _identity_from_token(self, token: str, request_id, run_id) -> Identity:
        try:   # signature, issuer, tenant, audience = MCP, expiry; acting application = the API
            claims = self.verifier.verify(token, required_azp=self.config.api_client_id)
        except TokenError as exc:
            raise McpError(ErrorCode.UNAUTHENTICATED, reason=f"AZ-01 {exc.reason}") from None
        named = {self.config.mcp_scope_name.lower(): "read", self.config.mcp_write_scope_name.lower(): "decide"}
        scopes = frozenset(named[s] for s in claims.scopes if s in named)
        if not scopes:
            raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 missing scope")
        with pool.connect(self.dsn) as conn:
            row = conn.execute("SELECT user_id, roles, licensed FROM users WHERE idp_oid = %s",
                               (claims.oid,)).fetchone()
        if row is None:
            raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 unknown oid")
        if not claims.roles:
            raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 no recognised role")
        if set(claims.roles) != set(row[1]):      # the token is the truth; the table is a drift tripwire
            raise McpError(ErrorCode.UNAUTHENTICATED, reason="AZ-01 role drift")
        return Identity(row[0], claims.roles, row[2], request_id, run_id, actor=claims.azp, scopes=scopes)

    # ---- authorisation (code, before any read) ----
    def authorize_claim(self, identity: Identity, claim_id: str, purpose: str = "read") -> tuple[bool, str]:
        """purpose: "read" | "run" (start the pipeline) | "write". SIU may only read FLAG claims (AZ-04)."""
        with pool.connect(self.dsn) as conn:
            row = conn.execute("SELECT assigned_adjuster FROM claims WHERE claim_id = %s", (claim_id,)).fetchone()
        if row is None:
            return False, "NOT_FOUND"
        if "senior_adjuster" in identity.roles:
            return True, "AZ-03 senior adjuster"
        if "adjuster" in identity.roles and row[0] == identity.user_id:
            return True, "AZ-02 assigned adjuster"
        if "siu" in identity.roles:
            if purpose != "read":
                return False, "AZ-04 siu is read only"
            return (True, "AZ-04 siu flag claim") if self.is_flagged(claim_id) else (False, "AZ-04 not a flag claim")
        return False, "AZ-02 not assigned"

    # ---- audit ----
    def audit(self, identity_or_none, request_id, action, resource, decision, reason) -> None:
        identity = identity_or_none
        try:
            with pool.connect(self.dsn) as conn:
                conn.execute(
                    "INSERT INTO audit_events (event_id, request_id, run_id, user_id, roles, action, resource, "
                    "decision, reason, source, actor) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'mcp',%s)",
                    (uuid.uuid4(), request_id, identity.run_id if identity else None,
                     identity.user_id if identity else "anonymous", list(identity.roles) if identity else [],
                     action, resource, decision, reason[:120], identity.actor if identity else None))
        except psycopg.Error as exc:  # fail closed: no audit row, no data
            logger.error("audit write failed: %s", exc)
            raise McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True, reason="audit unavailable") from exc

    def require_scope(self, identity: Identity, scope: str, request_id, action: str, resource: str) -> None:
        """Having the scope is necessary, never sufficient: entitlement and licence are checked after it."""
        if scope not in identity.scopes:
            self.audit(identity, request_id, action, resource, "denied", "AZ-05 scope")
            raise McpError(ErrorCode.REFUSED)

    # ---- the one entry point every tool goes through ----
    def call(self, headers, action: str, claim_id: str | None, fetch, scope: str = "read",
             purpose: str = "read", roles: tuple[str, ...] = ("adjuster", "senior_adjuster")):
        request_id = _uuid(headers.get("x-request-id")) or uuid.uuid4()
        resource = "claim/invalid" if claim_id is not None and not CLAIM_ID.match(claim_id) else (
            f"claim/{claim_id}" if claim_id else "claims/assigned")
        try:
            identity = self.resolve_identity(headers)
        except McpError as exc:
            self.audit(None, request_id, action, resource, "denied", exc.reason)
            return self.error(exc, request_id)
        try:
            self.require_scope(identity, scope, request_id, action, resource)
            if claim_id is not None:
                if not CLAIM_ID.match(claim_id):
                    self.audit(identity, request_id, action, resource, "denied", "VALIDATION claim id")
                    raise McpError(ErrorCode.VALIDATION)
                allowed, reason = self.authorize_claim(identity, claim_id, purpose)
                self.audit(identity, request_id, action, resource, "granted" if allowed else "denied", reason)
                if not allowed:
                    raise McpError(ErrorCode.REFUSED)
            elif not set(roles) & set(identity.roles):
                self.audit(identity, request_id, action, resource, "denied", "AZ-02 role not permitted")
                raise McpError(ErrorCode.REFUSED)
            else:
                self.audit(identity, request_id, action, resource, "granted", "AZ-02 own assignments")
            try:
                return {"ok": True, "data": fetch(identity)}
            except LookupError:
                raise McpError(ErrorCode.REFUSED, reason="not found in claim") from None
            except psycopg.Error as exc:     # down, or a missing table (unmigrated database): never a raw traceback
                logger.error("%s failed: %s", action, type(exc).__name__)
                raise McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=isinstance(exc, psycopg.OperationalError),
                               reason=f"database {type(exc).__name__}") from exc
        except McpError as exc:
            return self.error(exc, request_id)

    @staticmethod
    def error(exc: McpError, request_id) -> dict:
        envelope = ErrorEnvelope(code=exc.code, message=MESSAGES.get(exc.code, "Error"),
                                 request_id=request_id, retryable=exc.retryable)
        return {"ok": False, "error": envelope.model_dump(mode="json")}

    # ---- identity and access checks (no claim data) ----
    def whoami(self, headers):
        """Who the token says the caller is, in our terms. Works for every authenticated role."""
        request_id = _uuid(headers.get("x-request-id")) or uuid.uuid4()
        try:
            identity = self.resolve_identity(headers)
        except McpError as exc:
            self.audit(None, request_id, "iam.whoami", "identity/self", "denied", exc.reason)
            return self.error(exc, request_id)
        try:
            self.require_scope(identity, "read", request_id, "iam.whoami", "identity/self")
            self.audit(identity, request_id, "iam.whoami", "identity/self", "granted", "AZ-01 identity")
        except McpError as exc:
            return self.error(exc, request_id)
        return {"ok": True, "data": {"user_id": identity.user_id, "roles": list(identity.roles),
                                     "licensed": identity.licensed}}

    def check_claim_access(self, headers, claim_id, purpose="read"):
        """Same decision as a read (or, with purpose "run", as starting the pipeline), returning only
        {"allowed": true}. The API calls this before it starts the orchestrator, so a refused request runs no agent."""
        if purpose not in ("read", "run"):
            return self.error(McpError(ErrorCode.VALIDATION), uuid.uuid4())
        return self.call(headers, "cms.check_access", claim_id, lambda i: {"allowed": True}, purpose=purpose)

    # ---- reads ----
    def get_claim(self, headers, claim_id):
        return self.call(headers, "cms.get_claim", claim_id,
                         lambda i: self.backend.get_claim(claim_id).model_dump(mode="json"))

    def get_claim_history(self, headers, claim_id):
        # Minimal projection (id, date, type, amount, outcome), authorised through the parent claim.
        return self.call(headers, "cms.get_claim_history", claim_id,
                         lambda i: self.backend.get_claim_history(claim_id).model_dump(mode="json"))

    def get_policy_for_claim(self, headers, claim_id):
        return self.call(headers, "pas.get_policy_for_claim", claim_id,
                         lambda i: self.backend.get_policy_for_claim(claim_id).model_dump(mode="json"))

    def list_documents(self, headers, claim_id):
        return self.call(headers, "dms.list_documents", claim_id,
                         lambda i: self.backend.list_documents(claim_id).model_dump(mode="json"))

    def get_document_text(self, headers, claim_id, document_id):
        def fetch(i):
            if not DOCUMENT_ID.match(document_id):
                raise McpError(ErrorCode.VALIDATION)
            return self.backend.get_document_text(claim_id, document_id).model_dump(mode="json")
        return self.call(headers, "dms.get_document_text", claim_id, fetch)

    def search_clauses(self, headers, claim_id, query):
        from rag.search import search_clauses

        def fetch(i):
            if not query.strip() or len(query) > MAX_QUERY:
                raise McpError(ErrorCode.VALIDATION)
            return search_clauses(claim_id, query, k=SEARCH_K, dsn=self.dsn)
        return self.call(headers, "pas.search_clauses", claim_id, fetch)

    def list_assigned_claims(self, headers):
        def fetch(i):
            with pool.connect(self.dsn) as conn:
                rows = conn.execute(
                    "SELECT claim_id, policy_id, incident_date, incident_type, claim_status, assigned_adjuster "
                    "FROM claims WHERE assigned_adjuster = %s ORDER BY incident_date DESC, claim_id", (i.user_id,)
                ).fetchall()
            keys = ("claim_id", "policy_id", "incident_date", "incident_type", "claim_status", "assigned_adjuster")
            return [{**dict(zip(keys, r)), "incident_date": r[2].isoformat()} for r in rows]
        return self.call(headers, "cms.list_assigned_claims", None, fetch)

    def get_claim_view(self, headers, claim_id):
        return self.call(headers, "cms.get_claim_view", claim_id, lambda i: self._claim_view(claim_id))

    def _claim_view(self, claim_id: str) -> dict:
        """The dashboard's composite (claim, policy, vehicle, document metadata)."""
        with pool.connect(self.dsn) as conn:
            row = conn.execute(
                """SELECT claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make, vehicle_model,
                          vehicle_acv_usd, incident_date, incident_type, incident_description, damage_description,
                          repair_estimate_usd, injuries_reported, police_report_filed, assigned_adjuster,
                          prior_claims_12mo, fraud_risk_score, claim_status, created_at
                   FROM claims WHERE claim_id = %s""", (claim_id,)).fetchone()
            if row is None:
                raise LookupError(claim_id)
            policy_row = conn.execute(
                """SELECT policy_id, holder_first, holder_last, vin, form_id, edition, vehicle_acv_usd,
                          coverage_type, collision_coverage, comprehensive_coverage, collision_deductible_usd,
                          comprehensive_deductible_usd, liability_limit, medpay_limit_usd, policy_status,
                          policy_start, policy_end FROM policies WHERE policy_id = %s""", (row[1],)).fetchone()
            vehicle_row = conn.execute(
                "SELECT vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd FROM vehicles WHERE vin = %s",
                (row[2],)).fetchone()
            document_rows = conn.execute(
                """SELECT document_id, document_type, description, upload_date, page_count, ocr_status, uploaded_by,
                          storage_key, content_sha256 FROM documents WHERE claim_id = %s ORDER BY document_id""",
                (claim_id,)).fetchall()

        def jsonable(d: dict) -> dict:
            out = {}
            for k, v in d.items():
                out[k] = v.isoformat() if hasattr(v, "isoformat") else (str(v) if v.__class__.__name__ == "Decimal" else v)
            return out

        claim = jsonable(dict(zip(
            ["claim_id", "policy_id", "vehicle_vin", "vehicle_year", "vehicle_make", "vehicle_model",
             "vehicle_acv_usd", "incident_date", "incident_type", "incident_description", "damage_description",
             "repair_estimate_usd", "injuries_reported", "police_report_filed", "assigned_adjuster",
             "prior_claims_12mo", "fraud_risk_score", "claim_status", "created_at"], row)))
        policy = jsonable(dict(zip(
            ["policy_id", "holder_first", "holder_last", "vin", "form_id", "edition", "vehicle_acv_usd",
             "coverage_type", "collision_coverage", "comprehensive_coverage", "collision_deductible_usd",
             "comprehensive_deductible_usd", "liability_limit", "medpay_limit_usd", "policy_status",
             "policy_start", "policy_end"], policy_row)))
        vehicle = jsonable(dict(zip(["vin", "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_acv_usd"], vehicle_row)))
        documents = [jsonable(dict(zip(
            ["document_id", "document_type", "description", "upload_date", "page_count", "ocr_status",
             "uploaded_by", "storage_key", "content_sha256"], r))) for r in document_rows]
        return {"claim": claim, "policy": policy, "vehicle": vehicle, "documents": documents}
