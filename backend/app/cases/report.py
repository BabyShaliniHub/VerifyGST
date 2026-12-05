"""The written report of a case, built from what the database holds.

The report keeps facts, rule-based findings, uncertain information, investigator notes and evidence
received apart. Findings are indicators, not proof, and missing evidence is never presented as a
positive result. It is plain text or CSV so it can be read, archived and compared. Nothing here
reads payment accounts or any other sensitive invoice field.

There is no login yet, so every action is recorded under a fixed actor label, and the report says so.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.cases.queries import CaseDetail

DATA_LABEL = "Synthetic demonstration data"

SECTIONS = (
    ("fact", "FACTS"),
    ("finding", "RULE-BASED FINDINGS"),
    ("uncertain", "UNCERTAIN INFORMATION"),
    ("note", "INVESTIGATOR NOTES"),
    ("evidence", "EVIDENCE RECEIVED"),
)

STATEMENT = (
    "This report keeps facts, rule-based findings, uncertain information, investigator notes and "
    "evidence received separate. Rule-based findings are indicators for investigation, not proof of "
    "wrongdoing. Missing evidence is not treated as a positive result. There is no login yet, so every "
    "action is recorded under the fixed label 'analyst'."
)

STATUS_LABELS = {"open": "Open", "in_review": "In review", "closed": "Closed"}
PRIORITY_LABELS = {"high": "High", "medium": "Medium", "low": "Low"}
EVIDENCE_KIND_LABELS = {
    "invoice": "Invoice",
    "e_way_bill": "E-way bill",
    "payment_record": "Payment record",
    "delivery_record": "Delivery record",
    "correspondence": "Correspondence",
    "other": "Other",
}

CSV_HEADER = (
    "case_reference",
    "category",
    "subject",
    "check",
    "result",
    "explanation",
    "limitations",
    "source",
    "source_available",
    "recorded_at_utc",
    "recorded_by",
    "data_label",
)


@dataclass(frozen=True)
class LedgerRow:
    category: str  # fact, finding, uncertain, note or evidence
    subject: str
    check: str
    result: str
    explanation: str
    limitations: str
    source: str
    source_available: bool
    recorded_at: str  # already formatted, empty when there is no time
    recorded_by: str  # empty for records that no person created


def case_reference(case_number: int) -> str:
    return f"CASE-{case_number:04d}"


def _utc(value: object) -> str:
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if isinstance(value, str) and value:
        try:
            return _utc(datetime.fromisoformat(value))
        except ValueError:
            return value
    return ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _items(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _money(amount: Decimal, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def describe_history(action: str, details: dict) -> tuple[str, str | None]:
    """An audit event in plain words. Notes and evidence text are never in the history."""
    if action == "case.opened":
        companies, transactions = details.get("companies"), details.get("transactions")
        both = isinstance(companies, int) and isinstance(transactions, int)
        return "Case opened", f"{companies} companies, {transactions} transactions" if both else None
    if action == "case.note_added":
        return "Note added", None
    if action == "case.evidence_added":
        kind = _text(details.get("kind"))
        return "Evidence added", EVIDENCE_KIND_LABELS.get(kind, kind) or None
    if action == "case.status_changed":
        old = STATUS_LABELS.get(_text(details.get("from")), "unknown").lower()
        new = STATUS_LABELS.get(_text(details.get("to")), "unknown").lower()
        reason = _text(details.get("reason"))
        return f"Status changed from {old} to {new}", f"Reason: {reason}" if reason else None
    return action, None


def ledger_rows(detail: CaseDetail) -> tuple[LedgerRow, ...]:
    names = {company.id: company.name for company in detail.companies}
    transactions = list(detail.transactions)
    total = len(transactions)
    finding = detail.finding if isinstance(detail.finding, dict) else {}
    saved_at = _utc(finding.get("captured_at")) or _utc(detail.case.created_at)

    def transaction_name(transaction_id: object) -> str:
        for index, t in enumerate(transactions):
            if t.id == transaction_id:
                seller = names.get(t.seller_id, "A company")
                buyer = names.get(t.buyer_id, "a company")
                return f"Transaction {index + 1} of {total}: {seller} to {buyer}"
        return "The case as a whole"

    rows: list[LedgerRow] = []

    # Facts: what the transaction records say.
    for index, t in enumerate(transactions):
        seller = names.get(t.seller_id, "A company")
        buyer = names.get(t.buyer_id, "a company")
        reference = f"Invoice reference {t.invoice_reference}." if t.invoice_reference else "No invoice reference recorded."
        rows.append(
            LedgerRow(
                category="fact",
                subject=f"Transaction {index + 1} of {total}",
                check="Transaction record",
                result=f"{seller} to {buyer}: {_money(t.amount, t.currency)} on {t.occurred_on.isoformat()}",
                explanation=f"{reference} Evidence is recorded as {t.evidence_level or 'unknown'}.",
                limitations="Taken from the transaction record. No external source was consulted.",
                source="Transaction record in the VerifiGST database",
                source_available=True,
                recorded_at="",
                recorded_by="",
            )
        )

    # Rule-based findings: the loop itself, then each signal, as saved when the case was opened.
    disclaimer = _text(finding.get("disclaimer")) or "An indicator for human review, not proof of fraud."
    loop_names = [company.name for company in detail.companies]
    loop_text = " -> ".join([*loop_names, loop_names[0]]) if loop_names else "A closed trading loop"
    rows.append(
        LedgerRow(
            category="finding",
            subject="The trading loop",
            check="Closed trading loop",
            result=_text(finding.get("summary")) or loop_text,
            explanation=_text(finding.get("priority_explanation")),
            limitations=disclaimer,
            source="Loop analysis, saved with the case",
            source_available=True,
            recorded_at=saved_at,
            recorded_by="system",
        )
    )
    signals = _items(finding.get("signals"))
    for signal in signals:
        rows.append(
            LedgerRow(
                category="finding",
                subject="The trading loop",
                check=_text(signal.get("title")) or _text(signal.get("code")) or "Signal",
                result=_text(signal.get("observed")),
                explanation=_text(signal.get("may_indicate")),
                limitations=_text(signal.get("does_not_prove")),
                source="Loop analysis, saved with the case",
                source_available=True,
                recorded_at=saved_at,
                recorded_by="system",
            )
        )
    if not signals and finding:
        checks = _items(finding.get("checks"))
        ran = sum(1 for check in checks if check.get("result") != "not_evaluated")
        rows.append(
            LedgerRow(
                category="finding",
                subject="The trading loop",
                check="Additional signals",
                result="None found",
                explanation=f"{ran} of {len(checks)} checks ran and none triggered." if checks else "",
                limitations="A loop with no signals is not cleared: the loop itself is still a pattern worth knowing about.",
                source="Loop analysis, saved with the case",
                source_available=True,
                recorded_at=saved_at,
                recorded_by="system",
            )
        )

    # Uncertain information: what could not be established.
    for index, t in enumerate(transactions):
        if t.evidence_level in ("missing", "partial"):
            rows.append(
                LedgerRow(
                    category="uncertain",
                    subject=f"Transaction {index + 1} of {total}",
                    check="Supporting evidence for the transaction",
                    result=f"Evidence recorded as {t.evidence_level}",
                    explanation=f"The transaction record says its supporting evidence is {t.evidence_level}.",
                    limitations="Absence from this record does not show that the documents do not exist.",
                    source="Supporting documents (not stored in VerifiGST)",
                    source_available=False,
                    recorded_at="",
                    recorded_by="",
                )
            )
    titles = {check.get("code"): _text(check.get("title")) for check in _items(finding.get("checks"))}
    for item in _items(finding.get("not_evaluated")):
        rows.append(
            LedgerRow(
                category="uncertain",
                subject="The trading loop",
                check=titles.get(item.get("code")) or _text(item.get("code")) or "A check",
                result="Could not be evaluated",
                explanation=_text(item.get("reason")),
                limitations="A check that could not run is not a pass.",
                source="Loop analysis, saved with the case",
                source_available=True,
                recorded_at=saved_at,
                recorded_by="system",
            )
        )
    if detail.evidence:
        rows.append(
            LedgerRow(
                category="uncertain",
                subject="Recorded evidence",
                check="Evidence files",
                result="The files are not stored in VerifiGST",
                explanation="VerifiGST records what was received and where it can be found. It does not store or verify the files.",
                limitations="Recorded evidence has not been verified by VerifiGST.",
                source="Case evidence records",
                source_available=False,
                recorded_at="",
                recorded_by="",
            )
        )

    # Investigator notes: human comments, never findings.
    for note in detail.notes:
        first_line = note.body.strip().splitlines()[0] if note.body.strip() else ""
        rows.append(
            LedgerRow(
                category="note",
                subject="The case",
                check="Investigator note",
                result=first_line if len(first_line) <= 80 else first_line[:77] + "...",
                explanation=note.body,
                limitations="A human comment, not a finding.",
                source="Case note",
                source_available=True,
                recorded_at=_utc(note.created_at),
                recorded_by=note.created_by,
            )
        )

    # Evidence received, as recorded by the investigator.
    for item in detail.evidence:
        details = []
        if item.reference:
            details.append(f"Reference {item.reference}.")
        if item.received_on:
            details.append(f"Received on {item.received_on.isoformat()}.")
        rows.append(
            LedgerRow(
                category="evidence",
                subject=transaction_name(item.transaction_id) if item.transaction_id else "The case as a whole",
                check=EVIDENCE_KIND_LABELS.get(item.kind, item.kind),
                result=item.description,
                explanation=" ".join(details),
                limitations="Recorded by the investigator. The file is not stored here and has not been verified by VerifiGST.",
                source=item.reference or "No reference recorded",
                source_available=bool(item.reference),
                recorded_at=_utc(item.created_at),
                recorded_by=item.created_by,
            )
        )
    return tuple(rows)


def _indent(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\n", "\r\n  ")


def _row_lines(row: LedgerRow) -> list[str]:
    lines = [f"- {row.check}: {_indent(row.result)}", f"  Subject: {row.subject}"]
    if row.explanation:
        lines.append(f"  {_indent(row.explanation)}")
    if row.limitations:
        lines.append(f"  Limitations: {_indent(row.limitations)}")
    source = f"  Source: {row.source}; source available: {'yes' if row.source_available else 'no'}"
    if row.recorded_at:
        source += f"; recorded {row.recorded_at}"
    if row.recorded_by:
        source += f" by {row.recorded_by}"
    lines.append(source)
    return lines


def render_text(detail: CaseDetail) -> str:
    case = detail.case
    reference = case_reference(case.case_number)
    lines = ["VerifiGST case report", ""]
    if case.is_synthetic:
        lines += [f"{DATA_LABEL}. The companies, invoices and transactions in this case are invented.", ""]
    lines += [
        f"Case: {reference} - {case.title}",
        f"Review priority: {PRIORITY_LABELS.get(case.priority, case.priority)}",
        f"Status: {STATUS_LABELS.get(case.status, case.status)}",
        f"Opened: {_utc(case.created_at)} by {case.created_by}",
        f"Last updated: {_utc(case.updated_at)}",
    ]
    if case.status == "closed":
        lines.append(f"Closed: {_utc(case.closed_at)} - {case.closure_reason or 'no reason recorded'}")
    loop = [company.name for company in detail.companies]
    if loop:
        lines.append("Trading loop: " + " -> ".join([*loop, loop[0]]))
    lines += ["", STATEMENT]

    rows = ledger_rows(detail)
    for category, heading in SECTIONS:
        lines += ["", heading]
        section = [row for row in rows if row.category == category]
        if not section:
            lines.append("None recorded.")
        for row in section:
            lines.extend(_row_lines(row))

    lines += ["", "HISTORY"]
    if not detail.history:
        lines.append("None recorded.")
    for event in detail.history:
        title, extra = describe_history(event.action, event.details)
        entry = f"- {_utc(event.occurred_at)} - {event.actor} - {title}"
        lines.append(entry + (f" ({extra})" if extra else ""))
    return "\r\n".join(lines) + "\r\n"


def _safe_cell(value: str) -> str:
    """Stop a spreadsheet from treating a cell as a formula."""
    return "'" + value if value and value[0] in "=+-@\t\r" else value


def render_csv(detail: CaseDetail) -> bytes:
    """The evidence ledger as CSV, encoded as UTF-8 with a byte-order mark so Excel reads it correctly."""
    reference = case_reference(detail.case.case_number)
    label = DATA_LABEL if detail.case.is_synthetic else "Not marked synthetic"
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for row in ledger_rows(detail):
        cells = (
            reference,
            row.category,
            row.subject,
            row.check,
            row.result,
            row.explanation,
            row.limitations,
            row.source,
            "yes" if row.source_available else "no",
            row.recorded_at,
            row.recorded_by,
            label,
        )
        writer.writerow([_safe_cell(cell) for cell in cells])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")
