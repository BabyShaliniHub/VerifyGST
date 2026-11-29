"""Write operations for cases.

Each operation runs in its own savepoint and writes its audit event in the same transaction as the
change itself, so a failure leaves neither of them behind. The caller owns the outer transaction
and decides when to commit it.

There is no login yet: every action is recorded under the fixed actor label from rules.ACTOR.
Audit events record that something happened and which record it touched. They never copy note
text, and they never contain secrets.
"""

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.analysis.findings import Finding, check_results
from app.cases import rules
from app.cases.errors import CaseClosedError, CaseNotFound, CaseValidationError

_CASE_COLUMNS = (
    "id, case_number, title, status, priority, loop_key, closure_reason, created_by, "
    "is_synthetic, created_at, updated_at, closed_at"
)
_ACTIVE_LOOP_INDEX = "ix_cases_one_active_per_loop"


@dataclass(frozen=True)
class CaseRecord:
    id: uuid.UUID
    case_number: int
    title: str
    status: str
    priority: str
    loop_key: str | None
    closure_reason: str | None
    created_by: str
    is_synthetic: bool
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


@dataclass(frozen=True)
class OpenResult:
    case: CaseRecord
    created: bool  # False when an active case for this loop already existed


@dataclass(frozen=True)
class NoteRecord:
    id: uuid.UUID
    case_id: uuid.UUID
    body: str
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class EvidenceRecord:
    id: uuid.UUID
    case_id: uuid.UUID
    transaction_id: uuid.UUID | None
    kind: str
    description: str
    reference: str | None
    received_on: date | None
    created_by: str
    created_at: datetime


def _case_from(row) -> CaseRecord:
    return CaseRecord(**dict(row._mapping))


def _audit(connection: Connection, action: str, case_id: uuid.UUID, actor: str, details: dict) -> None:
    connection.execute(
        text(
            "INSERT INTO audit_events (actor, action, entity_type, entity_id, details) "
            "VALUES (:actor, :action, 'case', :entity_id, CAST(:details AS jsonb))"
        ),
        {"actor": actor, "action": action, "entity_id": str(case_id), "details": json.dumps(details, default=str)},
    )


def _lock_case(connection: Connection, case_id: uuid.UUID) -> CaseRecord:
    """Read the case and lock its row, so two changes to the same case cannot interleave."""
    row = connection.execute(
        text(f"SELECT {_CASE_COLUMNS} FROM cases WHERE id = :id FOR UPDATE"), {"id": case_id}
    ).one_or_none()
    if row is None:
        raise CaseNotFound("The case does not exist.")
    return _case_from(row)


def _require_not_closed(case: CaseRecord) -> None:
    if case.status == "closed":
        raise CaseClosedError("The case is closed. Reopen it before adding to it.")


def _touch(connection: Connection, case_id: uuid.UUID) -> None:
    connection.execute(text("UPDATE cases SET updated_at = now() WHERE id = :id"), {"id": case_id})


def _active_case_for_loop(connection: Connection, key: str) -> CaseRecord | None:
    row = connection.execute(
        text(f"SELECT {_CASE_COLUMNS} FROM cases WHERE loop_key = :key AND status <> 'closed'"), {"key": key}
    ).one_or_none()
    return _case_from(row) if row else None


# ---- open a case from a finding ---------------------------------------------------------------


def _verify_loop_records(connection: Connection, finding: Finding) -> bool:
    """Check that the finding really is a loop of existing records. Returns True when every
    company and transaction in it is synthetic demonstration data."""
    company_ids = list(finding.company_ids)
    transaction_ids = list(finding.transaction_ids)
    if (
        len(company_ids) < 2
        or len(company_ids) != len(transaction_ids)
        or len(set(company_ids)) != len(company_ids)
        or len(finding.company_names) != len(company_ids)
        or finding.priority not in rules.PRIORITIES
    ):
        raise CaseValidationError("The finding is not a valid trading loop.")
    try:
        for value in (*company_ids, *transaction_ids):
            uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as error:
        raise CaseValidationError("The finding is not a valid trading loop.") from error

    companies = connection.execute(
        text("SELECT id, is_synthetic FROM companies WHERE id::text = ANY(:ids)"), {"ids": company_ids}
    ).all()
    transactions = connection.execute(
        text(
            "SELECT id, seller_company_id, buyer_company_id, is_synthetic FROM transactions "
            "WHERE id::text = ANY(:ids)"
        ),
        {"ids": transaction_ids},
    ).all()
    if {str(r.id) for r in companies} != set(company_ids):
        raise CaseValidationError("A company in the loop does not exist.")
    by_id = {str(r.id): r for r in transactions}
    if set(by_id) != set(transaction_ids):
        raise CaseValidationError("A transaction in the loop does not exist.")

    count = len(company_ids)
    for position, transaction_id in enumerate(transaction_ids):
        row = by_id[transaction_id]
        if (
            str(row.seller_company_id) != company_ids[position]
            or str(row.buyer_company_id) != company_ids[(position + 1) % count]
        ):
            raise CaseValidationError("The transactions do not form this loop.")
    return all(r.is_synthetic for r in companies) and all(r.is_synthetic for r in transactions)


def _snapshot(finding: Finding) -> dict:
    data = asdict(finding)
    data["checks"] = [asdict(check) for check in check_results(finding)]
    data["captured_at"] = datetime.now(timezone.utc).isoformat()
    data["snapshot_version"] = 1
    return data


def open_case_from_finding(connection: Connection, finding: Finding, *, actor: str = rules.ACTOR) -> OpenResult:
    """Open a case for a trading loop, or return the loop's existing active case.

    The finding is saved as a snapshot, so the case stays readable if the data changes later. A
    closed case does not count: a loop whose case was closed can be opened again.
    """
    actor = rules.clean_actor(actor)
    key = rules.loop_key(finding.company_ids)

    with connection.begin_nested():
        existing = _active_case_for_loop(connection, key)
        if existing is not None:
            return OpenResult(existing, created=False)

        is_synthetic = _verify_loop_records(connection, finding)
        try:
            with connection.begin_nested():
                row = connection.execute(
                    text(
                        "INSERT INTO cases (title, priority, loop_key, finding_snapshot, created_by, is_synthetic) "
                        "VALUES (:title, :priority, :loop_key, CAST(:snapshot AS jsonb), :actor, :is_synthetic) "
                        f"RETURNING {_CASE_COLUMNS}"
                    ),
                    {
                        "title": rules.case_title(finding.company_names),
                        "priority": finding.priority,
                        "loop_key": key,
                        "snapshot": json.dumps(_snapshot(finding), default=str),
                        "actor": actor,
                        "is_synthetic": is_synthetic,
                    },
                ).one()
        except IntegrityError as error:
            # Another request opened a case for this loop at the same moment.
            if _ACTIVE_LOOP_INDEX not in str(error.orig):
                raise
            existing = _active_case_for_loop(connection, key)
            if existing is None:
                raise
            return OpenResult(existing, created=False)

        case = _case_from(row)
        connection.execute(
            text("INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, :p, :x)"),
            [{"c": case.id, "p": p, "x": uuid.UUID(i)} for p, i in enumerate(finding.company_ids)],
        )
        connection.execute(
            text("INSERT INTO case_transactions (case_id, position, transaction_id) VALUES (:c, :p, :x)"),
            [{"c": case.id, "p": p, "x": uuid.UUID(i)} for p, i in enumerate(finding.transaction_ids)],
        )
        _audit(
            connection,
            "case.opened",
            case.id,
            actor,
            {
                "case_number": case.case_number,
                "priority": case.priority,
                "companies": len(finding.company_ids),
                "transactions": len(finding.transaction_ids),
                "synthetic": is_synthetic,
            },
        )
        return OpenResult(case, created=True)


# ---- notes and evidence -----------------------------------------------------------------------


def add_note(connection: Connection, case_id: uuid.UUID, body: object, *, actor: str = rules.ACTOR) -> NoteRecord:
    actor = rules.clean_actor(actor)
    body = rules.clean_text(body, field="The note", max_length=rules.NOTE_MAX, multiline=True)
    with connection.begin_nested():
        _require_not_closed(_lock_case(connection, case_id))
        row = connection.execute(
            text(
                "INSERT INTO case_notes (case_id, body, created_by) VALUES (:c, :body, :actor) "
                "RETURNING id, case_id, body, created_by, created_at"
            ),
            {"c": case_id, "body": body, "actor": actor},
        ).one()
        _touch(connection, case_id)
        note = NoteRecord(**dict(row._mapping))
        _audit(connection, "case.note_added", case_id, actor, {"note_id": str(note.id)})
        return note


def add_evidence(
    connection: Connection,
    case_id: uuid.UUID,
    kind: object,
    description: object,
    *,
    reference: object = None,
    transaction_id: uuid.UUID | None = None,
    received_on: date | None = None,
    actor: str = rules.ACTOR,
) -> EvidenceRecord:
    """Record evidence received for a case. The file itself is not stored, only what it is and where
    it can be found. When transaction_id is given it must be one of the case's own transactions."""
    actor = rules.clean_actor(actor)
    if kind not in rules.EVIDENCE_KINDS:
        raise CaseValidationError("The evidence kind is not one of the allowed kinds.")
    description = rules.clean_text(
        description, field="The description", max_length=rules.EVIDENCE_DESCRIPTION_MAX, multiline=True
    )
    reference = rules.clean_text(
        reference, field="The reference", max_length=rules.EVIDENCE_REFERENCE_MAX, required=False
    )
    if received_on is not None and (isinstance(received_on, datetime) or not isinstance(received_on, date)):
        raise CaseValidationError("The received date must be a date.")

    with connection.begin_nested():
        _require_not_closed(_lock_case(connection, case_id))
        if transaction_id is not None:
            belongs = connection.execute(
                text("SELECT 1 FROM case_transactions WHERE case_id = :c AND transaction_id = :t"),
                {"c": case_id, "t": transaction_id},
            ).first()
            if belongs is None:
                raise CaseValidationError("The transaction is not part of this case.")
        row = connection.execute(
            text(
                "INSERT INTO case_evidence_items "
                "(case_id, transaction_id, kind, description, reference, received_on, created_by) "
                "VALUES (:c, :t, :kind, :description, :reference, :received_on, :actor) "
                "RETURNING id, case_id, transaction_id, kind, description, reference, received_on, "
                "created_by, created_at"
            ),
            {
                "c": case_id,
                "t": transaction_id,
                "kind": kind,
                "description": description,
                "reference": reference,
                "received_on": received_on,
                "actor": actor,
            },
        ).one()
        _touch(connection, case_id)
        item = EvidenceRecord(**dict(row._mapping))
        details = {"evidence_id": str(item.id), "kind": item.kind}
        if item.transaction_id is not None:
            details["transaction_id"] = str(item.transaction_id)
        _audit(connection, "case.evidence_added", case_id, actor, details)
        return item


# ---- status -----------------------------------------------------------------------------------


def change_status(
    connection: Connection,
    case_id: uuid.UUID,
    new_status: object,
    *,
    reason: object = None,
    actor: str = rules.ACTOR,
) -> CaseRecord:
    """Move a case to another status. Closing and reopening both need a reason. The reason is kept
    in the case while it is closed, and in the audit event, which survives a reopening."""
    actor = rules.clean_actor(actor)
    with connection.begin_nested():
        current = _lock_case(connection, case_id)
        reason = rules.check_status_change(current.status, new_status, reason)
        closing = new_status == "closed"
        row = connection.execute(
            text(
                "UPDATE cases SET status = :status, closure_reason = :closure_reason, "
                "closed_at = CASE WHEN :closing THEN now() ELSE NULL END, updated_at = now() "
                f"WHERE id = :id RETURNING {_CASE_COLUMNS}"
            ),
            {
                "status": new_status,
                "closure_reason": reason if closing else None,
                "closing": closing,
                "id": case_id,
            },
        ).one()
        details = {"from": current.status, "to": new_status}
        if reason is not None:
            details["reason"] = reason
        _audit(connection, "case.status_changed", case_id, actor, details)
        return _case_from(row)
