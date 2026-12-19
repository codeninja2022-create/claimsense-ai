"""Document store (DMS) contract.

Operations
  READ   list_documents          GET  /dms/claims/{claim_id}/documents
  READ   get_document_text       GET  /dms/claims/{claim_id}/documents/{document_id}/text
  WRITE  request_documents       POST /dms/claims/{claim_id}/document-requests     Idempotency-Key required

Scoping: document_id is always addressed under its claim_id. A document_id that does not
belong to the path claim_id returns 403 REFUSED (same body as not-found).

Untrusted content: document text is returned inside DocumentTextResponse.text_is_untrusted=True.
The dossier builder wraps it in delimiters and the agents' instructions treat it as quoted data.
Text containing instruction-like content is not stripped (the reader may need to flag it as a
fraud/tampering signal), but it can never change tools, scope or outcome rules, which live in code.

Idempotency rules for request_documents (in addition to W1-W7 in claims_system.py)
  D1  Natural key: (claim_id, document_type, state=open). At most ONE open request per
      document type per claim. A second request for an already-open type returns the existing
      request with status="unchanged", even under a new Idempotency-Key.
  D2  Clients should derive the key as f"docreq-{claim_id}-{run_id}".
  D3  A request is only accepted for types in ComputedFacts.documents_missing (code-computed);
      anything else -> 409 STATE_CONFLICT. The model can't invent document requests.
  D4  Requests are created in "draft" state; an adjuster must release them to the claimant.
      ClaimSense never contacts a claimant directly.
"""
from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import Field

from .common import ClaimId, DocumentId, IdempotencyKey, Strict, WriteReceipt
from .records import DocumentRecord, DocumentText, DocumentType, OcrStatus


class ListDocumentsRequest(Strict):
    claim_id: ClaimId


class ListDocumentsResponse(Strict):
    claim_id: ClaimId
    documents: tuple[DocumentRecord, ...]


class GetDocumentTextRequest(Strict):
    claim_id: ClaimId
    document_id: DocumentId


class GetDocumentTextResponse(Strict):
    document_id: DocumentId
    ocr_status: OcrStatus
    text: DocumentText | None             # None unless ocr_status == Completed
    text_is_untrusted: Literal[True] = True


class RequestDocumentsRequest(Strict):
    idempotency_key: IdempotencyKey
    claim_id: ClaimId
    run_id: UUID
    document_types: tuple[DocumentType, ...] = Field(min_length=1, max_length=7)
    due_by: date


class DocumentRequestItem(Strict):
    request_id: UUID
    document_type: DocumentType
    state: Literal["draft", "released", "fulfilled", "cancelled"]
    status: Literal["created", "unchanged"]


class RequestDocumentsResponse(Strict):
    receipt: WriteReceipt
    items: tuple[DocumentRequestItem, ...]
