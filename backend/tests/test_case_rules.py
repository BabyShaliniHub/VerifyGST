import pytest

from app.cases import rules
from app.cases.errors import CaseValidationError, InvalidStatusChange

ALLOWED = [
    ("open", "in_review"),
    ("open", "closed"),
    ("in_review", "open"),
    ("in_review", "closed"),
    ("closed", "open"),
]
REFUSED = [
    (current, new)
    for current in rules.STATUSES
    for new in rules.STATUSES
    if current != new and (current, new) not in ALLOWED
]


@pytest.mark.parametrize("current, new", ALLOWED)
def test_every_allowed_move_is_accepted_and_returns_the_cleaned_reason(current, new):
    assert rules.check_status_change(current, new, "  A reason  ") == "A reason"


@pytest.mark.parametrize("current, new", REFUSED)
def test_every_other_move_is_refused(current, new):
    with pytest.raises(InvalidStatusChange):
        rules.check_status_change(current, new, "A reason")


def test_the_only_refused_move_is_from_closed_straight_to_in_review():
    assert REFUSED == [("closed", "in_review")]


@pytest.mark.parametrize("status", rules.STATUSES)
def test_moving_to_the_same_status_is_refused(status):
    with pytest.raises(InvalidStatusChange):
        rules.check_status_change(status, status, "A reason")


@pytest.mark.parametrize("current", ["open", "in_review"])
@pytest.mark.parametrize("reason", [None, "", "   "])
def test_closing_a_case_needs_a_reason(current, reason):
    with pytest.raises(CaseValidationError):
        rules.check_status_change(current, "closed", reason)


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_reopening_a_closed_case_needs_a_reason(reason):
    with pytest.raises(CaseValidationError):
        rules.check_status_change("closed", "open", reason)


@pytest.mark.parametrize("current, new", [("open", "in_review"), ("in_review", "open")])
def test_a_move_between_open_and_in_review_does_not_need_a_reason(current, new):
    assert rules.check_status_change(current, new, None) is None
    assert rules.check_status_change(current, new, "   ") is None


@pytest.mark.parametrize("new", ["archived", "", None, 5, "OPEN"])
def test_an_unknown_status_is_a_validation_error_not_a_move(new):
    with pytest.raises(CaseValidationError):
        rules.check_status_change("open", new, "A reason")


def test_a_closure_reason_that_is_too_long_is_refused():
    with pytest.raises(CaseValidationError):
        rules.check_status_change("open", "closed", "x" * (rules.REASON_MAX + 1))
    assert rules.check_status_change("open", "closed", "x" * rules.REASON_MAX) == "x" * rules.REASON_MAX


def test_clean_text_strips_and_keeps_the_content():
    assert rules.clean_text("  hello  ", field="The note", max_length=10) == "hello"


@pytest.mark.parametrize("value", ["", "   ", "\n\t "])
def test_clean_text_refuses_empty_required_text(value):
    with pytest.raises(CaseValidationError):
        rules.clean_text(value, field="The note", max_length=10)


def test_clean_text_returns_none_for_empty_optional_text():
    assert rules.clean_text(None, field="The reference", max_length=10, required=False) is None
    assert rules.clean_text("  ", field="The reference", max_length=10, required=False) is None


def test_clean_text_enforces_the_length_after_stripping():
    assert rules.clean_text("  " + "x" * 10 + "  ", field="The note", max_length=10) == "x" * 10
    with pytest.raises(CaseValidationError):
        rules.clean_text("x" * 11, field="The note", max_length=10)


@pytest.mark.parametrize("value", [5, 1.5, ["a"], {"a": 1}, b"bytes"])
def test_clean_text_refuses_values_that_are_not_text(value):
    with pytest.raises(CaseValidationError):
        rules.clean_text(value, field="The note", max_length=10)


@pytest.mark.parametrize("value", ["a\x00b", "a\x07b", "a\x1bb"])
def test_clean_text_refuses_control_characters_even_in_multiline_text(value):
    with pytest.raises(CaseValidationError):
        rules.clean_text(value, field="The note", max_length=10, multiline=True)


def test_newlines_and_tabs_are_allowed_only_in_multiline_text():
    assert rules.clean_text("a\nb\tc", field="The note", max_length=10, multiline=True) == "a\nb\tc"
    with pytest.raises(CaseValidationError):
        rules.clean_text("a\nb", field="The title", max_length=10)


def test_error_messages_name_the_field_and_never_echo_the_input():
    with pytest.raises(CaseValidationError) as error:
        rules.clean_text("secret-" + "x" * 50, field="The note", max_length=10)
    assert "The note" in str(error.value)
    assert "secret" not in str(error.value)


def test_the_actor_defaults_to_the_fixed_label_and_cannot_be_blank():
    assert rules.ACTOR == "analyst"
    assert rules.clean_actor("reviewer") == "reviewer"
    with pytest.raises(CaseValidationError):
        rules.clean_actor("   ")
    with pytest.raises(CaseValidationError):
        rules.clean_actor("x" * 101)


def test_the_loop_key_is_the_company_ids_in_trade_order():
    assert rules.loop_key(["b", "a", "c"]) == "b>a>c"


def test_the_case_title_names_the_loop_and_closes_it():
    assert rules.case_title(["Alder", "Birch", "Cedar"]) == "Trading loop: Alder -> Birch -> Cedar -> Alder"


def test_a_very_long_title_is_shortened_to_the_database_limit():
    title = rules.case_title([f"Company number {i} with a long name" for i in range(12)])
    assert len(title) <= rules.TITLE_MAX
    assert title.endswith("...")


def test_the_limits_match_the_database_rules():
    assert (rules.TITLE_MAX, rules.NOTE_MAX, rules.EVIDENCE_DESCRIPTION_MAX) == (200, 5000, 2000)
    assert (rules.EVIDENCE_REFERENCE_MAX, rules.REASON_MAX, rules.ACTOR_MAX) == (200, 1000, 100)
    assert rules.EVIDENCE_KINDS == (
        "invoice",
        "e_way_bill",
        "payment_record",
        "delivery_record",
        "correspondence",
        "other",
    )
