# Slack Gateway — full specification and contracts

Document version: requirements triage (2026-05).  
Service name: `aegis-slack-gateway` (Cloud Run, Aegis Hub project)

---

## 1. Purpose and placement in Aegis Hub

The **Slack Gateway** is a public Cloud Run service in the **Aegis Hub** project. It acts as a thin communication layer between Slack and the internal Hub services (Query Processor, Incident Analyzer).

**Core responsibilities:**

- Receive Slack bot mentions (`app_mention` events) from Slack Events API for incident queries
- Receive slash command **`/aegis-latest-incidents`** from Slack for the latest-incidents list
- Extract `incident_id` and raw user text from app mentions; parse optional limit from slash command `text`
- Forward requests to Query Processor via REST
- Receive alert payloads from Incident Analyzer via internal HTTP endpoint
- Post all responses and alerts to Slack channels/threads

**What Slack Gateway does NOT do:**

- No direct access to BigQuery, Cloud Monitoring, or Vertex AI
- No direct access to incident Firestore sessions or conversation history
- No business logic (metric analysis, incident processing, AI queries)
- No session state management
- No business authentication logic beyond Slack HMAC verification and internal caller verification

**Small exception:** Slack Gateway writes short-lived Firestore documents in
`slack_event_receipts` for Slack Events API idempotency. These receipts are
operational delivery metadata only. They are not incident sessions and are not
used for bot memory.

```mermaid
flowchart LR
  User[👤 SRE User] -->|@bot mention or /aegis-latest-incidents| Slack[Slack Workspace]
  Slack -->|HTTPS webhook| SG[Slack Gateway]
  SG -->|REST + OIDC token| QP[Query Processor]
  IA[Incident Analyzer] -->|POST alert| SG
  SG -->|chat.postMessage| Slack
  QP --> FS[(Firestore)]
  QP --> BQ[(BigQuery)]
  QP --> MON[Cloud Monitoring]
  QP --> GEM[Vertex AI]
```



### 1.1 Service characteristics


| Property           | Value                                                                      |
| ------------------ | -------------------------------------------------------------------------- |
| **Type**           | Cloud Run (stateless, autoscaling)                                         |
| **Ingress**        | `INGRESS_TRAFFIC_ALL` (public endpoint for Slack webhooks)                 |
| **IAM (inbound)**  | `allUsers` (Slack Events API needs public access); app verifies Slack HMAC and internal Google ID token callers |
| **IAM (outbound)** | Service account `aegis-slack-gateway-sa` with `roles/run.invoker` on Query Processor |
| **Language**       | Python 3.11+                                                               |
| **Framework**      | FastAPI                                                                    |
| **State**          | No incident/session state; short-lived Firestore receipts for Slack event idempotency |


---

## 2. User-facing flows (via Slack)

Users interact with Aegis AI through **app mentions** (incident troubleshooting) and the **`/aegis-latest-incidents`** slash command (recent incidents list). Slack Gateway translates both into Query Processor REST calls.

### 2.1 Incident query (troubleshooting conversation)

**Slack user action:**

```
@Aegis AI INC-2026-000041 what was resource usage and how do we fix this?
```

**Gateway responsibility:**

1. Receive `app_mention` event from Slack Events API
2. Extract `incident_id` (first token after bot mention)
3. Extract `text` (remaining text)
4. Validate structure (must have both incident ID and text)
5. Acknowledge Slack immediately with HTTP 200
6. Claim a Firestore `slack_event_receipts/{event_id}` receipt. Duplicate Slack retries are acknowledged but ignored.
7. Schedule detached background work
8. Call Query Processor: `POST /v1/incidents/{incident_id}/query` with `{"text": "what was resource usage and how do we fix this?"}`
9. On 200: post `slack_text` from response to same Slack thread and store `slack_reply_ts` in the receipt
10. On 404/4xx/5xx: post human-readable error to Slack and mark the receipt failed/posted accordingly

### 2.2 Latest incidents list (slash command)

**Slack user action:**

```
/aegis-latest-incidents 10
```

(or `/aegis-latest-incidents` with no text → default limit **10**)

**Gateway responsibility:**

1. Receive slash command payload on `POST /slack/commands` (`command=/aegis-latest-incidents`)
2. Parse optional limit from `text` field (integer); default **10** if empty or invalid
3. Acknowledge within 3 seconds (empty or ephemeral ack); post final list via `response_url` or `chat.postMessage` when ready
4. Call Query Processor: `GET /v1/incidents/latest?limit={limit}`
5. Format JSON response into readable Slack message, for example:
   ```
   Latest incidents:
   1. INC-2026-000041 | python-api | DownstreamTimeoutError | ERROR | Checkout pricing request timed out
   2. INC-2026-000040 | java-api | PricingUnavailableException | ERROR | Pricing dependency returned 5xx
   ```
6. Post the formatted text using `response_url` (preferred) or `chat.postMessage`

### 2.3 Alert posting (from Incident Analyzer)

**Incident Analyzer action:**
When a new incident is detected and stored in BigQuery, Analyzer creates initial Firestore session and wants to alert SRE team in Slack.

**Gateway responsibility:**

1. Receive `POST /v1/internal/incidents/alert` from Incident Analyzer (private, authenticated)
2. Extract `formatted_message`, fallback to `fallback_text`
3. Choose Slack destination channel from `DEFAULT_SLACK_CHANNEL_ID` (Analyzer does not send `channel_id`)
4. Post message to Slack using `chat.postMessage` API
5. Return 200 on success, 5xx on Slack API failure

---

## 3. HTTP API contracts

### 3.1 Inbound: Slack Events API → Gateway

**Endpoint:** `POST /slack/events`

**Purpose:** Receive Slack Events API callbacks (primarily `app_mention`)

**Authentication:** Slack request signing secret. The Gateway verifies `X-Slack-Request-Timestamp` and `X-Slack-Signature` before parsing the JSON body.

**Request body (Slack `app_mention` event example):**

```json
{
  "type": "event_callback",
  "event": {
    "type": "app_mention",
    "user": "U123456",
    "text": "<@U987654> INC-2026-000041 what was resource usage and how do we fix this?",
    "ts": "1653412345.000100",
    "channel": "C123456",
    "thread_ts": "1653410000.000000"
  }
}
```

**Special case: URL verification (Slack setup):**

```json
{
  "type": "url_verification",
  "challenge": "random_string"
}
```

**Response:** `{"challenge": "random_string"}` (HTTP 200)

**Response for app_mention:** HTTP 200 `{"ok": true}` (immediate acknowledgment)

**Processing (app mentions only — not latest incidents):**

1. Check `event.type == "app_mention"`
2. Parse `event.text`: strip bot user ID mention, extract `incident_id` and remaining `text`
3. Validate `incident_id` matches `INC-\d{4}-\d{6}` and `text` is non-empty; otherwise post usage error to Slack
4. Call Query Processor `POST /v1/incidents/{incident_id}/query` (async, no blocking)
5. Post response to Slack using `event.channel` and optional `event.thread_ts`

### 3.2 Inbound: Slack slash command → Gateway

**Endpoint:** `POST /slack/commands`

**Purpose:** Handle **`/aegis-latest-incidents`** only (MVP)

**Authentication:** Slack request signing secret. The Gateway verifies `X-Slack-Request-Timestamp` and `X-Slack-Signature` before parsing the form body.

**Request body (Slack `application/x-www-form-urlencoded` example):**

```
token=...
&team_id=T123
&command=/aegis-latest-incidents
&text=10
&response_url=https://hooks.slack.com/commands/...
&trigger_id=...
&user_id=U123456
&channel_id=C123456
```

| Field | Use |
|-------|-----|
| `command` | Must be `/aegis-latest-incidents` |
| `text` | Optional limit (integer); empty → default **10** |
| `response_url` | Post formatted list when processing completes (preferred for long Query Processor latency) |
| `channel_id` | Fallback target if using `chat.postMessage` instead of `response_url` |

**Response (immediate):** HTTP 200 with empty body or short ephemeral ack (within Slack 3s window)

**Processing:**

1. Verify `command == "/aegis-latest-incidents"`; ignore unknown commands with 200 + no-op or short help text
2. Parse `limit` from `text` (default **10**, clamp to Query Processor max, e.g. 25)
3. Call Query Processor `GET /v1/incidents/latest?limit={limit}` (async)
4. Format JSON and post to `response_url` (or `channel_id` via `chat.postMessage`)

### 3.3 Inbound: Incident Analyzer → Gateway

**Endpoint:** `POST /v1/internal/incidents/alert`

**Purpose:** Post incident alerts to Slack on behalf of Incident Analyzer

**Authentication:** Google OIDC identity token with audience = Slack Gateway URL. Because the Slack Gateway Cloud Run service is public for Slack ingress, this endpoint also verifies the caller service-account claim in application code.

**IAM:** `aegis-incident-analyzer-sa` service account with `roles/run.invoker` on Slack Gateway

**Request body:**

```json
{
  "incident_id": "INC-2026-000041",
  "client_project_id": "aegis-client-420",
  "service_name": "python-api",
  "severity": "ERROR",
  "error_type": "DownstreamTimeoutError",
  "short_message": "Checkout failed because java-api pricing request exceeded configured timeout",
  "sanitized_stack_trace_preview": "DownstreamTimeoutError: java-api pricing request timed out ...",
  "ai_summary": "Customer checkout failed because the java-api pricing dependency did not respond before the configured timeout.",
  "ai_recommendation": "Check java-api pricing latency and availability first, then verify pod CPU, memory, and recent rollout or configuration changes.",
  "formatted_message": "*Incident* INC-2026-000041 ...",
  "fallback_text": "Incident INC-2026-000041 in aegis-client-420/python-api with severity ERROR was detected, but AI analysis is currently unavailable."
}
```

**Channel:** Gateway posts to `DEFAULT_SLACK_CHANNEL_ID`. Incident Analyzer must not send `channel_id` or `thread_ts`.

**Response:**

- **200 OK:** `{"ok": true, "ts": "1653412345.000100"}` (Slack message timestamp)
- **400 Bad Request:** Missing required fields
- **502 Bad Gateway:** Slack API returned error
- **503 Service Unavailable:** Cannot reach Slack API

### 3.4 Outbound: Gateway → Query Processor

**Base URL:** Environment variable `QUERY_PROCESSOR_URL` (Cloud Run service URI)

**Authentication:** Google Cloud Run OIDC identity token (audience = Query Processor URL)

**Headers:**

```
Authorization: Bearer <identity_token>
Content-Type: application/json
X-Request-Id: <uuid>
```

#### 3.4.1 Incident query

**Endpoint:** `POST /v1/incidents/{incident_id}/query`

**Request body:**

```json
{
  "text": "what was resource usage and how do we fix this?"
}
```

**Success response (200 OK):**

```json
{
  "incident_id": "INC-2026-000041",
  "slack_text": "CPU near incident time: *0.39% of container CPU limit*\nMemory near incident time: *55.8 MiB*\n\nAvailable resource metrics do not support CPU or memory exhaustion as the primary cause.\n\nRecommended actions:\n1. Check java-api latency\n2. Review recent rollout or config changes",
  "timestamp": "2026-05-20T21:30:00Z",
  "session_updated": true,
  "metrics_fetched": true,
  "processing_ms": 8420
}
```

**Error responses:**


| HTTP | `error_code`                                      | Meaning                            | Gateway action                                                  |
| ---- | ------------------------------------------------- | ---------------------------------- | --------------------------------------------------------------- |
| 400  | `INVALID_REQUEST`                                 | Malformed request                  | Post "Invalid request format" to Slack                          |
| 404  | `SESSION_NOT_FOUND`                               | Incident/session does not exist yet or ID is wrong | Retry briefly, then post a session-context error to Slack |
| 403  | `PROJECT_NOT_ALLOWED`                             | Client project not allowed         | Post "Access denied to project" to Slack                        |
| 502  | `GEMINI_INVALID_PLAN` / `GEMINI_INVALID_RESPONSE` | AI processing failed               | Post "AI analysis failed, try again" to Slack                   |
| 503  | `DEPENDENCY_UNAVAILABLE`                          | Firestore/Monitoring/BigQuery down | Post "Service temporarily unavailable" to Slack                 |
| 504  | `PROCESSING_TIMEOUT`                              | Processing exceeded deadline       | Post "Request timed out, try again" to Slack                    |


#### 3.4.2 Latest incidents

**Endpoint:** `GET /v1/incidents/latest?limit=10`

**Query parameters:**

- `limit` (optional, default 10): Number of incidents to return

**Success response (200 OK):**

```json
{
  "incidents": [
    {
      "incident_id": "INC-2026-000041",
      "client_project_id": "aegis-client-420",
      "service_name": "python-api",
      "error_type": "DownstreamTimeoutError",
      "severity": "ERROR",
      "created_at": "2026-05-20T21:26:00Z",
      "short_message": "Checkout failed because java-api pricing request exceeded configured timeout",
      "ai_summary": "Optional one-line from analyzer"
    },
    {
      "incident_id": "INC-2026-000040",
      "client_project_id": "aegis-client-420",
      "service_name": "python-api",
      "error_type": "TimeoutError",
      "severity": "WARNING",
      "created_at": "2026-05-20T21:11:00Z",
      "short_message": "API checkout timeout",
      "ai_summary": "Optional one-line from analyzer"
    }
  ],
  "count": 2,
  "limit": 10
}
```

**Error responses:**


| HTTP | Meaning                 | Gateway action                      |
| ---- | ----------------------- | ----------------------------------- |
| 400  | Invalid limit parameter | Post "Invalid request" to Slack     |
| 503  | BigQuery unavailable    | Post "Service unavailable" to Slack |


### 3.5 Outbound: Gateway → Slack Web API

**Endpoint:** `https://slack.com/api/chat.postMessage`

**Authentication:** `Authorization: Bearer <SLACK_BOT_TOKEN>`

**Request body:**

```json
{
  "channel": "C123456",
  "text": "Message text here",
  "thread_ts": "1653410000.000000"
}
```

**Response:**

```json
{
  "ok": true,
  "channel": "C123456",
  "ts": "1653412345.000100",
  "message": {
    "text": "Message text here",
    "user": "U987654"
  }
}
```

**Error handling:**

- If `ok == false`: log error, return 502 to caller (if Incident Analyzer), or silently fail (if posting user response)

---

## 4. Parsing logic

### 4.1 App mention text format (incident query only)

**Expected structure:**

```
@bot-name INCIDENT_ID TEXT
```

**Parsing algorithm:**

1. Strip bot user ID mention (e.g. `<@U987654>`) from `event.text`
2. Split remaining text by whitespace: `tokens = text.strip().split()`
3. Extract `incident_id = tokens[0]`
4. Validate format: must match pattern `INC-\d{4}-\d{6}` (e.g. `INC-2026-000041`)
5. Extract `text = " ".join(tokens[1:])` (everything after incident ID)
6. If `text` is empty or `incident_id` invalid: post error with usage for incident queries and remind user to use `/aegis-latest-incidents` for the list
7. Call `POST /v1/incidents/{incident_id}/query`

App mentions must **not** trigger latest incidents; use slash command **`/aegis-latest-incidents`** instead.

### 4.2 Slash command `/aegis-latest-incidents`

**Command name:** `/aegis-latest-incidents` (register exactly this name in Slack app settings)

**Optional `text`:** limit integer only (e.g. `10`). Empty or non-numeric → default **10**.

**Parsing algorithm:**

1. Read `command`; must equal `/aegis-latest-incidents`
2. `limit = int(text.strip())` if `text` is a positive integer, else **10**
3. Clamp to Query Processor `MAX_LIMIT` (e.g. 25)
4. Call `GET /v1/incidents/latest?limit={limit}`

### 4.3 Latest incidents formatting

**Input (from Query Processor):**

```json
{
  "incidents": [
    {
      "incident_id": "INC-2026-000041",
      "service_name": "python-api",
      "error_type": "DownstreamTimeoutError",
      "severity": "ERROR",
      "created_at": "2026-05-20T21:26:00Z",
      "short_message": "Checkout failed because java-api pricing request exceeded configured timeout"
    }
  ],
  "count": 1,
  "limit": 10
}
```

**Output (Slack message):**

```
Latest incidents (1 total):

1. INC-2026-000041 | python-api | DownstreamTimeoutError | ERROR | Checkout pricing request timed out
```

**Formatting rules:**

- Add emoji prefix: 📋
- Header: "Latest incidents ({count} total):"
- Each incident: numbered list with format `{id} | {service} | {error_type} | {severity} | {short_message}`
- If `count == 0`: "No recent incidents found."

### 4.4 Error message mapping


| Query Processor error                                 | Slack user message                                                                                                                                 |
| ----------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| 404 `SESSION_NOT_FOUND`                               | Retry briefly; if still missing: "I do not have session context for `{incident_id}` yet. Check the incident ID or wait a few seconds after the alert." |
| 400 `INVALID_REQUEST`                                 | "Invalid request format. Usage: `@Aegis AI INC-XXXX-XXXXXX your question`"                                                                      |
| 403 `PROJECT_NOT_ALLOWED`                             | "Access denied to the specified project."                                                                                                        |
| 502 `GEMINI_INVALID_PLAN` / `GEMINI_INVALID_RESPONSE` | "AI analysis failed. Please try again."                                                                                                          |
| 503 `DEPENDENCY_UNAVAILABLE`                          | "Service temporarily unavailable. Please try again in a moment."                                                                                 |
| 504 `PROCESSING_TIMEOUT`                              | "Request timed out. Please try again."                                                                                                           |
| Gateway app-mention parsing error                     | "Invalid mention. Use `@Aegis AI INC-XXXX-XXXXXX your question` for incident queries, or `/aegis-latest-incidents [N]` for recent incidents." |


---

## 5. Threading behavior

**Requirement:** When user mentions bot in a Slack thread, Gateway should reply in the same thread (not as new top-level message).

**Implementation:**

1. Slack `app_mention` event includes `thread_ts` field if message was sent in a thread
2. When posting response via `chat.postMessage`, include `thread_ts` from original event
3. If `thread_ts` is not present (top-level mention), post as top-level message

**Example:**

```python
# Original event
event = {
    "channel": "C123456",
    "thread_ts": "1653410000.000000"  # Present if in thread
}

# Response
slack_client.chat_postMessage(
    channel=event["channel"],
    text="Response text",
    thread_ts=event.get("thread_ts")  # Preserves thread context
)
```

---

## 6. Environment variables


| Variable                   | Source           | Purpose                                                      | Required |
| -------------------------- | ---------------- | ------------------------------------------------------------ | -------- |
| `SLACK_BOT_TOKEN`          | Secret Manager   | OAuth token for Slack Web API (`chat.postMessage`)           | Yes      |
| `SLACK_SIGNING_SECRET`     | Secret Manager   | Verify Slack request signatures                              | Yes      |
| `GCP_PROJECT`              | Terraform var    | Hub project containing Firestore event receipts              | Yes      |
| `FIRESTORE_DATABASE`       | Terraform output | Firestore database for event receipts only                   | Yes      |
| `SLACK_EVENT_RECEIPT_TTL_HOURS` | `24`       | TTL for Slack event receipt documents                        | Yes      |
| `QUERY_PROCESSOR_URL`      | Terraform output | Cloud Run URL for Query Processor                            | Yes      |
| `INTERNAL_ALERT_ALLOWED_SERVICE_ACCOUNT` | Terraform service account | Exact service account allowed to call alert relay | Yes |
| `ENVIRONMENT`              | `dev` / `prod`   | Logging labels                                               | Yes      |
| `DEFAULT_SLACK_CHANNEL_ID` | Manual config    | Alert channel for Incident Analyzer posts (Analyzer never sends `channel_id`) | Yes      |


**Removed from Gateway (compared to current Terraform):**

- `BIGQUERY_DATASET` / `BIGQUERY_INCIDENTS_TABLE` — not needed (Query Processor owns BigQuery)
- `ALLOWED_CLIENT_PROJECT_IDS` — not needed (Query Processor validates projects)
- `METRICS_SERVICE_URL` — renamed to `QUERY_PROCESSOR_URL` (same purpose)

---

## 7. Authentication and authorization

### 7.1 Inbound from Slack (public endpoint)

**Current:** Verify Slack signing secret:

1. Extract `X-Slack-Signature` and `X-Slack-Request-Timestamp` headers
2. Compute HMAC-SHA256 of `v0:{timestamp}:{body}` using `SLACK_SIGNING_SECRET`
3. Compare computed signature with `X-Slack-Signature`
4. Reject if mismatch or timestamp > 5 minutes old

### 7.2 Inbound from Incident Analyzer (private endpoint)

**Method:** Google Cloud Run OIDC identity token

**IAM:** Incident Analyzer service account (`aegis-incident-analyzer-sa`) must have `roles/run.invoker` on Slack Gateway

**Verification:** FastAPI dependency validates the token audience against the request base URL and `email` matches `INTERNAL_ALERT_ALLOWED_SERVICE_ACCOUNT`

### 7.3 Outbound to Query Processor

**Method:** Google Cloud Run OIDC identity token

**IAM:** Slack Gateway service account (`aegis-slack-gateway-sa`) must have `roles/run.invoker` on Query Processor

**Implementation:** Use `google.auth.transport.requests` to obtain identity token with audience = Query Processor URL

```python
from google.auth.transport.requests import Request
from google.oauth2 import id_token

target_audience = os.getenv("QUERY_PROCESSOR_URL")
token = id_token.fetch_id_token(Request(), target_audience)
headers = {"Authorization": f"Bearer {token}"}
```

### 7.4 Outbound to Slack Web API

**Method:** OAuth bot token

**Retrieval:** Fetch `SLACK_BOT_TOKEN` from Secret Manager at startup

**Usage:** `Authorization: Bearer {token}` on all Slack API calls

---

## 8. Health and readiness endpoints


| Method | Path      | Purpose                    | Response                                                                            |
| ------ | --------- | -------------------------- | ----------------------------------------------------------------------------------- |
| GET    | `/health` | Liveness probe (Cloud Run) | `{"status": "ok"}`                                                                  |
| GET    | `/ready`  | Readiness probe (optional) | `{"status": "ready", "dependencies": {"query_processor": "ok", "slack_api": "ok"}}` |


**Authentication:** None (must be accessible by Cloud Run health checks)

**Implementation notes:**

- `/health`: Always return 200 (service is alive)
- `/ready`: Optionally test Query Processor and Slack API reachability (not required for MVP)

---

## 9. Error handling and logging

### 9.1 Structured logging

**Format:** JSON logs with standard fields

**Required fields:**

```json
{
  "severity": "INFO",
  "message": "Received app_mention event",
  "trace": "projects/{project}/traces/{trace_id}",
  "incident_id": "INC-2026-000041",
  "slack_user": "U123456",
  "slack_channel": "C123456",
  "request_id": "uuid"
}
```

**Log levels:**

- `INFO`: Normal operations (received event, posted message, called Query Processor)
- `WARNING`: Retryable errors (Query Processor 503, Slack API rate limit)
- `ERROR`: Non-retryable errors (400 from Query Processor, invalid message format)
- `CRITICAL`: Service failures (cannot obtain OIDC token, Secret Manager unavailable)

### 9.2 Retry logic

**Query Processor calls:**

- Retry on 503, 504 (max 2 retries, exponential backoff)
- No retry on 400, 404, 502

**Slack API calls:**

- Retry on rate limit (respect `Retry-After` header)
- Retry on 5xx (max 3 retries)
- No retry on 4xx

---

## 10. Service dependencies


| Dependency                  | Type                | Purpose                                          | Failure impact                            |
| --------------------------- | ------------------- | ------------------------------------------------ | ----------------------------------------- |
| **Query Processor**         | Cloud Run (private) | Execute incident queries, fetch latest incidents | User queries fail; post error to Slack    |
| **Slack Web API**           | External HTTP       | Post messages to Slack                           | Alerts/responses not delivered; log error |
| **Secret Manager**          | GCP service         | Retrieve `SLACK_BOT_TOKEN`                       | Service fails to start                    |
| **Identity Token Provider** | GCP metadata server | Obtain OIDC tokens for Query Processor           | Cannot authenticate; queries fail         |


**Startup checks:**

1. Retrieve `SLACK_BOT_TOKEN` from Secret Manager (fail fast if missing)
2. Validate `QUERY_PROCESSOR_URL` format (fail fast if invalid)
3. Test identity token generation (log warning if fails, but don't block startup)

---

## 11. Deployment and scaling

### 11.1 Cloud Run configuration

```hcl
resource "google_cloud_run_v2_service" "slack_gateway" {
  name     = "aegis-slack-gateway"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  
  template {
    service_account = google_service_account.aegis_bot.email
    
    scaling {
      min_instance_count = 0  # Scale to zero when idle
      max_instance_count = 2  # Max 2 concurrent instances
    }
    
    containers {
      image = var.slack_gateway_image
      
      resources {
        limits = {
          cpu    = "1000m"
          memory = "512Mi"
        }
        cpu_idle = false
      }
    }
  }
}
```

`cpu_idle = false` is required for the Slack Gateway because app mentions and
slash commands acknowledge Slack first and finish the slow Query Processor /
Slack posting work in detached in-process tasks. `min_instance_count = 0` still
allows the service to scale to zero when idle.

### 11.2 Performance targets


| Metric                       | Target       | Notes                                                             |
| ---------------------------- | ------------ | ----------------------------------------------------------------- |
| Slack Events API ack latency | < 3 seconds  | Slack requirement; webhook path schedules detached work before slow Query Processor calls |
| Incident query end-to-end    | < 30 seconds | Includes Query Processor AI processing                            |
| Latest incidents end-to-end  | < 5 seconds  | Query Processor reads from BigQuery                               |
| Alert posting latency        | < 2 seconds  | Incident Analyzer → Gateway → Slack                               |


---

## 12. Testing strategy

### 12.1 Unit tests

**Test cases:**

1. App mention parsing: valid incident query, invalid format
2. Slash command parsing: `/aegis-latest-incidents` with limit, default limit, invalid text
3. Latest incidents formatting: empty list, single incident, multiple incidents
4. Error mapping: 404 → user message, 503 → user message
5. Threading: preserve `thread_ts`, handle missing `thread_ts`
6. Token extraction: strip bot mention, handle extra whitespace

### 12.2 Integration tests

**Test cases:**

1. Mock Slack app mention → Gateway → Mock Query Processor (200 response) → Mock Slack API
2. Mock Slack app mention with invalid format → Gateway posts error to Mock Slack API
3. Mock Slack slash command `/aegis-latest-incidents` → Gateway → Mock Query Processor → `response_url` or Mock Slack API
4. Mock Incident Analyzer → Gateway → Mock Slack API (alert posting)
5. Query Processor returns 404 → Gateway posts "not found" error
6. Latest incidents: Query Processor returns JSON → Gateway formats correctly

### 12.3 Manual testing checklist

- Send `@bot INC-2026-000041 test message` in Slack → verify Query Processor receives call
- Send `/aegis-latest-incidents 5` → verify formatted list appears in Slack
- Send `@bot invalid format` → verify error message appears
- Trigger incident in client project → verify alert appears in Slack
- Reply to incident in thread → verify response stays in thread
- Query Processor returns 404 → verify user-friendly error in Slack

---

## 13. Future enhancements (out of scope for MVP)


| Feature                                             | Priority | Notes                                            |
| --------------------------------------------------- | -------- | ------------------------------------------------ |
| Additional slash commands (`/aegis status`, `/aegis help`) | Low | Only `/aegis-latest-incidents` in MVP |
| Rich Slack Block Kit formatting                     | Low      | Replace plain text with interactive blocks       |
| Request deduplication (by `X-Request-Id`)           | Low      | Prevent duplicate Query Processor calls on retry |
| Rate limiting per user                              | Low      | Prevent abuse of AI queries                      |
| Metrics export (request count, latency, error rate) | Medium   | Cloud Monitoring integration                     |
| `/ready` with dependency checks                     | Low      | More robust health checking                      |


---

## 14. Related documents

- `docs/query-processor-spec.md` — Query Processor specification (Gateway's primary dependency)
- `.llm_context/Aegis_AI_plan.pdf` — Original architecture plan (partially superseded)
- `AGENTS.md` — Current architecture (thin Gateway, Query Processor separation)
- `terraform/aegis-hub/cloudrun.tf` — Infrastructure definition
- `terraform/aegis-hub/secrets.tf` — Slack token and signing secret management

---

## 15. Open implementation decisions


| Decision                                       | Options                                                       | Recommendation                                  |
| ---------------------------------------------- | ------------------------------------------------------------- | ----------------------------------------------- |
| FastAPI dependency injection for clients       | Create Slack/Query Processor clients per request vs singleton | Singleton (reuse HTTP sessions)                 |
| Async vs sync HTTP calls                       | `httpx.AsyncClient` vs `requests`                             | Async (better concurrency for Cloud Run)        |
| Error response format to user                  | Plain text vs structured mrkdwn                               | Plain text (simpler, mrkdwn can be added later) |
| Latest incidents default limit                 | 5, 10, or 25                                                  | 10 (aligns with Query Processor default)        |
| Incident Analyzer alert endpoint path          | `/v1/internal/incidents/alert` vs `/internal/v1/alerts`        | `/v1/internal/incidents/alert`                  |
| Store alert Slack channel in code vs env var   | Hardcode vs `DEFAULT_SLACK_CHANNEL_ID`                        | Env var (required; only Gateway knows channel)  |


---

## 16. Implementation checklist

### Phase 1: Core infrastructure

- FastAPI app scaffold with `/health` endpoint
- Retrieve `SLACK_BOT_TOKEN` from Secret Manager at startup
- OIDC token generation for Query Processor authentication
- Structured JSON logging setup

### Phase 2: Slack Events API integration

- `POST /slack/events` endpoint (app mentions)
- `POST /slack/commands` endpoint (`/aegis-latest-incidents`)
- URL verification handler (`type: url_verification`)
- App mention parsing (incident ID + text only)
- Slash command limit parsing

### Phase 3: Query Processor integration

- `POST /v1/incidents/{incident_id}/query` client
- `GET /v1/incidents/latest` client
- Error response parsing and mapping
- Retry logic for 5xx responses

### Phase 4: Slack Web API integration

- `chat.postMessage` client
- Threading support (`thread_ts` passthrough)
- Error handling for Slack API failures

### Phase 5: Incident Analyzer integration

- `POST /v1/internal/incidents/alert` endpoint
- OIDC token verification (Cloud Run authentication)
- Forward alert to Slack

### Phase 6: Message formatting

- Latest incidents JSON → Slack text formatter
- Error message templates
- Emoji prefixes for different message types

### Phase 7: Testing and deployment

- Unit tests for parsing and formatting
- Integration tests with mocked dependencies
- Dockerfile
- Cloud Build trigger
- Terraform variable updates (remove unnecessary env vars)

---

## 17. Example end-to-end flows

### Flow 1: User asks incident question

```
1. User in Slack: "@Aegis AI INC-2026-000041 what was resource usage and how do we fix this?"
2. Slack → Gateway: POST /slack/events
   {
     "type": "event_callback",
     "event": {
       "type": "app_mention",
      "text": "<@U987654> INC-2026-000041 what was resource usage and how do we fix this?",
       "channel": "C123456",
       "thread_ts": "1653410000.000000"
     }
   }
3. Gateway: Parse → incident_id="INC-2026-000041", text="what was resource usage and how do we fix this?"
4. Gateway → Slack Events API: immediate HTTP 200 {"ok": true}
5. Gateway detached task → Query Processor: POST /v1/incidents/INC-2026-000041/query
   Authorization: Bearer <oidc_token>
   {"text": "what was resource usage and how do we fix this?"}
6. Query Processor → Gateway detached task: 200 OK
   {
     "incident_id": "INC-2026-000041",
     "slack_text": "CPU near incident time: *0.39% of container CPU limit*\nMemory near incident time: *55.8 MiB*\n\nAvailable resource metrics do not support CPU or memory exhaustion as the primary cause.\n\nActions:\n1. Check java-api latency\n2. Review recent rollout or config changes",
     "timestamp": "2026-05-20T21:30:00Z",
     "session_updated": true,
     "metrics_fetched": true,
     "processing_ms": 8420
   }
7. Gateway detached task → Slack: POST https://slack.com/api/chat.postMessage
   Authorization: Bearer <slack_bot_token>
   {
     "channel": "C123456",
     "thread_ts": "1653410000.000000",
     "text": "CPU near incident time: *0.39% of container CPU limit*\nMemory near incident time: *55.8 MiB*\n\nAvailable resource metrics do not support CPU or memory exhaustion as the primary cause.\n\nActions:\n1. Check java-api latency\n2. Review recent rollout or config changes"
   }
8. Slack → Gateway detached task: {"ok": true, "ts": "..."}
9. Gateway logs success
```

### Flow 2: User requests latest incidents

```
1. User in Slack: "/aegis-latest-incidents 5"
2. Slack → Gateway: POST /slack/commands (command=/aegis-latest-incidents, text=5)
3. Gateway: Immediate 200 ack; parse limit=5
4. Gateway → Query Processor: GET /v1/incidents/latest?limit=5
5. Query Processor → Gateway: 200 OK
   {
     "incidents": [
       {"incident_id": "INC-2026-000041", "service_name": "python-api", ...},
       ...
     ],
     "count": 5,
     "limit": 5
   }
6. Gateway: Format JSON → "Latest incidents (5 total):\n\n1. INC-2026-000041 | python-api | ..."
7. Gateway → Slack: POST response_url (or chat.postMessage) with formatted text
8. Done
```

### Flow 3: Incident Analyzer posts alert

```
1. Incident Analyzer: Detects new incident, stores in BigQuery + Firestore
2. Analyzer → Gateway: POST /v1/internal/incidents/alert
   Authorization: Bearer <oidc_token>
   {
     "incident_id": "INC-2026-000041",
     "formatted_message": "New incident:\n**INC-2026-000041** | python-api | DownstreamTimeoutError\nReply: @Aegis AI INC-2026-000041 <question>",
     "fallback_text": "Incident INC-2026-000041 in aegis-client-420/python-api with severity ERROR was detected, but AI analysis is currently unavailable."
   }
3. Gateway: Verify OIDC token; post to DEFAULT_SLACK_CHANNEL_ID
4. Gateway → Slack: POST chat.postMessage
5. Slack → Gateway: {"ok": true}
6. Gateway → Analyzer: 200 OK {"ok": true, "ts": "..."}
```

### Flow 4: Query Processor returns 404 (session not found)

```
1. User: "@Aegis AI INC-9999-999999 help"
2. Gateway → Query Processor: POST /v1/incidents/INC-9999-999999/query
3. Query Processor → Gateway: 404 Not Found
   {
     "error_code": "SESSION_NOT_FOUND",
     "message": "No session found for incident INC-9999-999999"
   }
4. Gateway: Map error → "Incident INC-9999-999999 not found. Please check the incident ID."
5. Gateway → Slack: POST chat.postMessage with error text
6. Done
```

---

## 18. Summary: What makes Slack Gateway "thin"

**Gateway does:**

- Parse Slack app mentions (incident ID + text) and slash command `/aegis-latest-incidents` (limit)
- Deduplicate Slack Events API retries with short-lived Firestore receipts
- Format lists for display (latest incidents JSON → readable text)
- Route Slack ingress to the correct Query Processor endpoint
- Post messages to Slack (on behalf of Query Processor and Incident Analyzer)
- Map error codes to user-friendly messages

**Gateway does NOT:**

- Store incident sessions, conversations, or incidents
- Call AI (Gemini)
- Fetch metrics (Cloud Monitoring)
- Query incidents (BigQuery)
- Analyze errors (Incident Analyzer responsibility)
- Make decisions about which metrics to fetch (Query Processor responsibility)

**In summary:** Slack Gateway is a thin translation layer between Slack's
message format and Aegis Hub's internal REST APIs. The only persisted data it
owns is operational receipt metadata used to prevent duplicate Slack replies.
