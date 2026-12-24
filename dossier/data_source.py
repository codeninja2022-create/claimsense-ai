from __future__ import annotations

from abc import ABC, abstractmethod

from contracts.claims_system import GetClaimHistoryResponse
from contracts.document_store import GetDocumentTextResponse, ListDocumentsResponse
from contracts.policy_system import GetPolicyForClaimResponse
from contracts.records import ClaimRecord


class ClaimDataSource(ABC):
    @abstractmethod
    def get_claim(self, claim_id: str) -> ClaimRecord:
        raise NotImplementedError

    @abstractmethod
    def get_claim_history(self, claim_id: str) -> GetClaimHistoryResponse:
        raise NotImplementedError

    @abstractmethod
    def get_policy_for_claim(self, claim_id: str) -> GetPolicyForClaimResponse:
        raise NotImplementedError

    @abstractmethod
    def list_documents(self, claim_id: str) -> ListDocumentsResponse:
        raise NotImplementedError

    @abstractmethod
    def get_document_text(self, claim_id: str, document_id: str) -> GetDocumentTextResponse:
        raise NotImplementedError
