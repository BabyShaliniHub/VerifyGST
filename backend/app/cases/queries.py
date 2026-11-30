"""Read operations for cases: the list, and everything about one case.

Reads never change anything. Nothing here selects payment accounts or any other sensitive invoice
field: a case only ever shows the companies and transactions it was opened for.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Connection, text

from app.cases import rules
from app.cases.errors import CaseValidationError
from app.cases.service import CaseRecord, EvidenceRecord, NoteRecord

_COLUMNS = (
    "id",
    "case_number",
    "title",
    "status",
    "priority",
    "loop_key",
    "closure_reason",
    "created_by",
    "is_synthetic",
    "created_at",
    "updated_at",
    "closed_at",
)
_SELECT = ", ".join(f"c.{name}" for name in _COLUMNS)
_STATUS_FILTER = "(CAST(:status AS text) IS NULL OR c.status = CAST(:status AS text))"


def _record(mapping) -> CaseRecord:
    return CaseRecord(**{name: mapping[name] for name in _COLUMNS})


@dataclass(frozen=True)
class CaseListItem:
    case: CaseRecord
    note_count: int
    evidence_count: int


@dataclass(frozen=True)
class CaseList:
    items: tuple[CaseListItem, ...]
    total: int  # all cases that match the filter, not only this page


@dataclass(frozen=True)
class CaseCompanyRef:
    position: int
    id: uuid.UUID
    name: str
    is_synthetic: bool


@dataclass(frozen=True)
class CaseTransactionRef:
    position: int
    id: uuid.UUID
    seller_id: uuid.UUID
    buyer_id: uuid.UUID
    invoice_reference: str | None
    amount: Decimal
    currency: str
    occurred_on: date
    evidence_level: str


@dataclass(frozen=True)
class HistoryItem:
    id: uuid.UUID
    occurred_at: datetime
    actor: str
    action: str
    details: dict


@dataclass(frozen=True)
class CaseDetail:
    case: CaseRecord
    finding: dict  # the finding as it was when the case was opened
    companies: tuple[CaseCompanyRef, ...]
    transactions: tuple[CaseTransactionRef, ...]
    notes: tuple[NoteRecord, ...]
    evidence: tuple[EvidenceRecord, ...]
    history: tuple[HistoryItem, ...]


def list_cases(
    connection: Connection, *, status: str | None = None, limit: int = 25, offset: int = 0
) -> CaseList:
    """Newest cases first. Cases opened in the same moment are ordered by case number."""
    if status is not None and status not in rules.STATUSES:
        raise CaseValidationError("The status must be open, in_review or closed.")
    if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
        raise CaseValidationError("The page size or offset is out of range.")

    total = connection.execute(
        text(f"SELECT count(*) FROM cases c WHERE {_STATUS_FILTER}"), {"status": status}
    ).scalar_one()
    rows = connection.execute(
        text(
            f"SELECT {_SELECT}, "
            "(SELECT count(*) FROM case_notes n WHERE n.case_id = c.id) AS note_count, "
            "(SELECT count(*) FROM case_evidence_items e WHERE e.case_id = c.id) AS evidence_count "
            f"FROM cases c WHERE {_STATUS_FILTER} "
            "ORDER BY c.created_at DESC, c.case_number DESC LIMIT :limit OFFSET :offset"
        ),
        {"status": status, "limit": limit, "offset": offset},
    ).all()
    items = tuple(
        CaseListItem(_record(r._mapping), r._mapping["note_count"], r._mapping["evidence_count"]) for r in rows
    )
    return CaseList(items, total)


def get_case_detail(connection: Connection, case_id: uuid.UUID) -> CaseDetail | None:
    row = connection.execute(
        text(f"SELECT {_SELECT}, c.finding_snapshot FROM cases c WHERE c.id = :id"), {"id": case_id}
    ).one_or_none()
    if row is None:
        return None
    mapping = row._mapping

    companies = connection.execute(
        text(
            "SELECT cc.position, co.id, co.name, co.is_synthetic FROM case_companies cc "
            "JOIN companies co ON co.id = cc.company_id WHERE cc.case_id = :id ORDER BY cc.position"
        ),
        {"id": case_id},
    ).all()
    transactions = connection.execute(
        text(
            "SELECT ct.position, t.id, t.seller_company_id, t.buyer_company_id, t.invoice_reference, "
            "t.amount, t.currency, t.occurred_on, t.evidence_level FROM case_transactions ct "
            "JOIN transactions t ON t.id = ct.transaction_id WHERE ct.case_id = :id ORDER BY ct.position"
        ),
        {"id": case_id},
    ).all()
    notes = connection.execute(
        text(
            "SELECT id, case_id, body, created_by, created_at FROM case_notes "
            "WHERE case_id = :id ORDER BY created_at, id"
        ),
        {"id": case_id},
    ).all()
    evidence = connection.execute(
        text(
            "SELECT id, case_id, transaction_id, kind, description, reference, received_on, created_by, "
            "created_at FROM case_evidence_items WHERE case_id = :id ORDER BY created_at, id"
        ),
        {"id": case_id},
    ).all()
    history = connection.execute(
        text(
            "SELECT id, occurred_at, actor, action, details FROM audit_events "
            "WHERE entity_type = 'case' AND entity_id = :id ORDER BY occurred_at, id"
        ),
        {"id": str(case_id)},
    ).all()

    return CaseDetail(
        case=_record(mapping),
        finding=mapping["finding_snapshot"],
        companies=tuple(CaseCompanyRef(**dict(r._mapping)) for r in companies),
        transactions=tuple(
            CaseTransactionRef(
                position=r.position,
                id=r.id,
                seller_id=r.seller_company_id,
                buyer_id=r.buyer_company_id,
                invoice_reference=r.invoice_reference,
                amount=r.amount,
                currency=r.currency,
                occurred_on=r.occurred_on,
                evidence_level=r.evidence_level,
            )
            for r in transactions
        ),
        notes=tuple(NoteRecord(**dict(r._mapping)) for r in notes),
        evidence=tuple(EvidenceRecord(**dict(r._mapping)) for r in evidence),
        history=tuple(HistoryItem(**dict(r._mapping)) for r in history),
    )
