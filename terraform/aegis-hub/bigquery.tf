# ------------------------------------------------------------------------------
# BIGQUERY DATASET (The Filing Cabinet)
# ------------------------------------------------------------------------------
resource "google_bigquery_dataset" "incidents" {
  project                    = var.hub_project_id
  dataset_id                 = "aegis_incidents"
  location                   = var.region
  delete_contents_on_destroy = true

  depends_on = [google_project_service.enabled_apis]
}

# ------------------------------------------------------------------------------
# BIGQUERY TABLE (The specific folder inside the cabinet)
# ------------------------------------------------------------------------------
resource "google_bigquery_table" "incidents" {
  project    = var.hub_project_id
  dataset_id = google_bigquery_dataset.incidents.dataset_id
  table_id   = "incidents"

  # Partition by day (makes time-based SLO queries very cheap)
  time_partitioning {
    type          = "DAY"
    field         = "created_at"
    expiration_ms = 31536000000 # 365 days
  }

  # Cluster by common filters (speeds up searching for specific errors)
  clustering = ["client_project_id", "service_name", "severity"]

  # Final incident snapshot. Lifecycle details live in incident_events and views.
  schema = <<EOF
[
  {"name": "incident_id", "type": "STRING", "mode": "REQUIRED"},
  {"name": "idempotency_key", "type": "STRING", "mode": "REQUIRED"},
  {"name": "event_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "source_log_insert_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "client_project_id", "type": "STRING", "mode": "REQUIRED"},
  {"name": "correlation_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "demo_run_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "resource_type", "type": "STRING", "mode": "NULLABLE"},
  {"name": "cluster_name", "type": "STRING", "mode": "NULLABLE"},
  {"name": "namespace", "type": "STRING", "mode": "NULLABLE"},
  {"name": "service_name", "type": "STRING", "mode": "REQUIRED"},
  {"name": "pod_name", "type": "STRING", "mode": "NULLABLE"},
  {"name": "severity", "type": "STRING", "mode": "REQUIRED"},
  {"name": "scenario", "type": "STRING", "mode": "NULLABLE"},
  {"name": "incident_scope", "type": "STRING", "mode": "NULLABLE"},
  {"name": "error_type", "type": "STRING", "mode": "NULLABLE"},
  {"name": "short_message", "type": "STRING", "mode": "NULLABLE"},
  {"name": "stack_trace_preview", "type": "STRING", "mode": "NULLABLE"},
  {"name": "http_method", "type": "STRING", "mode": "NULLABLE"},
  {"name": "path", "type": "STRING", "mode": "NULLABLE"},
  {"name": "status_code", "type": "INTEGER", "mode": "NULLABLE"},
  {"name": "upstream_service", "type": "STRING", "mode": "NULLABLE"},
  {"name": "labels_json", "type": "STRING", "mode": "NULLABLE"},
  {"name": "ai_summary", "type": "STRING", "mode": "NULLABLE"},
  {"name": "ai_recommendation", "type": "STRING", "mode": "NULLABLE"},
  {"name": "slack_channel", "type": "STRING", "mode": "NULLABLE"},
  {"name": "slack_message_ts", "type": "STRING", "mode": "NULLABLE"},
  {"name": "created_at", "type": "TIMESTAMP", "mode": "REQUIRED"},
  {"name": "hub_received_at", "type": "TIMESTAMP", "mode": "REQUIRED"},
  {"name": "incident_persisted_at", "type": "TIMESTAMP", "mode": "NULLABLE"},
  {"name": "first_alert_sent_at", "type": "TIMESTAMP", "mode": "NULLABLE"},
  {"name": "ai_summary_completed_at", "type": "TIMESTAMP", "mode": "NULLABLE"},
  {"name": "processing_completed_at", "type": "TIMESTAMP", "mode": "NULLABLE"},
  {"name": "terminal_status", "type": "STRING", "mode": "REQUIRED"},
  {"name": "terminal_failure_reason", "type": "STRING", "mode": "NULLABLE"}
]
EOF

  deletion_protection = false
}

resource "google_bigquery_table" "incident_events" {
  project    = var.hub_project_id
  dataset_id = google_bigquery_dataset.incidents.dataset_id
  table_id   = "incident_events"

  time_partitioning {
    type          = "DAY"
    field         = "event_timestamp"
    expiration_ms = 31536000000 # 365 days
  }

  clustering = ["incident_id", "event_type", "service_name"]

  schema = <<EOF
[
  {"name": "event_id", "type": "STRING", "mode": "REQUIRED"},
  {"name": "incident_id", "type": "STRING", "mode": "REQUIRED"},
  {"name": "idempotency_key", "type": "STRING", "mode": "NULLABLE"},
  {"name": "event_type", "type": "STRING", "mode": "REQUIRED"},
  {"name": "event_timestamp", "type": "TIMESTAMP", "mode": "REQUIRED"},
  {"name": "client_project_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "service_name", "type": "STRING", "mode": "NULLABLE"},
  {"name": "scenario", "type": "STRING", "mode": "NULLABLE"},
  {"name": "incident_scope", "type": "STRING", "mode": "NULLABLE"},
  {"name": "severity", "type": "STRING", "mode": "NULLABLE"},
  {"name": "error_type", "type": "STRING", "mode": "NULLABLE"},
  {"name": "correlation_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "demo_run_id", "type": "STRING", "mode": "NULLABLE"},
  {"name": "actor", "type": "STRING", "mode": "NULLABLE"},
  {"name": "details_json", "type": "STRING", "mode": "NULLABLE"}
]
EOF

  deletion_protection = false
}

resource "google_bigquery_table" "incidents_current_view" {
  project    = var.hub_project_id
  dataset_id = google_bigquery_dataset.incidents.dataset_id
  table_id   = "incidents_current_v"

  deletion_protection = false

  view {
    use_legacy_sql = false
    query          = <<EOF
WITH event_rollup AS (
  SELECT
    incident_id,
    MIN(IF(event_type = 'RECEIVED', event_timestamp, NULL)) AS received_event_at,
    MIN(IF(event_type = 'ANALYZED', event_timestamp, NULL)) AS analyzed_event_at,
    MIN(IF(event_type = 'SESSION_CREATED', event_timestamp, NULL)) AS session_created_event_at,
    MIN(IF(event_type = 'SLACK_ALERT_SENT', event_timestamp, NULL)) AS slack_alert_sent_event_at,
    MIN(IF(event_type = 'BIGQUERY_PERSISTED', event_timestamp, NULL)) AS bigquery_persisted_event_at,
    MIN(IF(event_type = 'COMPLETED', event_timestamp, NULL)) AS completed_event_at,
    MAX(event_timestamp) AS last_event_at,
    ARRAY_AGG(event_type ORDER BY event_timestamp DESC LIMIT 1)[SAFE_OFFSET(0)] AS latest_event_type
  FROM `${var.hub_project_id}.${google_bigquery_dataset.incidents.dataset_id}.${google_bigquery_table.incident_events.table_id}`
  GROUP BY incident_id
)
SELECT
  i.*,
  r.received_event_at,
  r.analyzed_event_at,
  r.session_created_event_at,
  COALESCE(r.slack_alert_sent_event_at, i.first_alert_sent_at) AS slack_alert_sent_event_at,
  COALESCE(r.bigquery_persisted_event_at, i.incident_persisted_at) AS bigquery_persisted_event_at,
  r.completed_event_at,
  r.last_event_at,
  COALESCE(r.latest_event_type, i.terminal_status) AS latest_event_type,
  TIMESTAMP_DIFF(i.first_alert_sent_at, i.created_at, MILLISECOND) AS alert_latency_ms,
  TIMESTAMP_DIFF(i.processing_completed_at, i.hub_received_at, MILLISECOND) AS processing_latency_ms
FROM `${var.hub_project_id}.${google_bigquery_dataset.incidents.dataset_id}.${google_bigquery_table.incidents.table_id}` AS i
LEFT JOIN event_rollup AS r
USING (incident_id)
EOF
  }
}

resource "google_bigquery_table" "incident_demo_report_view" {
  project    = var.hub_project_id
  dataset_id = google_bigquery_dataset.incidents.dataset_id
  table_id   = "incident_demo_report_v"

  deletion_protection = false

  view {
    use_legacy_sql = false
    query          = <<EOF
SELECT
  DATE(created_at) AS incident_date,
  COALESCE(demo_run_id, 'unassigned') AS demo_run_id,
  client_project_id,
  service_name,
  COALESCE(scenario, 'unknown') AS scenario,
  COALESCE(error_type, 'unknown') AS error_type,
  COALESCE(incident_scope, 'UNKNOWN') AS incident_scope,
  COUNT(*) AS incident_count,
  COUNTIF(slack_message_ts IS NOT NULL) AS slack_alert_count,
  ROUND(AVG(alert_latency_ms), 2) AS avg_alert_latency_ms,
  ROUND(AVG(processing_latency_ms), 2) AS avg_processing_latency_ms
FROM `${var.hub_project_id}.${google_bigquery_dataset.incidents.dataset_id}.${google_bigquery_table.incidents_current_view.table_id}`
GROUP BY
  incident_date,
  demo_run_id,
  client_project_id,
  service_name,
  scenario,
  error_type,
  incident_scope
EOF
  }
}

resource "google_bigquery_table" "incident_slo_report_view" {
  project    = var.hub_project_id
  dataset_id = google_bigquery_dataset.incidents.dataset_id
  table_id   = "incident_slo_report_v"

  deletion_protection = false

  view {
    use_legacy_sql = false
    query          = <<EOF
SELECT
  DATE(created_at) AS incident_date,
  COUNT(*) AS total_incidents,
  COUNTIF(terminal_status = 'SUCCESS') AS successful_incidents,
  ROUND(SAFE_DIVIDE(COUNTIF(terminal_status = 'SUCCESS'), COUNT(*)), 4) AS processing_success_rate,
  ROUND(SAFE_DIVIDE(COUNTIF(slack_message_ts IS NOT NULL), COUNT(*)), 4) AS slack_alert_success_rate,
  ROUND(AVG(alert_latency_ms), 2) AS avg_alert_latency_ms,
  APPROX_QUANTILES(alert_latency_ms, 100)[OFFSET(95)] AS p95_alert_latency_ms,
  ROUND(AVG(processing_latency_ms), 2) AS avg_processing_latency_ms,
  APPROX_QUANTILES(processing_latency_ms, 100)[OFFSET(95)] AS p95_processing_latency_ms
FROM `${var.hub_project_id}.${google_bigquery_dataset.incidents.dataset_id}.${google_bigquery_table.incidents_current_view.table_id}`
GROUP BY incident_date
EOF
  }
}
