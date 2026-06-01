# Aegis AI

Aegis AI is a cloud computing course project that behaves like a small
cross-project SRE/ChatOps platform on Google Cloud.

The idea is simple: a central **Aegis Hub** project watches a separate
**Client** project. When the client application fails, Google Cloud Logging
exports the structured error log to Pub/Sub, the Hub turns it into an incident,
stores the audit trail, posts a Slack alert, and lets an engineer ask follow-up
questions in Slack with real incident context and Cloud Monitoring metrics.

This is a student prototype, not a production SaaS product, but the architecture
uses the same patterns a production system would need: separate trust domains,
least-privilege IAM, managed services, infrastructure as code, asynchronous
event handling, structured logs, and analytical incident storage.

## What The Demo Proves

The professor-facing demo follows a realistic checkout failure:

1. `python-api` receives a checkout request.
2. `python-api` calls `java-api` for pricing.
3. `java-api` becomes slow, unavailable, or returns a bad pricing contract.
4. `python-api` emits one structured `ERROR` log with a correlation ID.
5. The client log sink exports the log to the Hub Pub/Sub topic.
6. Incident Analyzer creates a Firestore session, writes BigQuery records, and
   sends an alert through Slack Gateway.
7. An engineer asks `@Aegis AI INC-... what happened and were CPU or memory high?`
8. Query Processor answers from stored incident context and Cloud Monitoring
   metrics around the incident time.

That flow demonstrates the whole path:

```text
GKE workload error log
-> Cloud Logging sink
-> Hub Pub/Sub
-> Incident Analyzer
-> Firestore + BigQuery + Slack alert
-> Slack follow-up
-> Query Processor
-> Cloud Monitoring + Gemini
-> Slack answer + audit event
```

## Current Architecture

```mermaid
flowchart TB
  User[Engineer in Slack] --> Slack[Slack Workspace]

  subgraph Client["Client Project: aegis-client-420"]
    GKE["GKE Standard cluster<br/>java-api + python-api"]
    Logging[Cloud Logging]
    Monitoring[Cloud Monitoring]
    Sink[Log Router sink<br/>incident_candidate=true]
    GKE --> Logging
    GKE --> Monitoring
    Logging --> Sink
  end

  subgraph Hub["Aegis Hub Project: aegis-hub-2137"]
    PubSub[Pub/Sub topic<br/>aegis-incoming-logs]
    DLQ[Dead-letter topic]
    SG[Cloud Run<br/>Slack Gateway]
    IA[Cloud Run<br/>Incident Analyzer]
    QP[Cloud Run<br/>Query Processor]
    FS[(Firestore<br/>incident sessions)]
    BQ[(BigQuery<br/>incidents + lifecycle events + views)]
    Gemini[Vertex AI Gemini]
  end

  Sink --> PubSub
  PubSub --> IA
  PubSub -. repeated failures .-> DLQ

  IA --> FS
  IA --> BQ
  IA --> Gemini
  IA --> SG
  SG --> Slack

  Slack --> SG
  SG --> QP
  QP --> FS
  QP --> BQ
  QP --> Monitoring
  QP --> Gemini
  QP --> SG
```

## Components

| Component | Role | Main cloud services |
| --- | --- | --- |
| Slack Gateway | Public Slack ingress and egress. Verifies Slack signatures, acknowledges fast, forwards work to Query Processor, posts alerts/replies, and writes short-lived Slack event receipts for idempotency. It has no incident-session, BigQuery, Monitoring, or Vertex AI access. | Cloud Run, Secret Manager, Firestore event receipts |
| Incident Analyzer | Receives Pub/Sub push messages from the client log sink, normalizes incident logs, deduplicates retries, creates Firestore sessions, writes BigQuery records, and sends alert payloads to Slack Gateway. | Cloud Run, Pub/Sub, Firestore, BigQuery, Vertex AI |
| Query Processor | Handles app-mention follow-ups and `/aegis-latest-incidents`. It loads Firestore context, reads BigQuery views, fetches Cloud Monitoring metrics, and formats Slack-ready answers. | Cloud Run, Firestore, BigQuery, Cloud Monitoring, Vertex AI |
| Client backend | Mock monitored checkout system. `python-api` is the customer-facing checkout service. `java-api` is the pricing dependency. Failure windows are manual and deterministic for a clean live demo. | GKE Standard, Cloud Logging, Cloud Monitoring, Artifact Registry |
| BigQuery analytics | Stores one final incident snapshot plus append-only lifecycle/user-query events. Views provide current incidents, demo reporting, and SLO evidence. | BigQuery |

## Engineering And Cloud Practices

- **Infrastructure as code:** hub and client infrastructure live in separate
  Terraform stacks under `terraform/aegis-hub` and `terraform/client-agent`.
- **Separate trust domains:** the Hub and Client are separate Google Cloud
  projects with explicit cross-project IAM.
- **Serverless hub:** Cloud Run services handle Hub logic; Pub/Sub buffers
  incident delivery and supports retries and a dead-letter path.
- **Least privilege:** Slack Gateway is intentionally thin. It can store
  short-lived Slack retry receipts, but only Query Processor can read incident
  sessions, Monitoring, and BigQuery for user questions.
- **Structured observability:** client services emit JSON logs with
  `incident_candidate`, `scenario`, `correlation_id`, `demo_run_id`, HTTP path,
  status, and upstream service fields.
- **Append-friendly analytics:** BigQuery stores final incident rows and
  append-only lifecycle events instead of fragile row updates.
- **Session memory:** Firestore stores per-incident conversation context for
  multi-turn Slack follow-ups.
- **Controlled demo failures:** incidents are manually triggered business
  failures, not random background noise.
- **Cost control:** the client cluster can be destroyed when not in use, and Hub
  Cloud Run min instances can be set back to zero after the demo.

## Current Scope

Implemented user-facing Slack paths:

- `/aegis-latest-incidents [limit]`
- `@Aegis AI INC-YYYY-NNNNNN <question>`

Intentionally out of scope for this version:

- extra slash commands such as `/aegis status`, `/aegis explain`, or
  `/aegis help`
- a real client SQL database
- destructive OOM/crash live-demo scenarios
- automatic random incident generation during the professor demo
- production-grade tenant management or billing

Those omissions are documented design choices, not accidental gaps. See
[Plan Alignment And Deviations](docs/plan-alignment-and-deviations.md).

## Repository Layout

```text
terraform/
  aegis-hub/          Hub project: Cloud Run, Pub/Sub, Firestore, BigQuery, IAM
  client-agent/       Client project: GKE, Artifact Registry, log sink, IAM

aegis-hub-code/
  slack-gateway/      Slack Events API, slash command, alert relay
  incident-analyzer/  Pub/Sub incident ingestion and persistence
  query-processor/    Incident Q&A, latest incidents, metrics, Gemini

client-backend/
  apps/java-api/      Pricing dependency service
  apps/python-api/    Checkout service
  k8s/                Kubernetes manifests for the demo namespace
  scripts/            Build, deploy, smoke, and incident demo scripts

docs/                 Public runbooks, specs, validation notes, and demo docs
presentation/         Course presentation deck source
```

## Deployment Summary

Create or select the Google Cloud projects first:

- Hub project: `aegis-hub-2137`
- Client project: `aegis-client-420`
- Region: `europe-central2`

Enable Service Usage manually in each project:

```bash
gcloud auth application-default login
gcloud services enable serviceusage.googleapis.com --project=aegis-hub-2137
gcloud services enable serviceusage.googleapis.com --project=aegis-client-420
```

The Terraform state bucket must already exist:

```bash
gsutil mb -p aegis-hub-2137 -l europe-central2 gs://igor-aegis-tf-state-123
gsutil versioning set on gs://igor-aegis-tf-state-123
```

Deploy Hub infrastructure:

```bash
cd terraform/aegis-hub
terraform init
terraform apply
```

Add Slack secrets manually so token values do not enter Terraform state:

```bash
printf '%s' '<xoxb-slack-bot-token>' | gcloud secrets versions add slack-bot-token \
  --data-file=- \
  --project=aegis-hub-2137

printf '%s' '<slack-signing-secret>' | gcloud secrets versions add slack-signing-secret \
  --data-file=- \
  --project=aegis-hub-2137
```

Deploy client infrastructure:

```bash
cd terraform/client-agent
terraform init
terraform apply
```

Build, push, and deploy client workloads:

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

For full start/stop, Slack, cleanup, and demo commands, use
[Live Demo Operations](docs/live-demo-operations.md).

## Documentation Map

- [Plan Alignment And Deviations](docs/plan-alignment-and-deviations.md) -
  what changed from the original course plan and why.
- [Live Demo Operations](docs/live-demo-operations.md) - turn the project on,
  run the professor demo, and turn it off.
- [Professor Demo Plan](docs/professor-demo-plan.md) - recommended presentation
  story, live incident sequence, verification screens, and fallback path.
- [Client Incident Management](docs/client-incident-management.md) - realistic
  incident catalog and frequency policy.
- [Client Workload Deployment](docs/client-workload-deployment.md) - build,
  deploy, smoke-test, and stop the GKE workloads.
- [BigQuery Analytics](docs/bigquery-analytics.md) - incident lifecycle,
  reporting views, and SLO queries.
- [End-to-End Validation](docs/e2e-validation-2026-06-01.md) - latest live
  verification evidence.
- [Project Status And PR Consolidation](docs/project-status-2026-05-31.md) -
  final state of old pull requests and hardening work.
- [Slack Gateway Spec](docs/slack-gateway-spec.md), [Incident Analyzer Spec](docs/incident-analyzer-spec.md),
  and [Query Processor Spec](docs/query-processor-spec.md) - service contracts.

## Validation Status

The latest documented validation run confirmed:

- GKE workloads were healthy.
- realistic checkout/pricing incidents reached Slack, Firestore, and BigQuery.
- `/aegis-latest-incidents` showed only realistic incident signals.
- Slack follow-up answers used Firestore context and real Cloud Monitoring
  CPU/memory facts.
- BigQuery SLO and demo reporting views populated correctly.
- Pub/Sub dead-letter queue was empty.
- Terraform plans for Hub and Client were clean after reconciliation.

See [End-to-End Validation - 2026-06-01](docs/e2e-validation-2026-06-01.md) for
the exact incidents and measurements.
