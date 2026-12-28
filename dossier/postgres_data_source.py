from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import psycopg

from contracts.claims_system import GetClaimHistoryResponse
from contracts.document_store import GetDocumentTextResponse, ListDocumentsResponse
from contracts.policy_system import GetPolicyForClaimResponse
from contracts.records import (
    DocumentText,
    ClaimHistoryItem,
    ClaimRecord,
    DocumentRecord,
    OcrStatus,
)
from db.migrate import database_dsn
from dossier.data_source import ClaimDataSource

DOCUMENT_ROOT = Path(__file__).resolve().parents[1] / "data" / "documents" / "claims"


class PostgresDataSource(ClaimDataSource):
    def __init__(self, dsn: str | None = None, document_roots: tuple[Path, ...] | None = None):
        self.dsn = dsn or os.getenv("DATABASE_URL", database_dsn())
        self.document_roots = document_roots or (DOCUMENT_ROOT,)   # the eval database adds the golden documents

    def get_claim(self, claim_id: str) -> ClaimRecord:
        with psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make,
                           vehicle_model, vehicle_acv_usd, incident_date, incident_type,
                           incident_description, damage_description, repair_estimate_usd,
                           injuries_reported, police_report_filed, assigned_adjuster,
                           prior_claims_12mo, fraud_risk_score, claim_status, created_at
                    FROM claims WHERE claim_id = %s
                    """,
                    (claim_id,),
                )
                row = cur.fetchone()
        if row is None:
            raise LookupError(claim_id)
        fields = [
            "claim_id", "policy_id", "vehicle_vin", "vehicle_year", "vehicle_make",
            "vehicle_model", "vehicle_acv_usd", "incident_date", "incident_type",
            "incident_description", "damage_description", "repair_estimate_usd",
            "injuries_reported", "police_report_filed", "assigned_adjuster",
            "prior_claims_12mo", "fraud_risk_score", "claim_status", "created_at",
        ]
        data = dict(zip(fields, row))
        return ClaimRecord(**data)

    def get_claim_history(self, claim_id: str) -> GetClaimHistoryResponse:
        claim = self.get_claim(claim_id)
        with psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT claim_id, incident_date, incident_type, repair_estimate_usd, claim_status
                    FROM claims
                    WHERE claim_id <> %s
                      AND (policy_id = %s OR vehicle_vin = %s)
                      AND ABS(incident_date - %s) <= 365
                    """,
                    (claim_id, claim.policy_id, claim.vehicle_vin, claim.incident_date),
                )
                rows = cur.fetchall()
        same_policy = []
        same_vin = []
        for row in rows:
            item = ClaimHistoryItem(
                claim_id=row[0],
                incident_date=row[1],
                incident_type=row[2],
                repair_estimate_usd=row[3],
                outcome=row[4],
            )
            if row[0]:
                sibling = self.get_claim(row[0])
                (same_policy if sibling.policy_id == claim.policy_id else same_vin).append(item)
        return GetClaimHistoryResponse(
            claim_id=claim_id,
            same_policy=tuple(same_policy),
            same_vin_other_policy=tuple(same_vin),
        )

    def get_policy_for_claim(self, claim_id: str) -> GetPolicyForClaimResponse:
        claim = self.get_claim(claim_id)
        with psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.policy_id, p.holder_first, p.holder_last, p.vin,
                           v.vehicle_year, v.vehicle_make, v.vehicle_model,
                           p.vehicle_acv_usd,
                           p.coverage_type, p.collision_coverage, p.comprehensive_coverage,
                           p.collision_deductible_usd, p.comprehensive_deductible_usd,
                           p.liability_limit, p.medpay_limit_usd, p.policy_status,
                           p.policy_start, p.policy_end
                    FROM policies p
                    JOIN vehicles v ON v.vin = p.vin
                    WHERE p.policy_id = %s
                    """,
                    (str(claim.policy_id),),
                )
                row = cur.fetchone()
        if row is None:
            raise LookupError(claim.policy_id)
        fields = [
            "policy_id", "holder_first", "holder_last", "vehicle_vin",
            "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_acv_usd",
            "coverage_type", "collision_coverage", "comprehensive_coverage",
            "collision_deductible_usd", "comprehensive_deductible_usd", "liability_limit",
            "medpay_limit_usd", "policy_status", "policy_start", "policy_end",
        ]
        data = dict(zip(fields, row))
        from contracts.records import PolicyRecord
        policy = PolicyRecord(**data)
        return GetPolicyForClaimResponse(policy=policy, policy_form="TXA-PAP-01")

    def list_documents(self, claim_id: str) -> ListDocumentsResponse:
        with psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT document_id, claim_id, document_type, description, upload_date,
                           page_count, ocr_status, uploaded_by
                    FROM documents WHERE claim_id = %s
                    """,
                    (claim_id,),
                )
                rows = cur.fetchall()
        documents = [DocumentRecord(**dict(zip(
            ["document_id", "claim_id", "document_type", "description", "upload_date",
             "page_count", "ocr_status", "uploaded_by"],
            row,
        ))) for row in rows]
        from contracts.document_store import ListDocumentsResponse
        return ListDocumentsResponse(claim_id=claim_id, documents=tuple(documents))

    def get_document_text(self, claim_id: str, document_id: str) -> GetDocumentTextResponse:
        records = self.list_documents(claim_id)
        record = next((item for item in records.documents if item.document_id == document_id), None)
        if record is None:
            raise LookupError((claim_id, document_id))
        # Synthetic document text from the local store (S3 in Module 6/12). Missing file -> no text.
        path = next((root / claim_id / f"{document_id}.json" for root in self.document_roots
                     if (root / claim_id / f"{document_id}.json").exists()), None)
        if path is None:
            return GetDocumentTextResponse(document_id=document_id, ocr_status=record.ocr_status, text=None)
        payload = json.loads(path.read_text(encoding="utf-8"))
        text = DocumentText(
            document_id=document_id,
            claim_id=claim_id,
            pages=tuple(payload["pages"]),
            content_sha256=payload["content_sha256"],
            extracted_at=datetime.fromisoformat(payload["extracted_at"]),
        )
        return GetDocumentTextResponse(document_id=document_id, ocr_status=record.ocr_status, text=text)
