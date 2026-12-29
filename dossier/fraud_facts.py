"""Fraud facts that code can check (D-020): dates, VINs, names and claim counts are compared in Python, never by a model.

Each returns a plain sentence that goes into `structured_contradictions`; the outcome floor turns any of them into a FLAG.
Document text is untrusted: it is only parsed for a date, a VIN or a name, and only those parsed values reach the sentence.
Narrative contradictions (a story that does not fit the damage) stay model judgment and are not computed here.
"""
from __future__ import annotations

import re
from datetime import date

from contracts.records import DocumentType

CODE_FRAUD_PREFIXES = (
    "ESTIMATE_DATE_BEFORE_INCIDENT", "VIN_MISMATCH", "PHOTO_DATE_BEFORE_INCIDENT",
    "CLAIMANT_NAME_MISMATCH", "REPEAT_CLAIMS_12MO",
)
REPEAT_CLAIMS_THRESHOLD = 2          # two earlier claims on the policy in 12 months = this is the third

DATE = r"(\d{4}-\d{2}-\d{2})"
ESTIMATE_DATE = re.compile(rf"estimate\s+(?:is\s+)?dated\s+{DATE}", re.I)
PHOTO_DATE = re.compile(rf"(?:captured|taken)\s+on\s+{DATE}", re.I)
VIN = re.compile(r"(?:vehicle identification number|\bVIN\b)[^:\n]{0,40}:\s*([A-Za-z0-9]{17})\b", re.I)
PREPARED_FOR = re.compile(r"(?:estimate\s+)?prepared\s+for\s+([A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,3})")


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _name_matches(found: str, first: str, last: str) -> bool:
    tokens = [t.strip(".").lower() for t in found.split()]
    first, last = first.lower(), last.lower()
    return last in tokens and (first in tokens or first[0] in tokens)


def document_fraud_facts(claim, policy, documents, document_texts) -> tuple[str, ...]:
    kinds = {str(d.document_id): d.document_type for d in documents}
    out: list[str] = []
    for item in document_texts:
        if item.text is None:
            continue
        doc_id, kind = str(item.document_id), kinds.get(str(item.document_id))
        text = "\n".join(item.text.pages)
        if kind is DocumentType.REPAIR_ESTIMATE:
            for match in ESTIMATE_DATE.finditer(text):
                day = _day(match.group(1))
                if day and day < claim.incident_date:
                    out.append(f"ESTIMATE_DATE_BEFORE_INCIDENT: estimate {doc_id} is dated {day}, before the incident date {claim.incident_date}")
        if kind is DocumentType.DAMAGE_PHOTOS:
            for match in PHOTO_DATE.finditer(text):
                day = _day(match.group(1))
                if day and day < claim.incident_date:
                    out.append(f"PHOTO_DATE_BEFORE_INCIDENT: photos {doc_id} were captured on {day}, before the incident date {claim.incident_date}")
        for match in VIN.finditer(text):
            if match.group(1).upper() not in (str(policy.vehicle_vin).upper(), str(claim.vehicle_vin).upper()):
                out.append(f"VIN_MISMATCH: {doc_id} shows VIN {match.group(1).upper()}, the policy VIN is {policy.vehicle_vin}")
        if kind is DocumentType.REPAIR_ESTIMATE:
            for match in PREPARED_FOR.finditer(text):
                if not _name_matches(match.group(1), policy.holder_first, policy.holder_last):
                    out.append(f"CLAIMANT_NAME_MISMATCH: estimate {doc_id} is prepared for '{match.group(1)[:40].rstrip(".")}', "
                               f"the policyholder is {policy.holder_first} {policy.holder_last}")
    return tuple(dict.fromkeys(out))


def repeat_claims_fact(prior_computed: int) -> tuple[str, ...]:
    if prior_computed >= REPEAT_CLAIMS_THRESHOLD:
        return (f"REPEAT_CLAIMS_12MO: {prior_computed} earlier claims on this policy in the 12 months before this loss",)
    return ()


def code_fraud_facts(structured_contradictions) -> tuple[str, ...]:
    return tuple(c for c in structured_contradictions if c.startswith(CODE_FRAUD_PREFIXES))
