import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from app.cases import evidence_ledger, queries, report
from app.cases.queries import CaseCompanyRef, CaseDetail, CaseTransactionRef
from app.cases.service import CaseRecord, NoteRecord

NOW = datetime(2026, 10, 1, 10, 30, tzinfo=timezone.utc)
FINDING = {
    "summary": "A closed loop.",
    "priority_explanation": "Ranks what to look at first.",
    "signals": [
        {"code": "s1", "title": "Signal one", "observed": "Seen", "may_indicate": "Maybe", "does_not_prove": "Not proof"},
        {"code": "s2", "title": "Signal two", "observed": "Seen", "may_indicate": "Maybe", "does_not_prove": "Not proof"},
    ],
    "not_evaluated": [],
    "checks": [],
    "disclaimer": "An indicator, not proof.",
    "captured_at": "2026-10-01T10:00:00+00:00",
}


def make_detail(case_number=7, levels=("complete", "complete"), notes=1, synthetic=True, status="open"):
    case_id = uuid.uuid4()
    a, b = uuid.uuid4(), uuid.uuid4()
    case = CaseRecord(
        id=case_id,
        case_number=case_number,
        title=f"Trading loop {case_number}",
        status=status,
        priority="high",
        loop_key="k",
        closure_reason=None,
        created_by="analyst",
        is_synthetic=synthetic,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    transactions = tuple(
        CaseTransactionRef(i, uuid.uuid4(), (a, b)[i], (b, a)[i], f"INV-{i}", Decimal("100000.00"), "INR", date(2026, 9, 10 + i), level)
        for i, level in enumerate(levels)
    )
    return CaseDetail(
        case=case,
        finding=FINDING,
        companies=(CaseCompanyRef(0, a, "Alder", True), CaseCompanyRef(1, b, "Birch", True)),
        transactions=transactions,
        notes=tuple(NoteRecord(uuid.uuid4(), case_id, f"Note {i}", "analyst", NOW) for i in range(notes)),
        evidence=(),
        history=(),
    )


def test_every_record_has_a_readable_unique_id_counted_within_its_category():
    records = evidence_ledger.records_for_case(make_detail(notes=2))
    ids = [r.id for r in records]
    assert len(set(ids)) == len(ids)
    assert "CASE-0007:fact:1" in ids and "CASE-0007:fact:2" in ids
    assert "CASE-0007:finding:3" in ids  # the loop, then two signals
    assert "CASE-0007:note:1" in ids and "CASE-0007:note:2" in ids


def test_records_are_the_rows_of_the_case_report_in_the_same_order():
    detail = make_detail()
    assert [r.row for r in evidence_ledger.records_for_case(detail)] == list(report.ledger_rows(detail))


def test_every_record_carries_its_case():
    detail = make_detail(case_number=12, status="in_review", synthetic=False)
    for record in evidence_ledger.records_for_case(detail):
        assert record.case_id == detail.case.id
        assert record.case_reference == "CASE-0012"
        assert record.case_title == "Trading loop 12"
        assert record.case_status == "in_review"
        assert record.is_synthetic is False


def test_a_case_has_a_gap_when_any_transaction_evidence_is_missing_or_partial():
    assert all(r.case_has_gap for r in evidence_ledger.records_for_case(make_detail(levels=("complete", "partial"))))
    assert all(r.case_has_gap for r in evidence_ledger.records_for_case(make_detail(levels=("missing", "complete"))))
    assert not any(r.case_has_gap for r in evidence_ledger.records_for_case(make_detail(levels=("complete", "complete"))))


def test_the_loader_lists_the_newest_case_first_and_reports_how_many_cases_it_left_out(monkeypatch):
    newest, older = make_detail(case_number=2), make_detail(case_number=1)
    details = {newest.case.id: newest, older.case.id: older}
    asked = {}

    def fake_list(connection, *, status=None, limit=25, offset=0):
        asked["limit"] = limit
        items = tuple(queries.CaseListItem(d.case, 0, 0) for d in (newest, older))
        return queries.CaseList(items, 250)

    monkeypatch.setattr(queries, "list_cases", fake_list)
    monkeypatch.setattr(queries, "get_case_detail", lambda connection, case_id: details[case_id])
    ledger = evidence_ledger.load_ledger(object())
    assert asked["limit"] == evidence_ledger.MAX_CASES == 100
    assert (ledger.cases_included, ledger.cases_total) == (2, 250)
    references = [r.case_reference for r in ledger.records]
    assert references[0] == "CASE-0002" and references[-1] == "CASE-0001"
    assert references == sorted(references, reverse=True)


def test_the_loader_skips_a_case_that_disappeared_and_counts_only_those_it_read(monkeypatch):
    kept, gone = make_detail(case_number=2), make_detail(case_number=1)
    monkeypatch.setattr(
        queries, "list_cases",
        lambda connection, **kw: queries.CaseList(tuple(queries.CaseListItem(d.case, 0, 0) for d in (kept, gone)), 2),
    )
    monkeypatch.setattr(queries, "get_case_detail", lambda connection, case_id: kept if case_id == kept.case.id else None)
    ledger = evidence_ledger.load_ledger(object())
    assert ledger.cases_included == 1 and {r.case_reference for r in ledger.records} == {"CASE-0002"}


def test_with_no_cases_the_ledger_is_empty(monkeypatch):
    monkeypatch.setattr(queries, "list_cases", lambda connection, **kw: queries.CaseList((), 0))
    ledger = evidence_ledger.load_ledger(object())
    assert ledger.records == () and (ledger.cases_included, ledger.cases_total) == (0, 0)
