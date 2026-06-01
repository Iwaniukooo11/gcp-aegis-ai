# Final Demo Hardening - 2026-05-31

This note records the final reliability, analytics, and data-cleanup work for
the professor demo.

## Cloud Run Warm Mode

Hub Cloud Run services use the Terraform variable:

```text
cloud_run_min_instances
```

For the demo, set it to `1` so Slack commands, Slack mentions, Incident
Analyzer, and Query Processor avoid cold-start delays:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=1"
cd ../..
```

After the demo, set it back to `0`:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=0"
cd ../..
```

## BigQuery Role

BigQuery is the analytical and audit store, not the live conversation store.

The design is append-friendly:

- `aegis_incidents.incidents` stores one final incident snapshot row after the
  Slack handoff is known.
- `aegis_incidents.incident_events` stores append-only lifecycle and user-query
  events.
- `aegis_incidents.incidents_current_v` joins the snapshot with lifecycle
  rollups.
- `aegis_incidents.incident_demo_report_v` groups incidents by demo run,
  service, scenario, error type, and scope.
- `aegis_incidents.incident_slo_report_v` reports daily processing and Slack
  alert success rates plus latency.

This avoids fragile BigQuery row updates on recently streamed rows and still
models the incident lifecycle clearly.

## Incident Data Cleanup

Historical dirty data should be removed, not hidden with hardcoded service
filters.

Before destructive cleanup, preserve a backup table:

```bash
bq cp \
  aegis-hub-2137:aegis_incidents.incidents \
  aegis-hub-2137:aegis_incidents.incidents_backup_pre_demo_$(date +%Y%m%d_%H%M%S)
```

Then run:

```bash
PROJECT_ID=aegis-hub-2137 ./scripts/cleanup-demo-incidents.sh
```

For the final professor dataset, keep only the polished run:

```bash
KEEP_DEMO_RUN_ID=final-polished-demo-YYYYMMDD-HHMMSS \
PROJECT_ID=aegis-hub-2137 \
./scripts/cleanup-demo-incidents.sh
```

The cleanup script refuses to run while BigQuery reports a streaming buffer on
either `incidents` or `incident_events`. That is intentional. BigQuery does not
allow safe `UPDATE` or `DELETE` against recently streamed rows until the buffer
clears. Wait and rerun the script instead of masking bad rows in application
code.

Rows kept by cleanup must be successful realistic demo incidents:

```text
terminal_status IN ('SUCCESS', 'PARTIAL_SUCCESS')
incident_scope IN ('CUSTOMER_IMPACT', 'DEPENDENCY_SIGNAL')
scenario IN (
  PYTHON_DOWNSTREAM_TIMEOUT,
  PYTHON_DOWNSTREAM_5XX,
  PYTHON_DOWNSTREAM_CONTRACT_REGRESSION,
  PYTHON_CHECKOUT_CALCULATION_BUG,
  JAVA_PRICING_5XX
)
demo_run_id is not empty
```

## Demo-Visible Incidents

The intended visible scenarios are:

```text
Checkout pricing latency       -> DownstreamTimeoutError          -> HTTP 504
Pricing unavailable checkout   -> DownstreamBadResponseError      -> HTTP 502
Pricing contract regression    -> DownstreamMalformedResponseError -> HTTP 502
Checkout calculation bug        -> CheckoutCalculationError        -> HTTP 500
```

Direct `java-api` rows are valid if they are dependency signals. They are not
dirty data when `incident_scope=DEPENDENCY_SIGNAL` and the scenario is part of
the catalog.

## Slack Expectations

`/aegis-latest-incidents 5` should show:

```text
incident_id
service
severity
incident_scope
scenario
age
short error message
```

It must not show:

```text
INFO startup lines
Request completed success logs
old /chaos/* smoke-test incidents
rows without a real error_type
```

Follow-up app mentions should:

- require an `INC-YYYY-NNNNNN` id
- keep replies in the incident thread
- use Firestore session history for context
- append user and model turns to Firestore
- append `USER_QUERY_RECEIVED`, `USER_QUERY_ANSWERED`, or
  `USER_QUERY_FAILED` rows to BigQuery `incident_events`
- include real Cloud Monitoring metric facts for CPU, memory, and restarts
- answer timestamp questions from Firestore `log_timestamp` in UTC and
  Europe/Warsaw without Gemini
- report Cloud Monitoring `403` as missing client-project Monitoring IAM,
  usually because client-agent Terraform was destroyed
- prefer memory used MiB over memory limit percent when percent is missing or
  misleading

Expected timestamp follow-up shape:

```text
Incident: INC-... | Service: python-api | Scenario: ...
Time: 2026-05-31 22:27:12 UTC / 2026-06-01 00:27:12 CEST
Request: GET /api/checkout -> HTTP 500
```

Latest verified polished run:

```text
demo_run_id=final-polished-demo-20260601-002646
INC-2026-669595 python-api PYTHON_DOWNSTREAM_TIMEOUT HTTP 504
INC-2026-438634 python-api PYTHON_DOWNSTREAM_5XX HTTP 502
INC-2026-609846 java-api JAVA_PRICING_5XX HTTP 503
INC-2026-828241 python-api PYTHON_DOWNSTREAM_CONTRACT_REGRESSION HTTP 502
INC-2026-569533 python-api PYTHON_CHECKOUT_CALCULATION_BUG HTTP 500
```

## Verification Checklist

Use this before the professor demo:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT
  incident_id,
  service_name,
  scenario,
  incident_scope,
  error_type,
  path,
  status_code,
  slack_message_ts,
  created_at
FROM `aegis-hub-2137.aegis_incidents.incidents_current_v`
WHERE
  terminal_status IN ("SUCCESS", "PARTIAL_SUCCESS")
  AND severity IN ("ERROR", "CRITICAL", "ALERT", "EMERGENCY")
  AND incident_scope IN ("CUSTOMER_IMPACT", "DEPENDENCY_SIGNAL")
ORDER BY created_at DESC
LIMIT 10'
```

Check lifecycle events:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT incident_id, event_type, event_timestamp, actor, details_json
FROM `aegis-hub-2137.aegis_incidents.incident_events`
ORDER BY event_timestamp DESC
LIMIT 30'
```

Then in Slack:

```text
/aegis-latest-incidents 5
@Aegis AI INC-YYYY-NNNNNN what happened and were CPU or memory high?
```

Expected behavior:

- Slack latest list contains only realistic incident signals
- incident alert text names `python-api`, `/api/checkout`, and `java-api`
  for checkout scenarios
- follow-up answer uses Firestore incident context
- CPU and memory facts come from Cloud Monitoring
- normal CPU/RAM is reported as evidence against resource exhaustion, not as a
  root cause
