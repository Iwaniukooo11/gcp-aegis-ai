# Slack Gateway

Cloud Run service acting as a thin relay between Slack and internal Aegis Hub
services. It has no BigQuery, Vertex AI, Cloud Monitoring, or incident-session
access. It uses Firestore only for short-lived Slack Events API idempotency
receipts.

## Responsibilities

- `POST /slack/events` — Slack Events API: handle `url_verification` and
  `app_mention`; return 200 immediately; process QP call asynchronously in a
  detached task; deduplicate Slack retries with Firestore event receipts
- `POST /slack/commands` — `/aegis-latest-incidents` slash command; ack within
  3s and post full result via response_url from a detached task
- `POST /v1/internal/incidents/alert` — receive alert payload from Incident
  Analyzer and post to `DEFAULT_SLACK_CHANNEL_ID`

Slack ingress handlers must not use FastAPI `BackgroundTasks` for slow Query
Processor calls. Cloud Run still counts that work in request latency. The
service uses tracked `asyncio` tasks and offloads blocking HTTP calls to worker
threads so Slack receives the acknowledgement first. Terraform keeps Cloud Run
CPU allocated after the response (`cpu_idle = false`) so the detached task can
finish reliably.

## Message parsing

App mention parsing (extracting `INC-YYYY-NNNNNN` + question) happens here,
not in Query Processor. Regex: `INC-\d{4}-\d{6}`.

If Query Processor returns `SESSION_NOT_FOUND`, Gateway retries briefly before
posting an error. This covers the small race where a user mentions the bot while
Incident Analyzer is still seeding Firestore session context.

## Slack event receipts

Slack can retry the same Events API callback when acknowledgements are delayed
or network delivery is uncertain. Gateway stores one document per Slack
`event_id` in `slack_event_receipts` before scheduling background work. If the
same event arrives again, Gateway acknowledges it but does not call Query
Processor or post a second Slack reply.

Receipts include operational metadata such as channel, thread timestamp,
incident id, question hash, status, and Slack reply timestamp. They expire by
Firestore TTL and are not used as conversation memory.

## OIDC outbound auth

All calls to Query Processor use Google OIDC:
```python
token = id_token.fetch_id_token(Request(), audience=QUERY_PROCESSOR_URL)
```
The `slack-gateway` service account must have `roles/run.invoker` on
the `aegis-query-processor` Cloud Run service.

## Local dev

```bash
cp .env.example .env
gcloud auth application-default login
uv run uvicorn app.main:app --reload --port 8082
```

Use [ngrok](https://ngrok.com) or similar to expose the local port for Slack
Events API verification.

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GCP_PROJECT` | yes | Hub project containing Firestore receipt collection |
| `FIRESTORE_DATABASE` | yes | Firestore database for receipt collection |
| `SLACK_BOT_TOKEN` | yes | From Secret Manager `slack-bot-token` |
| `SLACK_SIGNING_SECRET` | yes | From Secret Manager `slack-signing-secret` |
| `QUERY_PROCESSOR_URL` | yes | Internal Cloud Run URL for Query Processor |
| `DEFAULT_SLACK_CHANNEL_ID` | yes | Slack channel ID for incident alerts |
| `INTERNAL_ALERT_ALLOWED_SERVICE_ACCOUNT` | yes | Incident Analyzer service account allowed to call alert relay |
| `SLACK_EVENT_RECEIPT_TTL_HOURS` | no | Default: 24 |
| `INCIDENT_ANALYZER_URL` | no | Used for potential future direct calls |
| `ENVIRONMENT` | no | Default: dev |
