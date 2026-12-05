"""The written report of one case, as plain text or CSV, built on the server from the database."""

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import Connection

from app.api.cases import case_errors
from app.api.dependencies import get_connection
from app.api.errors import ApiError
from app.cases import queries, report

router = APIRouter(prefix="/api/v1", tags=["case reports"])


@router.get("/cases/{case_id}/report")
def get_case_report(
    case_id: uuid.UUID,
    report_format: str = Query("text", alias="format", pattern="^(text|csv)$", description="text or csv"),
    connection: Connection = Depends(get_connection),
) -> Response:
    with case_errors():
        detail = queries.get_case_detail(connection, case_id)
    if detail is None:
        raise ApiError(404, "case_not_found", "The case does not exist.")

    if report_format == "csv":
        body = report.render_csv(detail)
        media_type, extension = "text/csv; charset=utf-8", "csv"
    else:
        body = report.render_text(detail).encode("utf-8")
        media_type, extension = "text/plain; charset=utf-8", "txt"
    filename = f"{report.case_reference(detail.case.case_number)}-report.{extension}"
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
