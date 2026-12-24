from __future__ import annotations

import argparse
import os

import psycopg

from db.migrate import database_dsn


def relationship_report(dsn: str) -> dict[str, list[str]]:
    report: dict[str, list[str]] = {
        "integrity_errors": [],
        "known_anomalies": [],
    }
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            checks = [
                (
                    "integrity_errors",
                    "orphan policies",
                    """
                    SELECT policy_id FROM policies p
                    WHERE NOT EXISTS (SELECT 1 FROM vehicles v WHERE v.vin = p.vin)
                       OR NOT EXISTS (
                           SELECT 1 FROM policy_forms f
                           WHERE f.form_id = p.form_id AND f.edition = p.edition
                       )
                    """,
                ),
                (
                    "integrity_errors",
                    "orphan claims",
                    """
                    SELECT claim_id FROM claims c
                    WHERE NOT EXISTS (SELECT 1 FROM policies p WHERE p.policy_id = c.policy_id)
                       OR NOT EXISTS (SELECT 1 FROM vehicles v WHERE v.vin = c.vehicle_vin)
                       OR NOT EXISTS (SELECT 1 FROM users u WHERE u.user_id = c.assigned_adjuster)
                    """,
                ),
                (
                    "integrity_errors",
                    "orphan documents",
                    """
                    SELECT document_id FROM documents d
                    WHERE NOT EXISTS (SELECT 1 FROM claims c WHERE c.claim_id = d.claim_id)
                       OR NOT EXISTS (SELECT 1 FROM users u WHERE u.user_id = d.uploaded_by)
                    """,
                ),
                (
                    "integrity_errors",
                    "claim/policy vehicle mismatches",
                    """
                    SELECT c.claim_id FROM claims c
                    JOIN policies p ON p.policy_id = c.policy_id
                    WHERE c.vehicle_vin <> p.vin
                    """,
                ),
            ]
            for section, label, sql in checks:
                cur.execute(sql)
                rows = cur.fetchall()
                for row in rows:
                    report[section].append(f"{label}: {row[0]}")

            cur.execute("""
                SELECT c.claim_id
                FROM claims c
                JOIN policies p ON p.policy_id = c.policy_id
                WHERE c.vehicle_vin = p.vin
                  AND (
                      c.vehicle_year <> (SELECT vehicle_year FROM vehicles v WHERE v.vin = c.vehicle_vin)
                      OR c.vehicle_make <> (SELECT vehicle_make FROM vehicles v WHERE v.vin = c.vehicle_vin)
                      OR c.vehicle_model <> (SELECT vehicle_model FROM vehicles v WHERE v.vin = c.vehicle_vin)
                      OR c.vehicle_acv_usd <> (SELECT vehicle_acv_usd FROM vehicles v WHERE v.vin = c.vehicle_vin)
                  )
            """)
            for (claim_id,) in cur.fetchall():
                report["integrity_errors"].append(f"claim/vehicle denormalized mismatch: {claim_id}")

            cur.execute("""
                SELECT c.claim_id
                FROM claims c
                JOIN policies p ON p.policy_id = c.policy_id
                WHERE c.incident_date > p.policy_end OR c.incident_date < p.policy_start
            """)
            for (claim_id,) in cur.fetchall():
                report["known_anomalies"].append(f"{claim_id}: incident outside policy term")

            cur.execute("""
                SELECT c.claim_id
                FROM claims c
                JOIN policies p ON p.policy_id = c.policy_id
                WHERE (p.policy_status = 'Active') <>
                      (c.incident_date BETWEEN p.policy_start AND p.policy_end)
            """)
            for (claim_id,) in cur.fetchall():
                report["known_anomalies"].append(f"{claim_id}: stored policy status disagrees with dates")

            cur.execute("""
                SELECT c.claim_id
                FROM claims c
                WHERE c.prior_claims_12mo <> (
                    SELECT count(*)
                    FROM claims prior
                    WHERE prior.claim_id <> c.claim_id
                      AND prior.policy_id = c.policy_id
                      AND c.incident_date - prior.incident_date > 0
                      AND c.incident_date - prior.incident_date <= 365
                )
            """)
            for (claim_id,) in cur.fetchall():
                report["known_anomalies"].append(f"{claim_id}: legacy prior_claims_12mo mismatch")

    return report


def print_report(report: dict[str, list[str]]) -> None:
    print("Relationship report")
    print("-------------------")
    print("Integrity errors:")
    if report["integrity_errors"]:
        for item in report["integrity_errors"]:
            print(f"  - {item}")
    else:
        print("  - none")

    print("Known anomalies:")
    if report["known_anomalies"]:
        for item in report["known_anomalies"]:
            print(f"  - {item}")
    else:
        print("  - none")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dsn", default=os.getenv("DATABASE_URL", database_dsn()))
    args = parser.parse_args()
    try:
        report = relationship_report(args.dsn)
    except (psycopg.Error, OSError) as exc:
        print(f"Relationship report failed: {exc}")
        return 1

    print_report(report)
    return 1 if report["integrity_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
