"""BigQuery integration for Query Processor."""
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


def _table_ref(table_name: str) -> str:
    s = get_settings()
    return f"`{s.gcp_project}.{s.bigquery_dataset}.{table_name}`"


def _build_latest_incidents_query(table: str) -> str:
    return f"""
        SELECT
            incident_id,
            service_name,
            client_project_id,
            severity,
            scenario,
            incident_scope,
            error_type,
            short_message,
            ai_summary,
            upstream_service,
            path,
            status_code,
            demo_run_id,
            created_at
        FROM {table}
        WHERE
            terminal_status IN ('SUCCESS', 'PARTIAL_SUCCESS')
            AND severity IN ('ERROR', 'CRITICAL', 'ALERT', 'EMERGENCY')
            AND error_type IS NOT NULL
            AND TRIM(error_type) != ''
            AND COALESCE(incident_scope, 'SERVICE_SIGNAL') IN ('CUSTOMER_IMPACT', 'DEPENDENCY_SIGNAL')
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY incident_id
            ORDER BY created_at DESC
        ) = 1
        ORDER BY created_at DESC
        LIMIT @limit
    """


def get_latest_incidents(limit: int = 10) -> list[dict]:
    """Return the most recent successfully processed incidents from BigQuery.

    The latest list is backed by the current incident view and includes
    customer-impact plus dependency-signal incidents from realistic scenarios.
    Caller is responsible for formatting times as minutes_ago.
    """
    s = get_settings()
    table = _table_ref(s.bigquery_incidents_current_view)
    query = _build_latest_incidents_query(table)
    job = _get_client().query(
        query,
        job_config=bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("limit", "INT64", limit)
            ]
        ),
    )
    return [dict(row) for row in job.result()]


def build_incident_event(
    *,
    incident_id: str,
    event_type: str,
    session: Mapping,
    actor: str = "query-processor",
    details: Mapping | None = None,
) -> dict:
    """Build an append-only incident interaction event row."""
    return {
        "event_id": str(uuid4()),
        "incident_id": incident_id,
        "idempotency_key": "",
        "event_type": event_type,
        "event_timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "client_project_id": session.get("client_project_id", ""),
        "service_name": session.get("service_name", ""),
        "scenario": session.get("scenario", ""),
        "incident_scope": session.get("incident_scope", ""),
        "severity": session.get("severity", ""),
        "error_type": session.get("error_type", ""),
        "correlation_id": session.get("correlation_id", ""),
        "demo_run_id": session.get("demo_run_id", ""),
        "actor": actor,
        "details_json": json.dumps(details or {}, sort_keys=True),
    }


def insert_event(row: dict) -> None:
    """Append a Query Processor event row to BigQuery."""
    s = get_settings()
    errors = _get_client().insert_rows_json(
        f"{s.gcp_project}.{s.bigquery_dataset}.{s.bigquery_incident_events_table}",
        [row],
    )
    if errors:
        raise RuntimeError(f"BigQuery event insert errors: {errors}")
