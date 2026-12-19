"""Validate the synthetic fixtures against contracts/records.py and profile them.

Usage:  python -m scripts.validate_fixtures [fixtures_dir]
Exit 0 when every row parses and every cross-file check passes; prints a per-claim table of
code-computed facts (the same facts the dossier builder will compute in M3) and the anomaly
catalogue that seeds the eval set.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from contracts.records import ClaimRecord, DocumentRecord, DocumentType, OcrStatus, PolicyRecord

TOTAL_LOSS_THRESHOLD = Decimal("0.750")   # config; client to confirm (see DECISIONS)
BASE_DOCS = {DocumentType.FNOL_FORM, DocumentType.DAMAGE_PHOTOS, DocumentType.REPAIR_ESTIMATE}
POLICE_REQUIRED_TYPES = {"Theft recovery", "Carjacking", "Hit and run", "Vandalism"}
# Incident labels that are first-party physical damage. Used only to say WHICH carried lines are
# candidates; whether a clause actually responds is model judgment over the policy wording.
FIRST_PARTY = "first_party_damage"


def _yn(v: str) -> bool:
    return {"Yes": True, "No": False}[v]


def _money(v: str):
    return None if v in ("N/A", "") else Decimal(v)


def load(dirpath: Path):
    rd = lambda n: list(csv.DictReader(open(dirpath / n, newline="")))
    policies = {}
    for r in rd("claimsense_policies.csv"):
        r.update(collision_coverage=_yn(r["collision_coverage"]), comprehensive_coverage=_yn(r["comprehensive_coverage"]),
                 collision_deductible_usd=_money(r["collision_deductible_usd"]),
                 comprehensive_deductible_usd=_money(r["comprehensive_deductible_usd"]))
        p = PolicyRecord(**r)
        policies[p.policy_id] = p
    claims = {}
    for r in rd("claimsense_claims.csv"):
        r.update(injuries_reported=_yn(r["injuries_reported"]), police_report_filed=_yn(r["police_report_filed"]))
        c = ClaimRecord(**r)
        claims[c.claim_id] = c
    docs = [DocumentRecord(**r) for r in rd("claimsense_documents.csv")]
    return policies, claims, docs


def compute_facts(c: ClaimRecord, p: PolicyRecord, all_claims, docs_for_claim):
    in_force = p.policy_start <= c.incident_date <= p.policy_end
    if c.incident_date > p.policy_end:
        outside = (c.incident_date - p.policy_end).days
    elif c.incident_date < p.policy_start:
        outside = (p.policy_start - c.incident_date).days
    else:
        outside = 0
    stored_disagrees = (p.policy_status.value == "Active") != in_force
    ratio = (c.repair_estimate_usd / p.vehicle_acv_usd).quantize(Decimal("0.0001"), ROUND_HALF_UP)
    window = timedelta(days=365)
    siblings = sorted(
        o.claim_id for o in all_claims.values()
        if o.claim_id != c.claim_id and (o.policy_id == c.policy_id or o.vehicle_vin == c.vehicle_vin)
        and abs((o.incident_date - c.incident_date).days) <= window.days
    )
    prior_computed = sum(
        1 for o in all_claims.values()
        if o.claim_id != c.claim_id and o.policy_id == c.policy_id
        and timedelta(0) < c.incident_date - o.incident_date <= window
    )
    expected = set(BASE_DOCS)
    if c.police_report_filed or c.incident_type in POLICE_REQUIRED_TYPES:
        expected.add(DocumentType.POLICE_REPORT)
    if c.injuries_reported:
        expected.add(DocumentType.MEDICAL_REPORT)
    present = {d.document_type for d in docs_for_claim}
    missing = sorted(t.value for t in expected - present)
    pending = sorted(d.document_id for d in docs_for_claim if d.ocr_status is OcrStatus.PENDING)
    contradictions = []
    if DocumentType.MEDICAL_REPORT in present and not c.injuries_reported:
        contradictions.append("MEDICAL_REPORT on file but injuries_reported=No")
    if c.police_report_filed and DocumentType.POLICE_REPORT not in present:
        contradictions.append("police_report_filed=Yes but no POLICE_REPORT on file")
    if DocumentType.POLICE_REPORT in present and not c.police_report_filed:
        contradictions.append("POLICE_REPORT on file but police_report_filed=No")
    if prior_computed != c.prior_claims_12mo:
        contradictions.append(f"prior_claims_12mo legacy={c.prior_claims_12mo} computed={prior_computed}")
    for o in siblings:
        oc = all_claims[o]
        o_ratio = oc.repair_estimate_usd / oc.vehicle_acv_usd
        if oc.incident_date < c.incident_date and o_ratio >= TOTAL_LOSS_THRESHOLD:
            contradictions.append(
                f"sibling {o} on {oc.incident_date} exceeded total-loss threshold ({o_ratio:.2f}); "
                f"this loss is {(c.incident_date - oc.incident_date).days} days later on the same VIN")
    return dict(
        in_force=in_force, days_outside_term=outside, stored_status_disagrees=stored_disagrees,
        collision=p.collision_coverage, comprehensive=p.comprehensive_coverage, ratio=ratio,
        exceeds_tl=ratio >= TOTAL_LOSS_THRESHOLD, prior_computed=prior_computed, siblings=siblings,
        missing=missing, pending=pending, contradictions=contradictions,
    )


def main(argv):
    d = Path(argv[1]) if len(argv) > 1 else Path("data/fixtures")
    policies, claims, docs = load(d)
    errors = []
    by_claim = defaultdict(list)
    for doc in docs:
        if doc.claim_id not in claims:
            errors.append(f"{doc.document_id}: unknown claim {doc.claim_id}")
        by_claim[doc.claim_id].append(doc)
    if len({x.document_id for x in docs}) != len(docs):
        errors.append("duplicate document_id")
    for c in claims.values():
        p = policies.get(c.policy_id)
        if not p:
            errors.append(f"{c.claim_id}: unknown policy {c.policy_id}")
            continue
        for f in ("vehicle_vin", "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_acv_usd"):
            if getattr(c, f) != getattr(p, f):
                errors.append(f"{c.claim_id}: {f} disagrees with policy")
        for doc in by_claim[c.claim_id]:
            if doc.upload_date < c.incident_date:
                errors.append(f"{doc.document_id}: uploaded before incident")
            if doc.uploaded_by != c.assigned_adjuster:
                errors.append(f"{doc.document_id}: uploaded_by != assigned_adjuster")
        if not by_claim[c.claim_id]:
            errors.append(f"{c.claim_id}: no documents")

    print(f"parsed: {len(policies)} policies, {len(claims)} claims, {len(docs)} documents -> all rows valid\n")
    hdr = "claim_id       in_force out_by stale_status col cmp ratio  TL   prior(c/l) missing / contradictions"
    print(hdr)
    print("-" * len(hdr))
    for c in sorted(claims.values(), key=lambda x: x.claim_id):
        f = compute_facts(c, policies[c.policy_id], claims, by_claim[c.claim_id])
        print(f"{c.claim_id}  {str(f['in_force']):5}    {f['days_outside_term']:>4}   {str(f['stored_status_disagrees']):5}"
              f"        {'Y' if f['collision'] else 'N'}   {'Y' if f['comprehensive'] else 'N'}  {f['ratio']:.2f}  "
              f"{'Y' if f['exceeds_tl'] else '-'}    {f['prior_computed']}/{c.prior_claims_12mo}        "
              f"{','.join(f['missing']) or '-'}")
        for x in f["contradictions"]:
            print(f"{'':16}! {x}")
    if errors:
        print("\nCROSS-FILE ERRORS:")
        for e in errors:
            print("  " + e)
        return 1
    print("\ncross-file checks: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
