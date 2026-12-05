import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.cases import report
from app.cases.queries import CaseCompanyRef, CaseDetail, CaseTransactionRef, HistoryItem
from app.cases.service import CaseRecord, EvidenceRecord, NoteRecord

NOW = datetime(2026, 10, 1, 10, 30, tzinfo=timezone.utc)
A, B, C = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
T1, T2, T3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
CASE_ID = uuid.uuid4()

FINDING = {
    "summary": "3 companies trade in a closed loop: Alder Traders -> Birch Metals -> Cedar Logistics -> Alder Traders.",
    "priority": "high",
    "priority_explanation": "Review priority ranks which loops to look at first. It is not a probability.",
    "signals": [
        {
            "code": "evidence_gaps",
            "title": "Evidence is missing or incomplete",
            "observed": "Evidence recorded for the 3 transactions: 1 missing, 1 partial, 1 complete.",
            "may_indicate": "Without supporting invoices the trades cannot be checked.",
            "does_not_prove": "Missing evidence can simply mean the documents have not been uploaded yet.",
        },
        {
            "code": "tight_timing",
            "title": "The whole loop closes within days",
            "observed": "All 3 transactions fall within 2 day(s).",
            "may_indicate": "A loop that closes within days leaves little time for goods to move.",
            "does_not_prove": "Fast turnaround is normal in some trades.",
        },
    ],
    "not_evaluated": [{"code": "similar_amounts", "reason": "The transactions use different currencies."}],
    "checks": [
        {"code": "evidence_gaps", "title": "Evidence is missing or incomplete", "result": "triggered"},
        {"code": "similar_amounts", "title": "The amounts barely change", "result": "not_evaluated"},
    ],
    "disclaimer": "This is an indicator for human review, not proof of fraud.",
    "captured_at": "2026-10-01T10:00:00+00:00",
}

QUIET_FINDING = {
    "summary": "3 companies trade in a closed loop.",
    "priority": "low",
    "priority_explanation": "Ranks what to look at first.",
    "signals": [],
    "not_evaluated": [],
    "checks": [{"code": f"c{i}", "title": f"Check {i}", "result": "not_triggered"} for i in range(4)],
    "disclaimer": "An indicator, not proof.",
    "captured_at": "2026-10-01T10:00:00+00:00",
}


def record(**overrides):
    values = dict(
        id=CASE_ID,
        case_number=7,
        title="Trading loop: Alder Traders -> Birch Metals -> Cedar Logistics -> Alder Traders",
        status="open",
        priority="high",
        loop_key="k",
        closure_reason=None,
        created_by="analyst",
        is_synthetic=True,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )
    values.update(overrides)
    return CaseRecord(**values)


def transaction(position, transaction_id, seller, buyer, amount, reference, level):
    return CaseTransactionRef(
        position=position,
        id=transaction_id,
        seller_id=seller,
        buyer_id=buyer,
        invoice_reference=reference,
        amount=Decimal(amount),
        currency="INR",
        occurred_on=date(2026, 9, 10 + position),
        evidence_level=level,
    )


def detail(**overrides):
    values = dict(
        case=record(),
        finding=FINDING,
        companies=(
            CaseCompanyRef(0, A, "Alder Traders", True),
            CaseCompanyRef(1, B, "Birch Metals", True),
            CaseCompanyRef(2, C, "Cedar Logistics", True),
        ),
        transactions=(
            transaction(0, T1, A, B, "1250000.00", "INV-1", "complete"),
            transaction(1, T2, B, C, "1180000.00", "INV-2", "partial"),
            transaction(2, T3, C, A, "1300000.00", None, "missing"),
        ),
        notes=(NoteRecord(uuid.uuid4(), CASE_ID, "Called the supplier.\nNo reply yet.", "analyst", NOW),),
        evidence=(
            EvidenceRecord(
                uuid.uuid4(), CASE_ID, T2, "invoice", "Invoice copy received", "INV-2", date(2026, 9, 20), "analyst", NOW
            ),
        ),
        history=(
            HistoryItem(uuid.uuid4(), NOW, "analyst", "case.opened", {"companies": 3, "transactions": 3}),
            HistoryItem(uuid.uuid4(), NOW, "analyst", "case.note_added", {"note_id": "x"}),
            HistoryItem(uuid.uuid4(), NOW, "analyst", "case.evidence_added", {"evidence_id": "y", "kind": "invoice"}),
            HistoryItem(
                uuid.uuid4(), NOW, "analyst", "case.status_changed",
                {"from": "open", "to": "in_review", "reason": "Starting the review"},
            ),
        ),
    )
    values.update(overrides)
    return CaseDetail(**values)


def section(text, heading):
    """The lines of one section of the text report."""
    lines = text.split("\r\n")
    start = lines.index(heading) + 1
    headings = {h for _, h in report.SECTIONS} | {"HISTORY"}
    end = next((i for i in range(start, len(lines)) if lines[i] in headings), len(lines))
    return "\r\n".join(lines[start:end])


def test_the_case_reference_is_padded_to_four_digits():
    assert report.case_reference(7) == "CASE-0007"
    assert report.case_reference(1234) == "CASE-1234"
    assert report.case_reference(12345) == "CASE-12345"


def test_the_text_report_has_the_fixed_sections_in_order_and_ends_with_the_history():
    text = report.render_text(detail())
    order = [text.index("\r\n" + heading + "\r\n") for _, heading in report.SECTIONS]
    assert order == sorted(order)
    assert text.index("\r\nHISTORY\r\n") > order[-1]
    assert text.startswith("VerifiGST case report\r\n")
    assert text.endswith("\r\n")


def test_the_report_says_what_it_is_and_what_it_is_not():
    text = report.render_text(detail())
    assert "not proof of wrongdoing" in text
    assert "Missing evidence is not treated as a positive result" in text
    assert "There is no login yet" in text


def test_the_header_names_the_case_its_status_and_who_opened_it():
    text = report.render_text(detail())
    assert "Case: CASE-0007 - Trading loop: Alder Traders" in text
    assert "Review priority: High" in text
    assert "Status: Open" in text
    assert "Opened: 2026-10-01 10:30 UTC by analyst" in text
    assert "Trading loop: Alder Traders -> Birch Metals -> Cedar Logistics -> Alder Traders" in text


def test_the_facts_list_every_transaction_with_exact_amounts_and_references():
    facts = section(report.render_text(detail()), "FACTS")
    assert "Alder Traders to Birch Metals: INR 1,250,000.00 on 2026-09-10" in facts
    assert "Birch Metals to Cedar Logistics: INR 1,180,000.00" in facts
    assert "Cedar Logistics to Alder Traders: INR 1,300,000.00" in facts
    assert "Invoice reference INV-1." in facts
    assert "No invoice reference recorded." in facts
    assert sum(line.startswith("- Transaction record: ") for line in facts.split("\r\n")) == 3


def test_the_findings_show_each_signal_with_what_it_may_mean_and_what_it_does_not_prove():
    findings = section(report.render_text(detail()), "RULE-BASED FINDINGS")
    assert "Closed trading loop" in findings
    assert "Evidence is missing or incomplete: Evidence recorded for the 3 transactions" in findings
    assert "Without supporting invoices the trades cannot be checked." in findings
    assert "Limitations: Missing evidence can simply mean the documents have not been uploaded yet." in findings
    assert "The whole loop closes within days" in findings
    assert "Source: Loop analysis, saved with the case; source available: yes; recorded 2026-10-01 10:00 UTC by system" in findings


def test_a_loop_without_signals_is_reported_as_checked_but_not_cleared():
    findings = section(report.render_text(detail(finding=QUIET_FINDING)), "RULE-BASED FINDINGS")
    assert "Additional signals: None found" in findings
    assert "4 of 4 checks ran and none triggered." in findings
    assert "not cleared" in findings


def test_uncertain_information_lists_missing_and_partial_evidence_and_checks_that_could_not_run():
    uncertain = section(report.render_text(detail()), "UNCERTAIN INFORMATION")
    assert "Subject: Transaction 2 of 3" in uncertain and "Evidence recorded as partial" in uncertain
    assert "Subject: Transaction 3 of 3" in uncertain and "Evidence recorded as missing" in uncertain
    assert "Subject: Transaction 1 of 3" not in uncertain  # its evidence is complete
    assert "The amounts barely change: Could not be evaluated" in uncertain
    assert "The transactions use different currencies." in uncertain
    assert "A check that could not run is not a pass." in uncertain
    assert "The files are not stored in VerifiGST" in uncertain
    assert "source available: no" in uncertain


def test_the_evidence_files_row_appears_only_when_evidence_was_recorded():
    without = report.render_text(detail(evidence=()))
    assert "Evidence files" not in section(without, "UNCERTAIN INFORMATION")


def test_notes_keep_their_line_breaks_their_author_and_their_time():
    notes = section(report.render_text(detail()), "INVESTIGATOR NOTES")
    assert "Investigator note: Called the supplier." in notes
    assert "Called the supplier.\r\n  No reply yet." in notes
    assert "A human comment, not a finding." in notes
    assert "recorded 2026-10-01 10:30 UTC by analyst" in notes


def test_evidence_received_names_its_kind_reference_date_and_transaction():
    evidence = section(report.render_text(detail()), "EVIDENCE RECEIVED")
    assert "- Invoice: Invoice copy received" in evidence
    assert "Subject: Transaction 2 of 3: Birch Metals to Cedar Logistics" in evidence
    assert "Reference INV-2. Received on 2026-09-20." in evidence
    assert "has not been verified by VerifiGST" in evidence


def test_evidence_about_the_whole_case_names_the_case_as_its_subject():
    whole = EvidenceRecord(uuid.uuid4(), CASE_ID, None, "other", "A letter", None, None, "analyst", NOW)
    evidence = section(report.render_text(detail(evidence=(whole,))), "EVIDENCE RECEIVED")
    assert "Subject: The case as a whole" in evidence
    assert "source available: no" in evidence  # no reference recorded


def test_the_history_is_in_plain_words_with_reasons_and_never_repeats_note_or_evidence_text():
    history = report.render_text(detail()).split("\r\nHISTORY\r\n")[1]
    assert "Case opened (3 companies, 3 transactions)" in history
    assert "Note added" in history
    assert "Evidence added (Invoice)" in history
    assert "Status changed from open to in review (Reason: Starting the review)" in history
    assert "Called the supplier" not in history
    assert "Invoice copy received" not in history


def test_a_closed_case_shows_when_and_why_it_was_closed():
    closed = record(
        status="closed", closure_reason="Documents confirm the trades", closed_at=datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
    )
    text = report.render_text(detail(case=closed))
    assert "Status: Closed" in text
    assert "Closed: 2026-10-02 09:00 UTC - Documents confirm the trades" in text
    assert "Closed:" not in report.render_text(detail())


def test_the_synthetic_label_appears_only_for_synthetic_cases():
    assert "Synthetic demonstration data" in report.render_text(detail())
    assert "Synthetic demonstration data" not in report.render_text(detail(case=record(is_synthetic=False)))


def test_empty_sections_say_none_recorded():
    text = report.render_text(detail(notes=(), evidence=(), history=()))
    assert "INVESTIGATOR NOTES\r\nNone recorded." in text
    assert "EVIDENCE RECEIVED\r\nNone recorded." in text
    assert text.rstrip().endswith("HISTORY\r\nNone recorded.")


@pytest.mark.parametrize(
    "finding", [{}, [], {"signals": "oops"}, {"signals": [1, None, "x"]}, {"checks": 5, "not_evaluated": [1, 2]}]
)
def test_a_damaged_or_unexpected_saved_finding_never_breaks_the_report(finding):
    text = report.render_text(detail(finding=finding))
    assert "RULE-BASED FINDINGS" in text
    assert "Closed trading loop" in text  # the loop itself is always reported


def test_times_are_shown_in_utc_whatever_the_zone_they_were_stored_in():
    india = datetime(2026, 10, 1, 16, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    note = NoteRecord(uuid.uuid4(), CASE_ID, "A note", "analyst", india)
    assert "recorded 2026-10-01 10:30 UTC" in section(report.render_text(detail(notes=(note,))), "INVESTIGATOR NOTES")


@pytest.mark.parametrize(
    "action, details, expected",
    [
        ("case.opened", {}, ("Case opened", None)),
        ("case.opened", {"companies": 3, "transactions": 3}, ("Case opened", "3 companies, 3 transactions")),
        ("case.note_added", {"note_id": "x"}, ("Note added", None)),
        ("case.evidence_added", {"kind": "e_way_bill"}, ("Evidence added", "E-way bill")),
        ("case.evidence_added", {"kind": "something_new"}, ("Evidence added", "something_new")),
        ("case.evidence_added", {}, ("Evidence added", None)),
        (
            "case.status_changed",
            {"from": "closed", "to": "open", "reason": "New documents"},
            ("Status changed from closed to open", "Reason: New documents"),
        ),
        ("case.status_changed", {}, ("Status changed from unknown to unknown", None)),
        ("case.something_else", {}, ("case.something_else", None)),
    ],
)
def test_history_events_are_described_in_plain_words(action, details, expected):
    assert report.describe_history(action, details) == expected


def parse_csv(data: bytes):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_the_csv_starts_with_a_byte_order_mark_and_the_exact_header():
    data = report.render_csv(detail())
    assert data.startswith(b"\xef\xbb\xbf")
    assert tuple(parse_csv(data)[0]) == report.CSV_HEADER
    assert len(report.CSV_HEADER) == 12


def test_the_csv_has_one_row_per_ledger_row_and_every_row_is_complete():
    rows = parse_csv(report.render_csv(detail()))
    ledger = report.ledger_rows(detail())
    assert len(rows) == len(ledger) + 1
    assert all(len(row) == 12 for row in rows)
    assert {row[1] for row in rows[1:]} == {"fact", "finding", "uncertain", "note", "evidence"}
    assert {row[0] for row in rows[1:]} == {"CASE-0007"}
    assert {row[11] for row in rows[1:]} == {"Synthetic demonstration data"}


def test_the_csv_keeps_line_breaks_and_quotes_inside_cells():
    tricky = NoteRecord(uuid.uuid4(), CASE_ID, 'Said "yes"\nthen "no", later', "analyst", NOW)
    rows = parse_csv(report.render_csv(detail(notes=(tricky,))))
    note_row = next(row for row in rows if row[1] == "note")
    assert note_row[5] == 'Said "yes"\nthen "no", later'


@pytest.mark.parametrize("text", ['=HYPERLINK("http://example")', "+1+1", "-2+3", "@SUM(A1)"])
def test_the_csv_stops_a_spreadsheet_from_running_a_cell_as_a_formula(text):
    note = NoteRecord(uuid.uuid4(), CASE_ID, text, "analyst", NOW)
    rows = parse_csv(report.render_csv(detail(notes=(note,))))
    note_row = next(row for row in rows if row[1] == "note")
    assert note_row[4].startswith("'") and note_row[5] == "'" + text


def test_the_csv_marks_cases_that_are_not_synthetic():
    rows = parse_csv(report.render_csv(detail(case=record(is_synthetic=False))))
    assert {row[11] for row in rows[1:]} == {"Not marked synthetic"}


def test_the_text_report_mentions_every_record_of_the_ledger():
    d = detail()
    text = report.render_text(d)
    for row in report.ledger_rows(d):
        assert row.check in text
