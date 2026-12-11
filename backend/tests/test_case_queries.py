import uuid
from collections import namedtuple
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.analysis.findings import TransactionFact, build_finding
from app.cases import queries, service
from app.cases.errors import CaseValidationError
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


def make_loop(conn, size=3):
    companies = []
    for _ in range(size):
        unique = uuid.uuid4().hex[:10]
        companies.append(
            conn.execute(
                text("INSERT INTO companies (name, domain) VALUES (:n, :d) RETURNING id"),
                {"n": f"Query Co {unique}", "d": f"query-{unique}.example"},
            ).scalar_one()
        )
    transactions = [
        conn.execute(
            text(
                "INSERT INTO transactions (seller_company_id, buyer_company_id, invoice_reference, amount, "
                "currency, occurred_on) VALUES (:s, :b, :ref, 100000.00, 'INR', :d) RETURNING id"
            ),
            {
                "s": companies[i],
                "b": companies[(i + 1) % size],
                "ref": f"REF-{i}",
                "d": date(2026, 9, 1) + timedelta(days=30 * i),
            },
        ).scalar_one()
        for i in range(size)
    ]
    company_ids = tuple(str(c) for c in companies)
    transaction_ids = tuple(str(t) for t in transactions)
    facts = {
        transaction_ids[i]: TransactionFact(
            id=transaction_ids[i],
            seller_id=company_ids[i],
            buyer_id=company_ids[(i + 1) % size],
            invoice_reference=f"REF-{i}",
            amount_minor=10_000_000,
            currency="INR",
            occurred_on=date(2026, 9, 1) + timedelta(days=30 * i),
            evidence_level="missing",
        )
        for i in range(size)
    }
    names = {cid: f"Query Co {k}" for k, cid in enumerate(company_ids)}
    return Loop(build_finding(Cycle(company_ids, transaction_ids), facts, names), companies, transactions)


def open_case(conn):
    loop = make_loop(conn)
    return loop, service.open_case_from_finding(conn, loop.finding).case


# ---- the list ---------------------------------------------------------------------------------


def test_the_list_shows_the_newest_case_first(connection):
    before = queries.list_cases(connection).total
    cases = [open_case(connection)[1] for _ in range(3)]
    result = queries.list_cases(connection, limit=100)
    assert result.total == before + 3
    # Cases opened in the same moment are ordered by case number, newest first.
    assert [item.case.id for item in result.items[:3]] == [c.id for c in reversed(cases)]


def test_the_list_counts_each_cases_notes_and_evidence(connection):
    loop, case = open_case(connection)
    _, quiet = open_case(connection)
    service.add_note(connection, case.id, "First")
    service.add_note(connection, case.id, "Second")
    service.add_evidence(connection, case.id, "invoice", "Copy", transaction_id=loop.transaction_ids[0])
    items = {item.case.id: item for item in queries.list_cases(connection, limit=100).items}
    assert (items[case.id].note_count, items[case.id].evidence_count) == (2, 1)
    assert (items[quiet.id].note_count, items[quiet.id].evidence_count) == (0, 0)


def test_the_list_can_be_filtered_by_status(connection):
    _, still_open = open_case(connection)
    _, to_close = open_case(connection)
    service.change_status(connection, to_close.id, "closed", reason="Done")
    closed = queries.list_cases(connection, status="closed", limit=100)
    open_cases = queries.list_cases(connection, status="open", limit=100)
    assert to_close.id in {i.case.id for i in closed.items}
    assert still_open.id not in {i.case.id for i in closed.items}
    assert all(i.case.status == "closed" for i in closed.items)
    assert still_open.id in {i.case.id for i in open_cases.items}
    assert to_close.id not in {i.case.id for i in open_cases.items}
    assert closed.total == len(closed.items)  # nothing was cut off by the page size


def test_the_list_is_paged_and_the_total_covers_all_pages(connection):
    for _ in range(3):
        open_case(connection)
    everything = queries.list_cases(connection, limit=100)
    first_page = queries.list_cases(connection, limit=2, offset=0)
    second_page = queries.list_cases(connection, limit=2, offset=2)
    assert len(first_page.items) == 2
    assert first_page.total == second_page.total == everything.total
    assert [i.case.id for i in first_page.items + second_page.items] == [
        i.case.id for i in everything.items[:4]
    ]
    beyond = queries.list_cases(connection, limit=2, offset=100_000)
    assert beyond.items == () and beyond.total == everything.total


@pytest.mark.parametrize(
    "arguments",
    [{"status": "archived"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 100_001}],
)
def test_a_list_request_that_is_out_of_range_is_refused(connection, arguments):
    with pytest.raises(CaseValidationError):
        queries.list_cases(connection, **arguments)


# ---- one case in full -------------------------------------------------------------------------


def test_the_detail_shows_the_loop_in_order_with_amounts_and_the_saved_finding(connection):
    loop, case = open_case(connection)
    detail = queries.get_case_detail(connection, case.id)
    assert detail.case.id == case.id
    assert [c.position for c in detail.companies] == [0, 1, 2]
    assert [c.id for c in detail.companies] == loop.company_ids
    assert [t.position for t in detail.transactions] == [0, 1, 2]
    assert [t.id for t in detail.transactions] == loop.transaction_ids
    for position, transaction in enumerate(detail.transactions):
        assert transaction.seller_id == loop.company_ids[position]
        assert transaction.buyer_id == loop.company_ids[(position + 1) % 3]
        assert transaction.amount == Decimal("100000.00")
        assert transaction.currency == "INR"
    assert detail.finding["summary"] == loop.finding.summary
    assert detail.finding["priority"] == loop.finding.priority


def test_the_detail_collects_notes_evidence_and_history(connection):
    loop, case = open_case(connection)
    service.add_note(connection, case.id, "First note")
    service.add_note(connection, case.id, "Second note")
    service.add_evidence(connection, case.id, "invoice", "Invoice copy", transaction_id=loop.transaction_ids[1])
    service.change_status(connection, case.id, "in_review")
    detail = queries.get_case_detail(connection, case.id)
    assert detail.case.status == "in_review"
    # Rows created inside one transaction share a timestamp, so their order is only checked as a set here.
    assert {n.body for n in detail.notes} == {"First note", "Second note"}
    assert [e.transaction_id for e in detail.evidence] == [loop.transaction_ids[1]]
    assert {h.action for h in detail.history} == {
        "case.opened",
        "case.note_added",
        "case.evidence_added",
        "case.status_changed",
    }
    assert {h.actor for h in detail.history} == {"analyst"}


def test_a_case_shows_only_its_own_records(connection):
    _, first = open_case(connection)
    _, second = open_case(connection)
    service.add_note(connection, first.id, "Only for the first case")
    detail = queries.get_case_detail(connection, second.id)
    assert detail.notes == () and detail.evidence == ()
    assert {h.action for h in detail.history} == {"case.opened"}


def test_an_unknown_case_has_no_detail(connection):
    assert queries.get_case_detail(connection, uuid.uuid4()) is None
