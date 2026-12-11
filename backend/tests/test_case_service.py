import dataclasses
import uuid
from collections import namedtuple
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.analysis.findings import CHECKS, TransactionFact, build_finding
from app.cases import service
from app.cases.errors import CaseClosedError, CaseNotFound, CaseValidationError, InvalidStatusChange
from app.db.session import IntegrationState, check_database, get_engine
from app.graph.cycles import Cycle

Loop = namedtuple("Loop", "finding company_ids transaction_ids")


@pytest.fixture
def connection():
    if check_database().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL is not available. Start it with: scripts\\test-up.ps1")
    with get_engine().connect() as conn:
        outer = conn.begin()
        yield conn
        outer.rollback()  # every test leaves the database exactly as it found it


def make_loop(conn, *, size=3, company_synthetic=None, transaction_synthetic=False):
    """Create real companies and transactions that form a loop, and the finding that describes it."""
    company_synthetic = company_synthetic or [False] * size
    companies = []
    for index in range(size):
        unique = uuid.uuid4().hex[:10]
        companies.append(
            conn.execute(
                text("INSERT INTO companies (name, domain, is_synthetic) VALUES (:n, :d, :s) RETURNING id"),
                {"n": f"Loop Co {unique}", "d": f"loop-{unique}.example", "s": company_synthetic[index]},
            ).scalar_one()
        )
    transactions = []
    for index in range(size):
        transactions.append(
            conn.execute(
                text(
                    "INSERT INTO transactions (seller_company_id, buyer_company_id, invoice_reference, amount, "
                    "currency, occurred_on, evidence_level, is_synthetic) VALUES (:s, :b, :ref, 100000.00, 'INR', "
                    ":d, 'complete', :syn) RETURNING id"
                ),
                {
                    "s": companies[index],
                    "b": companies[(index + 1) % size],
                    "ref": f"REF-{index}",
                    "d": date(2026, 9, 1) + timedelta(days=30 * index),
                    "syn": transaction_synthetic,
                },
            ).scalar_one()
        )
    company_ids = tuple(str(c) for c in companies)
    transaction_ids = tuple(str(t) for t in transactions)
    facts = {
        transaction_ids[i]: TransactionFact(
            id=transaction_ids[i],
            seller_id=company_ids[i],
            buyer_id=company_ids[(i + 1) % size],
            invoice_reference=f"REF-{i}",
            amount_minor=10_000_000 + i * 1_000_000,
            currency="INR",
            occurred_on=date(2026, 9, 1) + timedelta(days=30 * i),
            evidence_level="complete",
        )
        for i in range(size)
    }
    names = {company_id: f"Loop Co {k}" for k, company_id in enumerate(company_ids)}
    finding = build_finding(Cycle(company_ids, transaction_ids), facts, names)
    return Loop(finding, companies, transactions)


def audit_events(conn, case_id, action=None):
    sql = "SELECT actor, action, entity_type, entity_id, details FROM audit_events WHERE entity_type = 'case' AND entity_id = :id"
    params = {"id": str(case_id)}
    if action:
        sql += " AND action = :action"
        params["action"] = action
    return conn.execute(text(sql), params).all()


def count(conn, sql, **params):
    return conn.execute(text(sql), params).scalar_one()


def open_case(conn, **loop_options):
    loop = make_loop(conn, **loop_options)
    return loop, service.open_case_from_finding(conn, loop.finding).case


def fail_audit(*args, **kwargs):
    raise RuntimeError("audit down")


# ---- opening a case ---------------------------------------------------------------------------


def test_opening_a_case_uses_the_findings_priority_and_names_the_loop(connection):
    loop = make_loop(connection)
    result = service.open_case_from_finding(connection, loop.finding)
    case = result.case
    assert result.created is True
    assert case.status == "open"
    assert case.priority == loop.finding.priority
    assert case.created_by == "analyst"
    assert case.title.startswith("Trading loop: Loop Co 0 -> Loop Co 1 -> Loop Co 2")
    assert case.loop_key == ">".join(loop.finding.company_ids)
    assert case.case_number >= 1
    assert case.closed_at is None and case.closure_reason is None


def test_the_cases_companies_and_transactions_are_linked_in_loop_order(connection):
    loop, case = open_case(connection)
    companies = connection.execute(
        text("SELECT company_id FROM case_companies WHERE case_id = :c ORDER BY position"), {"c": case.id}
    ).all()
    transactions = connection.execute(
        text("SELECT transaction_id FROM case_transactions WHERE case_id = :c ORDER BY position"), {"c": case.id}
    ).all()
    assert [r[0] for r in companies] == loop.company_ids
    assert [r[0] for r in transactions] == loop.transaction_ids


def test_the_finding_is_saved_as_a_snapshot(connection):
    loop, case = open_case(connection)
    snapshot = connection.execute(text("SELECT finding_snapshot FROM cases WHERE id = :id"), {"id": case.id}).scalar_one()
    assert snapshot["summary"] == loop.finding.summary
    assert snapshot["company_names"] == list(loop.finding.company_names)
    assert snapshot["disclaimer"] == loop.finding.disclaimer
    assert [c["code"] for c in snapshot["checks"]] == [code for code, _ in CHECKS]
    assert snapshot["snapshot_version"] == 1
    assert datetime.fromisoformat(snapshot["captured_at"]).tzinfo is not None


def test_a_case_is_synthetic_only_when_every_record_in_the_loop_is(connection):
    _, synthetic = open_case(connection, company_synthetic=[True, True, True], transaction_synthetic=True)
    _, mixed_companies = open_case(connection, company_synthetic=[True, True, False], transaction_synthetic=True)
    _, mixed_transactions = open_case(connection, company_synthetic=[True, True, True], transaction_synthetic=False)
    assert synthetic.is_synthetic is True
    assert mixed_companies.is_synthetic is False
    assert mixed_transactions.is_synthetic is False


def test_opening_a_case_writes_exactly_one_audit_event_with_no_free_text(connection):
    _, case = open_case(connection)
    events = audit_events(connection, case.id)
    assert len(events) == 1
    event = events[0]
    assert (event.actor, event.action, event.entity_type, event.entity_id) == (
        "analyst",
        "case.opened",
        "case",
        str(case.id),
    )
    assert set(event.details) == {"case_number", "priority", "companies", "transactions", "synthetic"}
    assert event.details["case_number"] == case.case_number


def test_opening_the_same_loop_again_returns_the_existing_case_without_a_second_audit_event(connection):
    loop, first = open_case(connection)
    again = service.open_case_from_finding(connection, loop.finding)
    assert again.created is False
    assert again.case.id == first.id
    assert count(connection, "SELECT count(*) FROM cases WHERE loop_key = :k", k=first.loop_key) == 1
    assert len(audit_events(connection, first.id, "case.opened")) == 1


def test_a_request_that_loses_the_race_to_open_the_same_loop_gets_the_winning_case(connection, monkeypatch):
    loop, first = open_case(connection)
    real = service._active_case_for_loop
    calls = {"n": 0}

    def flaky(conn, key):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(conn, key)  # the first look misses, as if too early

    monkeypatch.setattr(service, "_active_case_for_loop", flaky)
    result = service.open_case_from_finding(connection, loop.finding)
    assert result.created is False
    assert result.case.id == first.id
    assert len(audit_events(connection, first.id, "case.opened")) == 1


def test_a_closed_case_does_not_stop_the_loop_from_being_opened_again(connection):
    loop, first = open_case(connection)
    service.change_status(connection, first.id, "closed", reason="Evidence reviewed")
    second = service.open_case_from_finding(connection, loop.finding)
    assert second.created is True
    assert second.case.id != first.id
    assert second.case.case_number > first.case_number


def _break(finding, kind):
    ids = list(finding.company_ids)
    transactions = list(finding.transaction_ids)
    if kind == "transactions_in_the_wrong_order":
        return dataclasses.replace(finding, transaction_ids=tuple(reversed(transactions)))
    if kind == "unknown_company":
        ids[0] = str(uuid.uuid4())
        return dataclasses.replace(finding, company_ids=tuple(ids))
    if kind == "unknown_transaction":
        transactions[0] = str(uuid.uuid4())
        return dataclasses.replace(finding, transaction_ids=tuple(transactions))
    if kind == "malformed_ids":
        return dataclasses.replace(finding, company_ids=("a", "b", "c"))
    if kind == "single_company":
        return dataclasses.replace(finding, company_ids=(ids[0],), transaction_ids=(transactions[0],))
    if kind == "repeated_company":
        return dataclasses.replace(finding, company_ids=(ids[0], ids[0], ids[1]))
    if kind == "unknown_priority":
        return dataclasses.replace(finding, priority="urgent")
    raise AssertionError(kind)


@pytest.mark.parametrize(
    "kind",
    [
        "transactions_in_the_wrong_order",
        "unknown_company",
        "unknown_transaction",
        "malformed_ids",
        "single_company",
        "repeated_company",
        "unknown_priority",
    ],
)
def test_a_finding_that_is_not_a_real_loop_is_refused_and_leaves_nothing_behind(connection, kind):
    loop = make_loop(connection)
    broken = _break(loop.finding, kind)
    before = count(connection, "SELECT count(*) FROM audit_events WHERE action = 'case.opened'")
    with pytest.raises(CaseValidationError):
        service.open_case_from_finding(connection, broken)
    assert count(connection, "SELECT count(*) FROM cases WHERE loop_key = :k", k=">".join(broken.company_ids)) == 0
    assert count(connection, "SELECT count(*) FROM audit_events WHERE action = 'case.opened'") == before


# ---- notes ------------------------------------------------------------------------------------


def test_a_note_is_stored_trimmed_and_audited_without_its_text(connection):
    _, case = open_case(connection)
    note = service.add_note(connection, case.id, "  Called the supplier.\nNo reply yet.  ")
    assert note.body == "Called the supplier.\nNo reply yet."
    assert note.created_by == "analyst"
    events = audit_events(connection, case.id, "case.note_added")
    assert len(events) == 1
    assert events[0].details == {"note_id": str(note.id)}
    assert "supplier" not in str(events[0].details)


def test_an_actor_can_be_named_but_never_blank(connection):
    _, case = open_case(connection)
    note = service.add_note(connection, case.id, "Reviewed", actor="reviewer")
    assert note.created_by == "reviewer"
    assert audit_events(connection, case.id, "case.note_added")[0].actor == "reviewer"
    with pytest.raises(CaseValidationError):
        service.add_note(connection, case.id, "Reviewed", actor="   ")


@pytest.mark.parametrize("body", ["", "   ", "x" * 5001, "bad\x00text", None, 42])
def test_a_note_that_is_not_acceptable_is_refused_and_leaves_nothing_behind(connection, body):
    _, case = open_case(connection)
    with pytest.raises(CaseValidationError):
        service.add_note(connection, case.id, body)
    assert count(connection, "SELECT count(*) FROM case_notes WHERE case_id = :c", c=case.id) == 0
    assert audit_events(connection, case.id, "case.note_added") == []


def test_a_note_for_a_case_that_does_not_exist_is_refused(connection):
    with pytest.raises(CaseNotFound):
        service.add_note(connection, uuid.uuid4(), "orphan")


def test_notes_cannot_be_added_to_a_closed_case_until_it_is_reopened(connection):
    _, case = open_case(connection)
    service.change_status(connection, case.id, "closed", reason="Done")
    with pytest.raises(CaseClosedError):
        service.add_note(connection, case.id, "Too late")
    assert count(connection, "SELECT count(*) FROM case_notes WHERE case_id = :c", c=case.id) == 0
    service.change_status(connection, case.id, "open", reason="New information arrived")
    service.add_note(connection, case.id, "Now it fits")
    assert count(connection, "SELECT count(*) FROM case_notes WHERE case_id = :c", c=case.id) == 1


# ---- evidence ---------------------------------------------------------------------------------


def test_evidence_about_the_whole_case_is_recorded_and_audited_without_its_text(connection):
    _, case = open_case(connection)
    item = service.add_evidence(
        connection,
        case.id,
        "invoice",
        "  Copy of the invoice received from the supplier  ",
        reference="  INV-D-202  ",
        received_on=date(2026, 9, 20),
    )
    assert item.description == "Copy of the invoice received from the supplier"
    assert item.reference == "INV-D-202"
    assert item.transaction_id is None
    assert item.received_on == date(2026, 9, 20)
    events = audit_events(connection, case.id, "case.evidence_added")
    assert len(events) == 1
    assert events[0].details == {"evidence_id": str(item.id), "kind": "invoice"}


def test_evidence_can_point_at_a_transaction_of_the_case(connection):
    loop, case = open_case(connection)
    item = service.add_evidence(
        connection, case.id, "payment_record", "Bank statement line", transaction_id=loop.transaction_ids[1]
    )
    assert item.transaction_id == loop.transaction_ids[1]
    details = audit_events(connection, case.id, "case.evidence_added")[0].details
    assert details["transaction_id"] == str(loop.transaction_ids[1])


def test_evidence_cannot_point_at_a_transaction_outside_the_case(connection):
    _, case = open_case(connection)
    other = make_loop(connection)
    with pytest.raises(CaseValidationError):
        service.add_evidence(connection, case.id, "invoice", "Not ours", transaction_id=other.transaction_ids[0])
    assert count(connection, "SELECT count(*) FROM case_evidence_items WHERE case_id = :c", c=case.id) == 0
    assert audit_events(connection, case.id, "case.evidence_added") == []


def test_a_blank_reference_is_stored_as_nothing(connection):
    _, case = open_case(connection)
    assert service.add_evidence(connection, case.id, "other", "A document", reference="   ").reference is None


@pytest.mark.parametrize(
    "arguments",
    [
        {"kind": "photograph", "description": "x"},
        {"kind": None, "description": "x"},
        {"kind": "invoice", "description": ""},
        {"kind": "invoice", "description": "x" * 2001},
        {"kind": "invoice", "description": "x", "reference": "y" * 201},
        {"kind": "invoice", "description": "x", "received_on": datetime(2026, 9, 1, 10, 0)},
        {"kind": "invoice", "description": "x", "received_on": "2026-09-01"},
    ],
)
def test_evidence_that_is_not_acceptable_is_refused_and_leaves_nothing_behind(connection, arguments):
    _, case = open_case(connection)
    with pytest.raises(CaseValidationError):
        service.add_evidence(connection, case.id, **arguments)
    assert count(connection, "SELECT count(*) FROM case_evidence_items WHERE case_id = :c", c=case.id) == 0
    assert audit_events(connection, case.id, "case.evidence_added") == []


def test_evidence_for_a_missing_or_closed_case_is_refused(connection):
    with pytest.raises(CaseNotFound):
        service.add_evidence(connection, uuid.uuid4(), "invoice", "orphan")
    _, case = open_case(connection)
    service.change_status(connection, case.id, "closed", reason="Done")
    with pytest.raises(CaseClosedError):
        service.add_evidence(connection, case.id, "invoice", "Too late")


# ---- status -----------------------------------------------------------------------------------


def test_moving_between_open_and_in_review_needs_no_reason_and_is_audited(connection):
    _, case = open_case(connection)
    updated = service.change_status(connection, case.id, "in_review")
    assert updated.status == "in_review"
    assert updated.closed_at is None and updated.closure_reason is None
    events = audit_events(connection, case.id, "case.status_changed")
    assert [e.details for e in events] == [{"from": "open", "to": "in_review"}]
    assert service.change_status(connection, case.id, "open").status == "open"


def test_closing_a_case_stores_the_reason_and_the_time(connection):
    _, case = open_case(connection)
    closed = service.change_status(connection, case.id, "closed", reason="  Documents confirm the trades  ")
    assert closed.status == "closed"
    assert closed.closure_reason == "Documents confirm the trades"
    assert closed.closed_at is not None
    details = audit_events(connection, case.id, "case.status_changed")[0].details
    assert details == {"from": "open", "to": "closed", "reason": "Documents confirm the trades"}


def test_closing_without_a_reason_is_refused_and_changes_nothing(connection):
    _, case = open_case(connection)
    with pytest.raises(CaseValidationError):
        service.change_status(connection, case.id, "closed", reason="   ")
    assert count(connection, "SELECT status FROM cases WHERE id = :c", c=case.id) == "open"
    assert audit_events(connection, case.id, "case.status_changed") == []


def test_reopening_clears_the_closure_but_the_audit_event_keeps_the_reason(connection):
    _, case = open_case(connection)
    service.change_status(connection, case.id, "closed", reason="First review done")
    with pytest.raises(CaseValidationError):
        service.change_status(connection, case.id, "open")
    reopened = service.change_status(connection, case.id, "open", reason="Supplier sent new documents")
    assert reopened.status == "open"
    assert reopened.closed_at is None and reopened.closure_reason is None
    reasons = sorted(
        e.details["reason"] for e in audit_events(connection, case.id, "case.status_changed") if "reason" in e.details
    )
    assert reasons == ["First review done", "Supplier sent new documents"]


def test_a_closed_case_cannot_go_straight_back_to_review_and_the_attempt_leaves_no_trace(connection):
    _, case = open_case(connection)
    service.change_status(connection, case.id, "closed", reason="Done")
    before = len(audit_events(connection, case.id, "case.status_changed"))
    with pytest.raises(InvalidStatusChange):
        service.change_status(connection, case.id, "in_review", reason="Please look again")
    assert len(audit_events(connection, case.id, "case.status_changed")) == before


def test_moving_to_the_current_status_or_an_unknown_status_is_refused(connection):
    _, case = open_case(connection)
    with pytest.raises(InvalidStatusChange):
        service.change_status(connection, case.id, "open")
    with pytest.raises(CaseValidationError):
        service.change_status(connection, case.id, "archived")


def test_changing_the_status_of_a_missing_case_is_refused(connection):
    with pytest.raises(CaseNotFound):
        service.change_status(connection, uuid.uuid4(), "closed", reason="Done")


def test_the_audit_trail_of_a_case_lists_what_happened(connection):
    loop, case = open_case(connection)
    service.add_note(connection, case.id, "First note")
    service.add_evidence(connection, case.id, "invoice", "Invoice copy", transaction_id=loop.transaction_ids[0])
    service.change_status(connection, case.id, "in_review")
    service.change_status(connection, case.id, "closed", reason="Done")
    actions = sorted(e.action for e in audit_events(connection, case.id))
    assert actions == [
        "case.evidence_added",
        "case.note_added",
        "case.opened",
        "case.status_changed",
        "case.status_changed",
    ]
    assert {e.actor for e in audit_events(connection, case.id)} == {"analyst"}


# ---- a failed action leaves no half-written trail ---------------------------------------------


def test_if_the_audit_event_cannot_be_written_the_case_is_not_created_either(connection, monkeypatch):
    loop = make_loop(connection)
    monkeypatch.setattr(service, "_audit", fail_audit)
    with pytest.raises(RuntimeError):
        service.open_case_from_finding(connection, loop.finding)
    assert count(connection, "SELECT count(*) FROM cases WHERE loop_key = :k", k=">".join(loop.finding.company_ids)) == 0
    assert count(connection, "SELECT count(*) FROM case_companies WHERE company_id = :c", c=loop.company_ids[0]) == 0
    assert count(connection, "SELECT count(*) FROM case_transactions WHERE transaction_id = :t", t=loop.transaction_ids[0]) == 0


def test_if_the_audit_event_cannot_be_written_the_note_is_not_added_either(connection, monkeypatch):
    _, case = open_case(connection)
    monkeypatch.setattr(service, "_audit", fail_audit)
    with pytest.raises(RuntimeError):
        service.add_note(connection, case.id, "This must not survive")
    assert count(connection, "SELECT count(*) FROM case_notes WHERE case_id = :c", c=case.id) == 0


def test_if_the_audit_event_cannot_be_written_the_evidence_is_not_added_either(connection, monkeypatch):
    _, case = open_case(connection)
    monkeypatch.setattr(service, "_audit", fail_audit)
    with pytest.raises(RuntimeError):
        service.add_evidence(connection, case.id, "invoice", "This must not survive")
    assert count(connection, "SELECT count(*) FROM case_evidence_items WHERE case_id = :c", c=case.id) == 0


def test_if_the_audit_event_cannot_be_written_the_status_does_not_change_either(connection, monkeypatch):
    _, case = open_case(connection)
    monkeypatch.setattr(service, "_audit", fail_audit)
    with pytest.raises(RuntimeError):
        service.change_status(connection, case.id, "closed", reason="Must not survive")
    row = connection.execute(
        text("SELECT status, closure_reason, closed_at FROM cases WHERE id = :c"), {"c": case.id}
    ).one()
    assert (row.status, row.closure_reason, row.closed_at) == ("open", None, None)
