import inspect
import logging
import threading

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from app.api import warmup
from app.api.findings import get_findings
from app.graph.cycles import find_cycles
from app.main import create_app


def test_the_warm_up_runs_the_default_search_with_a_generous_time_limit(monkeypatch):
    calls = []
    monkeypatch.setattr(warmup, "get_driver", lambda: "driver")
    monkeypatch.setattr(warmup, "find_cycles", lambda driver, **kwargs: calls.append((driver, kwargs)))
    warmup.warm_up_graph_search()
    assert calls == [("driver", {"timeout_seconds": warmup.WARM_UP_TIMEOUT_SECONDS})]
    assert warmup.WARM_UP_TIMEOUT_SECONDS >= 15


@pytest.mark.parametrize("error", [ServiceUnavailable("secret-host-7687"), RuntimeError("secret-host-7687")])
def test_the_warm_up_never_raises_and_logs_only_the_error_type(monkeypatch, caplog, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(warmup, "get_driver", lambda: "driver")
    monkeypatch.setattr(warmup, "find_cycles", fail)
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    warmup.warm_up_graph_search()
    assert type(error).__name__ in caplog.text
    assert "secret-host" not in caplog.text


def test_the_warm_up_searches_with_the_same_bounds_as_the_findings_endpoint():
    # The warm-up should run the same queries the page will ask for, so their plans are ready.
    search_defaults = {name: p.default for name, p in inspect.signature(find_cycles).parameters.items()}
    endpoint_parameters = inspect.signature(get_findings).parameters
    for name in ("min_length", "max_length", "max_results"):
        assert endpoint_parameters[name].default.default == search_defaults[name]


def test_the_warm_up_starts_with_the_server_and_does_not_block_it(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_warm_up():
        started.set()
        release.wait(5)

    monkeypatch.setattr(warmup, "warm_up_graph_search", slow_warm_up)
    with TestClient(create_app()) as client:
        assert started.wait(2)
        assert client.get("/health").status_code == 200  # the server answers while the warm-up runs
        release.set()


def test_nothing_is_warmed_up_when_the_app_is_only_created(monkeypatch):
    called = threading.Event()
    monkeypatch.setattr(warmup, "warm_up_graph_search", called.set)
    TestClient(create_app())
    assert not called.wait(0.3)
