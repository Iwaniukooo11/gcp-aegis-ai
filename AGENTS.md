# Repository Instructions

## Project Context

Aegis AI is a serverless, multi-project ChatOps/SRE assistant for Google Cloud.
It was built for a university cloud computing course.

The system has two Google Cloud environments:

1. **Aegis Hub Project** - central serverless application operated by the team.
2. **Client Project** - mock monitored environment with GKE workloads that
   generate controlled, realistic incidents.

Use `.llm_context/` only for private planning notes and original course context.
Public, current documentation belongs in `docs/`.

Primary planning references:

- `.llm_context/Aegis_AI_plan.pdf` - original course plan
- `.llm_context/final-architecture-diagram.png` - final planning diagram
- `docs/plan-alignment-and-deviations.md` - current explanation of accepted
  implementation changes

## Current Architecture

```mermaid
flowchart TB
  User[Engineer in Slack] --> Slack[Slack Workspace]

  subgraph Client["Client Project"]
    GKE["GKE Standard<br/>java-api + python-api"]
    Logs[Cloud Logging]
    Metrics[Cloud Monitoring]
    Sink["Log Router sink<br/>incident_candidate=true"]
    GKE --> Logs
    GKE --> Metrics
    Logs --> Sink
  end

  subgraph Hub["Aegis Hub Project"]
    Topic[Pub/Sub<br/>aegis-incoming-logs"]
    DLQ[Dead-letter topic]
    Gateway[Cloud Run<br/>Slack Gateway]
    Analyzer[Cloud Run<br/>Incident Analyzer]
    Query[Cloud Run<br/>Query Processor]
    Firestore[(Firestore<br/>incident sessions)]
    BigQuery[(BigQuery<br/>incidents + lifecycle events + views)]
    Gemini[Vertex AI Gemini]
  end

  Sink --> Topic
  Topic --> Analyzer
  Topic -. retry failures .-> DLQ

  Analyzer --> Firestore
  Analyzer --> BigQuery
  Analyzer --> Gemini
  Analyzer --> Gateway
  Gateway --> Slack

  Slack --> Gateway
  Gateway --> Query
  Query --> Firestore
  Query --> BigQuery
  Query --> Metrics
  Query --> Gemini
  Query --> Gateway
```

Important implementation decisions:

- The old **Metrics Service** role is now **Query Processor**.
- Slack Gateway is intentionally thin: Slack ingress, Slack egress, Query
  Processor relay, and Incident Analyzer alert relay.
- Slack Gateway has no direct incident-session Firestore, BigQuery, Cloud
  Monitoring, or Vertex AI access. It uses Firestore only for short-lived Slack
  Events API idempotency receipts.
- Incident Analyzer receives Pub/Sub push messages, normalizes incidents,
  writes Firestore/BigQuery, and sends alert payloads to Slack Gateway.
- Query Processor handles app mentions and `/aegis-latest-incidents`.
- Query Processor uses Firestore session context, BigQuery views, Cloud
  Monitoring metrics, and Vertex AI Gemini.
- The professor demo uses deterministic checkout/pricing incidents through
  `/admin/failures/*`, not random automatic chaos.

## Repository Structure

```text
terraform/
  aegis-hub/          Hub project: Cloud Run, Pub/Sub, Firestore, BigQuery, IAM
  client-agent/       Client project: GKE, Artifact Registry, log sink, IAM

aegis-hub-code/
  slack-gateway/      Slack Events API, slash command, alert relay
  incident-analyzer/  Pub/Sub incident ingestion and persistence
  query-processor/    Incident Q&A, latest incidents, metrics, Gemini

client-backend/
  apps/java-api/      Spring Boot pricing dependency
  apps/python-api/    FastAPI checkout service
  k8s/                Kubernetes manifests for namespace aegis-demo
  scripts/            Build, deploy, smoke, and demo scripts

docs/                 Public current documentation and runbooks
presentation/         Course presentation deck source and rendered HTML
```

## Development Rules

- Use Python unless another language is already used by the component.
- Use `uv` for Python service dependencies.
- Use FastAPI for Python HTTP services.
- Prefer small, direct changes that match the existing service boundaries.
- Keep public documentation in `docs/` up to date with code and Terraform.
- Do not add extra slash commands, Cloud SQL, Autopilot migration, or
  destructive OOM/crash demo paths unless the project scope explicitly changes.
- Keep Slack Gateway thin. Do not give it incident data-plane permissions.
- Prefer deterministic incident handling for known demo scenarios; use Gemini
  only where open-ended explanation is useful.
- Do not commit secrets, `.tfvars`, generated local caches, or raw Slack tokens.

## Verification Pointers

- Full live runbook: `docs/live-demo-operations.md`
- Incident catalog: `docs/client-incident-management.md`
- BigQuery reporting: `docs/bigquery-analytics.md`
- Latest validation evidence: `docs/e2e-validation-2026-06-01.md`
