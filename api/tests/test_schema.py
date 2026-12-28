from __future__ import annotations

import os

import psycopg
import pytest


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


@pytest.fixture()
def conn():
    connection = psycopg.connect(DATABASE_URL)
    with connection.cursor() as cur:
        cur.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")  # immutable table: tests may reset it
        cur.execute("""
            TRUNCATE TABLE
                documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
            RESTART IDENTITY CASCADE
        """)
        cur.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")
    connection.commit()
    try:
        yield connection
    finally:
        with connection.cursor() as cur:
            cur.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")  # immutable table: tests may reset it
            cur.execute("""
                TRUNCATE TABLE
                    documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
                RESTART IDENTITY CASCADE
            """)
            cur.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")
        connection.commit()
        connection.close()


def table_names(conn):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT tablename FROM pg_tables
            WHERE schemaname = 'public'
        """)
        return {row[0] for row in cur.fetchall()}


def test_all_tables_exist(conn):
    assert {
        "vehicles",
        "policy_forms",
        "policies",
        "users",
        "claims",
        "documents",
        "ingestion_runs",
    } <= table_names(conn)


def test_unknown_policy_is_rejected(conn):
    with conn.transaction(), pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn.cursor() as cur:
            cur.execute("INSERT INTO users (user_id, roles, licensed) VALUES ('david', ARRAY['adjuster'], true)")
            cur.execute("INSERT INTO vehicles (vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd) VALUES ('5XYPGDA50NG024689', 2022, 'Kia', 'Sorento', 32000)")
            cur.execute("""
                INSERT INTO claims (
                    claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make, vehicle_model,
                    vehicle_acv_usd, incident_date, incident_type, incident_description,
                    damage_description, repair_estimate_usd, injuries_reported, police_report_filed,
                    assigned_adjuster, prior_claims_12mo, fraud_risk_score, claim_status, created_at
                ) VALUES (
                    'CLM-2024-2822', 'POL-TXA-99999', '5XYPGDA50NG024689', 2022, 'Kia', 'Sorento',
                    32000, '2024-01-31', 'Pothole damage', 'Pothole', 'Damage', 3100,
                    false, true, 'david', 0, 0.02, 'Approved', '2024-01-31T08:00:00Z'
                )
            """)


def test_negative_repair_estimate_is_rejected(conn):
    with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation):
        with conn.cursor() as cur:
            cur.execute("INSERT INTO users (user_id, roles, licensed) VALUES ('david', ARRAY['adjuster'], true)")
            cur.execute("""
                INSERT INTO policy_forms(form_id, edition, effective_from)
                VALUES ('TXA-PAP-01', 'negative-estimate', '2023-01-01')
            """)
            cur.execute("""
                INSERT INTO vehicles(vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd)
                VALUES ('5XYPGDA50NG024689', 2022, 'Kia', 'Sorento', 32000)
            """)
            cur.execute("""
                INSERT INTO policies (
                    policy_id, vin, form_id, edition, holder_first, holder_last, vehicle_acv_usd,
                    coverage_type, collision_coverage, comprehensive_coverage,
                    collision_deductible_usd, comprehensive_deductible_usd,
                    liability_limit, medpay_limit_usd, policy_status, policy_start, policy_end
                ) VALUES (
                    'POL-TXA-99997', '5XYPGDA50NG024689', 'TXA-PAP-01', 'negative-estimate',
                    'Test', 'Holder', 32000, 'Liability Only', false, false, NULL, NULL,
                    '300000/100000', 5000, 'Active', '2023-01-01', '2025-01-01'
                )
            """)
            cur.execute("""
                INSERT INTO claims (
                    claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make, vehicle_model,
                    vehicle_acv_usd, incident_date, incident_type, incident_description,
                    damage_description, repair_estimate_usd, injuries_reported, police_report_filed,
                    assigned_adjuster, prior_claims_12mo, fraud_risk_score, claim_status, created_at
                ) VALUES (
                    'CLM-2024-0001', 'POL-TXA-99997', '5XYPGDA50NG024689', 2022, 'Kia', 'Sorento',
                    32000, '2024-01-31', 'Pothole damage', 'Pothole', 'Damage', -1,
                    false, true, 'david', 0, 0.02, 'Approved', '2024-01-31T08:00:00Z'
                )
            """)


@pytest.mark.parametrize(
    ("coverage_type", "deductible", "accepted"),
    [
        ("Full Coverage", None, False),
        ("Liability Only", None, True),
    ],
)
def test_deductible_rules(conn, coverage_type, deductible, accepted):
    with conn.transaction():
        with conn.cursor() as cur:
            edition = "full-deductible" if coverage_type == "Full Coverage" else "liability-deductible"
            vin = "1HGBH41JXMN109186" if coverage_type == "Full Coverage" else "1HGBH41JXMN109187"
            cur.execute("""
                INSERT INTO policy_forms(form_id, edition, effective_from)
                VALUES ('TXA-PAP-01', %s, '2023-01-01')
            """, (edition,))
            cur.execute("""
                INSERT INTO vehicles(vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd)
                VALUES (%s, 2022, 'Honda', 'Test', 32000)
            """, (vin,))
            sql = """
                INSERT INTO policies (
                    policy_id, vin, form_id, edition, holder_first, holder_last, vehicle_acv_usd,
                    coverage_type, collision_coverage, comprehensive_coverage,
                    collision_deductible_usd, comprehensive_deductible_usd,
                    liability_limit, medpay_limit_usd, policy_status, policy_start, policy_end
                ) VALUES (
                    %s, %s, 'TXA-PAP-01', %s, 'Test', 'Holder', 32000,
                    %s, %s, %s, %s, %s, '300000/100000', 5000, 'Active', '2023-01-01', '2024-01-01'
                )
            """
            physical = coverage_type == "Full Coverage"
            args = (
                "POL-TXA-99996" if accepted else "POL-TXA-99995",
                vin,
                edition,
                coverage_type,
                physical,
                physical,
                deductible,
                deductible,
            )
            if accepted:
                cur.execute(sql, args)
            else:
                with pytest.raises(psycopg.errors.CheckViolation):
                    cur.execute(sql, args)


def test_policy_end_must_follow_start(conn):
    with conn.transaction(), pytest.raises(psycopg.errors.CheckViolation):
        with conn.cursor() as cur:
            cur.execute("INSERT INTO policy_forms(form_id, edition, effective_from) VALUES ('TXA-PAP-01', 'bad-date', '2023-01-01')")
            cur.execute("INSERT INTO vehicles(vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd) VALUES ('1HGBH41JXMN109188', 2022, 'Honda', 'Test', 32000)")
            cur.execute("""
                INSERT INTO policies (
                    policy_id, vin, form_id, edition, holder_first, holder_last, vehicle_acv_usd,
                    coverage_type, collision_coverage, comprehensive_coverage,
                    collision_deductible_usd, comprehensive_deductible_usd,
                    liability_limit, medpay_limit_usd, policy_status, policy_start, policy_end
                ) VALUES (
                    'POL-TXA-99998', '1HGBH41JXMN109188', 'TXA-PAP-01', 'bad-date', 'Test', 'Holder', 32000,
                    'Liability Only', false, false, NULL, NULL, '300000/100000', 5000,
                    'Active', '2024-01-01', '2024-01-01'
                )
            """)
