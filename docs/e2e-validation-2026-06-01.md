# End-to-End Validation - 2026-06-01

## Scope

Validation run after turning the client infrastructure back on.

- Hub project: `aegis-hub-2137`
- Client project: `aegis-client-420`
- Cluster: `mock-gke-standard`
- Namespace: `aegis-demo`
- Demo run ID: `validation-e2e-20260601-111422`
- Client image tag: `validation-20260601-111047`
- Latest Query Processor revision after final presentation hardening:
  `aegis-query-processor-00023-kws`

## Infrastructure State

Client Terraform was applied successfully.

- GKE cluster status: `RUNNING`
- Node pool: `mock-gke-primary-pool`
- Node shape: one `e2-medium` spot node, `20GiB` `pd-standard`
- GKE logging: `SYSTEM_COMPONENTS`, `WORKLOADS`
- GKE monitoring: `SYSTEM_COMPONENTS`, `POD`, `DEPLOYMENT`, `CADVISOR`,
  `KUBELET`, and related components enabled
- Log sink: `aegis-error-log-sink`
- Log sink destination: `projects/aegis-hub-2137/topics/aegis-incoming-logs`
- Query Processor has `roles/monitoring.viewer` on `aegis-client-420`
- Hub Cloud Run services are warm with `minScale=1`

Client workloads were deployed and smoke-tested.

- `java-api`: `1/1 Running`, zero restarts
- `python-api`: `1/1 Running`, zero restarts
- Normal checkout returned HTTP 200 before incidents were triggered
- After validation, demo failure switches were reset on both services

## Incidents Produced

| Incident | Service | Scenario | Scope | HTTP | Result |
| --- | --- | --- | --- | --- | --- |
| `INC-2026-691844` | `python-api` | `PYTHON_DOWNSTREAM_TIMEOUT` | `CUSTOMER_IMPACT` | 504 | Success |
| `INC-2026-391978` | `java-api` | `JAVA_PRICING_5XX` | `DEPENDENCY_SIGNAL` | 503 | Success |
| `INC-2026-693914` | `python-api` | `PYTHON_DOWNSTREAM_5XX` | `CUSTOMER_IMPACT` | 502 | Success |
| `INC-2026-520885` | `python-api` | `PYTHON_DOWNSTREAM_CONTRACT_REGRESSION` | `CUSTOMER_IMPACT` | 502 | Success |
| `INC-2026-631047` | `python-api` | `PYTHON_CHECKOUT_CALCULATION_BUG` | `CUSTOMER_IMPACT` | 500 | Success |

The pricing-unavailable scenario correctly produced two signals with the same
correlation ID:

- `java-api` dependency signal: pricing endpoint returned HTTP 503
- `python-api` customer-impact signal: checkout returned HTTP 502 because
  pricing returned HTTP 503

This is expected and useful for the live demo because it shows both
dependency-level and customer-facing incident handling.

## Persistence Checks

BigQuery `incidents_current_v` contained all five incidents with:

- `terminal_status = SUCCESS`
- populated `slack_channel`
- populated `slack_message_ts`
- populated `created_at`, `first_alert_sent_at`, and
  `processing_completed_at`
- correct `scenario`, `incident_scope`, `correlation_id`, and `demo_run_id`

BigQuery `incident_events` contained lifecycle events for each incident:

- `RECEIVED`
- `ANALYZED`
- `SESSION_CREATED`
- `SLACK_ALERT_SENT`
- `BIGQUERY_PERSISTED`
- `COMPLETED`

Firestore `sessions/{incident_id}` existed for each incident and contained:

- `client_project_id`
- `service_name`
- `cluster_name`
- `namespace`
- `pod_name`
- `scenario`
- `incident_scope`
- `correlation_id`
- `demo_run_id`
- `error_type`
- `short_message`
- `log_timestamp`
- HTTP method/path/status context
- seeded `messages[]`

After Slack follow-up questions, Firestore appended user/model turns with
`created_at`, and BigQuery appended `USER_QUERY_RECEIVED` and
`USER_QUERY_ANSWERED` audit events.

## Slack Behavior

Slack alert text was realistic and scenario-specific.

- Timeout alert described customer checkout failure caused by java-api pricing
  timeout.
- Pricing 503 alert described java-api dependency failure and suggested checking
  pricing backend health.
- Contract regression alert described malformed pricing response and suggested
  checking response contract/schema changes.
- Calculation bug alert described python-api checkout calculation failure.

No validation alert described the realistic scenarios as intentional chaos.

The `/aegis-latest-incidents 5` path was tested through Slack Gateway. It
returned the five fresh validation incidents, including the Java
`DEPENDENCY_SIGNAL`, and did not show older dirty startup or `/chaos/*` data in
the live-demo top five.

## Bot Follow-Up Checks

Follow-up questions were sent through the real Slack Events API path.

`INC-2026-691844`:

- Question: `what happened and show cpu and memory around the incident`
- Bot included deterministic incident context.
- Bot reported real Cloud Monitoring metrics:
  - CPU near incident time: about `10.0%` of container CPU limit
  - Memory near incident time: about `55.4 MiB`
- Bot correctly treated resource usage as evidence against python-api resource
  exhaustion.

`INC-2026-391978`:

- Question: `is this related to checkout failures and what should I inspect?`
- First answer exposed a UX bug: Gemini surfaced `Mem: 0.0% of container memory
  limit`.
- Query Processor was hardened so general metric-backed answers now prepend
  deterministic metric facts and suppress bare `0.0%` memory-limit readings.
- Retest result:
  - CPU near incident time: about `1.19%` of container CPU limit
  - Memory near incident time: about `124.7 MiB`
  - No `0.0%` memory-limit wording
  - Root-cause text focused on pricing backend HTTP 503 / connectivity

`INC-2026-631047`:

- Question: `what exact time did the incident happen?`
- Bot answered deterministically from Firestore:
  - `2026-06-01 09:14:49 UTC`
  - `2026-06-01 11:14:49 CEST`
- No Gemini hallucination or "timestamp needed" fallback appeared.

Post-fix retest on `INC-2026-288828`:

- Scenario: `PYTHON_DOWNSTREAM_TIMEOUT`
- Alert thread footer used the real app mention format:
  `@Aegis AI INC-2026-288828 <your question>`
- Question: `is this resource exhaustion or upstream failure? show cpu and memory and recommend fix`
- Bot included deterministic incident context, including UTC and Europe/Warsaw
  incident time, request path/status, upstream service, pod, namespace, cluster,
  and correlation ID.
- Bot reported real Cloud Monitoring values:
  - CPU near incident time: about `0.43%` of container CPU limit
  - Memory near incident time: about `55.6 MiB`
- Bot did not claim resource exhaustion. It identified upstream `java-api`
  latency/unresponsiveness or network/connectivity as the likely causes.
- Question: `what was resource usage when it happened?`
- Bot returned CPU and memory facts instead of incorrectly treating the wording
  as a time-only question. The intent classifier now gives metric/resource
  words precedence over `when`.

## Cloud Monitoring Check

Raw Monitoring API returned live GKE metrics for the incident pods.

- `python-api` memory used around incident time: about `58 MiB`
- `java-api` memory used around incident time: about `131 MiB`
- `python-api` CPU limit utilization around incident time: about `10%`
- `java-api` CPU limit utilization around incident time: about `30%` on the raw
  current sample and about `1.19%` near the pricing 503 incident timestamp used
  by Query Processor

`kubectl top pods` also showed sane current values:

- `java-api`: about `4m` CPU, `127Mi` memory
- `python-api`: about `2m` CPU, `55Mi` memory

## Analytics Checks

`incident_demo_report_v` showed one row per validation scenario.

- Five incidents
- Five Slack alerts
- Average alert latency between about `2.7s` and `7.1s` per scenario
- Average processing latency between about `1.1s` and `1.9s` per scenario

`incident_slo_report_v` for `2026-06-01` after the post-fix retest showed:

- `total_incidents = 6`
- `successful_incidents = 6`
- `processing_success_rate = 1.0`
- `slack_alert_success_rate = 1.0`
- `p95_alert_latency_ms = 7081`
- `p95_processing_latency_ms = 2611`

## Operational Health

- Pub/Sub dead-letter subscription returned no messages.
- Hub Cloud Run logs had no `ERROR` entries for the validation window.
- Terraform Hub plan returned no changes after manual Query Processor deploy
  reconciliation.
- Terraform client-agent plan returned no changes.
- Client demo failure toggles were reset after the run.

## Conclusion

The live validation confirms the complete incident path works:

GKE workload error log -> Cloud Logging sink -> Hub Pub/Sub -> Incident Analyzer
-> Firestore session -> BigQuery incident lifecycle -> Slack alert -> Slack
follow-up -> Query Processor -> Cloud Monitoring metrics -> Firestore/BigQuery
query audit.

The bugs found during validation were:

- metric wording in a general Java follow-up exposed a misleading bare `0.0%`
  memory-limit reading
- follow-up text containing both `resource usage` and `when it happened` was
  treated as a time-only question
- one Slack alert footer used stale `@aegis-bot` wording
- one apparent duplicate Slack reply was traced to a manually injected signed
  `/slack/events` test payload for the same incident thread. It was not a Slack
  retry, but it showed that validation should not create hidden thread turns.

The first three were fixed, covered by tests, redeployed, and retested against
Slack. A follow-up hardening change added Firestore-backed Slack event receipts
so real Slack Events API retries are idempotent, plus multi-intent handling so a
single "resources + how to fix" question gets one complete answer.

## Post-Hardening Validation

Additional Slack/query hardening was deployed on 2026-06-01 after the duplicate
reply investigation.

Validated changes:

- Slack Gateway stores short-lived Firestore `slack_event_receipts` before
  scheduling app-mention background work. Duplicate Slack `event_id` deliveries
  are acknowledged but do not call Query Processor or post another Slack reply.
- Query Processor detects multi-intent questions. A single message asking for
  resources, incident time, and remediation now follows one metrics path and
  returns one complete answer.
- Query Processor always inserts deterministic CPU/memory facts into the final
  Slack text when metrics were fetched, instead of relying on the model
  formatter to include them.
- Query Processor adds deterministic next actions for fix/remediation
  questions and removes root-cause candidates contradicted by normal CPU/RAM
  metrics.

Validation commands and results:

- `uv run pytest slack_gateway incident_analyzer query_processor` from `tests/`:
  `53 passed`
- `uv run python -m unittest discover -s tests` from
  `aegis-hub-code/query-processor/`: `17 passed`
- `uv run python -m unittest discover -s tests` from
  `aegis-hub-code/incident-analyzer/`: `10 passed`
- `terraform -chdir=terraform/aegis-hub validate -no-color`: success
- `terraform -chdir=terraform/aegis-hub plan -detailed-exitcode -no-color
  -input=false`: no changes after apply
- Slack Gateway `/health` and `/ready`: `{"status":"ok"}` and
  `{"status":"ready"}`
- Query Processor `/health` and `/ready` with an identity token:
  `{"status":"ok"}` and `{"status":"ready"}`
- Slack Events API `url_verification` signed with the real Slack signing secret:
  HTTP 200 and the expected challenge response
- Query Processor `/v1/incidents/latest?limit=3`: returned only realistic
  checkout/pricing incidents from `python-api`

Deployed revisions after validation:

- Slack Gateway: `aegis-slack-gateway-00012-sbz`
- Query Processor: `aegis-query-processor-00023-kws`

Terraform now manages the Firestore TTL field for `slack_event_receipts.ttl`,
and Hub infrastructure is back to a no-drift Terraform plan.

For cost control, turn the client infra off with the documented runbook when
not actively working or rehearsing the demo.

## Final Professor Rehearsal

A final clean rehearsal was run on 2026-06-01 with demo run id
`final-rehearsal-20260601-160618`.

Fresh incidents produced:

| Incident | Service | Scenario | Scope | Result |
| --- | --- | --- | --- | --- |
| `INC-2026-789930` | `python-api` | `PYTHON_DOWNSTREAM_TIMEOUT` | `CUSTOMER_IMPACT` | Success |
| `INC-2026-959573` | `java-api` | `JAVA_PRICING_5XX` | `DEPENDENCY_SIGNAL` | Success |
| `INC-2026-586988` | `java-api` | `JAVA_PRICING_5XX` | `DEPENDENCY_SIGNAL` | Success |
| `INC-2026-102468` | `python-api` | `PYTHON_DOWNSTREAM_5XX` | `CUSTOMER_IMPACT` | Success |

The first incident was the primary checkout-timeout demo. The remaining three
came from a pricing-unavailable rehearsal where `java-api` was called directly
once and then checkout was called. That proved both paths work, but it creates
one more Java dependency alert than desired for a polished live demo. The
documented live plan now avoids the direct Java call and triggers
pricing-unavailable through checkout only.

Verified for the rehearsal:

- Slack alerts were posted for all fresh incidents.
- A visible Slack follow-up on `INC-2026-789930` asked for resource usage and
  remediation. The bot replied once with incident context, UTC and
  Europe/Warsaw timestamps, CPU near incident time (`0.36%` of container CPU
  limit), memory near incident time (`55.8 MiB`), and next actions focused on
  upstream pricing latency rather than resource exhaustion.
- A visible Slack follow-up on `INC-2026-586988` returned Java context, CPU near
  incident time (`0.29%` of container CPU limit), memory near incident time
  (`152.0 MiB`), and next actions for pricing HTTP 503.
- Firestore `sessions/{incident_id}` existed for each incident. Follow-up
  threads appended user/model turns with `created_at`.
- BigQuery `incidents_current_v` had `terminal_status = SUCCESS`,
  `slack_channel`, `slack_message_ts`, `first_alert_sent_at`,
  `processing_completed_at`, and latency fields for each incident.
- BigQuery `incident_events` contained the expected lifecycle events:
  `RECEIVED`, `ANALYZED`, `SESSION_CREATED`, `SLACK_ALERT_SENT`,
  `BIGQUERY_PERSISTED`, and `COMPLETED`.
- Query follow-ups appended `USER_QUERY_RECEIVED` and `USER_QUERY_ANSWERED`
  events with intent details.
- Raw Cloud Monitoring data for `INC-2026-789930` matched the bot's resource
  facts around the incident timestamp.
- Failure windows were reset after the rehearsal.
- Hub Terraform plan returned no changes.

`incident_slo_report_v` for 2026-06-01 after this rehearsal showed:

- `total_incidents = 10`
- `successful_incidents = 10`
- `processing_success_rate = 1.0`
- `slack_alert_success_rate = 1.0`
- `p95_alert_latency_ms = 9648`
- `p95_processing_latency_ms = 2661`

The live demo should use a fresh `DEMO_RUN_ID` and follow
[Live Demo Plan](live-demo-plan.md), not older rehearsal threads.

## Presentation Deck And Final Bot Polish

During the presentation overhaul, one additional controlled checkout-latency
incident was run on 2026-06-01:

- Demo run id: `presentation-validation-1780325602`
- Incident: `INC-2026-366535`
- Scenario: `PYTHON_DOWNSTREAM_TIMEOUT`
- Slack alert timestamp: `1780325610.267929`
- BigQuery status: `SUCCESS`
- Alert latency: `4851 ms`
- Processing latency: `1817 ms`

Verified for this run:

- `python-api` emitted one structured `ERROR` log with
  `incident_candidate=true`, `path=/api/checkout`,
  `upstream_service=java-api`, and the matching demo run id.
- Firestore `sessions/INC-2026-366535` stored the incident context, timestamp,
  pod, correlation id, and Slack conversation turns.
- BigQuery `incidents_current_v` stored Slack channel, Slack message timestamp,
  `first_alert_sent_at`, `processing_completed_at`, and latency fields.
- BigQuery `incident_events` stored the full incident lifecycle plus query
  events.
- Slack showed the alert and incident follow-up answers with UTC and
  Europe/Warsaw incident time, CPU near incident time, memory near incident
  time, root-cause candidates, and next actions.
- `incident_slo_report_v` for 2026-06-01 updated to `11/11` successful
  incidents with `processing_success_rate = 1.0` and
  `slack_alert_success_rate = 1.0`.

Two Query Processor polish fixes were added after this rehearsal:

- Polish off-topic prompts are now normalized correctly before classification,
  so clearly unrelated questions return the deterministic incident-scope
  boundary instead of a generic cause analysis. This was verified with a signed
  Slack Events API request against the real Slack Gateway and the resulting
  Slack thread reply.
- If Gemini analysis or Slack formatting is temporarily unavailable after
  metrics are already fetched, Query Processor now returns a deterministic
  incident answer with context, metric facts, known-scenario root-cause
  candidates, and next actions instead of surfacing a generic Slack error.

## Final Readiness Check

A final controlled checkout-latency incident was run on 2026-06-01 after the
presentation and documentation cleanup:

- Demo run id: `final-readiness-20260601-201251`
- Correlation id: `final-readiness-1780337571`
- Incident: `INC-2026-945380`
- Scenario: `PYTHON_DOWNSTREAM_TIMEOUT`
- Slack alert timestamp: `1780337575.990679`
- BigQuery status: `SUCCESS`
- Alert latency: `3251 ms`
- Processing latency: `2197 ms`

Verified for this run:

- `python-api` returned HTTP 504 for `/api/checkout` while the `java-api`
  pricing latency window was active.
- Slack Gateway posted exactly one initial incident alert for the incident.
- Firestore `sessions/INC-2026-945380` stored the incident context, original
  log timestamp, pod, namespace, cluster, correlation id, demo run id, and
  conversation messages.
- BigQuery `incidents_current_v` stored the incident snapshot with
  `slack_channel`, `slack_message_ts`, `first_alert_sent_at`, and latency
  fields populated.
- BigQuery `incident_events` stored the lifecycle events:
  `RECEIVED`, `ANALYZED`, `SESSION_CREATED`, `SLACK_ALERT_SENT`,
  `BIGQUERY_PERSISTED`, and `COMPLETED`.
- Real Slack follow-ups returned incident context, UTC and Europe/Warsaw
  timestamps, CPU near incident time, memory near incident time, root-cause
  candidates, and next actions. The resource metrics were normal, and the bot
  correctly avoided claiming CPU or memory exhaustion.
- A Polish off-topic follow-up was classified as `off_topic` and returned the
  deterministic incident-scope boundary.
- Query follow-ups appended `USER_QUERY_RECEIVED` and `USER_QUERY_ANSWERED`
  events with intent details.
- Cloud Monitoring metrics were available for the client namespace and Query
  Processor used the incident timestamp as the metric anchor.
- Pub/Sub dead-letter pull returned no messages.
- Hub and client Terraform plans returned no changes.
- Failure windows were reset after the run.

One testing artifact is worth noting: a synthetic signed Slack Events API
request was sent during validation while a human Slack follow-up was also being
processed. That synthetic request produced an extra valid bot reply in the
thread and made the thread order look confusing. It was not a production
duplicate for the same Slack event; BigQuery and Firestore show distinct
`USER_QUERY_RECEIVED` events for the synthetic validation request and the human
off-topic question.

`incident_slo_report_v` for 2026-06-01 after this final check showed:

- `total_incidents = 12`
- `successful_incidents = 12`
- `processing_success_rate = 1.0`
- `slack_alert_success_rate = 1.0`
- `p95_alert_latency_ms = 9648`
- `p95_processing_latency_ms = 2661`
