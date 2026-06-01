# Professor Demo Plan

This is the recommended final presentation flow for Aegis AI. It keeps the demo
deterministic, business-oriented, and easy to verify in front of the professor.

## Story

Aegis AI is a cross-project SRE assistant for Google Cloud. The Hub project is
operated by our team. The Client project is a monitored checkout system running
on GKE.

The demo story is:

1. A customer starts checkout in `python-api`.
2. Checkout depends on `java-api` for pricing.
3. Pricing becomes slow or unavailable.
4. The client app emits structured incident logs.
5. Cloud Logging exports only incident candidates to the Hub Pub/Sub topic.
6. Incident Analyzer creates the incident, stores Firestore and BigQuery
   evidence, and sends a Slack alert through Slack Gateway.
7. An engineer asks the bot for resource usage and remediation guidance.
8. Query Processor answers with incident context, real Cloud Monitoring metrics,
   Gemini-supported explanation, and an audited conversation trail.

This proves the value of the project: a small team can monitor a separate cloud
environment, detect customer-impacting failures, alert engineers, preserve the
incident lifecycle, and provide metric-backed ChatOps assistance.

## Preflight

Run these checks before the meeting, not during the first minutes of the demo:

```bash
gcloud config set project aegis-hub-2137
terraform -chdir=terraform/aegis-hub plan -detailed-exitcode -no-color -input=false
gcloud run services list --project=aegis-hub-2137 --region=europe-central2
```

```bash
gcloud container clusters get-credentials mock-gke-standard \
  --region europe-central2 \
  --project aegis-client-420

kubectl -n aegis-demo get pods,svc
kubectl -n aegis-demo wait --for=condition=available deployment/java-api --timeout=120s
kubectl -n aegis-demo wait --for=condition=available deployment/python-api --timeout=120s
./client-backend/scripts/smoke-gke.sh
./client-backend/scripts/demo-reset-failures.sh
```

Hub Cloud Run should use `minScale=1` for the demo so Slack commands do not pay
cold-start latency:

```bash
terraform -chdir=terraform/aegis-hub apply -var="cloud_run_min_instances=1"
```

Open port-forwards in two terminals:

```bash
kubectl -n aegis-demo port-forward svc/python-api 8000:8000
```

```bash
kubectl -n aegis-demo port-forward svc/java-api 8080:8080
```

Set one shared demo run id:

```bash
export DEMO_RUN_ID="professor-live-$(date +%Y%m%d-%H%M%S)"
export PYTHON_API_URL="http://localhost:8000"
export JAVA_API_URL="http://localhost:8080"
```

Keep these browser tabs ready:

- Slack channel `aegis-incidents`
- Google Cloud Run services in `aegis-hub-2137`
- Firestore `sessions` collection in `aegis-hub-2137`
- BigQuery dataset `aegis_incidents` in `aegis-hub-2137`
- GKE workloads in `aegis-client-420`

## Live Flow

### 1. Explain The Architecture

Show the README architecture diagram and explain the split:

- Client project: GKE workloads, Cloud Logging, Cloud Monitoring, log sink.
- Hub project: Pub/Sub, Cloud Run services, Firestore, BigQuery, Vertex AI,
  Slack.
- Slack Gateway is intentionally thin. Query Processor owns incident context,
  metrics, BigQuery reads, and Gemini-backed answers.

Keep this section short. The live proof matters more than reading the diagram.

### 2. Show The System Is Healthy

Run:

```bash
kubectl -n aegis-demo get pods
kubectl -n aegis-demo top pods
curl -fsS "${PYTHON_API_URL}/healthz/ready"
curl -fsS "${JAVA_API_URL}/healthz/ready"
curl -fsS "${PYTHON_API_URL}/api/checkout"
```

Expected result: both services are ready and normal checkout returns HTTP 200.

### 3. Trigger Incident 1: Checkout Latency

Run:

```bash
FAILURE_SECONDS=20 \
CORRELATION_ID="${DEMO_RUN_ID}-checkout-timeout" \
DEMO_RUN_ID="${DEMO_RUN_ID}" \
./client-backend/scripts/demo-checkout-latency.sh
```

Expected result:

- `python-api` returns HTTP 504.
- Slack receives one fresh alert for `PYTHON_DOWNSTREAM_TIMEOUT`.
- Alert says customer checkout failed because `java-api` pricing did not
  respond before timeout.

In Slack, ask in that incident thread:

```text
@Aegis AI INC-YYYY-NNNNNN what was resource usage when it happened and how do we fix this?
```

Expected bot answer:

- exactly one reply
- incident id, service, scenario, request, pod, namespace, cluster,
  correlation id
- incident time in UTC and Europe/Warsaw time
- deterministic CPU and memory facts from Cloud Monitoring
- no claim of CPU/RAM exhaustion when metrics are normal
- practical next actions focused on pricing latency, service health, network,
  rollout/config changes, and timeout behavior

### 4. Trigger Incident 2: Pricing Unavailable

This step proves that the system can capture both a dependency signal and the
customer-facing impact from one correlated checkout request.

Run:

```bash
./client-backend/scripts/demo-reset-failures.sh

curl -fsS -X POST "${JAVA_API_URL}/admin/failures/pricing-unavailable?seconds=60"

curl -i \
  -H "X-Correlation-ID: ${DEMO_RUN_ID}-pricing-unavailable" \
  -H "X-Demo-Run-ID: ${DEMO_RUN_ID}" \
  "${PYTHON_API_URL}/api/checkout"

./client-backend/scripts/demo-reset-failures.sh
```

Expected result:

- `java-api` emits a `JAVA_PRICING_5XX` dependency signal.
- `python-api` emits a `PYTHON_DOWNSTREAM_5XX` customer-impact incident.
- Both use the same correlation id and demo run id.

Do not call `java-api /api/pricing` directly in the live sequence unless you
intentionally want an extra dependency alert. The checkout request already
causes the Java dependency signal.

### 5. Show Latest Incidents

In Slack:

```text
/aegis-latest-incidents 5
```

Expected result: the fresh realistic incidents appear at the top. Startup logs,
INFO lines, successful requests, and old `/chaos/*` smoke tests should not be
shown in the professor-facing list.

### 6. Show Persistence And Analytics

Use the fresh `DEMO_RUN_ID`.

Current incidents:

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
ORDER BY created_at"
```

Lifecycle events for one incident:

```bash
INCIDENT_ID="INC-YYYY-NNNNNN"
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT event_type, event_timestamp, actor, details_json
FROM \`aegis-hub-2137.aegis_incidents.incident_events\`
WHERE incident_id = '${INCIDENT_ID}'
ORDER BY event_timestamp"
```

Demo report:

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

Firestore:

- Open `sessions/{incident_id}`.
- Show stored incident context.
- Show `messages[]` contains the initial assistant seed plus user/model turns.

The point is to show that Slack is not the only output. The incident is also an
auditable data product.

## Fallback Path

If the optional pricing-unavailable step behaves slowly or creates too many
alerts, stop after Incident 1 and show BigQuery/Firestore/SLO evidence for that
fresh incident. A single clean end-to-end incident is better than a noisy demo.

If Slack is slow, query the backend evidence directly:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT incident_id, service_name, scenario, slack_message_ts, terminal_status
FROM \`aegis-hub-2137.aegis_incidents.incidents_current_v\`
WHERE demo_run_id = '${DEMO_RUN_ID}'
ORDER BY created_at DESC"
```

Then explain that Pub/Sub, Firestore, BigQuery, and Cloud Run still prove the
cloud path even if Slack UI delivery is delayed.

## Finish And Cost Control

After the demo:

```bash
./client-backend/scripts/demo-reset-failures.sh
terraform -chdir=terraform/aegis-hub apply -var="cloud_run_min_instances=0"
```

If no more rehearsals are needed, stop the client project:

```bash
terraform -chdir=terraform/client-agent destroy
```

## Final Rehearsal Evidence

The final rehearsal on 2026-06-01 used demo run id
`final-rehearsal-20260601-160618`.

Validated:

- fresh Slack alerts for checkout timeout and pricing-unavailable scenarios
- real Slack follow-up questions posted visibly by a user
- exactly one bot answer per visible follow-up
- deterministic UTC and Europe/Warsaw incident timestamps
- CPU and memory facts matching Cloud Monitoring around the incident time
- Firestore sessions with appended conversation turns
- BigQuery snapshot rows and lifecycle/user-query events
- `incident_slo_report_v` with `processing_success_rate = 1.0` and
  `slack_alert_success_rate = 1.0`
- empty Pub/Sub dead-letter queue
- no Hub Terraform drift

The rehearsal also found one choreography detail: calling `java-api` directly
under `pricing-unavailable` and then calling checkout creates an extra Java
dependency alert. The professor flow above avoids that by triggering the
pricing-unavailable scenario through checkout only.
