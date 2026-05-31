"""BigQuery integration for Incident Analyzer.

Writes one final incident snapshot per real incident occurrence and append-only
lifecycle events for analytics/reporting.
"""
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from uuid import uuid4

from google.cloud import bigquery

from app.config import get_settings

_client: bigquery.Client | None = None


def _get_client() -> bigquery.Client:
    global _client
    if _client is None:
        _client = bigquery.Client(project=get_settings().gcp_project)
    return _client


def _table_ref() -> str:
    s = get_settings()
    return f"{s.gcp_project}.{s.bigquery_dataset}.{s.bigquery_incidents_table}"


def _events_table_ref() -> str:
    s = get_settings()
    return f"{s.gcp_project}.{s.bigquery_dataset}.{s.bigquery_incident_events_table}"


def _iso_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _parse_log_timestamp(raw: str) -> str | None:
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.isoformat()


def insert_incident(row: dict, insert_id: str | None = None) -> None:
    """Insert a single incident row into BigQuery.

    Expects a dict whose keys match the aegis_incidents.incidents schema.
    Raises on insert errors.
    """
    client = _get_client()
    kwargs = {"row_ids": [insert_id]} if insert_id else {}
    errors = client.insert_rows_json(_table_ref(), [row], **kwargs)
    if errors:
        raise RuntimeError(f"BigQuery insert errors: {errors}")


def insert_event(row: dict, insert_id: str | None = None) -> None:
    """Append a lifecycle event row to BigQuery."""
    client = _get_client()
    kwargs = {"row_ids": [insert_id]} if insert_id else {}
    errors = client.insert_rows_json(_events_table_ref(), [row], **kwargs)
    if errors:
        raise RuntimeError(f"BigQuery event insert errors: {errors}")


def incident_exists_by_idempotency_key(idempotency_key: str) -> bool:
    """Return whether BigQuery already has an incident row for this idempotency key."""
    client = _get_client()
    query = (
        f"SELECT 1 FROM `{_table_ref()}` "
        "WHERE idempotency_key = @idempotency_key "
        "LIMIT 1"
    )
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("idempotency_key", "STRING", idempotency_key)
        ]
    )
    return next(iter(client.query(query, job_config=job_config)), None) is not None


def classify_incident_scope(service_name: str, path: str, upstream_service: str) -> str:
    """Classify whether an incident directly affects customers or a dependency."""
    if service_name == "python-api" and path == "/api/checkout":
        return "CUSTOMER_IMPACT"
    if upstream_service or service_name == "java-api":
        return "DEPENDENCY_SIGNAL"
    return "SERVICE_SIGNAL"


def build_incident_event(
    *,
    incident_id: str,
    event_type: str,
    idempotency_key: str = "",
    client_project_id: str = "",
    service_name: str = "",
    scenario: str = "",
    incident_scope: str = "",
    severity: str = "",
    error_type: str = "",
    correlation_id: str = "",
    demo_run_id: str = "",
    actor: str = "incident-analyzer",
    details: Mapping | None = None,
    event_timestamp: str | None = None,
) -> dict:
    """Build an append-only incident lifecycle event row."""
    return {
        "event_id": str(uuid4()),
        "incident_id": incident_id,
        "idempotency_key": idempotency_key,
        "event_type": event_type,
        "event_timestamp": event_timestamp or _iso_now(),
        "client_project_id": client_project_id,
        "service_name": service_name,
        "scenario": scenario,
        "incident_scope": incident_scope,
        "severity": severity,
        "error_type": error_type,
        "correlation_id": correlation_id,
        "demo_run_id": demo_run_id,
        "actor": actor,
        "details_json": json.dumps(details or {}, sort_keys=True),
    }


def build_incident_row(
    incident_id: str,
    idempotency_key: str,
    event_id: str,
    source_log_insert_id: str,
    client_project_id: str,
    correlation_id: str,
    demo_run_id: str,
    resource_type: str,
    cluster_name: str,
    namespace: str,
    service_name: str,
    pod_name: str,
    severity: str,
    scenario: str,
    incident_scope: str,
    error_type: str,
    short_message: str,
    stack_trace_preview: str,
    http_method: str,
    path: str,
    status_code: int | None,
    upstream_service: str,
    labels_json: str,
    ai_summary: str,
    ai_recommendation: str,
    terminal_status: str,
    terminal_failure_reason: str = "",
    slack_channel: str | None = None,
    slack_message_ts: str | None = None,
    first_alert_sent_at: str | None = None,
    hub_received_at: str | None = None,
    log_timestamp: str = "",
) -> dict:
    """Build a BigQuery row dict with all required and optional incident fields."""
    now = _iso_now()
    received_at = hub_received_at or now
    created_at = _parse_log_timestamp(log_timestamp) or received_at
    return {
        "incident_id": incident_id,
        "idempotency_key": idempotency_key,
        "event_id": event_id,
        "source_log_insert_id": source_log_insert_id,
        "client_project_id": client_project_id,
        "correlation_id": correlation_id,
        "demo_run_id": demo_run_id,
        "resource_type": resource_type,
        "cluster_name": cluster_name,
        "namespace": namespace,
        "service_name": service_name,
        "pod_name": pod_name,
        "severity": severity,
        "scenario": scenario,
        "incident_scope": incident_scope,
        "error_type": error_type,
        "short_message": short_message,
        "stack_trace_preview": stack_trace_preview,
        "http_method": http_method,
        "path": path,
        "status_code": status_code,
        "upstream_service": upstream_service,
        "labels_json": labels_json,
        "ai_summary": ai_summary,
        "ai_recommendation": ai_recommendation,
        "slack_channel": slack_channel,
        "slack_message_ts": slack_message_ts,
        "created_at": created_at,
        "hub_received_at": received_at,
        "incident_persisted_at": now,
        "first_alert_sent_at": first_alert_sent_at,
        "ai_summary_completed_at": now if ai_summary else None,
        "processing_completed_at": now,
        "terminal_status": terminal_status,
        "terminal_failure_reason": terminal_failure_reason,
    }
