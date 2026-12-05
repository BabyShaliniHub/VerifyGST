"""The evidence ledger: every record of every case's report, in one list.

Each record is one row of a case report, so the Evidence page and the downloadable report always agree.
The ledger is read-only. It covers the newest cases only, and says how many cases it left out.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.cases import queries, report

if TYPE_CHECKING:
    from sqlalchemy import Connection

MAX_CASES = 100


@dataclass(frozen=True)
class LedgerRecord:
    id: str  # readable and stable while the case data is unchanged, for example CASE-0001:fact:2
    case_id: uuid.UUID
    case_reference: str
    case_title: str
    case_status: str
    is_synthetic: bool
    case_has_gap: bool  # at least one transaction has missing or partial supporting evidence
    row: report.LedgerRow


@dataclass(frozen=True)
class Ledger:
    records: tuple[LedgerRecord, ...]
    cases_included: int
    cases_total: int


def records_for_case(detail: queries.CaseDetail) -> tuple[LedgerRecord, ...]:
    case = detail.case
    reference = report.case_reference(case.case_number)
    has_gap = any(t.evidence_level in ("missing", "partial") for t in detail.transactions)
    counters: dict[str, int] = {}
    records = []
    for row in report.ledger_rows(detail):
        counters[row.category] = counters.get(row.category, 0) + 1
        records.append(
            LedgerRecord(
                id=f"{reference}:{row.category}:{counters[row.category]}",
                case_id=case.id,
                case_reference=reference,
                case_title=case.title,
                case_status=case.status,
                is_synthetic=case.is_synthetic,
                case_has_gap=has_gap,
                row=row,
            )
        )
    return tuple(records)


def load_ledger(connection: Connection, *, max_cases: int = MAX_CASES) -> Ledger:
    """The records of the newest cases, newest case first and each case in its report order."""
    listing = queries.list_cases(connection, limit=max_cases)
    records: list[LedgerRecord] = []
    included = 0
    for item in listing.items:
        detail = queries.get_case_detail(connection, item.case.id)
        if detail is None:  # cases are never deleted, so this only guards a race
            continue
        included += 1
        records.extend(records_for_case(detail))
    return Ledger(tuple(records), included, listing.total)
