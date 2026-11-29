"""Errors raised by the case service. Every message is fixed text that is safe to show to a user:
none of them contains a database message, an address or any record content."""


class CaseError(Exception):
    """Base class for all case errors."""


class CaseNotFound(CaseError):
    """The case does not exist."""


class CaseValidationError(CaseError):
    """An input is missing, too long, or otherwise not acceptable."""


class CaseClosedError(CaseError):
    """The action is not allowed on a closed case. Reopen it first."""


class InvalidStatusChange(CaseError):
    """The requested status change is not one of the allowed moves."""
