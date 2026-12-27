from __future__ import annotations

import argparse
import csv
import hashlib
import os
from decimal import Decimal
from pathlib import Path
from typing import Iterable

import psycopg

from contracts.records import ClaimRecord, DocumentRecord, PolicyRecord
from db.migrate import database_dsn


class IngestionError(RuntimeError):
    pass


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _yes_no(value: str) -> bool:
    if value not in {"Yes", "No"}:
        raise IngestionError(f"Expected Yes/No, got {value!r}")
    return value == "Yes"


def _optional_money(value: str):
    return None if value in {"N/A", ""} else Decimal(value)


def _source_set_hash(paths: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda item: item.name):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _validate_policies(path: Path):
    records = []
    for row in _read_csv(path):
        data = dict(row)
        data.update(
            collision_coverage=_yes_no(data["collision_coverage"]),
            comprehensive_coverage=_yes_no(data["comprehensive_coverage"]),
            collision_deductible_usd=_optional_money(data["collision_deductible_usd"]),
            comprehensive_deductible_usd=_optional_money(data["comprehensive_deductible_usd"]),
        )
        records.append(PolicyRecord(**data))
    return records


def _validate_claims(path: Path):
    records = []
    for row in _read_csv(path):
        data = dict(row)
        data.update(
            injuries_reported=_yes_no(data["injuries_reported"]),
            police_report_filed=_yes_no(data["police_report_filed"]),
        )
        records.append(ClaimRecord(**data))
    return records


def _apply_local_oids(users: list[dict[str, object]], path: Path) -> None:
    """Overlay Entra object ids from a gitignored local file (user_id,oid). No file: no Entra login works."""
    if not path.is_file():
        return
    by_id = {u["user_id"]: u for u in users}
    for row in _read_csv(path):
        if row["user_id"] not in by_id:
            raise IngestionError(f"{path.name}: unknown user {row['user_id']}")
        if not row["oid"].strip():
            raise IngestionError(f"{path.name}: empty oid for {row['user_id']}")
        by_id[row["user_id"]]["idp_oid"] = row["oid"].strip().lower()


def _validate_documents(path: Path):
    return [DocumentRecord(**row) for row in _read_csv(path)]


def _load_users(path: Path) -> list[dict[str, object]]:
    users = []
    for row in _read_csv(path):
        roles = [role for role in row["roles"].split("|") if role]
        if not roles:
            raise IngestionError(f"{row['user_id']}: roles cannot be empty")
        licensed = row["licensed"].lower()
        if licensed not in {"true", "false"}:
            raise IngestionError(f"{row['user_id']}: licensed must be true or false")
        users.append(
            {
                "user_id": row["user_id"],
                "roles": roles,
                "licensed": licensed == "true",
                "idp_oid": row["idp_oid"] or None,
            }
        )
    return users


def _load_policy_forms(path: Path) -> list[dict[str, object]]:
    forms = []
    for row in _read_csv(path):
        forms.append(
            {
                "form_id": row["form_id"],
                "edition": row["edition"],
                "effective_from": row["effective_from"],
                "effective_to": row["effective_to"] or None,
            }
        )
    return forms


def _load_policy_form_map(path: Path) -> dict[str, tuple[str, str]]:
    mapping = {}
    for row in _read_csv(path):
        mapping[row["policy_id"]] = (row["form_id"], row["edition"])
    return mapping


def ingest_all(
    dsn: str,
    fixtures_dir: Path,
    supplementary_dir: Path,
) -> dict[str, int]:
    policies_path = fixtures_dir / "claimsense_policies.csv"
    claims_path = fixtures_dir / "claimsense_claims.csv"
    documents_path = fixtures_dir / "claimsense_documents.csv"
    users_path = supplementary_dir / "users.csv"
    forms_path = supplementary_dir / "policy_forms.csv"
    mapping_path = supplementary_dir / "policy_form_map.csv"

    source_paths = [
        policies_path,
        claims_path,
        documents_path,
        users_path,
        forms_path,
        mapping_path,
    ]
    missing = [str(path) for path in source_paths if not path.is_file()]
    if missing:
        raise IngestionError(f"Missing source files: {', '.join(missing)}")

    policies = _validate_policies(policies_path)
    claims = _validate_claims(claims_path)
    documents = _validate_documents(documents_path)
    users = _load_users(users_path)
    _apply_local_oids(users, supplementary_dir / "entra_oids.local.csv")
    forms = _load_policy_forms(forms_path)
    mapping = _load_policy_form_map(mapping_path)

    policy_ids = {record.policy_id for record in policies}
    claim_ids = {record.claim_id for record in claims}
    user_ids = {record["user_id"] for record in users}
    if set(mapping) != policy_ids:
        raise IngestionError("Policy form map must contain exactly one row for every policy")
    if any(claim.policy_id not in policy_ids for claim in claims):
        raise IngestionError("A claim references an unknown policy")
    if any(claim.assigned_adjuster not in user_ids for claim in claims):
        raise IngestionError("A claim references an unknown assigned adjuster")
    if any(document.claim_id not in claim_ids for document in documents):
        raise IngestionError("A document references an unknown claim")
    if any(document.uploaded_by not in user_ids for document in documents):
        raise IngestionError("A document references an unknown uploader")

    source_hash = _source_set_hash(source_paths)
    try:
        with psycopg.connect(dsn) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    for user in users:
                        cur.execute(
                            """
                            INSERT INTO users(user_id, roles, licensed, idp_oid)
                            VALUES (%(user_id)s, %(roles)s, %(licensed)s, %(idp_oid)s)
                            ON CONFLICT (user_id) DO UPDATE SET
                                roles = EXCLUDED.roles,
                                licensed = EXCLUDED.licensed,
                                idp_oid = EXCLUDED.idp_oid
                            """,
                            user,
                        )

                    for form in forms:
                        cur.execute(
                            """
                            INSERT INTO policy_forms(form_id, edition, effective_from, effective_to)
                            VALUES (%(form_id)s, %(edition)s, %(effective_from)s, %(effective_to)s)
                            ON CONFLICT (form_id, edition) DO UPDATE SET
                                effective_from = EXCLUDED.effective_from,
                                effective_to = EXCLUDED.effective_to
                            """,
                            form,
                        )

                    form_keys = {(form["form_id"], form["edition"]) for form in forms}
                    if any(form_key not in form_keys for form_key in mapping.values()):
                        raise IngestionError("Policy form map references an unknown policy form")

                    for policy in policies:
                        form_id, edition = mapping[str(policy.policy_id)]
                        cur.execute(
                            """
                            INSERT INTO vehicles(vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (vin) DO UPDATE SET
                                vehicle_year = EXCLUDED.vehicle_year,
                                vehicle_make = EXCLUDED.vehicle_make,
                                vehicle_model = EXCLUDED.vehicle_model,
                                vehicle_acv_usd = EXCLUDED.vehicle_acv_usd
                            """,
                            (
                                policy.vehicle_vin,
                                policy.vehicle_year,
                                policy.vehicle_make,
                                policy.vehicle_model,
                                policy.vehicle_acv_usd,
                            ),
                        )
                        cur.execute(
                            """
                            INSERT INTO policies (
                                policy_id, vin, form_id, edition, holder_first, holder_last,
                                vehicle_acv_usd, coverage_type, collision_coverage,
                                comprehensive_coverage, collision_deductible_usd,
                                comprehensive_deductible_usd, liability_limit, medpay_limit_usd,
                                policy_status, policy_start, policy_end
                            ) VALUES (
                                %(policy_id)s, %(vin)s, %(form_id)s, %(edition)s,
                                %(holder_first)s, %(holder_last)s, %(vehicle_acv_usd)s,
                                %(coverage_type)s, %(collision_coverage)s, %(comprehensive_coverage)s,
                                %(collision_deductible_usd)s, %(comprehensive_deductible_usd)s,
                                %(liability_limit)s, %(medpay_limit_usd)s, %(policy_status)s,
                                %(policy_start)s, %(policy_end)s
                            )
                            ON CONFLICT (policy_id) DO UPDATE SET
                                vin = EXCLUDED.vin,
                                form_id = EXCLUDED.form_id,
                                edition = EXCLUDED.edition,
                                holder_first = EXCLUDED.holder_first,
                                holder_last = EXCLUDED.holder_last,
                                vehicle_acv_usd = EXCLUDED.vehicle_acv_usd,
                                coverage_type = EXCLUDED.coverage_type,
                                collision_coverage = EXCLUDED.collision_coverage,
                                comprehensive_coverage = EXCLUDED.comprehensive_coverage,
                                collision_deductible_usd = EXCLUDED.collision_deductible_usd,
                                comprehensive_deductible_usd = EXCLUDED.comprehensive_deductible_usd,
                                liability_limit = EXCLUDED.liability_limit,
                                medpay_limit_usd = EXCLUDED.medpay_limit_usd,
                                policy_status = EXCLUDED.policy_status,
                                policy_start = EXCLUDED.policy_start,
                                policy_end = EXCLUDED.policy_end
                            """,
                            {
                                "policy_id": str(policy.policy_id),
                                "vin": policy.vehicle_vin,
                                "form_id": form_id,
                                "edition": edition,
                                "holder_first": policy.holder_first,
                                "holder_last": policy.holder_last,
                                "vehicle_acv_usd": policy.vehicle_acv_usd,
                                "coverage_type": policy.coverage_type.value,
                                "collision_coverage": policy.collision_coverage,
                                "comprehensive_coverage": policy.comprehensive_coverage,
                                "collision_deductible_usd": policy.collision_deductible_usd,
                                "comprehensive_deductible_usd": policy.comprehensive_deductible_usd,
                                "liability_limit": policy.liability_limit,
                                "medpay_limit_usd": policy.medpay_limit_usd,
                                "policy_status": policy.policy_status.value,
                                "policy_start": policy.policy_start,
                                "policy_end": policy.policy_end,
                            },
                        )

                    for claim in claims:
                        cur.execute(
                            """
                            INSERT INTO claims (
                                claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make,
                                vehicle_model, vehicle_acv_usd, incident_date, incident_type,
                                incident_description, damage_description, repair_estimate_usd,
                                injuries_reported, police_report_filed, assigned_adjuster,
                                prior_claims_12mo, fraud_risk_score, claim_status, created_at
                            ) VALUES (
                                %(claim_id)s, %(policy_id)s, %(vehicle_vin)s, %(vehicle_year)s,
                                %(vehicle_make)s, %(vehicle_model)s, %(vehicle_acv_usd)s,
                                %(incident_date)s, %(incident_type)s, %(incident_description)s,
                                %(damage_description)s, %(repair_estimate_usd)s,
                                %(injuries_reported)s, %(police_report_filed)s, %(assigned_adjuster)s,
                                %(prior_claims_12mo)s, %(fraud_risk_score)s, %(claim_status)s, %(created_at)s
                            )
                            ON CONFLICT (claim_id) DO UPDATE SET
                                policy_id = EXCLUDED.policy_id,
                                vehicle_vin = EXCLUDED.vehicle_vin,
                                vehicle_year = EXCLUDED.vehicle_year,
                                vehicle_make = EXCLUDED.vehicle_make,
                                vehicle_model = EXCLUDED.vehicle_model,
                                vehicle_acv_usd = EXCLUDED.vehicle_acv_usd,
                                incident_date = EXCLUDED.incident_date,
                                incident_type = EXCLUDED.incident_type,
                                incident_description = EXCLUDED.incident_description,
                                damage_description = EXCLUDED.damage_description,
                                repair_estimate_usd = EXCLUDED.repair_estimate_usd,
                                injuries_reported = EXCLUDED.injuries_reported,
                                police_report_filed = EXCLUDED.police_report_filed,
                                assigned_adjuster = EXCLUDED.assigned_adjuster,
                                prior_claims_12mo = EXCLUDED.prior_claims_12mo,
                                fraud_risk_score = EXCLUDED.fraud_risk_score,
                                claim_status = EXCLUDED.claim_status,
                                created_at = EXCLUDED.created_at
                            """,
                            {
                                "claim_id": str(claim.claim_id),
                                "policy_id": str(claim.policy_id),
                                "vehicle_vin": claim.vehicle_vin,
                                "vehicle_year": claim.vehicle_year,
                                "vehicle_make": claim.vehicle_make,
                                "vehicle_model": claim.vehicle_model,
                                "vehicle_acv_usd": claim.vehicle_acv_usd,
                                "incident_date": claim.incident_date,
                                "incident_type": claim.incident_type,
                                "incident_description": claim.incident_description,
                                "damage_description": claim.damage_description,
                                "repair_estimate_usd": claim.repair_estimate_usd,
                                "injuries_reported": claim.injuries_reported,
                                "police_report_filed": claim.police_report_filed,
                                "assigned_adjuster": claim.assigned_adjuster,
                                "prior_claims_12mo": claim.prior_claims_12mo,
                                "fraud_risk_score": claim.fraud_risk_score,
                                "claim_status": claim.claim_status.value,
                                "created_at": claim.created_at,
                            },
                        )

                    for document in documents:
                        cur.execute(
                            """
                            INSERT INTO documents (
                                document_id, claim_id, document_type, description, upload_date,
                                page_count, ocr_status, uploaded_by
                            ) VALUES (
                                %(document_id)s, %(claim_id)s, %(document_type)s, %(description)s,
                                %(upload_date)s, %(page_count)s, %(ocr_status)s, %(uploaded_by)s
                            )
                            ON CONFLICT (document_id) DO UPDATE SET
                                claim_id = EXCLUDED.claim_id,
                                document_type = EXCLUDED.document_type,
                                description = EXCLUDED.description,
                                upload_date = EXCLUDED.upload_date,
                                page_count = EXCLUDED.page_count,
                                ocr_status = EXCLUDED.ocr_status,
                                uploaded_by = EXCLUDED.uploaded_by
                            """,
                            {
                                "document_id": str(document.document_id),
                                "claim_id": str(document.claim_id),
                                "document_type": document.document_type.value,
                                "description": document.description,
                                "upload_date": document.upload_date,
                                "page_count": document.page_count,
                                "ocr_status": document.ocr_status.value,
                                "uploaded_by": document.uploaded_by,
                            },
                        )

                    cur.execute(
                        """
                        INSERT INTO ingestion_runs(
                            file_name, sha256, policies_rows, claims_rows, documents_rows
                        ) VALUES (%s, %s, %s, %s, %s)
                        """,
                        ("claimsense fixture/supplementary set", source_hash, len(policies), len(claims), len(documents)),
                    )
    except (psycopg.Error, OSError, ValueError) as exc:
        raise IngestionError(str(exc)) from exc

    return {"policies": len(policies), "claims": len(claims), "documents": len(documents)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures-dir", type=Path, default=Path("data/fixtures"))
    parser.add_argument("--supplementary-dir", type=Path, default=Path("data/supplementary"))
    parser.add_argument("--dsn", default=os.getenv("DATABASE_URL", database_dsn()))
    args = parser.parse_args()
    try:
        counts = ingest_all(args.dsn, args.fixtures_dir, args.supplementary_dir)
    except Exception as exc:
        print(f"Ingestion failed: {exc}")
        return 1
    print(
        "Ingestion complete:",
        f"{counts['policies']} policies,",
        f"{counts['claims']} claims,",
        f"{counts['documents']} documents",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
