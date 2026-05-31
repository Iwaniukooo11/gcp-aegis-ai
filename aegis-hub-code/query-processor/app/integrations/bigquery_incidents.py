"""BigQuery read integration for Query Processor.

Only reads incident rows — Query Processor never writes to BigQuery.
"""
from google.cloud import bigquery

from app.config import get_settings

_client: bigquery.Client | None = None


def _get_client() -> bigquery.Client:
    global _client
    if _client is None:
        _client = bigquery.Client(project=get_settings().gcp_project)
    return _client


def _build_latest_incidents_query(table: str) -> str:
    return f"""
        SELECT
            incident_id,
            service_name,
            client_project_id,
            severity,
            error_type,
            short_message,
            ai_summary,
            created_at
        FROM {table}
        WHERE
            terminal_status = 'SUCCESS'
            AND severity IN ('ERROR', 'CRITICAL', 'ALERT', 'EMERGENCY')
            AND error_type IS NOT NULL
            AND TRIM(error_type) != ''
            AND service_name = 'python-api'
            AND error_type IN ('DownstreamTimeoutError', 'DownstreamBadResponseError')
            AND STARTS_WITH(short_message, 'Checkout failed')
            AND (
                JSON_VALUE(labels_json, '$."k8s-pod/app_kubernetes_io/part-of"') = 'aegis-ai'
                OR service_name = 'python-api'
            )
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY incident_id
            ORDER BY created_at DESC
        ) = 1
        ORDER BY created_at DESC
        LIMIT @limit
    """


def get_latest_incidents(limit: int = 10) -> list[dict]:
    """Return the most recent successfully processed incidents from BigQuery.

    Only completed, customer-facing checkout dependency incidents are returned.
    Direct upstream failures and older `/chaos/*` smoke-test incidents may still
    be stored for audit/debugging, but they are intentionally hidden from the
    professor-facing latest-incidents Slack command.
    Caller is responsible for formatting times as minutes_ago.
    """
    s = get_settings()
    table = f"`{s.gcp_project}.{s.bigquery_dataset}.{s.bigquery_incidents_table}`"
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
