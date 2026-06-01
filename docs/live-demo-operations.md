# Live Demo Operations

This is the runbook for turning Aegis AI on, proving it works, running a live incident demo, and turning it off before it burns credits.

## Projects

- Hub project: `aegis-hub-2137`
- Client project: `aegis-client-420`
- Region: `europe-central2`
- Client cluster: `mock-gke-standard`
- Client namespace: `aegis-demo`

## Before Demo Day

Run this at least one day before the professor demo.

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project aegis-hub-2137
gcloud auth configure-docker europe-central2-docker.pkg.dev --quiet
```

Confirm required CLIs exist:

```bash
gcloud --version
terraform version
kubectl version --client=true
docker version
```

## Turn On Hub

Build and deploy all Hub Cloud Run services:

```bash
PROJECT=aegis-hub-2137 REGION=europe-central2 bash aegis-hub-code/deploy.sh
```

Keep Hub Cloud Run warm for the professor demo:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=1"
cd ../..
```

This keeps Slack Gateway, Incident Analyzer, and Query Processor ready so Slack
commands and follow-up answers do not hit cold-start delays. Set it back to `0`
after the demo if credits matter.

If Slack secrets are missing or rotated, add new versions:

```bash
printf '%s' '<xoxb-slack-bot-token>' | gcloud secrets versions add slack-bot-token \
  --data-file=- \
  --project=aegis-hub-2137

printf '%s' '<slack-signing-secret>' | gcloud secrets versions add slack-signing-secret \
  --data-file=- \
  --project=aegis-hub-2137
```

Get Hub URLs:

```bash
cd terraform/aegis-hub
terraform output -raw slack_gateway_url
terraform output -raw query_processor_url
terraform output -raw incoming_logs_topic_name
cd ../..
```

Update Slack app settings if the Slack Gateway URL changed:

- Events API request URL: `<slack_gateway_url>/slack/events`
- Slash command request URL: `<slack_gateway_url>/slack/commands`

## Turn On Client Infrastructure

Create or refresh the client GKE cluster, Artifact Registry, Monitoring IAM, and log sink:

```bash
cd terraform/client-agent
terraform init
terraform apply
cd ../..
```

Connect `kubectl`:

```bash
gcloud container clusters get-credentials mock-gke-standard \
  --region europe-central2 \
  --project aegis-client-420
```

## Deploy Client Workloads

Build, push, and deploy both mock services:

```bash
CLIENT_PROJECT_ID=aegis-client-420 \
REGION=europe-central2 \
CLUSTER_NAME=mock-gke-standard \
REPOSITORY_ID=aegis-client-services \
./client-backend/scripts/deploy-gke.sh
```

Run smoke checks:

```bash
./client-backend/scripts/smoke-gke.sh
```

Expected result:

- `java-api` rollout succeeds
- `python-api` rollout succeeds
- `/healthz/ready`, `/api/info`, and `/api/checkout` return HTTP 200

## Pre-Demo Health Check

Run this 10 minutes before the demo.

```bash
gcloud run services list --project=aegis-hub-2137 --region=europe-central2
kubectl -n aegis-demo get pods,svc
kubectl -n aegis-demo wait --for=condition=available deployment/java-api --timeout=120s
kubectl -n aegis-demo wait --for=condition=available deployment/python-api --timeout=120s
```

Check Pub/Sub dead letter queue is empty or understood:

```bash
gcloud pubsub subscriptions pull aegis-dead-letter-pull \
  --project=aegis-hub-2137 \
  --limit=5 \
  --auto-ack
```

Check recent successful incidents through the reporting view:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT incident_id, service_name, scenario, incident_scope, error_type, severity, created_at
FROM `aegis-hub-2137.aegis_incidents.incidents_current_v`
WHERE
  terminal_status IN ("SUCCESS", "PARTIAL_SUCCESS")
  AND severity IN ("ERROR", "CRITICAL", "ALERT", "EMERGENCY")
  AND error_type IS NOT NULL
  AND TRIM(error_type) != ""
  AND incident_scope IN ("CUSTOMER_IMPACT", "DEPENDENCY_SIGNAL")
ORDER BY created_at DESC
LIMIT 5'
```

Check Slack:

```text
/aegis-latest-incidents 5
```

The latest incidents list should show only realistic incident signals. Older
`/chaos/*`, startup, INFO, and success request rows are not part of the
professor-facing list.

## Live Demo Flow

See [Client Incident Management](client-incident-management.md) for the
incident catalog, frequency policy, and expected Aegis behavior.
For the recommended professor presentation, including the multi-incident
sequence, verification screens, and fallback path, use
[Professor Demo Plan](professor-demo-plan.md).

This is the primary professor demo. It simulates a real customer-facing outage:
checkout depends on the internal pricing service, pricing becomes slow, and
checkout times out.

Open port-forward sessions to both services:

```bash
kubectl -n aegis-demo port-forward svc/python-api 8000:8000
```

```bash
kubectl -n aegis-demo port-forward svc/java-api 8080:8080
```

In another terminal, enable controlled pricing latency:

```bash
curl -i -X POST "http://localhost:8080/admin/failures/pricing-latency?seconds=15"
```

Now trigger checkout with a known correlation ID:

```bash
curl -i -H "X-Correlation-ID: demo-python-$(date +%s)" \
  "http://localhost:8000/api/checkout"
```

Equivalent scripted flow:

```bash
./client-backend/scripts/demo-reset-failures.sh
./client-backend/scripts/demo-checkout-latency.sh
```

Expected result:

- Python API returns HTTP 504
- GKE writes one structured `ERROR` log from `python-api`
- the log has `path=/api/checkout`, `upstream_service=java-api`,
  `scenario=PYTHON_DOWNSTREAM_TIMEOUT`, and `incident_candidate=true`
- the log message says checkout failed because java-api pricing timed out
- Client Log Router sends it to Hub Pub/Sub
- Incident Analyzer creates one incident
- Slack Gateway posts an alert
- BigQuery stores one row with `terminal_status = SUCCESS`

Get the latest incident:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT
  incident_id,
  idempotency_key,
  service_name,
  scenario,
  incident_scope,
  error_type,
  severity,
  correlation_id,
  demo_run_id,
  slack_message_ts,
  created_at
FROM `aegis-hub-2137.aegis_incidents.incidents_current_v`
ORDER BY created_at DESC
LIMIT 1'
```

Verify Firestore session context for the returned incident ID:

```bash
INCIDENT_ID="INC-YYYY-NNNNNN"
ACCESS_TOKEN="$(gcloud auth print-access-token)"
curl -sS -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  "https://firestore.googleapis.com/v1/projects/aegis-hub-2137/databases/(default)/documents/sessions/${INCIDENT_ID}"
```

The session must include `client_project_id`, `service_name`, `cluster_name`,
`namespace`, `pod_name`, `scenario`, `incident_scope`, `correlation_id`,
`demo_run_id`, `error_type`, `messages`, and `log_timestamp`.

Verify Cloud Monitoring has real client metrics around the incident:

```bash
START_TIME="$(date -u -d '30 minutes ago' +%Y-%m-%dT%H:%M:%SZ)"
END_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
ACCESS_TOKEN="$(gcloud auth print-access-token)"
curl -sS -G -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  --data-urlencode 'filter=metric.type="kubernetes.io/container/memory/used_bytes" AND resource.type="k8s_container" AND resource.labels.cluster_name="mock-gke-standard" AND resource.labels.namespace_name="aegis-demo" AND resource.labels.container_name="python-api"' \
  --data-urlencode "interval.startTime=${START_TIME}" \
  --data-urlencode "interval.endTime=${END_TIME}" \
  'https://monitoring.googleapis.com/v3/projects/aegis-client-420/timeSeries'
```

Expected result: non-empty `timeSeries[]` with points for `python-api`.

In Slack:

```text
/aegis-latest-incidents 5
@Aegis AI INC-YYYY-NNNNNN what happened and what should I check first?
```

Expected bot behavior:

- says checkout failed because the pricing dependency timed out
- mentions `python-api`, `/api/checkout`, and `java-api`
- reports real Cloud Monitoring CPU/RAM facts if asked about resources
- does not claim CPU/RAM caused the incident when metrics are normal
- does not describe this scenario as chaos engineering

Optional pricing-unavailable demo:

```bash
curl -i -X POST "http://localhost:8080/admin/failures/pricing-unavailable?seconds=60"
curl -i \
  -H "X-Correlation-ID: demo-downstream-001" \
  -H "X-Demo-Run-ID: professor-demo-final" \
  "http://localhost:8000/api/checkout"
```

Equivalent scripted flow:

```bash
./client-backend/scripts/demo-pricing-unavailable.sh
./client-backend/scripts/demo-reset-failures.sh
```

This produces a realistic HTTP 502 checkout incident. It may also produce a
separate `java-api` pricing incident because the upstream service itself returns
HTTP 503. That is acceptable when the row is marked `DEPENDENCY_SIGNAL`.
For a clean professor demo, trigger this through checkout only. A separate
direct `java-api /api/pricing` call under the same failure window creates an
additional dependency alert.

Optional pricing-contract-regression demo:

```bash
./client-backend/scripts/demo-pricing-contract-regression.sh
./client-backend/scripts/demo-reset-failures.sh
```

This simulates a bad upstream deploy: `java-api` returns malformed pricing
data, then `python-api` rejects it and raises
`PYTHON_DOWNSTREAM_CONTRACT_REGRESSION`.

Optional checkout-calculation-bug demo:

```bash
./client-backend/scripts/demo-checkout-calculation-bug.sh
./client-backend/scripts/demo-reset-failures.sh
```

This simulates an application bug in the customer-facing checkout path after a
successful pricing call.

Check or clear active client failure windows:

```bash
curl -fsS "http://localhost:8080/admin/failures"
curl -fsS "http://localhost:8000/admin/failures"
curl -fsS -X POST "http://localhost:8080/admin/failures/reset"
curl -fsS -X POST "http://localhost:8000/admin/failures/reset"
```

Fallback direct exception smoke test:

```bash
curl -i -H "X-Correlation-ID: demo-python-fallback-$(date +%s)" \
  "http://localhost:8000/chaos/exception?type=value_error"
```

Use this only if the dependency demo is blocked. It is less compelling because
the bot can correctly identify it as an intentional chaos endpoint.

## BigQuery Analytics Checks

Check the lifecycle path:

```bash
INCIDENT_ID="INC-YYYY-NNNNNN"
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false "
SELECT event_type, event_timestamp, actor, details_json
FROM \`aegis-hub-2137.aegis_incidents.incident_events\`
WHERE incident_id = '${INCIDENT_ID}'
ORDER BY event_timestamp"
```

Check demo reporting:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT *
FROM `aegis-hub-2137.aegis_incidents.incident_demo_report_v`
ORDER BY incident_date DESC, demo_run_id DESC, scenario
LIMIT 50'
```

Check SLI/SLO evidence:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT *
FROM `aegis-hub-2137.aegis_incidents.incident_slo_report_v`
ORDER BY incident_date DESC
LIMIT 7'
```

Ask a timestamp follow-up:

```text
@Aegis AI INC-YYYY-NNNNNN what exact time did the incident happen?
```

Expected: the bot answers directly with UTC and Europe/Warsaw time from
Firestore `log_timestamp`.

Ask a metric follow-up only after the client Terraform is applied:

```text
@Aegis AI INC-YYYY-NNNNNN show cpu, memory, and restart metrics around the incident
```

Expected: the bot shows deterministic metric facts first. If client infra was
destroyed and Monitoring IAM is gone, it should explicitly say Monitoring
access to the client project is unavailable.

Ask combined questions in one visible Slack message when validating the demo:

```text
@Aegis AI INC-YYYY-NNNNNN what was resource usage when it happened? how do we fix this?
```

Expected: exactly one bot reply in the incident thread. It should include the
incident timestamp/context, deterministic CPU and memory facts, a clear
statement when CPU/RAM do not support resource exhaustion, and scenario-specific
next actions.

Do not inject signed synthetic `/slack/events` payloads into the professor demo
thread. Directly posting a fabricated Events API request bypasses a visible
Slack user message and can make it look as if the bot replied twice. Use a real
Slack message for user-facing validation, or use a separate validation channel.

Clean historical dirty data only after making a backup and only when BigQuery
has no streaming buffer:

```bash
KEEP_DEMO_RUN_ID=final-polished-demo-YYYYMMDD-HHMMSS \
PROJECT_ID=aegis-hub-2137 \
./scripts/cleanup-demo-incidents.sh
```

## Debug Commands

Incident Analyzer logs:

```bash
gcloud run services logs read incident-analyzer \
  --project=aegis-hub-2137 \
  --region=europe-central2 \
  --limit=100
```

Slack Gateway logs:

```bash
gcloud run services logs read slack-gateway \
  --project=aegis-hub-2137 \
  --region=europe-central2 \
  --limit=100
```

Client workload logs:

```bash
kubectl -n aegis-demo logs deployment/python-api --tail=100
kubectl -n aegis-demo logs deployment/java-api --tail=100
```

## Turn Off After Working

Cheap off mode: delete only client workloads.

```bash
kubectl delete namespace aegis-demo
```

This stops mock pods but leaves the GKE cluster running. Use this only for short breaks.

Real credit-saving mode: destroy the client infrastructure.

```bash
cd terraform/client-agent
terraform destroy
cd ../..
```

This removes the GKE cluster, node pool, client Artifact Registry repository, and log sink.

Hub services are serverless and scale to zero, so idle cost is low. Leave Hub on while preparing the project unless you need hard off mode.

Hard off mode: destroy Hub after the course/demo is finished.

```bash
cd terraform/aegis-hub
terraform destroy
cd ../..
```

Do not run Hub destroy right before the demo. Recreating Slack secrets and app URLs costs time and creates avoidable risk.

Credit-saving Hub warm-down:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=0"
cd ../..
```

This keeps Hub resources deployed but allows Cloud Run services to scale to
zero again.

## Minimal Daily Routine

Start:

```bash
cd terraform/client-agent && terraform apply && cd ../..
./client-backend/scripts/deploy-gke.sh
./client-backend/scripts/smoke-gke.sh
```

Stop:

```bash
cd terraform/client-agent && terraform destroy && cd ../..
```
