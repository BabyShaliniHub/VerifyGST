from typing import Literal

from pydantic import BaseModel


class EvidenceRecordOut(BaseModel):
    id: str  # readable and stable while the case data is unchanged, for example CASE-0001:fact:2
    case_id: str
    case_reference: str
    case_title: str
    case_status: Literal["open", "in_review", "closed"]
    is_synthetic: bool
    case_has_gap: bool
    category: Literal["fact", "finding", "uncertain", "note", "evidence"]
    subject: str
    check: str
    result: str
    explanation: str
    limitations: str
    source: str
    source_available: bool
    recorded_at: str  # UTC, already formatted, empty when the record has no time of its own
    recorded_by: str  # empty for records that no person created


class EvidenceListOut(BaseModel):
    records: list[EvidenceRecordOut]
    cases_included: int
    cases_total: int  # larger than cases_included when only the newest cases are shown
