import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import IntegrationState, check_database, get_engine

NEW_TABLES = ("cases", "case_companies", "case_transactions", "case_notes", "case_evidence_items")


@pytest.fixture
def connection():
    if check_database().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL is not available. Start it with: scripts\\test-up.ps1")
    with get_engine().connect() as conn:
        outer = conn.begin()
        yield conn
        outer.rollback()  # every test leaves the database exactly as it found it


def refused(conn, sql, params=None, match=None):
    """Run a statement that PostgreSQL must reject, without aborting the surrounding test transaction."""
    with pytest.raises(DBAPIError, match=match):
        with conn.begin_nested():
            conn.execute(text(sql), params or {})


def add_company(conn):
    unique = uuid.uuid4().hex[:10]
    return conn.execute(
        text("INSERT INTO companies (name, domain) VALUES (:name, :domain) RETURNING id"),
        {"name": f"Case Test {unique}", "domain": f"case-test-{unique}.example"},
    ).scalar_one()


def add_transaction(conn, seller, buyer):
    return conn.execute(
        text(
            "INSERT INTO transactions (seller_company_id, buyer_company_id, invoice_reference, amount, "
            "currency, occurred_on) VALUES (:s, :b, 'INV-CASE-TEST', 100.00, 'INR', DATE '2026-09-01') "
            "RETURNING id"
        ),
        {"s": seller, "b": buyer},
    ).scalar_one()


CASE_SQL = (
    "INSERT INTO cases (title, priority, finding_snapshot, loop_key, status, closure_reason, closed_at, created_by) "
    "VALUES (:title, :priority, CAST(:snapshot AS jsonb), :loop_key, :status, :closure_reason, "
    "CAST(:closed_at AS timestamptz), :created_by)"
)


def case_values(**overrides):
    values = {
        "title": "Test case",
        "priority": "high",
        "snapshot": json.dumps({"summary": "a loop"}),
        "loop_key": None,
        "status": "open",
        "closure_reason": None,
        "closed_at": None,
        "created_by": "analyst",
    }
    values.update(overrides)
    return values


def add_case(conn, **overrides):
    return conn.execute(text(CASE_SQL + " RETURNING id"), case_values(**overrides)).scalar_one()


def two_companies_and_a_transaction(conn):
    seller, buyer = add_company(conn), add_company(conn)
    return seller, buyer, add_transaction(conn, seller, buyer)


# ---- the tables exist -------------------------------------------------------------------------


def test_every_new_table_exists(connection):
    found = {
        row[0]
        for row in connection.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        )
    }
    assert set(NEW_TABLES) <= found


# ---- cases ------------------------------------------------------------------------------------


def test_a_valid_case_is_stored_with_defaults(connection):
    case_id = add_case(connection)
    row = connection.execute(
        text(
            "SELECT status, created_by, is_synthetic, case_number, created_at, updated_at, closed_at, "
            "closure_reason FROM cases WHERE id = :id"
        ),
        {"id": case_id},
    ).one()
    assert row.status == "open"
    assert row.created_by == "analyst"
    assert row.is_synthetic is False
    assert row.case_number >= 1
    assert row.created_at is not None and row.updated_at is not None
    assert row.closed_at is None and row.closure_reason is None


def test_case_numbers_increase(connection):
    first = connection.execute(text(CASE_SQL + " RETURNING case_number"), case_values()).scalar_one()
    second = connection.execute(text(CASE_SQL + " RETURNING case_number"), case_values()).scalar_one()
    assert second > first


def test_a_case_number_cannot_be_set_by_hand(connection):
    refused(
        connection,
        "INSERT INTO cases (case_number, title, priority, finding_snapshot) "
        "VALUES (999, 'x', 'low', CAST('{}' AS jsonb))",
        match="case_number",
    )


@pytest.mark.parametrize(
    "overrides, rule",
    [
        ({"status": "archived"}, "ck_cases_status_valid"),
        ({"priority": "urgent"}, "ck_cases_priority_valid"),
        ({"title": ""}, "ck_cases_title_length"),
        ({"title": "   "}, "ck_cases_title_length"),
        ({"title": "x" * 201}, "ck_cases_title_length"),
        ({"created_by": ""}, "ck_cases_created_by_length"),
        ({"snapshot": "[]"}, "ck_cases_snapshot_is_object"),
        ({"loop_key": ""}, "ck_cases_loop_key_length"),
    ],
)
def test_invalid_case_values_are_rejected_by_the_database(connection, overrides, rule):
    refused(connection, CASE_SQL, case_values(**overrides), match=rule)


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "closed"},
        {"status": "closed", "closure_reason": "Resolved"},
        {"status": "closed", "closed_at": "2026-10-01T10:00:00+00:00"},
        {"status": "open", "closure_reason": "Resolved"},
        {"status": "in_review", "closed_at": "2026-10-01T10:00:00+00:00"},
    ],
)
def test_a_case_is_closed_only_with_both_a_reason_and_a_time(connection, overrides):
    refused(connection, CASE_SQL, case_values(**overrides), match="ck_cases_closed_consistency")


def test_a_properly_closed_case_is_accepted(connection):
    case_id = add_case(
        connection, status="closed", closure_reason="Evidence supports the trades", closed_at="2026-10-01T10:00:00+00:00"
    )
    status = connection.execute(text("SELECT status FROM cases WHERE id = :id"), {"id": case_id}).scalar_one()
    assert status == "closed"


def test_only_one_active_case_is_allowed_per_loop(connection):
    add_case(connection, loop_key="a>b>c")
    refused(connection, CASE_SQL, case_values(loop_key="a>b>c"), match="ix_cases_one_active_per_loop")
    refused(connection, CASE_SQL, case_values(loop_key="a>b>c", status="in_review"), match="ix_cases_one_active_per_loop")


def test_a_closed_case_does_not_block_a_new_case_for_the_same_loop(connection):
    add_case(
        connection,
        loop_key="d>e>f",
        status="closed",
        closure_reason="Closed earlier",
        closed_at="2026-10-01T10:00:00+00:00",
    )
    add_case(connection, loop_key="d>e>f")  # the new active case is accepted


def test_cases_without_a_loop_key_never_conflict(connection):
    add_case(connection)
    add_case(connection)


# ---- links to companies and transactions ------------------------------------------------------


def test_a_case_links_to_real_companies_in_loop_order(connection):
    case_id = add_case(connection)
    first, second = add_company(connection), add_company(connection)
    for position, company in enumerate((first, second)):
        connection.execute(
            text("INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, :p, :co)"),
            {"c": case_id, "p": position, "co": company},
        )
    rows = connection.execute(
        text("SELECT company_id FROM case_companies WHERE case_id = :c ORDER BY position"), {"c": case_id}
    ).all()
    assert [r[0] for r in rows] == [first, second]


def test_the_same_company_cannot_appear_twice_in_one_case(connection):
    case_id = add_case(connection)
    company = add_company(connection)
    sql = "INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, :p, :co)"
    connection.execute(text(sql), {"c": case_id, "p": 0, "co": company})
    refused(connection, sql, {"c": case_id, "p": 1, "co": company}, match="uq_case_companies_case_company")
    refused(connection, sql, {"c": case_id, "p": 0, "co": add_company(connection)}, match="pk_case_companies")


def test_a_case_cannot_link_a_company_that_does_not_exist_or_a_bad_position(connection):
    case_id = add_case(connection)
    sql = "INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, :p, :co)"
    refused(connection, sql, {"c": case_id, "p": 0, "co": uuid.uuid4()}, match="fk_case_companies_company_id_companies")
    refused(connection, sql, {"c": case_id, "p": 100, "co": add_company(connection)}, match="ck_case_companies_position_valid")


def test_a_company_that_a_case_relies_on_cannot_be_deleted(connection):
    case_id = add_case(connection)
    company = add_company(connection)
    connection.execute(
        text("INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, 0, :co)"),
        {"c": case_id, "co": company},
    )
    refused(connection, "DELETE FROM companies WHERE id = :id", {"id": company}, match="fk_case_companies_company_id_companies")


def test_a_case_with_links_cannot_be_deleted(connection):
    case_id = add_case(connection)
    connection.execute(
        text("INSERT INTO case_companies (case_id, position, company_id) VALUES (:c, 0, :co)"),
        {"c": case_id, "co": add_company(connection)},
    )
    refused(connection, "DELETE FROM cases WHERE id = :id", {"id": case_id}, match="fk_case_companies_case_id_cases")


def test_a_transaction_that_a_case_relies_on_cannot_be_deleted(connection):
    case_id = add_case(connection)
    _, _, transaction = two_companies_and_a_transaction(connection)
    sql = "INSERT INTO case_transactions (case_id, position, transaction_id) VALUES (:c, :p, :t)"
    connection.execute(text(sql), {"c": case_id, "p": 0, "t": transaction})
    refused(connection, sql, {"c": case_id, "p": 1, "t": transaction}, match="uq_case_transactions_case_transaction")
    refused(connection, sql, {"c": case_id, "p": 2, "t": uuid.uuid4()}, match="fk_case_transactions_transaction_id_transactions")
    refused(
        connection,
        "DELETE FROM transactions WHERE id = :id",
        {"id": transaction},
        match="fk_case_transactions_transaction_id_transactions",
    )


# ---- notes ------------------------------------------------------------------------------------


def add_note(conn, case_id, body="A note"):
    return conn.execute(
        text("INSERT INTO case_notes (case_id, body) VALUES (:c, :b) RETURNING id"), {"c": case_id, "b": body}
    ).scalar_one()


def test_a_valid_note_is_stored_with_defaults(connection):
    note_id = add_note(connection, add_case(connection))
    row = connection.execute(
        text("SELECT created_by, is_synthetic, created_at FROM case_notes WHERE id = :id"), {"id": note_id}
    ).one()
    assert row.created_by == "analyst"
    assert row.is_synthetic is False
    assert row.created_at is not None


@pytest.mark.parametrize("body", ["", "   ", "x" * 5001])
def test_blank_or_oversized_notes_are_rejected(connection, body):
    case_id = add_case(connection)
    refused(
        connection,
        "INSERT INTO case_notes (case_id, body) VALUES (:c, :b)",
        {"c": case_id, "b": body},
        match="ck_case_notes_body_length",
    )


def test_a_note_must_belong_to_a_real_case(connection):
    refused(
        connection,
        "INSERT INTO case_notes (case_id, body) VALUES (:c, 'orphan')",
        {"c": uuid.uuid4()},
        match="fk_case_notes_case_id_cases",
    )


def test_notes_are_append_only(connection):
    note_id = add_note(connection, add_case(connection))
    refused(connection, "UPDATE case_notes SET body = 'changed' WHERE id = :id", {"id": note_id}, match="case_notes is append-only")
    refused(connection, "DELETE FROM case_notes WHERE id = :id", {"id": note_id}, match="case_notes is append-only")
    refused(connection, "TRUNCATE case_notes", match="case_notes is append-only")


def test_a_case_with_notes_cannot_be_deleted(connection):
    case_id = add_case(connection)
    add_note(connection, case_id)
    refused(connection, "DELETE FROM cases WHERE id = :id", {"id": case_id}, match="fk_case_notes_case_id_cases")


# ---- evidence ---------------------------------------------------------------------------------

EVIDENCE_SQL = (
    "INSERT INTO case_evidence_items (case_id, transaction_id, kind, description, reference, received_on) "
    "VALUES (:c, :t, :kind, :description, :reference, :received_on)"
)


def evidence_values(case_id, **overrides):
    values = {
        "c": case_id,
        "t": None,
        "kind": "invoice",
        "description": "Invoice copy received from the supplier",
        "reference": "INV-D-202",
        "received_on": None,
    }
    values.update(overrides)
    return values


def test_evidence_about_the_case_as_a_whole_is_accepted_with_defaults(connection):
    case_id = add_case(connection)
    item_id = connection.execute(
        text(EVIDENCE_SQL + " RETURNING id"), evidence_values(case_id)
    ).scalar_one()
    row = connection.execute(
        text("SELECT created_by, is_synthetic, transaction_id FROM case_evidence_items WHERE id = :id"),
        {"id": item_id},
    ).one()
    assert row.created_by == "analyst"
    assert row.is_synthetic is False
    assert row.transaction_id is None


@pytest.mark.parametrize(
    "overrides, rule",
    [
        ({"kind": "photograph"}, "ck_case_evidence_items_kind_valid"),
        ({"description": ""}, "ck_case_evidence_items_description_length"),
        ({"description": "   "}, "ck_case_evidence_items_description_length"),
        ({"description": "x" * 2001}, "ck_case_evidence_items_description_length"),
        ({"reference": ""}, "ck_case_evidence_items_reference_length"),
        ({"reference": "x" * 201}, "ck_case_evidence_items_reference_length"),
    ],
)
def test_invalid_evidence_values_are_rejected_by_the_database(connection, overrides, rule):
    case_id = add_case(connection)
    refused(connection, EVIDENCE_SQL, evidence_values(case_id, **overrides), match=rule)


def test_evidence_may_point_at_a_transaction_that_belongs_to_the_case(connection):
    case_id = add_case(connection)
    _, _, transaction = two_companies_and_a_transaction(connection)
    connection.execute(
        text("INSERT INTO case_transactions (case_id, position, transaction_id) VALUES (:c, 0, :t)"),
        {"c": case_id, "t": transaction},
    )
    connection.execute(text(EVIDENCE_SQL), evidence_values(case_id, t=transaction))


def test_evidence_cannot_point_at_a_transaction_outside_the_case(connection):
    case_id = add_case(connection)
    _, _, outside = two_companies_and_a_transaction(connection)
    refused(
        connection,
        EVIDENCE_SQL,
        evidence_values(case_id, t=outside),
        match="fk_case_evidence_items_case_id_case_transactions",
    )


def test_evidence_is_append_only(connection):
    case_id = add_case(connection)
    item_id = connection.execute(text(EVIDENCE_SQL + " RETURNING id"), evidence_values(case_id)).scalar_one()
    refused(
        connection,
        "UPDATE case_evidence_items SET description = 'changed' WHERE id = :id",
        {"id": item_id},
        match="case_evidence_items is append-only",
    )
    refused(
        connection,
        "DELETE FROM case_evidence_items WHERE id = :id",
        {"id": item_id},
        match="case_evidence_items is append-only",
    )
    refused(connection, "TRUNCATE case_evidence_items", match="case_evidence_items is append-only")


def test_a_case_with_evidence_cannot_be_deleted(connection):
    case_id = add_case(connection)
    connection.execute(text(EVIDENCE_SQL), evidence_values(case_id))
    refused(connection, "DELETE FROM cases WHERE id = :id", {"id": case_id}, match="fk_case_evidence_items_case_id_cases")
