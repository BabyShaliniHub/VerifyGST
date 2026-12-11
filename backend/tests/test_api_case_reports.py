import csv
import io
import uuid
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.analysis.findings import TransactionFact, build_finding
from app.api.dependencies import get_connection
from app.cases import queries, report, service
from app.cases.queries import CaseCompanyRef, CaseDetail
from app.db.session import IntegrationState, check_database, get_engine
from app.graph.cycles import Cycle
from app.main import create_app

SECRET = "secret-host-7687"
NOW = datetime(2026, 10, 1, 10, 30, tzinfo=timezone.utc)
CASE_ID = uuid.uuid4()
Api = namedtuple("Api", "client connection")
Loop = namedtuple("Loop", "finding company_ids company_names transaction_ids")


class FakeConnection:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def minimal_detail():
    case = service.CaseRecord(
        id=CASE_ID,
        case_number=7,
        title="Trading loop: A -> B -> A",
        status="open",
        priority="medium",
        loop_key="k",
        closure_reason=None,
        created_by="analyst",
        is_synthetic=False,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    return CaseDetail(
        case=case,
        finding={},
        companies=(CaseCompanyRef(0, uuid.uuid4(), "A", False),),
        transactions=(),
        notes=(),
        evidence=(),
        history=(),
    )


@pytest.fixture
def api(monkeypatch):
    app = create_app()
    connection = FakeConnection()
    app.dependency_overrides[get_connection] = lambda: connection
    monkeypatch.setattr(queries, "get_case_detail", lambda conn, case_id: minimal_detail())
    return Api(TestClient(app, raise_server_exceptions=False), connection)


def raising(error):
    def fail(*args, **kwargs):
        raise error

    return fail


# ---- the endpoint, without a database ---------------------------------------------------------


def test_the_report_is_plain_text_by_default_and_downloads_as_a_named_file(api):
    response = api.client.get(f"/api/v1/cases/{CASE_ID}/report")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["content-disposition"] == 'attachment; filename="CASE-0007-report.txt"'
    assert "CASE-0007" in response.text
    assert response.text.startswith("VerifiGST case report")


def test_the_csv_report_has_a_byte_order_mark_and_its_own_file_name(api):
    response = api.client.get(f"/api/v1/cases/{CASE_ID}/report?format=csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == 'attachment; filename="CASE-0007-report.csv"'
    assert response.content.startswith(b"\xef\xbb\xbf")


def test_an_unknown_format_is_rejected_in_the_new_error_shape(api):
    response = api.client.get(f"/api/v1/cases/{CASE_ID}/report?format=pdf")
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert [item["field"] for item in error["details"]] == ["format"]


def test_a_malformed_case_id_is_rejected_in_the_new_error_shape(api):
    response = api.client.get("/api/v1/cases/not-a-uuid/report")
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"


def test_a_case_that_does_not_exist_has_no_report(api, monkeypatch):
    monkeypatch.setattr(queries, "get_case_detail", lambda conn, case_id: None)
    response = api.client.get(f"/api/v1/cases/{CASE_ID}/report")
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "case_not_found", "message": "The case does not exist."}}


def test_an_unreachable_database_gives_503_and_leaks_nothing(api, monkeypatch):
    error = OperationalError("SELECT 1", {}, Exception(SECRET))
    monkeypatch.setattr(queries, "get_case_detail", raising(error))
    response = api.client.get(f"/api/v1/cases/{CASE_ID}/report")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert SECRET not in response.text


def test_a_report_never_writes_anything(api):
    api.client.get(f"/api/v1/cases/{CASE_ID}/report")
    api.client.get(f"/api/v1/cases/{CASE_ID}/report?format=csv")
    assert api.connection.commits == 0


# ---- the report of a real case, from the real database ----------------------------------------


def make_loop(conn, size=3):
    names, companies = [], []
    for _ in range(size):
        unique = uuid.uuid4().hex[:10]
        names.append(f"Report Co {unique}")
        companies.append(
            conn.execute(
                text("INSERT INTO companies (name, domain) VALUES (:n, :d) RETURNING id"),
                {"n": names[-1], "d": f"report-{unique}.example"},
            ).scalar_one()
        )
    transactions = [
        conn.execute(
            text(
                "INSERT INTO transactions (seller_company_id, buyer_company_id, invoice_reference, amount, "
                "currency, occurred_on, evidence_level) VALUES (:s, :b, :ref, 100000.00, 'INR', :d, 'missing') "
                "RETURNING id"
            ),
            {
                "s": companies[i],
                "b": companies[(i + 1) % size],
                "ref": f"REF-{i}",
                "d": date(2026, 9, 1) + timedelta(days=i),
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
            occurred_on=date(2026, 9, 1) + timedelta(days=i),
            evidence_level="missing",
        )
        for i in range(size)
    }
    labels = {cid: f"Label {k}" for k, cid in enumerate(company_ids)}
    finding = build_finding(Cycle(company_ids, transaction_ids), facts, labels)
    return Loop(finding, companies, names, transactions)


@pytest.fixture
def live():
    if check_database().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL is not available. Start it with: scripts\\test-up.ps1")
    with get_engine().connect() as connection:
        outer = connection.begin()
        loop = make_loop(connection)
        case = service.open_case_from_finding(connection, loop.finding).case
        service.add_note(connection, case.id, "Called the supplier.\nNo reply yet.")
        service.add_evidence(
            connection,
            case.id,
            "invoice",
            "Invoice copy received",
            reference="INV-LIVE-1",
            transaction_id=loop.transaction_ids[0],
            received_on=date(2026, 9, 20),
        )
        service.change_status(connection, case.id, "in_review")
        app = create_app()
        app.dependency_overrides[get_connection] = lambda: connection  # reads only
        yield TestClient(app), case, loop, connection
        outer.rollback()


def test_the_text_report_of_a_real_case_shows_its_records_and_history(live):
    client, case, loop, _ = live
    response = client.get(f"/api/v1/cases/{case.id}/report")
    body = response.text
    assert response.status_code == 200
    assert f"Case: CASE-{case.case_number:04d}" in body
    for name in loop.company_names:
        assert name in body
    assert f"{loop.company_names[0]} to {loop.company_names[1]}: INR 100,000.00" in body
    assert "Called the supplier." in body and "No reply yet." in body
    assert "Invoice copy received" in body and "INV-LIVE-1" in body
    assert "Status: In review" in body
    assert "Case opened (3 companies, 3 transactions)" in body
    assert "Status changed from open to in review" in body
    assert "Evidence recorded as missing" in body  # the transactions were recorded without evidence


def test_the_csv_report_of_a_real_case_matches_its_ledger(live):
    client, case, _, connection = live
    response = client.get(f"/api/v1/cases/{case.id}/report?format=csv")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
    ledger = report.ledger_rows(queries.get_case_detail(connection, case.id))
    assert tuple(rows[0]) == report.CSV_HEADER
    assert len(rows) == len(ledger) + 1
    assert {row[1] for row in rows[1:]} == {"fact", "finding", "uncertain", "note", "evidence"}
    assert {row[0] for row in rows[1:]} == {f"CASE-{case.case_number:04d}"}


def test_a_real_case_that_does_not_exist_has_no_report(live):
    client, *_ = live
    assert client.get(f"/api/v1/cases/{uuid.uuid4()}/report").status_code == 404
