"""Rules for cases that need no database: statuses, allowed moves and cleaning of inputs.

There is no login yet, so every action is recorded under the fixed actor label below. The screens
must say so, and nothing here pretends to identify a person.
"""

import unicodedata
from collections.abc import Sequence

from app.cases.errors import CaseValidationError, InvalidStatusChange

ACTOR = "analyst"

STATUSES = ("open", "in_review", "closed")
PRIORITIES = ("low", "medium", "high")
EVIDENCE_KINDS = (
    "invoice",
    "e_way_bill",
    "payment_record",
    "delivery_record",
    "correspondence",
    "other",
)

TITLE_MAX = 200
NOTE_MAX = 5000
EVIDENCE_DESCRIPTION_MAX = 2000
EVIDENCE_REFERENCE_MAX = 200
REASON_MAX = 1000
ACTOR_MAX = 100

# open and in review can move to each other or be closed. A closed case can only be reopened.
_ALLOWED_MOVES = {
    "open": ("in_review", "closed"),
    "in_review": ("open", "closed"),
    "closed": ("open",),
}

_STATUS_LABELS = {"open": "open", "in_review": "in review", "closed": "closed"}


def clean_text(
    value: object,
    *,
    field: str,
    max_length: int,
    required: bool = True,
    multiline: bool = False,
) -> str | None:
    """Strip a text input and check it. Returns None for an optional input that is empty."""
    if value is None:
        if required:
            raise CaseValidationError(f"{field} is required.")
        return None
    if not isinstance(value, str):
        raise CaseValidationError(f"{field} must be text.")
    text = value.strip()
    if not text:
        if required:
            raise CaseValidationError(f"{field} must not be empty.")
        return None
    if len(text) > max_length:
        raise CaseValidationError(f"{field} must be at most {max_length} characters.")
    allowed_controls = "\n\r\t" if multiline else ""
    if any(unicodedata.category(ch) == "Cc" and ch not in allowed_controls for ch in text):
        raise CaseValidationError(f"{field} contains control characters.")
    return text


def clean_actor(actor: object) -> str:
    return clean_text(actor, field="The actor", max_length=ACTOR_MAX) or ACTOR


def check_status_change(current: str, new: object, reason: object) -> str | None:
    """Check a status change and return the cleaned reason.

    Closing a case and reopening a closed case both need a reason. For a move between open and in
    review the reason is optional.
    """
    if new not in STATUSES:
        raise CaseValidationError("The status must be open, in_review or closed.")
    if new == current:
        raise InvalidStatusChange(f"The case is already {_STATUS_LABELS[current]}.")
    if new not in _ALLOWED_MOVES[current]:
        raise InvalidStatusChange("A closed case must be reopened first.")
    needs_reason = new == "closed" or current == "closed"
    return clean_text(reason, field="The reason", max_length=REASON_MAX, required=needs_reason, multiline=True)


def loop_key(company_ids: Sequence[str]) -> str:
    """The identity of a trading loop: its company ids in trade order. This is the same key the
    Network Explorer uses, so a finding on screen can be matched to its case."""
    return ">".join(company_ids)


def case_title(company_names: Sequence[str]) -> str:
    loop = " -> ".join((*company_names, company_names[0]))
    title = f"Trading loop: {loop}"
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 3].rstrip() + "..."
