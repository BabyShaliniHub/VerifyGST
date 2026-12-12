"""Command line tools for the derived Neo4j graph.

    python -m app.graph.cli check            compare the graph with PostgreSQL (changes nothing)
    python -m app.graph.cli rebuild --yes    replace the graph with a fresh copy of PostgreSQL

PostgreSQL is authoritative and the graph is derived from it, so a rebuild can never lose data. It is
still a deliberate action, so it needs --yes. Without it, the command only shows what would change.

Exit codes: 0 the stores agree, 1 they differ or the operation failed, 2 a database is unreachable,
3 a rebuild was not confirmed, 64 wrong usage. Output never contains addresses, users or passwords.
"""

import sys
from collections.abc import Sequence

from app.core.settings import get_settings
from app.db.session import IntegrationState, check_database, create_db_engine
from app.graph.client import check_graph, create_driver
from app.graph.schema import apply_schema
from app.graph.sync import Comparison, compare_stores, read_postgres_rows, rebuild_graph

EXIT_OK = 0
EXIT_DIFFERENT_OR_FAILED = 1
EXIT_UNREACHABLE = 2
EXIT_NOT_CONFIRMED = 3
EXIT_USAGE = 64

MAX_LISTED = 20

USAGE = """Usage:
  python -m app.graph.cli check            Compare the graph with PostgreSQL. Changes nothing.
  python -m app.graph.cli rebuild --yes    Replace the graph with a fresh copy of PostgreSQL.

Exit codes: 0 the stores agree, 1 they differ or the operation failed, 2 a database is unreachable,
3 a rebuild was not confirmed (add --yes), 64 wrong usage."""


def _unreachable() -> str | None:
    for name, check in (("PostgreSQL", check_database()), ("Neo4j", check_graph())):
        if check.state is not IntegrationState.CONNECTED:
            return f"{name} is not ready ({check.state.value})."
    return None


def _compare() -> Comparison:
    settings = get_settings()
    engine = create_db_engine(settings)
    driver = create_driver(settings)
    try:
        with engine.connect() as connection:
            return compare_stores(connection, driver)
    finally:
        driver.close()
        engine.dispose()


def _rebuild() -> None:
    settings = get_settings()
    engine = create_db_engine(settings)
    driver = create_driver(settings)
    try:
        apply_schema(driver)
        with engine.connect() as connection:
            rows = read_postgres_rows(connection)
        rebuild_graph(driver, rows)
    finally:
        driver.close()
        engine.dispose()


def _print_comparison(comparison: Comparison) -> None:
    print(f"PostgreSQL: {comparison.postgres_companies} companies, {comparison.postgres_transactions} transactions")
    print(f"Neo4j:      {comparison.graph_companies} companies, {comparison.graph_transactions} transactions")
    if comparison.agree:
        print("The two stores agree.")
        return
    print("The two stores DISAGREE:")
    for label, items in (("PostgreSQL", comparison.only_in_postgres), ("Neo4j", comparison.only_in_graph)):
        for item in items[:MAX_LISTED]:
            print(f"  only in {label}: {item}")
        if len(items) > MAX_LISTED:
            print(f"  ... and {len(items) - MAX_LISTED} more only in {label}")


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else ""
    flags = args[1:]
    if command == "check" and not flags:
        confirmed = False
    elif command == "rebuild" and flags in ([], ["--yes"]):
        confirmed = flags == ["--yes"]
    else:
        print(USAGE)
        return EXIT_USAGE

    problem = _unreachable()
    if problem:
        print(f"{problem} Start the databases and try again.")
        return EXIT_UNREACHABLE

    try:
        before = _compare()
        _print_comparison(before)
        if command == "check":
            return EXIT_OK if before.agree else EXIT_DIFFERENT_OR_FAILED

        if not confirmed:
            print("")
            print("Nothing was changed. To replace the graph with a fresh copy of PostgreSQL, run again with --yes.")
            return EXIT_NOT_CONFIRMED

        print("")
        print("Rebuilding the graph from PostgreSQL...")
        _rebuild()
        after = _compare()
        _print_comparison(after)
        return EXIT_OK if after.agree else EXIT_DIFFERENT_OR_FAILED
    except Exception as error:
        # The message is not shown: a driver error can contain an address or a user name.
        print(f"The operation failed ({type(error).__name__}). Check the databases, then try again.")
        return EXIT_DIFFERENT_OR_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
