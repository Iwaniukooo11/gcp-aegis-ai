# BigQuery Analytics

BigQuery gives Aegis AI an audit trail and simple reporting layer. It is not
the live source of Slack conversation state. Firestore owns active incident
sessions and conversation history.

## Tables And Views

| Object | Role |
| --- | --- |
| `aegis_incidents.incidents` | Final incident snapshot. One row per processed incident occurrence. Written after Slack handoff so Slack fields are present. |
| `aegis_incidents.incident_events` | Append-only lifecycle and user-query events. Used to reconstruct incident progress and Query Processor interactions. |
| `aegis_incidents.incidents_current_v` | Current incident view. Joins the snapshot row with lifecycle rollup timestamps and latency fields. |
| `aegis_incidents.incident_demo_report_v` | Demo/reporting aggregation by day, demo run, service, scenario, error type, and scope. |
| `aegis_incidents.incident_slo_report_v` | Daily success-rate and latency view for the Aegis processing path. |

## Why Not Update One Big Lifecycle Row

BigQuery is optimized for analytical reads and append-heavy writes. Incident
Analyzer writes via streaming insert. Recently streamed rows can stay in the
streaming buffer, and BigQuery refuses `UPDATE`, `DELETE`, `MERGE`, or truncate
operations that would touch those rows until the buffer clears.

For this project, the robust model is:

```text
final incident snapshot row
+ append-only event rows
+ reporting views
```

That still gives lifecycle visibility without making the production path depend
on fragile row mutations.

## Lifecycle Event Types

Incident Analyzer writes:

```text
RECEIVED
ANALYZED
SESSION_CREATED
SLACK_ALERT_SENT
BIGQUERY_PERSISTED
COMPLETED
FAILED
```

Query Processor writes:

```text
USER_QUERY_RECEIVED
USER_QUERY_ANSWERED
USER_QUERY_FAILED
```

Each event carries:

```text
incident_id
event_type
event_timestamp
client_project_id
service_name
scenario
incident_scope
severity
error_type
correlation_id
demo_run_id
actor
details_json
```

## SLI And SLO Evidence

The project can report basic Aegis pipeline SLIs:

| SLI | Source |
| --- | --- |
| Incident processing success rate | `incident_slo_report_v.processing_success_rate` |
| Slack alert success rate | `incident_slo_report_v.slack_alert_success_rate` |
| Average/p95 alert latency | `incident_slo_report_v.avg_alert_latency_ms`, `p95_alert_latency_ms` |
| Average/p95 processing latency | `incident_slo_report_v.avg_processing_latency_ms`, `p95_processing_latency_ms` |
| Incident count by scenario | `incident_demo_report_v.incident_count` |
| Slack alert count by scenario | `incident_demo_report_v.slack_alert_count` |

Example:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT *
FROM `aegis-hub-2137.aegis_incidents.incident_slo_report_v`
ORDER BY incident_date DESC
LIMIT 7'
```

Demo report:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT *
FROM `aegis-hub-2137.aegis_incidents.incident_demo_report_v`
ORDER BY incident_date DESC, demo_run_id DESC, scenario
LIMIT 50'
```

Lifecycle path for one incident:

```bash
INCIDENT_ID=INC-YYYY-NNNNNN
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT event_type, event_timestamp, actor, details_json
FROM \`aegis-hub-2137.aegis_incidents.incident_events\`
WHERE incident_id = '${INCIDENT_ID}'
ORDER BY event_timestamp"
```

## Cleanup Rule

Clean historical dirty data with:

```bash
PROJECT_ID=aegis-hub-2137 ./scripts/cleanup-demo-incidents.sh
```

To keep exactly one polished demo run and delete older realistic-but-stale
demo rows too, pass that run id:

```bash
KEEP_DEMO_RUN_ID=final-polished-demo-YYYYMMDD-HHMMSS \
PROJECT_ID=aegis-hub-2137 \
./scripts/cleanup-demo-incidents.sh
```

The script exits without deleting anything when the `incidents` or
`incident_events` table still has a streaming buffer. Wait until `bq show` no
longer reports `streamingBuffer`, then rerun it.
