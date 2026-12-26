from __future__ import annotations

from contracts.claims_system import GetClaimHistoryResponse
from contracts.document_store import GetDocumentTextResponse, ListDocumentsResponse
from contracts.policy_system import GetPolicyForClaimResponse
from contracts.records import ClaimRecord
from dossier.data_source import ClaimDataSource
from mcp_server.client import McpClient


class McpDataSource(ClaimDataSource):
    """Every read goes through the governed MCP server, on behalf of one user."""

    def __init__(self, client: McpClient):
        self.client = client

    def get_claim(self, claim_id: str) -> ClaimRecord:
        return ClaimRecord.model_validate(self.client.call("get_claim", claim_id=claim_id))

    def get_claim_history(self, claim_id: str) -> GetClaimHistoryResponse:
        return GetClaimHistoryResponse.model_validate(self.client.call("get_claim_history", claim_id=claim_id))

    def get_policy_for_claim(self, claim_id: str) -> GetPolicyForClaimResponse:
        return GetPolicyForClaimResponse.model_validate(self.client.call("get_policy_for_claim", claim_id=claim_id))

    def list_documents(self, claim_id: str) -> ListDocumentsResponse:
        return ListDocumentsResponse.model_validate(self.client.call("list_documents", claim_id=claim_id))

    def get_document_text(self, claim_id: str, document_id: str) -> GetDocumentTextResponse:
        return GetDocumentTextResponse.model_validate(
            self.client.call("get_document_text", claim_id=claim_id, document_id=document_id))
