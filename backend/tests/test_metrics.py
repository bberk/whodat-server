"""Tests for the Prometheus scrape endpoint.

These cover the endpoint's contract with Prometheus and its absence from the public OpenAPI
surface. Request-metric label shape is asserted here because a high-cardinality label (the raw
path, a league id) is the failure mode that hurts a self-hosted Prometheus most.
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app import metrics as metrics_module
from app.api.main import create_app
from app.api.monitoring import _ProbeAccessLogFilter
from app.metrics import forget_league, observe_league_request, observe_user_request


def _scrape() -> str:
    """Return one ``/metrics`` scrape body from a fresh application."""
    response = TestClient(create_app()).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    return response.text


def test_metrics_exposes_request_counter_using_route_templates() -> None:
    """A scrape includes the instrumented request counter keyed by a handler template."""
    client = TestClient(create_app())
    assert client.get("/health").status_code == 200

    body = client.get("/metrics").text

    assert "# TYPE http_requests_total counter" in body
    assert 'handler="/health"' in body


def test_metrics_exposes_custom_provider_and_build_metrics() -> None:
    """Custom backend metrics are registered alongside the request metrics."""
    body = _scrape()

    assert "# TYPE app_build_info gauge" in body
    assert 'app_build_info{env="' in body
    assert "# TYPE app_provider_fetch_total counter" in body
    assert "# TYPE app_provider_fetch_duration_seconds histogram" in body


def test_metrics_scrape_is_not_instrumented_as_a_request() -> None:
    """Scrapes do not create their own request series, so scraping never inflates the graphs."""
    client = TestClient(create_app())
    client.get("/metrics")

    assert 'handler="/metrics"' not in client.get("/metrics").text


def test_metrics_is_absent_from_the_public_openapi_schema() -> None:
    """``/metrics`` is a scrape endpoint, not part of the typed API contract."""
    assert "/metrics" not in create_app().openapi()["paths"]


# Attribution (app_user_requests_total / app_league_requests_total) is asserted end to end in
# tests/test_api_leagues.py::test_metrics_attribute_requests_to_the_user_and_league and
# ::test_metrics_do_not_attribute_rejected_league_requests, where the authenticated HTTP
# fixture lives.
def test_base_request_counter_keeps_attribution_labels_off() -> None:
    """User and league ids live on their dedicated counters, not on every request series."""
    client = TestClient(create_app())
    assert client.get("/health").status_code == 200

    lines = [
        line
        for line in client.get("/metrics").text.splitlines()
        if line.startswith("http_requests_total{")
    ]

    assert lines
    assert all("user_id=" not in line and "league_id=" not in line for line in lines)


def test_league_attribution_series_can_be_forgotten() -> None:
    """Forgetting a league removes every label set it contributed to the counter."""
    labels = {"league_id": "987654", "method": "GET", "status": "200"}
    observe_league_request(987654, "GET", "200")
    assert REGISTRY.get_sample_value("app_league_requests_total", labels) is not None

    forget_league(987654)

    assert REGISTRY.get_sample_value("app_league_requests_total", labels) is None


def test_league_attribution_label_sets_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Create/delete churn cannot grow the league series without bound."""
    monkeypatch.setattr(metrics_module, "MAX_LEAGUE_LABEL_SETS", 2)
    league_ids = (987650, 987651, 987652)
    for league_id in league_ids:
        observe_league_request(league_id, "GET", "200")

    def sample(league_id: int) -> float | None:
        return REGISTRY.get_sample_value(
            "app_league_requests_total",
            {"league_id": str(league_id), "method": "GET", "status": "200"},
        )

    assert sample(league_ids[0]) is None
    assert sample(league_ids[1]) is not None
    assert sample(league_ids[2]) is not None
    for league_id in league_ids:
        forget_league(league_id)


def test_user_attribution_label_sets_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Account growth cannot make the user series unbounded."""
    monkeypatch.setattr(metrics_module, "MAX_USER_LABEL_SETS", 2)
    user_ids = (987660, 987661, 987662)
    for user_id in user_ids:
        observe_user_request(user_id, "GET", "200")

    def sample(user_id: int) -> float | None:
        return REGISTRY.get_sample_value(
            "app_user_requests_total",
            {"user_id": str(user_id), "method": "GET", "status": "200"},
        )

    assert sample(user_ids[0]) is None
    assert sample(user_ids[1]) is not None
    assert sample(user_ids[2]) is not None


def _access_record(args: object) -> logging.LogRecord:
    """Build a synthetic uvicorn.access log record without formatting it."""
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %s',
        args=args,  # type: ignore[arg-type]
        exc_info=None,
    )


def test_probe_access_log_filter_suppresses_successful_probes_only() -> None:
    """Successful GET /health and /metrics logs are dropped; errors and API logs remain."""
    access_logger = logging.getLogger("uvicorn.access")
    create_app()
    create_app()
    probe_filters = [f for f in access_logger.filters if isinstance(f, _ProbeAccessLogFilter)]
    assert len(probe_filters) == 1
    log_filter = probe_filters[0]

    assert not log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/health", "1.1", 200)))
    assert not log_filter.filter(
        _access_record(("127.0.0.1:1234", "GET", "/health?live=1", "1.1", 200))
    )
    assert not log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/metrics", "1.1", 200)))

    assert log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/health", "1.1", 500)))
    assert log_filter.filter(_access_record(("127.0.0.1:1234", "POST", "/health", "1.1", 405)))
    assert log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/api/v1/me", "1.1", 200)))
    assert log_filter.filter(_access_record(("only", "two")))
    assert log_filter.filter(_access_record(("127.0.0.1:1234", 123, "/health", "1.1", 200)))
    assert log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/health", "1.1", None)))
    assert log_filter.filter(_access_record(("127.0.0.1:1234", "GET", "/health", "1.1", "abc")))
