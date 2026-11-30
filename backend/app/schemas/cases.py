import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Request bodies reject unknown fields and cap every text, so one request cannot carry a huge payload.
# The case service applies the real limits (for example 5,000 characters for a note) after trimming.
MAX_TEXT = 10_000


class OpenCaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The ids of the companies in the loop, as shown by a finding. The server finds the loop itself.
    company_ids: list[uuid.UUID] = Field(min_length=2, max_length=8)


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(max_length=MAX_TEXT)


class EvidenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=50)
    description: str = Field(max_length=MAX_TEXT)
    reference: str | None = Field(default=None, max_length=1000)
    transaction_id: uuid.UUID | None = None
    received_on: date | None = None


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(max_length=20)
    reason: str | None = Field(default=None, max_length=MAX_TEXT)


class CaseOut(BaseModel):
    id: str
    case_number: int
    title: str
    status: Literal["open", "in_review", "closed"]
    priority: Literal["low", "medium", "high"]
    loop_key: str | None
    closure_reason: str | None
    created_by: str
    is_synthetic: bool
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class CaseListItemOut(CaseOut):
    note_count: int
    evidence_count: int


class CaseListOut(BaseModel):
    cases: list[CaseListItemOut]
    total: int
    limit: int
    offset: int


class OpenCaseOut(BaseModel):
    case: CaseOut
    created: bool  # false when an active case for this loop already existed


class CaseCompanyOut(BaseModel):
    position: int
    id: str
    name: str
    is_synthetic: bool


class CaseTransactionOut(BaseModel):
    position: int
    id: str
    seller_id: str
    buyer_id: str
    invoice_reference: str | None
    amount: Decimal  # an exact decimal string such as "4800000.00"
    currency: str
    occurred_on: date
    evidence_level: str


class NoteOut(BaseModel):
    id: str
    case_id: str
    body: str
    created_by: str
    created_at: datetime


class EvidenceOut(BaseModel):
    id: str
    case_id: str
    transaction_id: str | None
    kind: str
    description: str
    reference: str | None
    received_on: date | None
    created_by: str
    created_at: datetime


class HistoryItemOut(BaseModel):
    id: str
    occurred_at: datetime
    actor: str
    action: str
    details: dict


class CaseDetailOut(BaseModel):
    case: CaseOut
    finding: dict  # the finding as it was when the case was opened
    companies: list[CaseCompanyOut]
    transactions: list[CaseTransactionOut]
    notes: list[NoteOut]
    evidence: list[EvidenceOut]
    history: list[HistoryItemOut]
