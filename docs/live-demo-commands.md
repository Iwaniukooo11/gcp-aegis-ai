


1. Show Slack interface

2. Show gcp is running (on gcloud for example)

3. Reset old failures
```
./client-backend/scripts/demo-reset-failures.sh
```

Error 1: timeout
```
FAILURE_SECONDS=20 \
CORRELATION_ID="${DEMO_RUN_ID}-checkout-timeout" \
DEMO_RUN_ID="${DEMO_RUN_ID}" \
./client-backend/scripts/demo-checkout-latency.sh
```

Ask Aegis:
```
@Aegis AI INC-YYYY-NNNNNN what was resource usage when it happened and how do we fix this?
```

Error 2: Pricing unavailable - java api does not have pricing for item

```
  FAILURE_SECONDS=60 \
  CORRELATION_ID="${DEMO_RUN_ID}-pricing-unavailable" \
  DEMO_RUN_ID="${DEMO_RUN_ID}" \
  ./client-backend/scripts/demo-pricing-unavailable.sh
```

Error 3: Pricing contract: java-api returns bad structured response

```
  FAILURE_SECONDS=60 \
  CORRELATION_ID="${DEMO_RUN_ID}-contract-regression" \
  DEMO_RUN_ID="${DEMO_RUN_ID}" \
  ./client-backend/scripts/demo-pricing-contract-regression.sh
```


Error 4: Checkout calculation bug - in python-api

```
  FAILURE_SECONDS=60 \
  CORRELATION_ID="${DEMO_RUN_ID}-checkout-bug" \
  DEMO_RUN_ID="${DEMO_RUN_ID}" \
  ./client-backend/scripts/demo-checkout-calculation-bug.sh
```


Latest incidents on SLACK:
```
/aegis-latest-incidents 5
```

Check BIGQUERY for last 5 incidents


```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT
  incident_id,
  service_name,
  scenario,
  incident_scope,
  error_type,
  correlation_id,
  terminal_status,
  slack_channel,
  slack_message_ts,
  alert_latency_ms,
  processing_latency_ms
FROM \`aegis-hub-2137.aegis_incidents.incidents_current_v\`
WHERE demo_run_id = '${DEMO_RUN_ID}'
ORDER BY created_at
LIMIT 5"
```


Firestore - show session context for incident:


```bash
INCIDENT_ID="INC-XXX-YYYYY"
ACCESS_TOKEN="$(gcloud auth print-access-token)"
curl -sS -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  "https://firestore.googleapis.com/v1/projects/aegis-hub-2137/databases/(default)/documents/sessions/${INCIDENT_ID}"
```



Demo report: (na poziomie pojedynczych errorów)

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT *
FROM \`aegis-hub-2137.aegis_incidents.incident_demo_report_v\`
WHERE demo_run_id = '${DEMO_RUN_ID}'
ORDER BY scenario"
```

SLO report:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT *
FROM `aegis-hub-2137.aegis_incidents.incident_slo_report_v`
ORDER BY incident_date DESC
LIMIT 7'
```






