import uuid

import pytest

from app.core.settings import get_settings
from app.db.session import DatabaseCheck, IntegrationState, check_database
from app.graph import cli
from app.graph.client import check_graph, create_driver
from app.graph.sync import Comparison
from app.seed.run import run_seed


# ---- usage and failures: no database needed ---------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [[], ["nope"], ["check", "--yes"], ["rebuild", "--force"], ["rebuild", "--yes", "extra"]],
)
def test_wrong_usage_prints_the_usage_and_changes_nothing(arguments, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_unreachable", lambda: pytest.fail("the databases must not be touched"))
    assert cli.main(arguments) == cli.EXIT_USAGE == 64
    assert "python -m app.graph.cli check" in capsys.readouterr().out


@pytest.mark.parametrize("which", ["check_database", "check_graph"])
def test_an_unreachable_database_gives_exit_code_2_and_a_safe_message(which, monkeypatch, capsys):
    down = DatabaseCheck(IntegrationState.UNAVAILABLE, "ignored")
    up = DatabaseCheck(IntegrationState.CONNECTED, "ignored")
    monkeypatch.setattr(cli, "check_database", lambda: down if which == "check_database" else up)
    monkeypatch.setattr(cli, "check_graph", lambda: down if which == "check_graph" else up)
    monkeypatch.setattr(cli, "_compare", lambda: pytest.fail("nothing may be compared"))
    assert cli.main(["check"]) == cli.EXIT_UNREACHABLE == 2
    out = capsys.readouterr().out
    assert ("PostgreSQL" if which == "check_database" else "Neo4j") in out
    assert "bolt://" not in out and "127.0.0.1" not in out


def test_an_unexpected_failure_shows_only_the_error_type(monkeypatch, capsys):
    def explode():
        raise RuntimeError("bolt://user:TOP-SECRET@host:7687 refused")

    monkeypatch.setattr(cli, "_unreachable", lambda: None)
    monkeypatch.setattr(cli, "_compare", explode)
    assert cli.main(["check"]) == cli.EXIT_DIFFERENT_OR_FAILED
    out = capsys.readouterr().out
    assert "RuntimeError" in out
    assert "TOP-SECRET" not in out and "bolt://" not in out


def test_a_long_difference_list_is_shortened(monkeypatch, capsys):
    many = tuple(f"transaction:{i}" for i in range(25))
    monkeypatch.setattr(cli, "_unreachable", lambda: None)
    monkeypatch.setattr(cli, "_compare", lambda: Comparison(1, 1, 25, 0, many, ()))
    assert cli.main(["check"]) == 1
    out = capsys.readouterr().out
    assert out.count("only in PostgreSQL: transaction:") == cli.MAX_LISTED
    assert "... and 5 more only in PostgreSQL" in out


# ---- the real databases (the test stack) ------------------------------------------------------


@pytest.fixture
def stores():
    if check_database().state is not IntegrationState.CONNECTED or check_graph().state is not IntegrationState.CONNECTED:
        pytest.skip("PostgreSQL and Neo4j must both be running. Start the test stack with: scripts\\test-up.ps1")
    run_seed(audit=False)  # a consistent starting point
    driver = create_driver(get_settings())
    yield driver
    driver.close()
    run_seed(audit=False)  # leave the test graph consistent for the next test


def remove_one_edge(driver) -> str:
    with driver.session() as session:
        edge_id = session.run("MATCH ()-[t:SOLD_TO]->() RETURN t.id AS id ORDER BY t.id LIMIT 1").single()["id"]
        session.run("MATCH ()-[t:SOLD_TO {id: $id}]->() DELETE t", id=edge_id).consume()
    return edge_id


def add_phantom_company(driver) -> str:
    phantom = str(uuid.uuid4())
    with driver.session() as session:
        session.run(
            "CREATE (:Company {id: $id, name: 'Phantom', domain: 'phantom.example', is_synthetic: true})", id=phantom
        ).consume()
    return phantom


def test_check_reports_agreement_and_exits_0(stores, capsys):
    assert cli.main(["check"]) == 0
    assert "The two stores agree." in capsys.readouterr().out


def test_check_finds_a_missing_relationship_and_does_not_repair_it(stores, capsys):
    edge_id = remove_one_edge(stores)
    assert cli.main(["check"]) == 1
    assert f"only in PostgreSQL: transaction:{edge_id}" in capsys.readouterr().out
    assert cli.main(["check"]) == 1  # still different: check only reports


def test_check_finds_a_node_that_postgresql_does_not_have(stores, capsys):
    phantom = add_phantom_company(stores)
    assert cli.main(["check"]) == 1
    assert f"only in Neo4j: company:{phantom}" in capsys.readouterr().out


def test_rebuild_without_yes_changes_nothing_and_exits_3(stores, capsys):
    remove_one_edge(stores)
    assert cli.main(["rebuild"]) == cli.EXIT_NOT_CONFIRMED == 3
    out = capsys.readouterr().out
    assert "Nothing was changed" in out and "--yes" in out
    assert cli.main(["check"]) == 1  # the drift is still there


def test_rebuild_with_yes_repairs_drift_in_both_directions(stores, capsys):
    removed = remove_one_edge(stores)
    phantom = add_phantom_company(stores)
    assert cli.main(["rebuild", "--yes"]) == 0
    out = capsys.readouterr().out
    assert f"only in PostgreSQL: transaction:{removed}" in out  # shown before the rebuild
    assert f"only in Neo4j: company:{phantom}" in out
    assert out.rstrip().endswith("The two stores agree.")
    assert cli.main(["check"]) == 0


def test_the_output_never_contains_connection_details(stores, capsys):
    remove_one_edge(stores)
    cli.main(["check"])
    cli.main(["rebuild", "--yes"])
    out = capsys.readouterr().out
    settings = get_settings()
    for fragment in ("://", "bolt:", "postgresql+", "127.0.0.1", "localhost"):
        assert fragment not in out
    for secret in (settings.neo4j_password.get_secret_value(), settings.postgres_password.get_secret_value()):
        if secret:
            assert secret not in out
