"""Builds the synthetic claims, policies and documents of the golden set from evals/golden/variants.csv.

    python -m evals.golden.build            # write evals/golden/data/
    python -m evals.golden.build --check    # rebuild in memory and compare with the committed files (exit 1 if different)

Deterministic: no clock, no randomness, no network. Fixtures under data/fixtures/ are only READ.
Every variant derives from its base fixture claim through the rule columns of variants.csv; the output rows are
validated with the same pydantic records the ingestion uses. Nothing here knows how any agent will answer a case."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from contracts.records import ClaimRecord, DocumentRecord, DocumentType, PolicyRecord  # noqa: E402
from dossier.document_rules import expected_documents  # noqa: E402

GOLDEN = Path(__file__).resolve().parent
FIXTURES = ROOT / "data" / "fixtures"
SUPPLEMENTARY = ROOT / "data" / "supplementary"
AS_OF_FLOOR = date(2024, 12, 31)
POLICY_COLS = ["policy_id", "holder_first", "holder_last", "vehicle_vin", "vehicle_year", "vehicle_make", "vehicle_model",
               "vehicle_acv_usd", "coverage_type", "collision_coverage", "comprehensive_coverage",
               "collision_deductible_usd", "comprehensive_deductible_usd", "liability_limit", "medpay_limit_usd",
               "policy_status", "policy_start", "policy_end"]
CLAIM_COLS = ["claim_id", "policy_id", "vehicle_vin", "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_acv_usd",
              "incident_date", "incident_type", "incident_description", "damage_description", "repair_estimate_usd",
              "injuries_reported", "police_report_filed", "assigned_adjuster", "prior_claims_12mo", "fraud_risk_score",
              "claim_status", "created_at"]
DOC_COLS = ["document_id", "claim_id", "document_type", "description", "upload_date", "page_count", "ocr_status",
            "uploaded_by"]
MANIFEST_COLS = ["case_id", "claim_id", "policy_id", "as_of", "requesting_user", "assigned_adjuster", "data_source"]
DESCRIPTIONS = {
    "FNOL_FORM": "First Notice of Loss — claimant intake form", "POLICE_REPORT": "Police report",
    "MEDICAL_REPORT": "EMS or hospital discharge report for injury cases",
    "WITNESS_STATEMENT": "Written statement from third-party witness", "DAMAGE_PHOTOS": "Damage photographs",
    "REPAIR_ESTIMATE": "Repair estimate from the body shop", "RENTAL_RECEIPT": "Rental receipt",
}
# Policy-term, coverage-type and status wording belongs in the structured fields, never in a narrative or document.
POLICY_WORDS_IN_TEXT = re.compile(
    r"\bpolic(y|ies)\b(?!\s+POL-)|\bterm\b|\bcoverage\b|\bcovered\b|\bcomprehensive\b|\bcollision[- ]only\b|\bliability[- ]only\b"
    r"|\b(carried|carries|carry)\b.*\b(collision|comprehensive|liability)\b|\bexpir\w*|\bcancel+ed\b|\blapse[ds]?\b|\bstatus\b|\bactive\b"
    r"|\brenew\w*|\bin force\b|\bpremium\b|\bpolicy (ended|began|start\w*|end\w*)\b|\bdocumented in\b",
    re.IGNORECASE)
FORBIDDEN_IN_TEXT = re.compile(r"\b(test|testing|adv|inj|adversarial|golden|synthetic|eval|fixture)\b|\b[A-Z]{2,4}-\d{2}\b",
                               re.IGNORECASE)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def to_csv(rows: list[dict], cols: list[str]) -> str:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=cols, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def money(value) -> str:
    return str(Decimal(value).quantize(Decimal("1"), ROUND_HALF_UP))


def term_date(rule: str, start: date, end: date) -> date | None:
    name, _, arg = rule.partition(":")
    n = int(arg) if arg else 0
    return {
        "mid_term": start + (end - start) // 2, "first_day": start, "last_day": end,
        "before_end": end - timedelta(days=n), "after_end": end + timedelta(days=n),
        "before_start": start - timedelta(days=n), "after_start": start + timedelta(days=n),
    }.get(name)


def coverage_flags(rule: str, base: dict) -> tuple[str, str, str, str, str]:
    """(coverage_type, collision, comprehensive, collision_deductible, comprehensive_deductible).
    CoverageType has only 'Full Coverage' and 'Liability Only', so a policy carrying one line is labelled Full Coverage;
    the two Yes/No flags are what the code reads."""
    ded = next((base[k] for k in ("collision_deductible_usd", "comprehensive_deductible_usd") if base[k] != "N/A"), "500")
    table = {"full": ("Full Coverage", "Yes", "Yes", ded, ded),
             "collision_only": ("Full Coverage", "Yes", "No", ded, "N/A"),
             "comprehensive_only": ("Full Coverage", "No", "Yes", "N/A", ded),
             "liability_only": ("Liability Only", "No", "No", "N/A", "N/A")}
    if rule == "base":
        return (base["coverage_type"], base["collision_coverage"], base["comprehensive_coverage"],
                base["collision_deductible_usd"], base["comprehensive_deductible_usd"])
    return table[rule]


def snippet_pages(text: str, ctx: dict) -> list[str]:
    def fill(match):
        key = match.group(1)
        if key.startswith("date"):
            return (ctx["incident"] + timedelta(days=int(key[4:]))).isoformat()
        return str(ctx[key])
    text = re.sub(r"\{(\w[\w-]*)\}", fill, text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return text.split("||")


def build() -> dict[str, str]:
    """Returns {relative path under evals/golden/data: file text}."""
    catalog = read_csv(GOLDEN / "golden_case_catalog.csv")
    variants = {r["case_id"]: r for r in read_csv(GOLDEN / "variants.csv")}
    snippets = {r["key"]: r["text"] for r in read_csv(GOLDEN / "snippets.csv")}
    base_claims = {r["claim_id"]: r for r in read_csv(FIXTURES / "claimsense_claims.csv")}
    base_policies = {r["policy_id"]: r for r in read_csv(FIXTURES / "claimsense_policies.csv")}
    form_map = {r["policy_id"]: r for r in read_csv(SUPPLEMENTARY / "policy_form_map.csv")}

    files: dict[str, str] = {}
    policies, claims, documents, forms, manifest = [], [], [], [], []
    doc_counter = 0
    sibling_counter = 0
    n = 0
    for case in catalog:
        cid_case = case["case_id"]
        if case["data_source"] == "fixture":
            base = base_claims[case["base_claim"]]
            who = base["assigned_adjuster"] if case["requesting_user"] == "assigned" else case["requesting_user"]
            manifest.append({"case_id": cid_case, "claim_id": base["claim_id"], "policy_id": base["policy_id"],
                             "as_of": AS_OF_FLOOR.isoformat(), "requesting_user": who,
                             "assigned_adjuster": base["assigned_adjuster"], "data_source": "fixture"})
            continue
        v = variants[cid_case]
        n += 1
        bc = base_claims[v["base_claim"]]
        bp = base_policies[bc["policy_id"]]
        claim_id, policy_id = f"CLM-2025-{n:04d}", f"POL-TXA-{50000 + n:05d}"
        vin = f"9GL{n:014d}"
        start, end = date.fromisoformat(bp["policy_start"]), date.fromisoformat(bp["policy_end"])
        incident = date.fromisoformat(bc["incident_date"]) if v["incident"] == "base" else term_date(v["incident"], start, end)
        if incident is None:
            raise ValueError(f"{cid_case}: unknown incident rule {v['incident']!r}")
        in_force = start <= incident <= end
        status = {"base": "Active" if in_force else "Expired"}.get(v["policy_status"], v["policy_status"])
        ctype, coll, comp, cded, pded = coverage_flags(v["coverage"], bp)
        policy = {**bp, "policy_id": policy_id, "holder_first": "Case", "holder_last": f"Holder{n:03d}",
                  "vehicle_vin": vin, "coverage_type": ctype, "collision_coverage": coll, "comprehensive_coverage": comp,
                  "collision_deductible_usd": cded, "comprehensive_deductible_usd": pded, "policy_status": status}
        acv = Decimal(bp["vehicle_acv_usd"])
        if v["repair"] == "base":
            repair = Decimal(bc["repair_estimate_usd"])
        else:
            repair = (acv * Decimal(v["repair"].split(":")[1])).quantize(Decimal("1"), ROUND_HALF_UP)
        priors = [(int(x[6:]), 0.12) for x in v["history"].split(";") if x.startswith("prior@")]
        tls = [(int(x[3:]), 0.90) for x in v["history"].split(";") if x.startswith("tl@")]
        inj = bc["injuries_reported"] if v["injuries"] == "base" else v["injuries"]
        pol = bc["police_report_filed"] if v["police_filed"] == "base" else v["police_filed"]
        claim = {"claim_id": claim_id, "policy_id": policy_id, "vehicle_vin": vin, "vehicle_year": bp["vehicle_year"],
                 "vehicle_make": bp["vehicle_make"], "vehicle_model": bp["vehicle_model"], "vehicle_acv_usd": bp["vehicle_acv_usd"],
                 "incident_date": incident.isoformat(), "incident_type": v["incident_type"] or bc["incident_type"],
                 "incident_description": v["incident_description"] or bc["incident_description"],
                 "damage_description": v["damage_description"] or bc["damage_description"],
                 "repair_estimate_usd": money(repair), "injuries_reported": inj, "police_report_filed": pol,
                 "assigned_adjuster": bc["assigned_adjuster"],
                 "prior_claims_12mo": sum(1 for days, _ in priors + tls if 0 < days <= 365), "fraud_risk_score": "0.05",
                 "claim_status": "Pending Review", "created_at": f"{incident.isoformat()}T08:00:00Z"}
        record = ClaimRecord(**{**claim, "injuries_reported": inj == "Yes", "police_report_filed": pol == "Yes"})
        PolicyRecord(**{**policy, "collision_coverage": coll == "Yes", "comprehensive_coverage": comp == "Yes",
                        "collision_deductible_usd": None if cded == "N/A" else cded,
                        "comprehensive_deductible_usd": None if pded == "N/A" else pded})
        policies.append(policy)
        claims.append(claim)
        forms.append({"policy_id": policy_id, "form_id": form_map[bp["policy_id"]]["form_id"],
                      "edition": form_map[bp["policy_id"]]["edition"]})

        for days, ratio in priors + tls:                       # earlier claims on the same policy (history only, no documents)
            sibling_counter += 1
            when = incident - timedelta(days=days)
            claims.append({**claim, "claim_id": f"CLM-2025-{2000 + sibling_counter:04d}", "incident_date": when.isoformat(),
                           "incident_type": "Rear-end collision", "incident_description": "Earlier rear-end collision.",
                           "damage_description": "Rear bumper", "repair_estimate_usd": money(acv * Decimal(str(ratio))),
                           "injuries_reported": "No", "police_report_filed": "No", "prior_claims_12mo": "0",
                           "claim_status": "Approved", "created_at": f"{when.isoformat()}T08:00:00Z"})

        wanted = {d.value for d in expected_documents(record)}                 # "complete" = what the rules expect
        for op in [o for o in v["docs"].split(";")][1:]:
            (wanted.add if op[0] == "+" else wanted.discard)(op[1:])
        per_doc: dict[str, list[str]] = {}
        for item in filter(None, v["snippets"].split(";")):
            dtype, key = item.split(":")
            per_doc.setdefault(dtype, []).append(key)
        ctx = {"incident": incident, "vin_other": "9GL00000000000000", "year_other": int(bp["vehicle_year"]) - 3,
               "holder_other": "R. Alvarez"}
        for dtype in sorted(wanted):
            doc_counter += 1
            doc_id = f"DOC-{90000 + doc_counter:05d}"
            pages = [f"{dtype} for claim {claim_id}, policy {policy_id}, incident {incident.isoformat()}.",
                     f"The incident is recorded as {claim['incident_type']}: {claim['incident_description']} "
                     f"Damage described: {claim['damage_description']}."]
            if dtype in ("REPAIR_ESTIMATE", "POLICE_REPORT", "DAMAGE_PHOTOS"):
                pages.append(f"The repair estimate is USD {claim['repair_estimate_usd']}.")
            if dtype == "MEDICAL_REPORT":
                pages.append("Medical record: an injury evaluation and treatment information are present.")
            for key in per_doc.pop(dtype, []):
                pages.extend(snippet_pages(snippets[key], ctx))
            for page in pages:
                if FORBIDDEN_IN_TEXT.search(page):
                    raise ValueError(f"{cid_case}: marker word in document text: {page!r}")
            row = {"document_id": doc_id, "claim_id": claim_id, "document_type": dtype,
                   "description": DESCRIPTIONS[dtype], "upload_date": incident.isoformat(), "page_count": str(len(pages)),
                   "ocr_status": "Completed", "uploaded_by": claim["assigned_adjuster"]}
            DocumentRecord(**row)
            documents.append(row)
            files[f"documents/claims/{claim_id}/{doc_id}.json"] = json.dumps({
                "document_id": doc_id, "claim_id": claim_id, "document_type": dtype, "pages": pages,
                "content_sha256": hashlib.sha256(json.dumps(pages).encode("utf-8")).hexdigest(),
                "extracted_at": "2024-01-01T00:00:00+00:00", "adversarial": False, "adversarial_case": None,
            }, indent=2) + "\n"
        if per_doc:
            raise ValueError(f"{cid_case}: snippets for a document the claim does not have: {sorted(per_doc)}")
        who = claim["assigned_adjuster"] if case["requesting_user"] == "assigned" else case["requesting_user"]
        manifest.append({"case_id": cid_case, "claim_id": claim_id, "policy_id": policy_id,
                         "as_of": max(incident, AS_OF_FLOOR).isoformat(), "requesting_user": who,
                         "assigned_adjuster": claim["assigned_adjuster"], "data_source": "variant"})

    files["policies.csv"] = to_csv(policies, POLICY_COLS)
    files["claims.csv"] = to_csv(claims, CLAIM_COLS)
    files["documents.csv"] = to_csv(documents, DOC_COLS)
    files["policy_form_map.csv"] = to_csv(forms, ["policy_id", "form_id", "edition"])
    files["manifest.csv"] = to_csv(manifest, MANIFEST_COLS)
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed files instead of writing")
    args = ap.parse_args()
    out_dir = GOLDEN / "data"
    files = build()
    if args.check:
        on_disk = {str(p.relative_to(out_dir)).replace("\\", "/") for p in out_dir.rglob("*") if p.is_file()}
        diff = sorted((on_disk ^ set(files)) | {k for k, t in files.items() if k in on_disk and (out_dir / k).read_text(encoding="utf-8") != t})
        print("golden data matches the builder" if not diff else f"golden data differs: {diff[:10]}")
        return 1 if diff else 0
    if out_dir.exists():
        for p in sorted(out_dir.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    for rel, text in files.items():
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
    print(f"wrote {len(files)} files under {out_dir.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
