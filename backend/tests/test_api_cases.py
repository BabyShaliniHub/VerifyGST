import uuid
from collections import namedtuple
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import Neo4jError, ServiceUnavailable
from sqlalchemy.exc import OperationalError
from sqlalchemy import text

from app.analysis.findings import Finding
from app.analysis.service import FindingSet
from app.api.dependencies import get_connection, get_driver
from app.cases import queries, service
from app.cases.errors import CaseClosedError, CaseNotFound, CaseValidationError, InvalidStatusChange
from app.db.session import IntegrationState, check_database, get_engine
from app.graph.client import check_graph
from app.main import create_app
from app.seed.run import run_seed

SECRET = "secret-host-7687"
CASE_ID = uuid.uuid4()
NOW = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
Api = namedtuple("Api", "client connection")


class FakeConnection:
    """Stands in for the database connection. It only counts commits, and fails on anything else."""

    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


class FakeTimeout(Neo4jError):
    code = "Neo.ClientError.Transaction.TransactionTimedOut"


def raising(error):
    def fail(*args, **kwargs):
        raise error

    return fail


def case_record(**overrides):
    values = dict(
        id=uuid.uuid4(),
        case_number=7,
        title="Trading loop: A -> B -> C -> A",
        status="open",
        priority="high",
        loop_key="k",
        closure_reason=None,
        created_by="analyst",
        is_synthetic=False,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    values.update(overrides)
    return service.CaseRecord(**values)


def finding_for(company_ids):
    return Finding(
        company_ids=tuple(company_ids),
        company_names=tuple(f"Company {i}" for i in range(len(company_ids))),
        transaction_ids=tuple(str(uuid.uuid4()) for _ in company_ids),
        summary="A closed loop.",
        priority="high",
        priority_explanation="Ranks what to look at first.",
        signals=(),
        not_evaluated=(),
        disclaimer="An indicator, not proof.",
    )


@pytest.fixture
def api():
    app = create_app()
    connection = FakeConnection()
    app.dependency_overrides[get_connection] = lambda: connection
    app.dependency_overrides[get_driver] = lambda: object()
    return Api(TestClient(app, raise_server_exceptions=False), connection)


# ---- invalid requests: the new error shape, and nothing is committed --------------------------

TWO_IDS = [str(uuid.uuid4()), str(uuid.uuid4())]


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/api/v1/cases", {}),
        ("post", "/api/v1/cases", {"company_ids": []}),
        ("post", "/api/v1/cases", {"company_ids": [str(uuid.uuid4())]}),
        ("post", "/api/v1/cases", {"company_ids": ["a", "b"]}),
        ("post", "/api/v1/cases", {"company_ids": [str(uuid.uuid4()) for _ in range(9)]}),
        ("post", "/api/v1/cases", {"company_ids": TWO_IDS, "extra": 1}),
        ("post", f"/api/v1/cases/{CASE_ID}/notes", {}),
        ("post", f"/api/v1/cases/{CASE_ID}/notes", {"body": 5}),
        ("post", f"/api/v1/cases/{CASE_ID}/notes", {"body": "x" * 10_001}),
        ("post", f"/api/v1/cases/{CASE_ID}/notes", {"body": "ok", "extra": 1}),
        ("post", f"/api/v1/cases/{CASE_ID}/evidence", {"kind": "invoice"}),
        ("post", f"/api/v1/cases/{CASE_ID}/evidence", {"kind": "invoice", "description": "x", "transaction_id": "no"}),
        ("post", f"/api/v1/cases/{CASE_ID}/evidence", {"kind": "invoice", "description": "x", "received_on": "soon"}),
        ("post", f"/api/v1/cases/{CASE_ID}/status", {}),
        ("post", f"/api/v1/cases/{CASE_ID}/status", {"status": "closed", "unknown": True}),
        ("post", "/api/v1/cases/not-a-uuid/notes", {"body": "x"}),
        ("get", "/api/v1/cases/not-a-uuid", None),
        ("get", "/api/v1/cases?limit=0", None),
        ("get", "/api/v1/cases?limit=101", None),
        ("get", "/api/v1/cases?offset=-1", None),
        ("get", "/api/v1/cases?status=archived", None),
    ],
)
def test_invalid_requests_get_422_in_the_new_error_shape_and_commit_nothing(api, method, path, body):
    if method == "get":
        response = api.client.get(path)
    else:
        response = api.client.post(path, json=body)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["details"] and all({"field", "message"} <= set(item) for item in error["details"])
    assert "x" * 50 not in response.text  # the input is never echoed back
    assert api.connection.commits == 0


# ---- case errors become typed API errors ------------------------------------------------------


@pytest.mark.parametrize(
    "error, status_code, code",
    [
        (CaseNotFound("The case does not exist."), 404, "case_not_found"),
        (CaseClosedError("The case is closed. Reopen it before adding to it."), 409, "case_closed"),
        (InvalidStatusChange("A closed case must be reopened first."), 409, "invalid_status_change"),
        (CaseValidationError("The note must not be empty."), 422, "invalid_request"),
    ],
)
@pytest.mark.parametrize(
    "path, body, function",
    [
        (f"/api/v1/cases/{CASE_ID}/notes", {"body": "text"}, "add_note"),
        (f"/api/v1/cases/{CASE_ID}/evidence", {"kind": "invoice", "description": "text"}, "add_evidence"),
        (f"/api/v1/cases/{CASE_ID}/status", {"status": "closed", "reason": "r"}, "change_status"),
    ],
)
def test_case_errors_become_typed_api_errors_with_their_own_fixed_message(
    api, monkeypatch, error, status_code, code, path, body, function
):
    monkeypatch.setattr(service, function, raising(error))
    response = api.client.post(path, json=body)
    assert response.status_code == status_code
    assert response.json() == {"error": {"code": code, "message": str(error)}}
    assert api.connection.commits == 0


def test_a_case_that_does_not_exist_gives_404_on_the_detail_endpoint(api, monkeypatch):
    monkeypatch.setattr(queries, "get_case_detail", lambda connection, case_id: None)
    response = api.client.get(f"/api/v1/cases/{CASE_ID}")
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "case_not_found", "message": "The case does not exist."}}


def test_an_unreachable_database_gives_503_for_every_case_endpoint_and_leaks_nothing(api, monkeypatch):
    error = OperationalError("SELECT 1", {}, Exception(SECRET))
    monkeypatch.setattr(queries, "list_cases", raising(error))
    monkeypatch.setattr(queries, "get_case_detail", raising(error))
    monkeypatch.setattr(service, "add_note", raising(error))
    requests = [
        ("get", "/api/v1/cases", None),
        ("get", f"/api/v1/cases/{CASE_ID}", None),
        ("post", f"/api/v1/cases/{CASE_ID}/notes", {"body": "text"}),
    ]
    for method, path, body in requests:
        response = api.client.get(path) if method == "get" else api.client.post(path, json=body)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"
        assert SECRET not in response.text
    assert api.connection.commits == 0


@pytest.mark.parametrize(
    "error, status_code, code",
    [
        (ServiceUnavailable(SECRET), 503, "graph_unavailable"),
        (FakeTimeout(SECRET), 504, "search_timeout"),
    ],
)
def test_a_graph_failure_while_opening_a_case_is_reported_safely(api, monkeypatch, error, status_code, code):
    monkeypatch.setattr("app.api.cases.analyse_cycles", raising(error))
    response = api.client.post("/api/v1/cases", json={"company_ids": TWO_IDS})
    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert SECRET not in response.text
    assert api.connection.commits == 0


# ---- opening a case: the server finds the loop itself -----------------------------------------


def three_sorted_ids():
    return sorted(str(uuid.uuid4()) for _ in range(3))


def test_a_loop_the_system_did_not_find_cannot_be_opened(api, monkeypatch):
    monkeypatch.setattr("app.api.cases.analyse_cycles", lambda *a, **k: FindingSet((), False, 3, 3))
    monkeypatch.setattr(service, "open_case_from_finding", raising(AssertionError("must not be called")))
    response = api.client.post("/api/v1/cases", json={"company_ids": three_sorted_ids()})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "loop_not_found"
    assert api.connection.commits == 0


def test_a_search_that_hit_its_limit_cannot_confirm_a_missing_loop(api, monkeypatch):
    monkeypatch.setattr("app.api.cases.analyse_cycles", lambda *a, **k: FindingSet((), True, 3, 3))
    response = api.client.post("/api/v1/cases", json={"company_ids": three_sorted_ids()})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "search_limit_reached"


def test_the_server_searches_only_for_the_length_of_the_loop_and_uses_its_own_finding(api, monkeypatch):
    ids = three_sorted_ids()
    finding = finding_for(ids)
    captured = {}

    def fake_analyse(connection, driver, **kwargs):
        captured["search"] = kwargs
        return FindingSet((finding,), False, 3, 3)

    def fake_open(connection, found):
        captured["finding"] = found
        return service.OpenResult(case_record(), created=True)

    monkeypatch.setattr("app.api.cases.analyse_cycles", fake_analyse)
    monkeypatch.setattr(service, "open_case_from_finding", fake_open)
    response = api.client.post("/api/v1/cases", json={"company_ids": ids})
    assert response.status_code == 201
    assert response.json()["created"] is True
    assert response.json()["case"]["case_number"] == 7
    assert captured["search"]["min_length"] == captured["search"]["max_length"] == 3
    assert captured["finding"] is finding  # the server's finding, never a client-supplied one
    assert api.connection.commits == 1


def test_the_same_loop_sent_from_another_starting_company_is_still_found(api, monkeypatch):
    first, second, third = three_sorted_ids()
    finding = finding_for([first, second, third])
    monkeypatch.setattr("app.api.cases.analyse_cycles", lambda *a, **k: FindingSet((finding,), False, 3, 3))
    monkeypatch.setattr(service, "open_case_from_finding", lambda c, f: service.OpenResult(case_record(), True))
    assert api.client.post("/api/v1/cases", json={"company_ids": [second, third, first]}).status_code == 201


def test_the_same_companies_in_the_opposite_direction_are_a_different_loop(api, monkeypatch):
    first, second, third = three_sorted_ids()
    finding = finding_for([first, second, third])
    monkeypatch.setattr("app.api.cases.analyse_cycles", lambda *a, **k: FindingSet((finding,), False, 3, 3))
    response = api.client.post("/api/v1/cases", json={"company_ids": [third, second, first]})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "loop_not_found"


def test_opening_a_loop_that_already_has_an_active_case_returns_it_with_status_200(api, monkeypatch):
    ids = three_sorted_ids()
    monkeypatch.setattr("app.api.cases.analyse_cycles", lambda *a, **k: FindingSet((finding_for(ids),), False, 3, 3))
    monkeypatch.setattr(service, "open_case_from_finding", lambda c, f: service.OpenResult(case_record(), False))
    response = api.client.post("/api/v1/cases", json={"company_ids": ids})
    assert response.status_code == 200
    assert response.json()["created"] is False


# ---- success shapes ---------------------------------------------------------------------------


def test_adding_a_note_returns_201_and_commits_once(api, monkeypatch):
    note = service.NoteRecord(id=uuid.uuid4(), case_id=CASE_ID, body="Called the supplier", created_by="analyst", created_at=NOW)
    monkeypatch.setattr(service, "add_note", lambda connection, case_id, body: note)
    response = api.client.post(f"/api/v1/cases/{CASE_ID}/notes", json={"body": "Called the supplier"})
    assert response.status_code == 201
    assert response.json()["body"] == "Called the supplier"
    assert response.json()["created_by"] == "analyst"
    assert api.connection.commits == 1


def test_changing_the_status_returns_the_updated_case_and_commits_once(api, monkeypatch):
    seen = {}

    def fake_change(connection, case_id, new_status, *, reason=None):
        seen.update(status=new_status, reason=reason)
        return case_record(status="closed", closure_reason=reason, closed_at=NOW)

    monkeypatch.setattr(service, "change_status", fake_change)
    response = api.client.post(f"/api/v1/cases/{CASE_ID}/status", json={"status": "closed", "reason": "Done"})
    assert response.status_code == 200
    assert response.json()["status"] == "closed" and response.json()["closure_reason"] == "Done"
    assert seen == {"status": "closed", "reason": "Done"}
    assert api.connection.commits == 1


# ---- the whole flow against the real databases ------------------------------------------------


class NoCommit:
    """Lets the API's own commit calls pass without ending the test's outer transaction, so
    nothing a test does is ever kept."""

    def __init__(self, connection):
        self._connection = connection

    def commit(self):
        pass

    def __getattr__(self, name):
        return getattr(self._connection, name)


def committed_case_count():
    with get_engine().connect() as connection:
        return connection.execute(text("SELECT count(*) FROM cases")).scalar_one()


@pytest.fixture(scope="module")
def seeded():
    if (
        check_database().state is not IntegrationState.CONNECTED
        or check_graph().state is not IntegrationState.CONNECTED
    ):
        pytest.skip("PostgreSQL and Neo4j must both be running. Start them with: scripts\\test-up.ps1")
    return run_seed(audit=False)


@pytest.fixture
def live(seeded):
    before = committed_case_count()
    with get_engine().connect() as connection:
        outer = connection.begin()
        app = create_app()
        # Real cases may already exist in the database. Close them inside this test's own transaction,
        # which is always rolled back, so the seeded loops are free for the test to open.
        connection.execute(
            text(
                "UPDATE cases SET status = 'closed', closure_reason = 'closed for test isolation', "
                "closed_at = now() WHERE status <> 'closed'"
            )
        )
        app.dependency_overrides[get_connection] = lambda: NoCommit(connection)
        yield TestClient(app)
        outer.rollback()
    assert committed_case_count() == before  # the test kept nothing


def loop_named(client, names):
    for finding in client.get("/api/v1/findings").json()["findings"]:
        if {c["name"] for c in finding["companies"]} == names:
            return finding
    raise AssertionError(f"no loop with {names}")


HIGH_LOOP = {"Dune Textiles", "Elm Packaging", "Fern Agro"}
LOW_LOOP = {"Alder Traders", "Birch Metals", "Cedar Logistics"}


def open_loop(client, names=HIGH_LOOP):
    finding = loop_named(client, names)
    ids = [c["id"] for c in finding["companies"]]
    return client.post("/api/v1/cases", json={"company_ids": ids}), finding, ids


def test_a_case_is_opened_once_per_loop_whichever_company_the_request_starts_from(live):
    response, finding, ids = open_loop(live)
    assert response.status_code == 201
    body = response.json()
    assert body["created"] is True
    assert body["case"]["status"] == "open"
    assert body["case"]["priority"] == "high"
    assert body["case"]["is_synthetic"] is True
    assert body["case"]["created_by"] == "analyst"
    assert body["case"]["loop_key"] == ">".join(ids)

    again = live.post("/api/v1/cases", json={"company_ids": ids})
    assert again.status_code == 200 and again.json()["created"] is False
    assert again.json()["case"]["id"] == body["case"]["id"]

    rotated = live.post("/api/v1/cases", json={"company_ids": ids[1:] + ids[:1]})
    assert rotated.status_code == 200
    assert rotated.json()["case"]["id"] == body["case"]["id"]


def test_two_different_loops_get_two_different_cases(live):
    high, _, _ = open_loop(live, HIGH_LOOP)
    low, _, _ = open_loop(live, LOW_LOOP)
    assert high.json()["case"]["id"] != low.json()["case"]["id"]
    assert low.json()["case"]["priority"] == "low"


def test_loops_that_do_not_exist_cannot_be_opened(live):
    invented = live.post("/api/v1/cases", json={"company_ids": [str(uuid.uuid4()) for _ in range(3)]})
    assert invented.status_code == 404 and invented.json()["error"]["code"] == "loop_not_found"
    companies = live.get("/api/v1/graph").json()["companies"][:2]
    not_a_loop = live.post("/api/v1/cases", json={"company_ids": [c["id"] for c in companies]})
    assert not_a_loop.status_code == 404


def test_the_detail_shows_the_loop_the_saved_finding_and_the_history(live):
    response, finding, ids = open_loop(live)
    case_id = response.json()["case"]["id"]
    detail = live.get(f"/api/v1/cases/{case_id}").json()
    assert [c["id"] for c in detail["companies"]] == ids
    assert [c["name"] for c in detail["companies"]] == [c["name"] for c in finding["companies"]]
    assert [t["id"] for t in detail["transactions"]] == finding["transaction_ids"]
    assert all(isinstance(t["amount"], str) for t in detail["transactions"])
    assert detail["finding"]["summary"] == finding["summary"]
    assert detail["notes"] == [] and detail["evidence"] == []
    assert [h["action"] for h in detail["history"]] == ["case.opened"]
    assert detail["history"][0]["actor"] == "analyst"


def test_notes_and_evidence_are_added_and_counted(live):
    response, finding, _ = open_loop(live)
    case_id = response.json()["case"]["id"]

    note = live.post(f"/api/v1/cases/{case_id}/notes", json={"body": "  Asked the supplier for the invoice  "})
    assert note.status_code == 201 and note.json()["body"] == "Asked the supplier for the invoice"

    evidence = live.post(
        f"/api/v1/cases/{case_id}/evidence",
        json={
            "kind": "invoice",
            "description": "Invoice copy received",
            "reference": "INV-D-202",
            "transaction_id": finding["transaction_ids"][1],
            "received_on": "2026-09-20",
        },
    )
    assert evidence.status_code == 201
    assert evidence.json()["transaction_id"] == finding["transaction_ids"][1]
    assert evidence.json()["received_on"] == "2026-09-20"

    elsewhere = loop_named(live, LOW_LOOP)["transaction_ids"][0]
    refused = live.post(
        f"/api/v1/cases/{case_id}/evidence",
        json={"kind": "invoice", "description": "Not part of this case", "transaction_id": elsewhere},
    )
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_request"

    detail = live.get(f"/api/v1/cases/{case_id}").json()
    assert len(detail["notes"]) == 1 and len(detail["evidence"]) == 1
    listed = next(c for c in live.get("/api/v1/cases?limit=100").json()["cases"] if c["id"] == case_id)
    assert (listed["note_count"], listed["evidence_count"]) == (1, 1)


def test_the_status_moves_follow_the_rules_and_the_history_keeps_the_reasons(live):
    response, _, _ = open_loop(live)
    case_id = response.json()["case"]["id"]
    status_url = f"/api/v1/cases/{case_id}/status"

    assert live.post(status_url, json={"status": "in_review"}).json()["status"] == "in_review"
    no_reason = live.post(status_url, json={"status": "closed"})
    assert no_reason.status_code == 422 and no_reason.json()["error"]["code"] == "invalid_request"

    closed = live.post(status_url, json={"status": "closed", "reason": "Documents confirm the trades"})
    assert closed.status_code == 200
    assert closed.json()["closure_reason"] == "Documents confirm the trades"
    assert closed.json()["closed_at"] is not None

    late_note = live.post(f"/api/v1/cases/{case_id}/notes", json={"body": "Too late"})
    assert late_note.status_code == 409 and late_note.json()["error"]["code"] == "case_closed"
    back_to_review = live.post(status_url, json={"status": "in_review", "reason": "Look again"})
    assert back_to_review.status_code == 409
    assert back_to_review.json()["error"]["code"] == "invalid_status_change"

    reopened = live.post(status_url, json={"status": "open", "reason": "New documents arrived"})
    assert reopened.status_code == 200
    assert reopened.json()["closure_reason"] is None and reopened.json()["closed_at"] is None

    history = live.get(f"/api/v1/cases/{case_id}").json()["history"]
    reasons = sorted(h["details"]["reason"] for h in history if "reason" in h["details"])
    assert reasons == ["Documents confirm the trades", "New documents arrived"]


def test_the_list_shows_cases_newest_first_with_filters_and_paging(live):
    high, _, _ = open_loop(live, HIGH_LOOP)
    low, _, _ = open_loop(live, LOW_LOOP)
    high_id, low_id = high.json()["case"]["id"], low.json()["case"]["id"]
    live.post(f"/api/v1/cases/{low_id}/status", json={"status": "closed", "reason": "Reviewed"})

    everything = live.get("/api/v1/cases?limit=100").json()
    ids = [c["id"] for c in everything["cases"]]
    assert ids.index(low_id) < ids.index(high_id)  # opened second, so listed first
    assert everything["total"] >= 2 and everything["limit"] == 100 and everything["offset"] == 0

    open_ids = {c["id"] for c in live.get("/api/v1/cases?status=open&limit=100").json()["cases"]}
    closed_ids = {c["id"] for c in live.get("/api/v1/cases?status=closed&limit=100").json()["cases"]}
    assert high_id in open_ids and low_id not in open_ids
    assert low_id in closed_ids and high_id not in closed_ids

    page = live.get("/api/v1/cases?limit=1").json()
    assert len(page["cases"]) == 1 and page["total"] == everything["total"]


def test_a_case_that_does_not_exist_gives_404_everywhere(live):
    missing = uuid.uuid4()
    for response in (
        live.get(f"/api/v1/cases/{missing}"),
        live.post(f"/api/v1/cases/{missing}/notes", json={"body": "orphan"}),
        live.post(f"/api/v1/cases/{missing}/status", json={"status": "closed", "reason": "x"}),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "case_not_found"
