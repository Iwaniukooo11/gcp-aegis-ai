import json

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import error_response
from app.java_client import (
    DownstreamBadResponseError,
    DownstreamMalformedResponseError,
    DownstreamTimeoutError,
    JavaApiClient,
    JavaPricingResponse,
)
from app.main import create_app


class FakeJavaClient:
    def __init__(
        self,
        *,
        pricing: JavaPricingResponse | None = None,
        exception: Exception | None = None,
    ) -> None:
        self.pricing = pricing or JavaPricingResponse(
            service_name="java-api",
            client_project_id="aegis-client-420",
            environment="local",
            scenario="JAVA_PRICING",
            currency="USD",
            subtotal_cents=1299,
            tax_cents=104,
            total_cents=1403,
        )
        self.exception = exception
        self.calls: list[tuple[str, str]] = []

    async def get_pricing(self, correlation_id: str, demo_run_id: str = "") -> JavaPricingResponse:
        self.calls.append((correlation_id, demo_run_id))
        if self.exception:
            raise self.exception
        return self.pricing


def make_client(settings: Settings | None = None, java_client=None) -> TestClient:
    app = create_app(settings or Settings())
    if java_client is not None:
        app.state.java_client = java_client
    return TestClient(app)


def test_liveness_returns_default_metadata() -> None:
    client = make_client()

    response = client.get("/healthz/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "live",
        "service_name": "python-api",
        "environment": "local",
        "client_project_id": "aegis-client-420",
    }
    assert response.headers["X-Correlation-ID"]


def test_readiness_returns_default_metadata() -> None:
    client = make_client()

    response = client.get("/healthz/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service_name": "python-api",
        "environment": "local",
        "client_project_id": "aegis-client-420",
    }


def test_info_returns_service_metadata() -> None:
    client = make_client()

    response = client.get("/api/info")

    assert response.status_code == 200
    assert response.json() == {
        "service_name": "python-api",
        "client_project_id": "aegis-client-420",
        "environment": "local",
        "team": "demo",
        "version": "0.1.0",
    }


def test_work_returns_deterministic_workload_response() -> None:
    client = make_client()

    response = client.get("/api/work")

    assert response.status_code == 200
    assert response.json() == {
        "service_name": "python-api",
        "client_project_id": "aegis-client-420",
        "environment": "local",
        "scenario": "PYTHON_WORK",
        "work_units": 17,
        "result": "completed",
    }


def test_checkout_calls_java_pricing_and_returns_checkout() -> None:
    java_client = FakeJavaClient()
    client = make_client(java_client=java_client)

    response = client.get("/api/checkout", headers={"X-Correlation-ID": "checkout-test-001"})

    assert response.status_code == 200
    assert response.json() == {
        "service_name": "python-api",
        "client_project_id": "aegis-client-420",
        "environment": "local",
        "scenario": "PYTHON_CHECKOUT",
        "upstream_service": "java-api",
        "currency": "USD",
        "subtotal_cents": 1299,
        "tax_cents": 104,
        "total_cents": 1403,
        "checkout_id": "checkout-local-001",
        "result": "completed",
    }
    assert java_client.calls == [("checkout-test-001", "")]


def test_correlation_id_is_propagated() -> None:
    client = make_client()

    response = client.get("/api/info", headers={"X-Correlation-ID": "local-test-001"})

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "local-test-001"


def test_demo_run_id_is_propagated_and_logged(capsys) -> None:
    client = make_client()

    response = client.get(
        "/api/info",
        headers={
            "X-Correlation-ID": "local-test-001",
            "X-Demo-Run-ID": "demo-final-001",
        },
    )

    assert response.status_code == 200
    assert response.headers["X-Demo-Run-ID"] == "demo-final-001"
    payload = latest_request_log(capsys)
    assert payload["correlation_id"] == "local-test-001"
    assert payload["demo_run_id"] == "demo-final-001"


def test_correlation_id_is_generated_when_missing() -> None:
    client = make_client()

    response = client.get("/api/info")

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"]


def test_settings_can_be_overridden() -> None:
    client = make_client(
        Settings(
            SERVICE_NAME="python-api-test",
            CLIENT_PROJECT_ID="test-project",
            ENVIRONMENT="test",
            TEAM="platform",
            VERSION="9.9.9",
        )
    )

    response = client.get("/api/info")

    assert response.status_code == 200
    assert response.json() == {
        "service_name": "python-api-test",
        "client_project_id": "test-project",
        "environment": "test",
        "team": "platform",
        "version": "9.9.9",
    }


def test_settings_read_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("CLIENT_PROJECT_ID", "env-project")
    monkeypatch.setenv("ENVIRONMENT", "env")
    monkeypatch.setenv("TEAM", "observability")

    client = make_client(Settings())

    response = client.get("/api/info")

    assert response.status_code == 200
    assert response.json() == {
        "service_name": "python-api",
        "client_project_id": "env-project",
        "environment": "env",
        "team": "observability",
        "version": "0.1.0",
    }


def test_error_response_shape() -> None:
    response = error_response(
        status_code=504,
        code="DOWNSTREAM_TIMEOUT",
        message="Checkout failed because java-api pricing request exceeded configured timeout",
        service_name="python-api",
        scenario="PYTHON_DOWNSTREAM_TIMEOUT",
        correlation_id="local-test-001",
        error_type="DownstreamTimeoutError",
    )

    assert response.status_code == 504
    assert json.loads(response.body) == {
        "error": {
            "code": "DOWNSTREAM_TIMEOUT",
            "message": "Checkout failed because java-api pricing request exceeded configured timeout",
            "service_name": "python-api",
            "scenario": "PYTHON_DOWNSTREAM_TIMEOUT",
            "correlation_id": "local-test-001",
            "error_type": "DownstreamTimeoutError",
        }
    }


def test_request_log_is_single_line_json(capsys) -> None:
    client = make_client()

    response = client.get("/api/info", headers={"X-Correlation-ID": "log-test-001"})

    assert response.status_code == 200
    captured = capsys.readouterr()
    log_line = captured.out.strip().splitlines()[-1]
    payload = json.loads(log_line)
    assert payload["severity"] == "INFO"
    assert payload["message"] == "Request completed"
    assert payload["service_name"] == "python-api"
    assert payload["client_project_id"] == "aegis-client-420"
    assert payload["environment"] == "local"
    assert payload["team"] == "demo"
    assert payload["correlation_id"] == "log-test-001"
    assert payload["http_method"] == "GET"
    assert payload["path"] == "/api/info"
    assert payload["status_code"] == 200
    assert payload["incident_candidate"] is False
    assert isinstance(payload["duration_ms"], float)


def test_checkout_timeout_returns_standard_error_and_log(capsys) -> None:
    client = make_client(
        java_client=FakeJavaClient(exception=DownstreamTimeoutError("java-api pricing request exceeded configured timeout"))
    )

    response = client.get("/api/checkout", headers={"X-Correlation-ID": "timeout-test-001"})

    assert response.status_code == 504
    assert response.headers["X-Correlation-ID"] == "timeout-test-001"
    assert response.json() == {
        "error": {
            "code": "DOWNSTREAM_TIMEOUT",
            "message": "Checkout failed because java-api pricing request exceeded configured timeout",
            "service_name": "python-api",
            "scenario": "PYTHON_DOWNSTREAM_TIMEOUT",
            "correlation_id": "timeout-test-001",
            "error_type": "DownstreamTimeoutError",
        }
    }
    payload = latest_request_log(capsys)
    assert payload["severity"] == "ERROR"
    assert payload["incident_candidate"] is True
    assert payload["scenario"] == "PYTHON_DOWNSTREAM_TIMEOUT"
    assert payload["error_type"] == "DownstreamTimeoutError"
    assert payload["correlation_id"] == "timeout-test-001"
    assert payload["upstream_service"] == "java-api"
    assert payload["message"] == "Checkout failed because java-api pricing request exceeded configured timeout"
    assert payload["path"] == "/api/checkout"
    assert payload["stack_trace_preview"] == "Checkout failed because java-api pricing request exceeded configured timeout"


def test_checkout_downstream_5xx_returns_bad_gateway_and_clean_log(capsys) -> None:
    client = make_client(java_client=FakeJavaClient(exception=DownstreamBadResponseError("java-api pricing returned HTTP 503")))

    response = client.get("/api/checkout", headers={"X-Correlation-ID": "bad-response-test-001"})

    assert response.status_code == 502
    assert response.json() == {
        "error": {
            "code": "DOWNSTREAM_BAD_RESPONSE",
            "message": "Checkout failed because java-api pricing returned HTTP 503",
            "service_name": "python-api",
            "scenario": "PYTHON_DOWNSTREAM_5XX",
            "correlation_id": "bad-response-test-001",
            "error_type": "DownstreamBadResponseError",
        }
    }
    payload = latest_request_log(capsys)
    assert payload["severity"] == "ERROR"
    assert payload["message"] == "Checkout failed because java-api pricing returned HTTP 503"
    assert payload["incident_candidate"] is True
    assert payload["scenario"] == "PYTHON_DOWNSTREAM_5XX"
    assert payload["error_type"] == "DownstreamBadResponseError"
    assert payload["upstream_service"] == "java-api"
    assert payload["path"] == "/api/checkout"
    assert "chaos" not in payload["message"].lower()
    assert "chaos" not in payload["stack_trace_preview"].lower()


def test_checkout_contract_regression_returns_specific_error_and_log(capsys) -> None:
    client = make_client(
        java_client=FakeJavaClient(exception=DownstreamMalformedResponseError("java-api pricing returned malformed response"))
    )

    response = client.get("/api/checkout", headers={"X-Correlation-ID": "contract-test-001"})

    assert response.status_code == 502
    assert response.json() == {
        "error": {
            "code": "DOWNSTREAM_CONTRACT_REGRESSION",
            "message": "Checkout failed because java-api pricing returned malformed response",
            "service_name": "python-api",
            "scenario": "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION",
            "correlation_id": "contract-test-001",
            "error_type": "DownstreamMalformedResponseError",
        }
    }
    payload = latest_request_log(capsys)
    assert payload["severity"] == "ERROR"
    assert payload["incident_candidate"] is True
    assert payload["scenario"] == "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION"
    assert payload["error_type"] == "DownstreamMalformedResponseError"
    assert payload["upstream_service"] == "java-api"
    assert payload["path"] == "/api/checkout"


def test_checkout_calculation_bug_returns_specific_error_and_log(capsys) -> None:
    java_client = FakeJavaClient()
    client = make_client(java_client=java_client)

    enable = client.post("/admin/failures/checkout-calculation-bug?seconds=5")
    response = client.get(
        "/api/checkout",
        headers={
            "X-Correlation-ID": "calculation-test-001",
            "X-Demo-Run-ID": "demo-final-001",
        },
    )

    assert enable.status_code == 202
    assert enable.json()["scenario"] == "PYTHON_CHECKOUT_CALCULATION_BUG"
    assert response.status_code == 500
    assert response.headers["X-Demo-Run-ID"] == "demo-final-001"
    assert response.json() == {
        "error": {
            "code": "CHECKOUT_CALCULATION_FAILED",
            "message": "Checkout failed because checkout discount calculation produced invalid total",
            "service_name": "python-api",
            "scenario": "PYTHON_CHECKOUT_CALCULATION_BUG",
            "correlation_id": "calculation-test-001",
            "error_type": "CheckoutCalculationError",
        }
    }
    assert java_client.calls == [("calculation-test-001", "demo-final-001")]
    payload = latest_request_log(capsys)
    assert payload["severity"] == "ERROR"
    assert payload["incident_candidate"] is True
    assert payload["scenario"] == "PYTHON_CHECKOUT_CALCULATION_BUG"
    assert payload["error_type"] == "CheckoutCalculationError"
    assert payload["demo_run_id"] == "demo-final-001"
    assert payload["upstream_service"] == "java-api"
    assert payload["path"] == "/api/checkout"


def test_failure_status_and_reset_clear_checkout_calculation_bug() -> None:
    client = make_client()

    reset = client.post("/admin/failures/reset")
    status = client.get("/admin/failures")
    enabled = client.post("/admin/failures/checkout-calculation-bug?seconds=5")
    active = client.get("/admin/failures")
    reset_again = client.post("/admin/failures/reset")
    cleared = client.get("/admin/failures")

    assert reset.status_code == 200
    assert status.json()["checkout_calculation_bug_active"] is False
    assert enabled.status_code == 202
    assert active.json()["checkout_calculation_bug_active"] is True
    assert active.json()["checkout_calculation_bug_expires_at"]
    assert reset_again.json()["status"] == "reset"
    assert cleared.json()["checkout_calculation_bug_active"] is False
    assert cleared.json()["checkout_calculation_bug_expires_at"] is None


def test_python_value_error_chaos_returns_standard_error(capsys) -> None:
    client = make_client()

    response = client.post("/chaos/exception?type=value_error", headers={"X-Correlation-ID": "value-error-001"})

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "PYTHON_VALUE_ERROR",
            "message": "Python value error chaos exception",
            "service_name": "python-api",
            "scenario": "PYTHON_EXCEPTION_VALUE_ERROR",
            "correlation_id": "value-error-001",
            "error_type": "ValueError",
        }
    }
    payload = latest_request_log(capsys)
    assert payload["severity"] == "ERROR"
    assert payload["scenario"] == "PYTHON_EXCEPTION_VALUE_ERROR"
    assert payload["error_type"] == "ValueError"
    assert payload["incident_candidate"] is True
    preview = payload["stack_trace_preview"]
    assert "Traceback" in preview
    assert "chaos.py" in preview
    assert "ValueError" in preview


def test_python_runtime_error_chaos_returns_standard_error() -> None:
    client = make_client()

    response = client.post("/chaos/exception?type=runtime_error")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "PYTHON_RUNTIME_ERROR"
    assert response.json()["error"]["scenario"] == "PYTHON_EXCEPTION_RUNTIME_ERROR"
    assert response.json()["error"]["error_type"] == "RuntimeError"


def test_invalid_python_chaos_type_returns_bad_request() -> None:
    client = make_client()

    response = client.post("/chaos/exception?type=unsupported")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CHAOS_REQUEST"
    assert response.json()["error"]["scenario"] == "PYTHON_EXCEPTION_INVALID_TYPE"
    assert response.json()["error"]["error_type"] == "InvalidChaosRequest"


def test_python_chaos_disabled_returns_forbidden() -> None:
    client = make_client(Settings(CHAOS_ENABLED=False))

    response = client.post("/chaos/exception?type=value_error")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CHAOS_DISABLED"
    assert response.json()["error"]["scenario"] == "PYTHON_CHAOS_DISABLED"


def test_java_client_forwards_correlation_and_demo_run_id() -> None:
    seen_headers: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(
            {
                "correlation_id": request.headers["X-Correlation-ID"],
                "demo_run_id": request.headers["X-Demo-Run-ID"],
            }
        )
        return httpx.Response(
            200,
            json={
                "service_name": "java-api",
                "client_project_id": "aegis-client-420",
                "environment": "local",
                "scenario": "JAVA_PRICING",
                "currency": "USD",
                "subtotal_cents": 1299,
                "tax_cents": 104,
                "total_cents": 1403,
            },
        )

    java_client = JavaApiClient(Settings(JAVA_API_BASE_URL="http://java-api"), transport=httpx.MockTransport(handler))

    pricing = anyio.run(java_client.get_pricing, "forward-test-001", "demo-final-001")

    assert pricing.total_cents == 1403
    assert seen_headers == [
        {
            "correlation_id": "forward-test-001",
            "demo_run_id": "demo-final-001",
        }
    ]


def test_java_client_maps_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    java_client = JavaApiClient(Settings(JAVA_API_BASE_URL="http://java-api"), transport=httpx.MockTransport(handler))

    with pytest.raises(DownstreamTimeoutError):
        anyio.run(java_client.get_pricing, "timeout-test-001")


def test_java_client_maps_http_503_to_business_dependency_error() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"code": "JAVA_PRICING_UNAVAILABLE"}})

    java_client = JavaApiClient(Settings(JAVA_API_BASE_URL="http://java-api"), transport=httpx.MockTransport(handler))

    with pytest.raises(DownstreamBadResponseError, match="java-api pricing returned HTTP 503"):
        anyio.run(java_client.get_pricing, "pricing-503-test-001")


def test_java_client_rejects_malformed_response() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"not": "pricing"})

    java_client = JavaApiClient(Settings(JAVA_API_BASE_URL="http://java-api"), transport=httpx.MockTransport(handler))

    with pytest.raises(DownstreamMalformedResponseError):
        anyio.run(java_client.get_pricing, "malformed-test-001")


def latest_request_log(capsys) -> dict:
    captured = capsys.readouterr()
    log_line = captured.out.strip().splitlines()[-1]
    return json.loads(log_line)
