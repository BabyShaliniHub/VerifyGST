"""The numbers and short lists behind the Overview page, read straight from the cases tables.

Read-only. Counts cover every case; the lists are short on purpose.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy import Connection

# A case has an evidence gap when any of its transactions has missing or partial supporting evidence.
_HAS_GAP = (
    "EXISTS (SELECT 1 FROM case_transactions ct JOIN transactions t ON t.id = ct.transaction_id "
    "WHERE ct.case_id = c.id AND t.evidence_level IN ('missing', 'partial'))"
)


@dataclass(frozen=True)
class CaseCounts:
    total: int
    active: int  # open or in review
    closed: int
    active_priority: int  # active cases with high or medium review priority
    with_gap: int  # cases of any status with an evidence gap


@dataclass(frozen=True)
class PriorityCase:
    id: uuid.UUID
    case_number: int
    title: str
    status: str
    priority: str
    updated_at: datetime
    has_gap: bool


@dataclass(frozen=True)
class ActivityItem:
    id: uuid.UUID
    occurred_at: datetime
    actor: str
    action: str
    details: dict
    case_id: uuid.UUID
    case_number: int
    case_title: str


@dataclass(frozen=True)
class Overview:
    counts: CaseCounts
    priority_cases: tuple[PriorityCase, ...]
    recent_activity: tuple[ActivityItem, ...]


def load_overview(connection: Connection, *, priority_limit: int = 5, activity_limit: int = 8) -> Overview:
    counts = connection.execute(
        text(
            f"WITH flagged AS (SELECT c.status, c.priority, {_HAS_GAP} AS has_gap FROM cases c) "
            "SELECT count(*) AS total, "
            "count(*) FILTER (WHERE status <> 'closed') AS active, "
            "count(*) FILTER (WHERE status = 'closed') AS closed, "
            "count(*) FILTER (WHERE status <> 'closed' AND priority IN ('high', 'medium')) AS active_priority, "
            "count(*) FILTER (WHERE has_gap) AS with_gap "
            "FROM flagged"
        )
    ).one()._mapping

    priority_rows = connection.execute(
        text(
            f"SELECT c.id, c.case_number, c.title, c.status, c.priority, c.updated_at, {_HAS_GAP} AS has_gap "
            "FROM cases c WHERE c.status <> 'closed' AND c.priority IN ('high', 'medium') "
            "ORDER BY CASE c.priority WHEN 'high' THEN 0 ELSE 1 END, c.updated_at DESC, c.case_number DESC "
            "LIMIT :limit"
        ),
        {"limit": priority_limit},
    ).all()

    activity_rows = connection.execute(
        text(
            "SELECT ae.id, ae.occurred_at, ae.actor, ae.action, ae.details, "
            "c.id AS case_id, c.case_number, c.title AS case_title "
            "FROM audit_events ae JOIN cases c ON CAST(c.id AS text) = CAST(ae.entity_id AS text) "
            "WHERE ae.entity_type = 'case' "
            "ORDER BY ae.occurred_at DESC, ae.id DESC LIMIT :limit"
        ),
        {"limit": activity_limit},
    ).all()

    return Overview(
        counts=CaseCounts(
            total=counts["total"],
            active=counts["active"],
            closed=counts["closed"],
            active_priority=counts["active_priority"],
            with_gap=counts["with_gap"],
        ),
        priority_cases=tuple(PriorityCase(**dict(row._mapping)) for row in priority_rows),
        recent_activity=tuple(ActivityItem(**dict(row._mapping)) for row in activity_rows),
    )
