# Query Processor

Cloud Run service that handles operator questions about incidents and surfaces
recent incident lists, with Vertex AI-powered analysis backed by Firestore
conversation history.

## Responsibilities

- `GET /v1/incidents/latest?limit=N` — BigQuery current-view SELECT, no AI, no Firestore
- `POST /v1/incidents/{incident_id}/query` — Firestore-backed incident answer:
  1. Load Firestore session, append user turn
  2. Detect all user intents in the question: time, context, metrics, cause, fix, or clearly off-topic
  3. Answer pure timestamp/context questions directly from stored incident fields
  4. Return a deterministic scope reminder for clearly unrelated questions
  5. For metric/root-cause/fix questions, choose allowlisted Cloud Monitoring metrics
  6. Execute Monitoring queries against the client project around the incident `log_timestamp`
  7. Format deterministic context, metric facts, metric interpretation, and scenario next actions before/after Gemini explanation
  8. Append model turn to Firestore session
  9. Append Query Processor interaction events to BigQuery `incident_events`

## Vertex AI + Firestore pattern

Firestore is the sole conversation store. Vertex is stateless — on every
request, the full `messages[]` array is read from Firestore and converted to
`Content` history objects before calling Gemini:

```python
def messages_to_contents(messages: list[dict]) -> list[Content]:
    return [
        Content(
            role="user" if m["role"] == "user" else "model",
            parts=[Part.from_text(m["content"])],
        )
        for m in messages
    ]
```

Query Processor adds `created_at` to every appended user/model message. This is
not sent to Gemini, but it prevents Firestore `ArrayUnion` from collapsing
repeated identical questions or identical deterministic replies.

Steps 1 and 2 use `generate_content` with `response_mime_type="application/json"`.
Step 3 produces a plain Slack mrkdwn string.

## Cloud Monitoring metrics

The allowlist is intentionally narrow and GKE-specific:

- `cpu_utilization`
- `cpu_request_utilization`
- `cpu_core_usage`
- `memory_utilization`
- `memory_limit_utilization`
- `pod_restart_count`

Every answer starts with deterministic incident context, including the original
incident time in UTC and Europe/Warsaw. Timestamp questions are answered without
Gemini or Monitoring because `log_timestamp` is already in Firestore.

For CPU, memory, and restart questions, deterministic metric facts are added to
the Slack response before Gemini explanation text. General questions also get
deterministic facts when the metric planner fetched metrics, so Gemini does not
format raw measurement values. Memory used in MiB is the primary memory display.
If the planner asks for `memory_limit_utilization`, Query Processor also fetches
`memory_utilization`; bare `0.0%` memory-limit readings are suppressed because
they are misleading in GKE while used-byte samples exist. Queries are scoped to
the incident pod when `pod_name` exists in Firestore session context.

When CPU and memory are normal, Query Processor says that resource metrics do
not support CPU or memory exhaustion as the primary cause and removes
contradicted Gemini root-cause candidates before formatting the Slack answer.
If the user asks how to fix an incident, Query Processor appends
scenario-specific next actions from deterministic incident context.

Clearly unrelated prompts, such as sports predictions or joke causes, do not
call Gemini or Monitoring. The bot replies with a short boundary message and
asks the user to keep the thread focused on the incident. The classifier is
intentionally conservative: vague operational questions still use the normal
incident-analysis path. Polish text is normalized before classification so
diacritics do not bypass the guardrail.

If Gemini cannot complete the analysis or Slack-formatting step after metrics
have already been fetched, Query Processor degrades to a deterministic answer
instead of returning a generic error. The fallback includes incident context,
metric facts, known-scenario root-cause candidates, and scenario-specific next
actions when the user asked for remediation.

If Monitoring returns `403 Permission denied`, the bot reports that
cross-project Monitoring access to the client project is unavailable and that
the client-agent Terraform/IAM must be restored before metric analysis.

BigQuery `incident_events` stores Query Processor audit events for each
follow-up. The raw Slack question is kept in Firestore conversation history;
BigQuery stores only `question_length`, classified primary `question_intent`,
all detected `question_intents`, `metrics_fetched`, degraded Monitoring flags,
failed metric names, and processing time.

Incident context also includes `scenario`, `short_message`,
`stack_trace_preview`, `upstream_service`, `http_method`, `path`, and
`status_code` when Incident Analyzer extracted them. The checkout demo depends
on this: the bot should explain that `/api/checkout` failed because `java-api`
pricing timed out or returned an error, and should treat normal CPU/RAM metrics
as evidence against resource exhaustion.

## Local dev

```bash
cp .env.example .env
gcloud auth application-default login
uv run uvicorn app.main:app --reload --port 8081
```

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GCP_PROJECT` | yes | Hub project ID |
| `GCP_REGION` | yes | Vertex AI region |
| `BIGQUERY_DATASET` | yes | `aegis_incidents` |
| `BIGQUERY_INCIDENTS_TABLE` | yes | `incidents` |
| `BIGQUERY_INCIDENT_EVENTS_TABLE` | yes | `incident_events` |
| `BIGQUERY_INCIDENTS_CURRENT_VIEW` | yes | `incidents_current_v` |
| `FIRESTORE_DATABASE` | yes | Firestore DB name |
| `ALLOWED_CLIENT_PROJECT_IDS` | no | Comma-separated project IDs for Monitoring queries |
| `VERTEX_MODEL` | no | Default: `gemini-2.5-flash` |
| `SESSION_TTL_HOURS` | no | Default: 24 |
