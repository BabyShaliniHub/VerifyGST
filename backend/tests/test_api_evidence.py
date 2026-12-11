import uuid
from collections import namedtuple
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.analysis.findings import TransactionFact, build_finding
from app.api.dependencies import get_connection
from app.cases import evidence_ledger, service
from app.cases.report import LedgerRow
from app.db.session import IntegrationState, check_database, get_engine
from app.graph.cycles import Cycle
from app.main import create_app

SECRET = "secret-host-7687"
CASE_ID = uuid.uuid4()
Api = namedtuple("Api", "client connection")
Loop = namedtuple("Loop", "finding transaction_ids")

FIELDS = {
    "id", "case_id", "case_reference", "case_title", "case_status", "is_synthetic", "case_has_gap",
    "category", "subject", "check", "result", "explanation", "limitations", "source",
    "source_available", "recorded_at", "recorded_by",
}


class FakeConnection:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def sample_ledger():
    def record(index, category, gap):
        row = LedgerRow(
            category=category,
            subject="Transaction 1 of 3",
            check="Transaction record",
            result=f"Result {index}",
            explanation="Explained",
            limitations="Limited",
            source="Transaction record in the VerifiGST database",
            source_available=True,
            recorded_at="2026-10-01 10:30 UTC",
            recorded_by="analyst",
        )
        return evidence_ledger.LedgerRecord(
            id=f"CASE-0007:{category}:{index}",
            case_id=CASE_ID,
            case_reference="CASE-0007",
            case_title="Trading loop: A -> B -> A",
            case_status="in_review",
            is_synthetic=True,
            case_has_gap=gap,
            row=row,
        )

    return evidence_ledger.Ledger((record(1, "fact", True), record(1, "note", True)), 1, 4)


@pytest.fixture
def api(monkeypatch):
    app = create_app()
    connection = FakeConnection()
    app.dependency_overrides[get_connection] = lambda: connection
    monkeypatch.setattr(evidence_ledger, "load_ledger", lambda conn, **kw: sample_ledger())
    return Api(TestClient(app, raise_server_exceptions=False), connection)


def test_the_evidence_list_has_the_agreed_shape(api):
    response = api.client.get("/api/v1/evidence")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"records", "cases_included", "cases_total"}
    assert (body["cases_included"], body["cases_total"]) == (1, 4)
    assert [r["id"] for r in body["records"]] == ["CASE-0007:fact:1", "CASE-0007:note:1"]
    for record in body["records"]:
        assert set(record) == FIELDS
    first = body["records"][0]
    assert first["case_id"] == str(CASE_ID) and first["case_status"] == "in_review"
    assert first["case_has_gap"] is True and first["is_synthetic"] is True
    assert first["recorded_at"] == "2026-10-01 10:30 UTC" and first["recorded_by"] == "analyst"


def test_an_empty_ledger_is_an_empty_list_not_an_error(api, monkeypatch):
    monkeypatch.setattr(evidence_ledger, "load_ledger", lambda conn, **kw: evidence_ledger.Ledger((), 0, 0))
    response = api.client.get("/api/v1/evidence")
    assert response.status_code == 200
    assert response.json() == {"records": [], "cases_included": 0, "cases_total": 0}


def test_an_unreachable_database_gives_503_in_the_new_error_shape_and_leaks_nothing(api, monkeypatch):
    def fail(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception(SECRET))

    monkeypatch.setattr(evidence_ledger, "load_ledger", fail)
    response = api.client.get("/api/v1/evidence")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert SECRET not in response.text


def test_the_evidence_list_only_reads(api):
    api.client.get("/api/v1/evidence")
    assert api.connection.commits == 0


def test_writing_to_the_evidence_list_is_not_allowed(api):
    assert api.client.post("/api/v1/evidence", json={}).status_code == 405


# ---- the ledger of real cases, from the real database -----------------------------------------


def make_loop(conn, size=3):
    companies = []
    for _ in range(size):
        unique = uuid.uuid4().hex[:10]
        companies.append(
            conn.execute(
                text("INSERT INTO companies (name, domain) VALUES (:n, :d) RETURNING id"),
                {"n": f"Ledger Co {unique}", "d": f"ledger-{unique}.example"},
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
    return Loop(build_finding(Cycle(company_ids, transaction_ids), facts, labels), transaction_ids)


@pytest.fixture
def live():
    if check_database().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL is not available. Start it with: scripts\\test-up.ps1")
    with get_engine().connect() as connection:
        outer = connection.begin()
        loop = make_loop(connection)
        case = service.open_case_from_finding(connection, loop.finding).case
        service.add_note(connection, case.id, "A note for the ledger")
        service.add_evidence(
            connection, case.id, "invoice", "Invoice for the ledger", reference="INV-LEDGER-1",
            transaction_id=loop.transaction_ids[0],
        )
        app = create_app()
        app.dependency_overrides[get_connection] = lambda: connection  # reads only
        yield TestClient(app), case
        outer.rollback()


def test_the_ledger_of_real_cases_includes_a_new_case_in_every_category(live):
    client, case = live
    body = client.get("/api/v1/evidence").json()
    mine = [r for r in body["records"] if r["case_id"] == str(case.id)]
    assert {r["category"] for r in mine} == {"fact", "finding", "uncertain", "note", "evidence"}
    assert all(r["case_has_gap"] is True for r in mine)  # its transactions are recorded as partial
    assert any(r["result"] == "A note for the ledger" for r in mine if r["category"] == "note")
    assert any("Invoice for the ledger" == r["result"] for r in mine if r["category"] == "evidence")
    assert body["cases_included"] >= 1 and body["cases_total"] >= body["cases_included"]


def test_record_ids_are_unique_across_all_cases(live):
    client, _ = live
    ids = [r["id"] for r in client.get("/api/v1/evidence").json()["records"]]
    assert len(set(ids)) == len(ids)
