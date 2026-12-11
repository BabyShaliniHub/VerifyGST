import uuid
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.analysis.findings import TransactionFact, build_finding
from app.api.dependencies import get_connection
from app.cases import overview, service
from app.db.session import IntegrationState, check_database, get_engine
from app.graph.cycles import Cycle
from app.main import create_app

SECRET = "secret-host-7687"
NOW = datetime(2026, 10, 1, 10, 30, tzinfo=timezone.utc)
CASE_ID = uuid.uuid4()
Api = namedtuple("Api", "client connection")
Loop = namedtuple("Loop", "finding")


class FakeConnection:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def sample_overview():
    return overview.Overview(
        counts=overview.CaseCounts(total=3, active=2, closed=1, active_priority=2, with_gap=1),
        priority_cases=(
            overview.PriorityCase(CASE_ID, 7, "Trading loop: A -> B -> A", "in_review", "high", NOW, True),
        ),
        recent_activity=(
            overview.ActivityItem(
                uuid.uuid4(), NOW, "analyst", "case.status_changed",
                {"from": "open", "to": "in_review", "reason": "Starting the review"}, CASE_ID, 7, "Trading loop: A -> B -> A",
            ),
            overview.ActivityItem(
                uuid.uuid4(), NOW, "analyst", "case.note_added", {"note_id": "x"}, CASE_ID, 7, "Trading loop: A -> B -> A"
            ),
        ),
    )


@pytest.fixture
def api(monkeypatch):
    app = create_app()
    connection = FakeConnection()
    app.dependency_overrides[get_connection] = lambda: connection
    monkeypatch.setattr(overview, "load_overview", lambda conn, **kw: sample_overview())
    return Api(TestClient(app, raise_server_exceptions=False), connection)


def test_the_overview_has_the_agreed_shape_and_values(api):
    response = api.client.get("/api/v1/overview")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"counts", "priority_cases", "recent_activity"}
    assert body["counts"] == {"total": 3, "active": 2, "closed": 1, "active_priority": 2, "with_gap": 1}
    case = body["priority_cases"][0]
    assert case["id"] == str(CASE_ID) and case["case_reference"] == "CASE-0007"
    assert (case["status"], case["priority"], case["has_gap"]) == ("in_review", "high", True)


def test_recent_activity_is_in_plain_words_and_never_carries_note_text(api):
    activity = api.client.get("/api/v1/overview").json()["recent_activity"]
    assert activity[0]["title"] == "Status changed from open to in review"
    assert activity[0]["detail"] == "Reason: Starting the review"
    assert activity[1]["title"] == "Note added" and activity[1]["detail"] is None
    for item in activity:
        assert item["case_reference"] == "CASE-0007" and item["actor"] == "analyst"
        assert set(item) == {"id", "occurred_at", "actor", "case_id", "case_number", "case_reference", "case_title", "title", "detail"}


def test_an_overview_with_no_cases_is_all_zeros_not_an_error(api, monkeypatch):
    empty = overview.Overview(overview.CaseCounts(0, 0, 0, 0, 0), (), ())
    monkeypatch.setattr(overview, "load_overview", lambda conn, **kw: empty)
    response = api.client.get("/api/v1/overview")
    assert response.status_code == 200
    assert response.json() == {
        "counts": {"total": 0, "active": 0, "closed": 0, "active_priority": 0, "with_gap": 0},
        "priority_cases": [],
        "recent_activity": [],
    }


def test_an_unreachable_database_gives_503_in_the_new_error_shape_and_leaks_nothing(api, monkeypatch):
    def fail(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception(SECRET))

    monkeypatch.setattr(overview, "load_overview", fail)
    response = api.client.get("/api/v1/overview")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert SECRET not in response.text


def test_the_overview_only_reads_and_cannot_be_written_to(api):
    api.client.get("/api/v1/overview")
    assert api.connection.commits == 0
    assert api.client.post("/api/v1/overview", json={}).status_code == 405


# ---- the overview of real cases, from the real database ---------------------------------------


def make_loop(conn, size=3):
    companies = []
    for _ in range(size):
        unique = uuid.uuid4().hex[:10]
        companies.append(
            conn.execute(
                text("INSERT INTO companies (name, domain) VALUES (:n, :d) RETURNING id"),
                {"n": f"Overview Co {unique}", "d": f"overview-{unique}.example"},
            ).scalar_one()
        )
    transactions = [
        conn.execute(
            text(
                "INSERT INTO transactions (seller_company_id, buyer_company_id, invoice_reference, amount, "
                "currency, occurred_on, evidence_level) VALUES (:s, :b, :ref, 100000.00, 'INR', :d, 'partial') "
                "RETURNING id"
            ),
            {"s": companies[i], "b": companies[(i + 1) % size], "ref": f"REF-{i}", "d": date(2026, 9, 1) + timedelta(days=i)},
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
            occurred_on=date(2026, 9, 1) + timedelta(days=i),
            evidence_level="partial",
        )
        for i in range(size)
    }
    labels = {cid: f"Label {k}" for k, cid in enumerate(company_ids)}
    return Loop(build_finding(Cycle(company_ids, transaction_ids), facts, labels))


@pytest.fixture
def live():
    if check_database().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL is not available. Start it with: scripts\\test-up.ps1")
    with get_engine().connect() as connection:
        outer = connection.begin()
        app = create_app()
        app.dependency_overrides[get_connection] = lambda: connection  # reads only
        yield TestClient(app), connection
        outer.rollback()


def test_the_counts_follow_a_case_from_open_to_closed(live):
    client, connection = live
    before = client.get("/api/v1/overview").json()["counts"]

    loop = make_loop(connection)
    case = service.open_case_from_finding(connection, loop.finding).case
    service.add_note(connection, case.id, "A note for the overview")
    counts = client.get("/api/v1/overview").json()["counts"]
    priority = 1 if case.priority in ("high", "medium") else 0
    assert counts["total"] == before["total"] + 1
    assert counts["active"] == before["active"] + 1
    assert counts["closed"] == before["closed"]
    assert counts["active_priority"] == before["active_priority"] + priority
    assert counts["with_gap"] == before["with_gap"] + 1  # its transactions are recorded as partial

    service.change_status(connection, case.id, "closed", reason="Reviewed")
    closed = client.get("/api/v1/overview").json()["counts"]
    assert closed["active"] == before["active"] and closed["closed"] == before["closed"] + 1
    assert closed["active_priority"] == before["active_priority"]
    assert closed["with_gap"] == before["with_gap"] + 1  # a gap is still a gap after closing


def test_recent_activity_shows_the_newest_events_of_a_new_case(live):
    client, connection = live
    loop = make_loop(connection)
    case = service.open_case_from_finding(connection, loop.finding).case
    service.add_note(connection, case.id, "A note for the overview")
    body = client.get("/api/v1/overview").json()
    mine = [item for item in body["recent_activity"] if item["case_id"] == str(case.id)]
    assert {item["title"] for item in mine} == {"Case opened", "Note added"}
    assert all(item["case_reference"] == f"CASE-{case.case_number:04d}" for item in mine)
    assert "A note for the overview" not in str(body)  # note text is never in the activity
    assert len(body["recent_activity"]) <= 8


def test_the_priority_list_holds_only_active_higher_priority_cases_highest_first(live):
    client, _ = live
    cases = client.get("/api/v1/overview").json()["priority_cases"]
    assert len(cases) <= 5
    assert all(c["status"] != "closed" and c["priority"] in ("high", "medium") for c in cases)
    ranks = [0 if c["priority"] == "high" else 1 for c in cases]
    assert ranks == sorted(ranks)
