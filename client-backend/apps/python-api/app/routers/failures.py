from datetime import UTC, datetime

from fastapi import APIRouter, Request

from app.config import Settings
from app.context import correlation_id_var
from app.errors import error_response
from app.failure_state import PythonFailureState


router = APIRouter(prefix="/admin/failures", tags=["failures"])
MAX_FAILURE_SECONDS = 300


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _failure_state(request: Request) -> PythonFailureState:
    return request.app.state.failure_state


def _expires_at_iso(expires_at: float | None) -> str | None:
    if expires_at is None:
        return None
    return datetime.fromtimestamp(expires_at, tz=UTC).isoformat()


def _status(request: Request, status: str) -> dict:
    state = _failure_state(request)
    return {
        "status": status,
        "checkout_calculation_bug_active": state.checkout_calculation_bug_active(),
        "checkout_calculation_bug_expires_at": _expires_at_iso(
            state.checkout_calculation_bug_expires_at()
        ),
    }


def _validate_seconds(request: Request, seconds: int, scenario: str):
    settings = _settings(request)
    correlation_id = correlation_id_var.get() or "unknown"
    if not settings.chaos_enabled:
        return error_response(
            status_code=403,
            code="CHAOS_DISABLED",
            message="Failure endpoints are disabled",
            service_name=settings.service_name,
            scenario="PYTHON_CHAOS_DISABLED",
            correlation_id=correlation_id,
            error_type="ChaosDisabled",
        )
    if seconds < 1 or seconds > MAX_FAILURE_SECONDS:
        return error_response(
            status_code=400,
            code="INVALID_FAILURE_REQUEST",
            message=f"seconds must be between 1 and {MAX_FAILURE_SECONDS}",
            service_name=settings.service_name,
            scenario=scenario,
            correlation_id=correlation_id,
            error_type="InvalidFailureRequest",
        )
    return None


@router.get("")
def status(request: Request) -> dict:
    return _status(request, "ok")


@router.post("/reset")
def reset(request: Request) -> dict:
    _failure_state(request).reset()
    return _status(request, "reset")


@router.post("/checkout-calculation-bug", status_code=202)
def checkout_calculation_bug(request: Request, seconds: int) -> dict:
    scenario = "PYTHON_CHECKOUT_CALCULATION_BUG"
    validation_error = _validate_seconds(request, seconds, scenario)
    if validation_error is not None:
        return validation_error
    expires_at = _failure_state(request).enable_checkout_calculation_bug(seconds)
    return {
        "status": "accepted",
        "scenario": scenario,
        "expires_at": _expires_at_iso(expires_at),
    }
