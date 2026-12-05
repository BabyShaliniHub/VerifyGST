"""The figures and short lists behind the Overview page, read-only."""

from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from app.api.cases import case_errors
from app.api.dependencies import get_connection
from app.cases import overview, report
from app.schemas.overview import ActivityOut, CountsOut, OverviewOut, PriorityCaseOut

router = APIRouter(prefix="/api/v1", tags=["overview"])


@router.get("/overview", response_model=OverviewOut)
def get_overview(connection: Connection = Depends(get_connection)) -> OverviewOut:
    with case_errors():
        data = overview.load_overview(connection)

    activity = []
    for item in data.recent_activity:
        title, detail = report.describe_history(item.action, item.details)
        activity.append(
            ActivityOut(
                id=str(item.id),
                occurred_at=item.occurred_at,
                actor=item.actor,
                case_id=str(item.case_id),
                case_number=item.case_number,
                case_reference=report.case_reference(item.case_number),
                case_title=item.case_title,
                title=title,
                detail=detail,
            )
        )

    return OverviewOut(
        counts=CountsOut(
            total=data.counts.total,
            active=data.counts.active,
            closed=data.counts.closed,
            active_priority=data.counts.active_priority,
            with_gap=data.counts.with_gap,
        ),
        priority_cases=[
            PriorityCaseOut(
                id=str(case.id),
                case_number=case.case_number,
                case_reference=report.case_reference(case.case_number),
                title=case.title,
                status=case.status,
                priority=case.priority,
                updated_at=case.updated_at,
                has_gap=case.has_gap,
            )
            for case in data.priority_cases
        ],
        recent_activity=activity,
    )
