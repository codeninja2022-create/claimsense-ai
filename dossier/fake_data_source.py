from __future__ import annotations

from contracts.claims_system import GetClaimHistoryResponse
from contracts.document_store import GetDocumentTextResponse, ListDocumentsResponse
from contracts.policy_system import GetPolicyForClaimResponse
from contracts.records import ClaimRecord, DocumentRecord, PolicyRecord
from dossier.data_source import ClaimDataSource


class FakeClaimDataSource(ClaimDataSource):
    def __init__(
        self,
        claims: dict[str, ClaimRecord],
        histories: dict[str, GetClaimHistoryResponse],
        policies: dict[str, PolicyRecord],
        documents: dict[str, tuple[DocumentRecord, ...]],
        document_text: dict[tuple[str, str], GetDocumentTextResponse] | None = None,
    ):
        self.claims = claims
        self.histories = histories
        self.policies = policies
        self.documents = documents
        self.document_text = document_text or {}

    def get_claim(self, claim_id: str) -> ClaimRecord:
        try:
            return self.claims[claim_id]
        except KeyError as exc:
            raise LookupError(claim_id) from exc

    def get_claim_history(self, claim_id: str) -> GetClaimHistoryResponse:
        try:
            return self.histories[claim_id]
        except KeyError as exc:
            raise LookupError(claim_id) from exc

    def get_policy_for_claim(self, claim_id: str) -> GetPolicyForClaimResponse:
        try:
            return GetPolicyForClaimResponse(policy=self.policies[claim_id], policy_form="TXA-PAP-01")
        except KeyError as exc:
            raise LookupError(claim_id) from exc

    def list_documents(self, claim_id: str) -> ListDocumentsResponse:
        try:
            records = self.documents[claim_id]
        except KeyError as exc:
            raise LookupError(claim_id) from exc
        return ListDocumentsResponse(claim_id=claim_id, documents=records)

    def get_document_text(self, claim_id: str, document_id: str) -> GetDocumentTextResponse:
        try:
            return self.document_text[(claim_id, document_id)]
        except KeyError as exc:
            records = self.documents.get(claim_id, ())
            record = next((item for item in records if item.document_id == document_id), None)
            if record is None:
                raise LookupError((claim_id, document_id)) from exc
            return GetDocumentTextResponse(document_id=document_id, ocr_status=record.ocr_status, text=None)
