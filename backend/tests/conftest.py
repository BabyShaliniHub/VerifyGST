"""Shared test setup.

SAFETY: the suite never runs against the development databases. Before anything else is imported it
points the application at a separate test PostgreSQL database and a separate test Neo4j instance,
and it refuses to run if either target does not look like a test target.

  PostgreSQL: a database whose name ends in _test (default verifigst_test, in the same Postgres container)
  Neo4j:      a throwaway container on port 7690 (the development graph uses port 7687)

Start the test stack with scripts\test-up.ps1. Set VERIFIGST_REQUIRE_DATABASES=1 to make an unreachable
test database a failure instead of skipped tests (for CI).
"""

import os
from urllib.parse import urlparse

# --- 1. Point the application at the test stack BEFORE anything reads the settings. ---------------
TEST_POSTGRES_DB = os.environ.get("VERIFIGST_TEST_POSTGRES_DB", "verifigst_test")
TEST_NEO4J_URI = os.environ.get("VERIFIGST_TEST_NEO4J_URI", "bolt://127.0.0.1:7690")
DEVELOPMENT_NEO4J_PORT = 7687

os.environ["POSTGRES_DB"] = TEST_POSTGRES_DB
os.environ["NEO4J_URI"] = TEST_NEO4J_URI

import pytest  # noqa: E402

from app.core.settings import get_settings  # noqa: E402
from app.db.session import check_database, get_engine  # noqa: E402
from app.graph.client import check_graph  # noqa: E402
from app.services.invoice_authentication.keys import generate_private_key  # noqa: E402
from app.services.invoice_authentication.payload import InvoicePayloadV1  # noqa: E402

get_settings.cache_clear()
get_engine.cache_clear()


# --- 2. Safeguards. -----------------------------------------------------------------------------------
def _unsafe_targets() -> list[str]:
    settings = get_settings()
    problems = []
    if not settings.postgres_db.endswith("_test"):
        problems.append(
            f"the PostgreSQL database is '{settings.postgres_db}', but a test database name must end in _test"
        )
    port = urlparse(settings.neo4j_uri).port
    if port is None or port == DEVELOPMENT_NEO4J_PORT:
        problems.append(
            f"the Neo4j address uses port {port}, which is the development graph or not a port at all; "
            "use the test instance (port 7690)"
        )
    return problems


def pytest_configure(config):
    problems = _unsafe_targets()
    if problems:
        raise pytest.UsageError(
            "Refusing to run the tests, because " + "; and ".join(problems) + ". The suite never runs against development data."
        )


def pytest_report_header(config):
    settings = get_settings()
    neo4j = urlparse(settings.neo4j_uri)
    return [
        f"verifigst test stack: PostgreSQL database '{settings.postgres_db}' on port {settings.postgres_port} "
        f"({check_database().state.value}); Neo4j {neo4j.hostname}:{neo4j.port} ({check_graph().state.value})"
    ]


def pytest_sessionstart(session):
    if os.environ.get("VERIFIGST_REQUIRE_DATABASES") != "1":
        return
    missing = []
    if check_database().state.value != "connected":
        missing.append("the test PostgreSQL database")
    if check_graph().state.value != "connected":
        missing.append("the test Neo4j instance")
    if missing:
        pytest.exit(
            "VERIFIGST_REQUIRE_DATABASES=1 but " + " and ".join(missing) + " could not be reached. "
            "Start them with scripts\\test-up.ps1.",
            returncode=3,
        )


# --- 3. Shared fixtures (unchanged). ------------------------------------------------------------------
# Synthetic values only. They describe no real company, invoice or account.
VALID_FIELDS = {
    "issuer_name": "Grove Chemicals",
    "issuer_domain": "grove-chemicals.example",
    "invoice_number": "SYN-2026-0142",
    "invoice_date": "2026-10-02",
    "buyer_name": "Hazel Components",
    "currency": "INR",
    "total_amount": "640000.00",
    "tax_amount": "97627.12",
    "payment_account": "SYNTH000005521",
    "document_reference": "DOC-SYN-0142",
}


@pytest.fixture
def valid_fields() -> dict:
    return dict(VALID_FIELDS)


@pytest.fixture
def payload(valid_fields) -> InvoicePayloadV1:
    return InvoicePayloadV1(**valid_fields)


@pytest.fixture
def private_key():
    return generate_private_key()
