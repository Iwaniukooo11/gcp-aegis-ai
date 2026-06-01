# Client Incident Management

This document is the public source of truth for how the mock client
infrastructure creates incidents for Aegis AI.

The client project is not a random chaos generator. It is a deterministic
failure lab for proving the full Aegis path:

```text
GKE workload error log
-> Cloud Logging sink
-> Hub Pub/Sub
-> Incident Analyzer
-> Firestore + Slack + BigQuery
-> Slack follow-up through Query Processor and Cloud Monitoring
```

## Default Policy

Use manual, controlled incidents by default.

```text
CHAOS_ENABLED=true
CHAOS_AUTO_MODE=false
ALLOW_DESTRUCTIVE_CHAOS=false
```

Do not enable automatic incidents during the professor demo. Constant random
failures make Slack noisy, pollute BigQuery, and make it harder to prove that
one controlled business action produced one controlled incident.

Normal demo rhythm:

```text
1. Reset failure windows.
2. Trigger one scenario.
3. Wait for Slack, Firestore, and BigQuery evidence.
4. Ask one or two Slack follow-up questions.
5. Reset or let the failure window expire.
6. Trigger the next scenario only if there is time.
```

Use a unique `X-Correlation-ID` for every incident request and one shared
`X-Demo-Run-ID` for the whole rehearsal or live demo. The correlation ID ties
one user request to one incident. The demo run ID groups several scenarios in
BigQuery reports.

## Incident Catalog

| Scenario | Trigger | Expected incident | Demo value |
| --- | --- | --- | --- |
| Checkout pricing latency | `POST /admin/failures/pricing-latency?seconds=15`, then `GET /api/checkout` | `python-api`, HTTP 504, `PYTHON_DOWNSTREAM_TIMEOUT`, `DownstreamTimeoutError`, `incident_scope=CUSTOMER_IMPACT` | Primary scenario. Shows customer checkout impact caused by slow pricing dependency. |
| Pricing unavailable | `POST /admin/failures/pricing-unavailable?seconds=60`, then `GET /api/checkout` | `python-api`, HTTP 502, `PYTHON_DOWNSTREAM_5XX`, `DownstreamBadResponseError`, `incident_scope=CUSTOMER_IMPACT`; the checkout-triggered `java-api` pricing call can also appear as `JAVA_PRICING_5XX` with `incident_scope=DEPENDENCY_SIGNAL` | Shows a hard dependency outage and the link between dependency failure and customer impact. |
| Pricing contract regression | `POST /admin/failures/pricing-contract-regression?seconds=60`, then `GET /api/checkout` | `python-api`, HTTP 502, `PYTHON_DOWNSTREAM_CONTRACT_REGRESSION`, `DownstreamMalformedResponseError`, `incident_scope=CUSTOMER_IMPACT` | Shows a bad upstream deploy/schema change. |
| Checkout calculation bug | `POST /admin/failures/checkout-calculation-bug?seconds=60`, then `GET /api/checkout` | `python-api`, HTTP 500, `PYTHON_CHECKOUT_CALCULATION_BUG`, `CheckoutCalculationError`, `incident_scope=CUSTOMER_IMPACT` | Shows an application logic failure inside the customer-facing service. |

The old `/chaos/*` endpoints still exist for smoke testing, but they are not
the presentation path. They look artificial and the bot is allowed to describe
them as intentional chaos experiments.

## Control Endpoints

`java-api` owns pricing dependency failures:

```text
POST /admin/failures/pricing-latency?seconds=N
POST /admin/failures/pricing-unavailable?seconds=N
POST /admin/failures/pricing-contract-regression?seconds=N
GET  /admin/failures
POST /admin/failures/reset
```

`python-api` owns checkout application failures:

```text
POST /admin/failures/checkout-calculation-bug?seconds=N
GET  /admin/failures
POST /admin/failures/reset
```

Reset both services before and after each rehearsal:

```bash
./client-backend/scripts/demo-reset-failures.sh
```

Compatibility endpoints:

```text
POST /chaos/slow?seconds=N
POST /chaos/pricing-5xx?seconds=N
POST /chaos/exception?type=null_pointer
POST /chaos/exception?type=illegal_state
POST /chaos/exception?type=value_error
POST /chaos/exception?type=runtime_error
```

Prefer `/admin/failures/*` in the professor presentation because those endpoint
names describe business failures instead of implementation mechanics.

For the live professor sequence, do not call `java-api /api/pricing` directly
while `pricing-unavailable` is active unless you intentionally want an extra
dependency alert. The checkout request already calls pricing and can produce
the Java dependency signal.

## Demo Scripts

After port-forwarding `python-api` to `localhost:8000` and `java-api` to
`localhost:8080`, run from the repository root:

```bash
./client-backend/scripts/demo-reset-failures.sh
```

Primary scenario:

```bash
DEMO_RUN_ID=professor-demo-$(date +%Y%m%d-%H%M%S) \
  ./client-backend/scripts/demo-checkout-latency.sh
```

Optional scenarios:

```bash
DEMO_RUN_ID=professor-demo-$(date +%Y%m%d-%H%M%S) \
  ./client-backend/scripts/demo-pricing-unavailable.sh

DEMO_RUN_ID=professor-demo-$(date +%Y%m%d-%H%M%S) \
  ./client-backend/scripts/demo-pricing-contract-regression.sh

DEMO_RUN_ID=professor-demo-$(date +%Y%m%d-%H%M%S) \
  ./client-backend/scripts/demo-checkout-calculation-bug.sh
```

Useful overrides:

```bash
FAILURE_SECONDS=20 CORRELATION_ID=professor-demo-checkout-001 \
  DEMO_RUN_ID=professor-demo-final \
  ./client-backend/scripts/demo-checkout-latency.sh

JAVA_API_URL=http://localhost:8080 PYTHON_API_URL=http://localhost:8000 \
  DEMO_RUN_ID=professor-demo-final \
  ./client-backend/scripts/demo-pricing-contract-regression.sh
```

## Expected Aegis Behavior

For every realistic scenario, Aegis should:

- create one Firestore `sessions/{incident_id}` document with incident context
- append conversation turns to the same Firestore session when Slack users ask
  follow-up questions
- post one Slack alert to the configured incidents channel
- write one final BigQuery incident snapshot row
- append BigQuery `incident_events` lifecycle rows
- show the incident in `/aegis-latest-incidents` when its scope is
  `CUSTOMER_IMPACT` or `DEPENDENCY_SIGNAL`
- include `correlation_id`, `demo_run_id`, `scenario`, `incident_scope`,
  `path`, `status_code`, and `upstream_service` where applicable
- use real Cloud Monitoring CPU/RAM/restart facts when asked
- avoid claiming CPU or memory caused the issue when metrics are normal

The BigQuery incident row should include:

```text
terminal_status=SUCCESS
severity=ERROR
scenario=<scenario from the client log>
incident_scope=CUSTOMER_IMPACT or DEPENDENCY_SIGNAL
correlation_id=<request correlation id>
demo_run_id=<demo run id>
path=/api/checkout or /api/pricing
slack_channel=<Slack channel id>
slack_message_ts=<Slack message timestamp>
first_alert_sent_at=<Slack handoff timestamp>
```

The Firestore session should include:

```text
client_project_id
cluster_name
namespace
pod_name
service_name
scenario
incident_scope
correlation_id
demo_run_id
path
upstream_service
status_code
log_timestamp
messages
```

`/aegis-latest-incidents` is professor-facing but it is not a dirty hardcoded
checkout filter. It reads the BigQuery current-incident view and shows
successfully processed incidents with severity `ERROR` or higher and
`incident_scope` in:

```text
CUSTOMER_IMPACT
DEPENDENCY_SIGNAL
```

This means realistic customer incidents and direct dependency signals can be
shown. Old startup logs, INFO lines, and fallback `/chaos/*` smoke tests do not
belong in the professor-facing list.

## What Not To Run During The Demo

Avoid these unless they are explicitly part of a later verified script:

- automatic chaos mode
- repeated bursts
- process crash loops
- OOM scenarios
- multiple simultaneous active failures
- public LoadBalancer or Ingress for the mock client

The point is to prove the Aegis architecture end to end, not to make the mock
client unstable.
