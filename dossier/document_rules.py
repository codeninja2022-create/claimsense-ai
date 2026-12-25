from contracts.records import ClaimRecord, DocumentType


POLICE_REQUIRED_TYPES = {"Theft recovery", "Carjacking", "Hit and run", "Vandalism"}
BASE_DOCS = {
    DocumentType.FNOL_FORM,
    DocumentType.DAMAGE_PHOTOS,
    DocumentType.REPAIR_ESTIMATE,
}


def expected_documents(claim: ClaimRecord) -> tuple[DocumentType, ...]:
    expected = set(BASE_DOCS)
    if claim.police_report_filed or claim.incident_type in POLICE_REQUIRED_TYPES:
        expected.add(DocumentType.POLICE_REPORT)
    if claim.injuries_reported:
        expected.add(DocumentType.MEDICAL_REPORT)
    return tuple(sorted(expected, key=lambda item: item.value))
