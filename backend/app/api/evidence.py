"""The evidence ledger across cases, read-only. Each record is one row of a case report."""

from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from app.api.cases import case_errors
from app.api.dependencies import get_connection
from app.cases import evidence_ledger
from app.schemas.evidence import EvidenceListOut, EvidenceRecordOut

router = APIRouter(prefix="/api/v1", tags=["evidence"])


@router.get("/evidence", response_model=EvidenceListOut)
def list_evidence(connection: Connection = Depends(get_connection)) -> EvidenceListOut:
    with case_errors():
        ledger = evidence_ledger.load_ledger(connection)
    return EvidenceListOut(
        records=[
            EvidenceRecordOut(
                id=record.id,
                case_id=str(record.case_id),
                case_reference=record.case_reference,
                case_title=record.case_title,
                case_status=record.case_status,
                is_synthetic=record.is_synthetic,
                case_has_gap=record.case_has_gap,
                category=record.row.category,
                subject=record.row.subject,
                check=record.row.check,
                result=record.row.result,
                explanation=record.row.explanation,
                limitations=record.row.limitations,
                source=record.row.source,
                source_available=record.row.source_available,
                recorded_at=record.row.recorded_at,
                recorded_by=record.row.recorded_by,
            )
            for record in ledger.records
        ],
        cases_included=ledger.cases_included,
        cases_total=ledger.cases_total,
    )
