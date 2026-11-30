"""Endpoints for investigation cases.

There is no login yet, so every action is recorded under the fixed actor label from the case rules.
Writes are committed here, before the response is returned. A failed request commits nothing.

Status changes use POST, not PATCH, because the API only allows GET and POST from the browser.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, Query, Response
from neo4j import Driver
from sqlalchemy import Connection

from app.analysis.findings import Finding
from app.analysis.service import analyse_cycles
from app.api.dependencies import get_connection, get_driver
from app.api.errors import ApiError, translate_backend_errors
from app.cases import queries, service
from app.cases.errors import CaseClosedError, CaseNotFound, CaseValidationError, InvalidStatusChange
from app.schemas.cases import (
    CaseCompanyOut,
    CaseDetailOut,
    CaseListItemOut,
    CaseListOut,
    CaseOut,
    CaseTransactionOut,
    EvidenceIn,
    EvidenceOut,
    HistoryItemOut,
    NoteIn,
    NoteOut,
    OpenCaseIn,
    OpenCaseOut,
    StatusIn,
)

router = APIRouter(prefix="/api/v1", tags=["cases"])

SEARCH_TIMEOUT_SECONDS = 5.0
LOOP_SEARCH_MAX_RESULTS = 500


@contextmanager
def case_errors() -> Iterator[None]:
    """Turn case errors into typed API errors, and database and graph failures into safe ones.
    The messages of case errors are fixed text, so they are safe to return."""
    with translate_backend_errors():
        try:
            yield
        except CaseNotFound as error:
            raise ApiError(404, "case_not_found", str(error)) from error
        except CaseClosedError as error:
            raise ApiError(409, "case_closed", str(error)) from error
        except InvalidStatusChange as error:
            raise ApiError(409, "invalid_status_change", str(error)) from error
        except CaseValidationError as error:
            raise ApiError(422, "invalid_request", str(error)) from error


def _case_out(case: service.CaseRecord) -> CaseOut:
    return CaseOut(
        id=str(case.id),
        case_number=case.case_number,
        title=case.title,
        status=case.status,
        priority=case.priority,
        loop_key=case.loop_key,
        closure_reason=case.closure_reason,
        created_by=case.created_by,
        is_synthetic=case.is_synthetic,
        created_at=case.created_at,
        updated_at=case.updated_at,
        closed_at=case.closed_at,
    )


def _note_out(note: service.NoteRecord) -> NoteOut:
    return NoteOut(
        id=str(note.id),
        case_id=str(note.case_id),
        body=note.body,
        created_by=note.created_by,
        created_at=note.created_at,
    )


def _evidence_out(item: service.EvidenceRecord) -> EvidenceOut:
    return EvidenceOut(
        id=str(item.id),
        case_id=str(item.case_id),
        transaction_id=str(item.transaction_id) if item.transaction_id else None,
        kind=item.kind,
        description=item.description,
        reference=item.reference,
        received_on=item.received_on,
        created_by=item.created_by,
        created_at=item.created_at,
    )


def _detail_out(detail: queries.CaseDetail) -> CaseDetailOut:
    return CaseDetailOut(
        case=_case_out(detail.case),
        finding=detail.finding,
        companies=[
            CaseCompanyOut(position=c.position, id=str(c.id), name=c.name, is_synthetic=c.is_synthetic)
            for c in detail.companies
        ],
        transactions=[
            CaseTransactionOut(
                position=t.position,
                id=str(t.id),
                seller_id=str(t.seller_id),
                buyer_id=str(t.buyer_id),
                invoice_reference=t.invoice_reference,
                amount=t.amount,
                currency=t.currency,
                occurred_on=t.occurred_on,
                evidence_level=t.evidence_level,
            )
            for t in detail.transactions
        ],
        notes=[_note_out(n) for n in detail.notes],
        evidence=[_evidence_out(e) for e in detail.evidence],
        history=[
            HistoryItemOut(
                id=str(h.id), occurred_at=h.occurred_at, actor=h.actor, action=h.action, details=h.details
            )
            for h in detail.history
        ],
    )


def _canonical_order(company_ids: list[str]) -> list[str]:
    """Rotate the loop so it starts at its smallest company id, as the loop search reports it. The
    same loop sent starting from another company is still the same loop."""
    start = company_ids.index(min(company_ids))
    return company_ids[start:] + company_ids[:start]


def _find_loop(connection: Connection, driver: Driver, company_ids: list[str]) -> Finding:
    """The server finds the loop itself, so a case can only be opened for a loop the system produced."""
    wanted = tuple(_canonical_order(company_ids))
    size = len(wanted)
    analysis = analyse_cycles(
        connection,
        driver,
        min_length=size,
        max_length=size,
        max_results=LOOP_SEARCH_MAX_RESULTS,
        timeout_seconds=SEARCH_TIMEOUT_SECONDS,
    )
    for finding in analysis.findings:
        if tuple(finding.company_ids) == wanted:
            return finding
    if analysis.truncated:
        raise ApiError(
            422,
            "search_limit_reached",
            "There are too many loops of this length to check, so this one could not be confirmed.",
        )
    raise ApiError(404, "loop_not_found", "No trading loop with these companies was found in the current data.")


@router.post("/cases", response_model=OpenCaseOut)
def open_case(
    body: OpenCaseIn,
    response: Response,
    connection: Connection = Depends(get_connection),
    driver: Driver = Depends(get_driver),
) -> OpenCaseOut:
    """Open a case for a trading loop, or return the loop's existing active case (status 200).
    A new case is returned with status 201."""
    with case_errors():
        finding = _find_loop(connection, driver, [str(i) for i in body.company_ids])
        result = service.open_case_from_finding(connection, finding)
        connection.commit()
    response.status_code = 201 if result.created else 200
    return OpenCaseOut(case=_case_out(result.case), created=result.created)


@router.get("/cases", response_model=CaseListOut)
def list_cases(
    status: str | None = Query(None, pattern="^(open|in_review|closed)$", description="Only cases with this status."),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100_000),
    connection: Connection = Depends(get_connection),
) -> CaseListOut:
    with case_errors():
        result = queries.list_cases(connection, status=status, limit=limit, offset=offset)
    return CaseListOut(
        cases=[
            CaseListItemOut(
                **_case_out(item.case).model_dump(),
                note_count=item.note_count,
                evidence_count=item.evidence_count,
            )
            for item in result.items
        ],
        total=result.total,
        limit=limit,
        offset=offset,
    )


@router.get("/cases/{case_id}", response_model=CaseDetailOut)
def get_case(case_id: uuid.UUID, connection: Connection = Depends(get_connection)) -> CaseDetailOut:
    with case_errors():
        detail = queries.get_case_detail(connection, case_id)
    if detail is None:
        raise ApiError(404, "case_not_found", "The case does not exist.")
    return _detail_out(detail)


@router.post("/cases/{case_id}/notes", response_model=NoteOut, status_code=201)
def add_note(case_id: uuid.UUID, body: NoteIn, connection: Connection = Depends(get_connection)) -> NoteOut:
    with case_errors():
        note = service.add_note(connection, case_id, body.body)
        connection.commit()
    return _note_out(note)


@router.post("/cases/{case_id}/evidence", response_model=EvidenceOut, status_code=201)
def add_evidence(
    case_id: uuid.UUID, body: EvidenceIn, connection: Connection = Depends(get_connection)
) -> EvidenceOut:
    with case_errors():
        item = service.add_evidence(
            connection,
            case_id,
            body.kind,
            body.description,
            reference=body.reference,
            transaction_id=body.transaction_id,
            received_on=body.received_on,
        )
        connection.commit()
    return _evidence_out(item)


@router.post("/cases/{case_id}/status", response_model=CaseOut)
def change_status(case_id: uuid.UUID, body: StatusIn, connection: Connection = Depends(get_connection)) -> CaseOut:
    with case_errors():
        case = service.change_status(connection, case_id, body.status, reason=body.reason)
        connection.commit()
    return _case_out(case)
