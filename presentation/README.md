# Aegis AI Presentation

15-minute cloud computing presentation: **10 min talk + 5 min live demo**.

```bash
quarto render index.qmd    # build — open index.html after this
quarto preview index.qmd   # live preview
```

Flow diagrams are pre-rendered SVGs in `diagrams/`. After editing a `.mmd` file, regenerate:

```bash
cd presentation/diagrams
for f in *.mmd; do
  npx -y @mermaid-js/mermaid-cli@11 -i "$f" -o "${f%.mmd}.svg" -b transparent
done
cd .. && quarto render index.qmd
```

Key diagrams: `security-trust.mmd` (IAM / service accounts), `delivery-pipeline.mmd` (Hub Registry → Cloud Run path), flow slides 1–3, `architecture.mmd`.

## Main deck (slides 1–11)

| # | Slide | Time | Cumulative |
| --- | --- | --- | --- |
| 1 | **Aegis AI** (hero) | 0:30 | 0:30 |
| 2 | **The Problem** | 1:00 | 1:30 |
| 3 | **Product Story** | 1:00 | 2:30 |
| 4 | **Current Architecture** | 1:30 | 4:00 |
| 5 | **Flow 1 — Incident Detection** | 1:30 | 5:30 |
| 6 | **Flow 2 — Incident Q&A** | 1:15 | 6:45 |
| 7 | **Flow 3 — Latest Incidents** | 0:45 | 7:30 |
| 8 | **Security — IAM And Service Access** | 1:00 | 8:30 |
| 9 | **Delivery Pipeline** (scripted deploy) | 1:00 | 9:30 |
| 10 | **SLI Agreement — Pipeline Evidence** | 0:30 | 10:00 |
| 11 | **Live Demo** (hero transition; leave on screen) | 0:15 | 10:15 |
| — | **Live demo** (terminal + Slack) | 5:00 | 15:15 |
| — | **Spoken close** (no slide) | 0:15 | 15:30 |

Advance to slide 11, then switch to terminal and Slack (keep the checklist visible).

## Opening line (~20 sec)

> When checkout fails in our client GKE cluster, the on-call engineer should not grep logs across two GCP projects. Aegis AI watches the client from a separate Hub project, turns filtered error logs into Slack incidents, and answers follow-up questions with real Cloud Monitoring metrics — all on serverless GCP.

## Closing line (~20 sec)

> We built a cross-project incident assistant: filtered log export, event-driven Cloud Run, least-privilege service boundaries, a scripted delivery pipeline, and a Slack workflow grounded in real metrics. The Hub runs outside the failing cluster — that is the point.

## Rehearsal checklist

- [ ] Render deck: `quarto render index.qmd`
- [ ] Run through slides 1–9 with a **10-minute timer**
- [ ] Run live demo with a **5-minute timer** (see below; slide 10 stays up)
- [ ] Practice Quarto slide jumps; slide 10 is the live demo title card
- [ ] Press `S` in preview for speaker notes on flow and delivery slides

## Presentation-day preflight (before class, not during the 5 min demo)

Full environment runbook: [docs/live-demo-operations.md](../docs/live-demo-operations.md)

**Browser tabs ready**

- Slack channel `#aegis-incidents`
- Optional: Firestore `sessions` collection in Hub project

**Terminal prep** (two terminals for port-forwards):

```bash
gcloud container clusters get-credentials mock-gke-standard \
  --region europe-central2 \
  --project aegis-client-420

kubectl -n aegis-demo get pods
kubectl -n aegis-demo wait --for=condition=available deployment/java-api --timeout=120s
kubectl -n aegis-demo wait --for=condition=available deployment/python-api --timeout=120s

./client-backend/scripts/demo-reset-failures.sh
./client-backend/scripts/smoke-gke.sh
```

Port-forwards (keep running in separate terminals):

```bash
kubectl -n aegis-demo port-forward svc/python-api 8000:8000
kubectl -n aegis-demo port-forward svc/java-api 8080:8080
```

**Demo environment variables** (export once per session):

```bash
export DEMO_RUN_ID="live-demo-$(date +%Y%m%d-%H%M%S)"
export PYTHON_API_URL="http://localhost:8000"
export JAVA_API_URL="http://localhost:8080"
```

During the alert wait after triggering the incident, **copy the `INC-...` id from Slack** so Flow 2 does not lose time.

## Live demo script (5 min)

| Time | Flow | Action |
| --- | --- | --- |
| 0:00–0:20 | — | `kubectl -n aegis-demo get pods` + `curl -fsS "${PYTHON_API_URL}/api/checkout"` |
| 0:20–1:00 | **1** | `FAILURE_SECONDS=20 CORRELATION_ID="${DEMO_RUN_ID}-checkout" DEMO_RUN_ID="${DEMO_RUN_ID}" ./client-backend/scripts/demo-checkout-latency.sh` |
| 1:00–1:30 | **1** | Slack alert: `PYTHON_DOWNSTREAM_TIMEOUT` — copy `INC-...` |
| 1:30–2:30 | **2** | `@Aegis AI INC-... what was resource usage and how do we fix this?` |
| 2:30–3:00 | **3** | `/aegis-latest-incidents 5` |
| 3:00–4:00 | optional | Firestore `sessions/{id}` peek or skip |
| 4:00–4:30 | — | `./client-backend/scripts/demo-reset-failures.sh` |
| 4:30–5:00 | — | Spoken close |

**Rules:** one scenario only (checkout pricing latency); no BigQuery console; do not trigger a second incident if Slack is slow.

## Q&A pocket answers

| Question | Answer |
| --- | --- |
| Why Pub/Sub? | Buffering, retries, DLQ; decouples async log export from processing |
| Why thin Gateway? | Least privilege; Slack token in one place; fast ack |
| Why Firestore? | Multi-turn session memory with TTL |
| Is this real CI? | Scripted repeatable pipeline; same stages as CI, run manually for course scope |
| Why Gemini? | Summarizes alerts and explains follow-ups after deterministic facts |

Speaker notes are in `index.qmd` via `::: {.notes}` blocks.
