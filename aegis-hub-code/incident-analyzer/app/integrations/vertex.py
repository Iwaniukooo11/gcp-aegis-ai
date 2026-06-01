"""Vertex AI / Gemini integration for Incident Analyzer.

Gemini uses single-turn generate_content — no chat history is needed here
because the input is always the raw log payload, not a conversation.
Firestore is populated after these steps run.
"""
import json

import vertexai
from vertexai.generative_models import GenerationConfig, GenerativeModel

from app.config import get_settings

_initialized = False


def _ensure_init() -> None:
    global _initialized
    if not _initialized:
        s = get_settings()
        vertexai.init(project=s.gcp_project, location=s.gcp_region)
        _initialized = True


def _get_model() -> GenerativeModel:
    _ensure_init()
    return GenerativeModel(get_settings().vertex_model)


def _structured_payload(raw_log: dict) -> dict:
    payload = raw_log.get("jsonPayload")
    if isinstance(payload, dict):
        return payload
    text_payload = raw_log.get("textPayload", "")
    if not isinstance(text_payload, str):
        return {}
    try:
        decoded = json.loads(text_payload)
    except json.JSONDecodeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _structured_incident_normalization(raw_log: dict) -> dict | None:
    payload = _structured_payload(raw_log)
    if not payload.get("incident_candidate") or not payload.get("error_type"):
        return None

    short_message = str(payload.get("message") or payload.get("stack_trace_preview") or "").strip()
    return {
        "error_type": str(payload.get("error_type") or ""),
        "short_message": short_message[:120],
        "stack_trace_preview": str(payload.get("stack_trace_preview") or short_message)[:500],
        "service_name": str(payload.get("service_name") or ""),
        "severity": str(raw_log.get("severity") or payload.get("severity") or "ERROR").upper(),
    }


def _business_incident_classification(raw_log: dict) -> dict | None:
    payload = _structured_payload(raw_log)
    error_type = str(payload.get("error_type") or "")
    scenario = str(payload.get("scenario") or "")
    message = str(payload.get("message") or payload.get("stack_trace_preview") or "").strip()
    path = str(payload.get("path") or "")
    upstream_service = str(payload.get("upstream_service") or "")
    service_name = str(payload.get("service_name") or "")

    if path == "/api/checkout" and (
        scenario == "PYTHON_CHECKOUT_CALCULATION_BUG" or error_type == "CheckoutCalculationError"
    ):
        return {
            "ai_summary": (
                "Customer checkout failed inside python-api because the checkout calculation produced "
                "an invalid total."
            ),
            "ai_recommendation": (
                "Inspect python-api checkout calculation and discount logic, then check recent code or "
                "configuration changes before rolling forward or back."
            ),
        }

    if path == "/api/checkout" and upstream_service == "java-api" and (
        scenario == "PYTHON_DOWNSTREAM_TIMEOUT"
        or "timeout" in error_type.lower()
        or "timeout" in message.lower()
    ):
        return {
            "ai_summary": (
                "Customer checkout failed because the java-api pricing dependency did not respond "
                "before the configured timeout."
            ),
            "ai_recommendation": (
                "Check java-api pricing latency and availability first, then verify pod CPU, memory, "
                "and recent rollout or configuration changes."
            ),
        }

    if path == "/api/checkout" and upstream_service == "java-api" and (
        scenario == "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION"
        or error_type == "DownstreamMalformedResponseError"
    ):
        return {
            "ai_summary": (
                "Customer checkout failed because java-api returned a malformed pricing response."
            ),
            "ai_recommendation": (
                "Inspect the java-api pricing response contract, recent deployments, and schema changes; "
                "verify python-api still receives subtotal, tax, currency, and total fields."
            ),
        }

    if path == "/api/checkout" and upstream_service == "java-api":
        return {
            "ai_summary": (
                "Customer checkout failed because the java-api pricing dependency returned an error "
                "to python-api."
            ),
            "ai_recommendation": (
                "Inspect java-api pricing health, recent logs, and recent rollout or configuration changes; "
                "use Monitoring metrics to confirm whether CPU or memory pressure contributed."
            ),
        }

    if service_name == "java-api" and (
        scenario == "JAVA_PRICING_5XX" or error_type == "PricingUnavailableException"
    ):
        return {
            "ai_summary": "java-api could not serve pricing because its pricing backend returned HTTP 503.",
            "ai_recommendation": (
                "Inspect java-api pricing backend health, recent dependency errors, and pod metrics; "
                "confirm whether this dependency signal also caused python-api checkout failures."
            ),
        }

    return None


def _fallback_value(value: object, default: str) -> str:
    text = str(value or "").strip()
    return text if text else default


def _slack_line(text: str) -> str:
    return " ".join(str(text).strip().split())


def _deterministic_slack_alert(incident_id: str, normalized: dict, classification: dict) -> str:
    service_name = _fallback_value(normalized.get("service_name"), "unknown-service")
    severity = _fallback_value(normalized.get("severity"), "ERROR")
    error_type = _fallback_value(normalized.get("error_type"), "unknown-error")
    ai_summary = _fallback_value(classification.get("ai_summary"), "Incident detected.")
    ai_recommendation = _fallback_value(
        classification.get("ai_recommendation"),
        "Inspect service logs, recent changes, and Cloud Monitoring metrics.",
    )
    return "\n".join(
        [
            f"*{incident_id}* | Service: *{service_name}* | Severity: *{severity}* | Error: *{error_type}*",
            f"*Summary:* {_slack_line(ai_summary)}",
            f"*Recommendation:* {_slack_line(ai_recommendation)}",
            f"_Reply in this thread with `@Aegis AI {incident_id} <your question>` for incident-specific analysis._",
        ]
    )


def normalize_log(raw_log: dict) -> dict:
    """Gemini step 1 — extract structured incident fields from a raw Cloud Logging entry.

    Returns a dict with keys: error_type, short_message, stack_trace_preview,
    service_name, severity.
    """
    structured = _structured_incident_normalization(raw_log)
    if structured is not None:
        return structured

    model = _get_model()
    system_prompt = (
        "You are an SRE incident normalizer. "
        "Extract structured fields from the provided Cloud Logging LogEntry JSON. "
        "Return ONLY valid JSON with these keys: "
        "error_type (string), short_message (string, max 120 chars), "
        "stack_trace_preview (string, max 500 chars, most relevant part only), "
        "service_name (string), severity (string). "
        "If jsonPayload.upstream_service is present, short_message should mention the dependency. "
        "Do not call an incident chaos engineering unless the failing request path is /chaos/* "
        "or the message explicitly says chaos. "
        "If a field is unavailable set it to null."
    )
    response = model.generate_content(
        [system_prompt, "Log entry:\n" + json.dumps(raw_log, default=str)],
        generation_config=GenerationConfig(
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )
    return json.loads(response.text)


def classify_incident(normalized: dict, raw_log: dict) -> dict:
    """Gemini step 2 — classify incident and produce ai_summary + ai_recommendation.

    Returns a dict with keys: ai_summary (string), ai_recommendation (string).
    """
    business_classification = _business_incident_classification(raw_log)
    if business_classification is not None:
        return business_classification

    model = _get_model()
    system_prompt = (
        "You are an SRE incident analyst. "
        "Given the normalized incident fields and original log, produce a concise diagnosis. "
        "Focus on the business symptom and dependency path. "
        "Do not describe an incident as intentional chaos unless the failing request path is /chaos/* "
        "or the log message explicitly says chaos. "
        "Return ONLY valid JSON with keys: "
        "ai_summary (1-2 sentences explaining likely cause), "
        "ai_recommendation (1-2 actionable next steps)."
    )
    payload = {
        "normalized_fields": normalized,
        "log_message": raw_log.get("textPayload") or raw_log.get("jsonPayload", {}),
    }
    response = model.generate_content(
        [system_prompt, json.dumps(payload, default=str)],
        generation_config=GenerationConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    return json.loads(response.text)


def format_slack_alert(incident_id: str, normalized: dict, classification: dict) -> str:
    """Produce a ready-to-post Slack mrkdwn alert string.

    Returns a plain Slack mrkdwn string (no JSON wrapper).
    """
    return _deterministic_slack_alert(incident_id, normalized, classification)
