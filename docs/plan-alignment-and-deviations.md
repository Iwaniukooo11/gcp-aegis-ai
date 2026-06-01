# Plan Alignment And Deviations

This document explains how the implemented project maps to the original course
plan in `.llm_context/Aegis_AI_plan.pdf` and the final architecture diagram in
`.llm_context/final-architecture-diagram.png`.

The short version: the project still implements the planned Aegis AI system.
The main changes are implementation-level adjustments made to keep the demo
reliable, cheap, and easier to reason about.

## Current System

```mermaid
flowchart TB
  User[Engineer in Slack] --> Slack[Slack Workspace]

  subgraph Client["Client Project"]
    GKE["GKE Standard<br/>java-api + python-api"]
    Logs[Cloud Logging]
    Metrics[Cloud Monitoring]
    Sink["Log Router sink<br/>structured incident logs only"]
    GKE --> Logs
    GKE --> Metrics
    Logs --> Sink
  end

  subgraph Hub["Aegis Hub Project"]
    Topic[Pub/Sub<br/>aegis-incoming-logs]
    DLQ[Dead-letter topic]
    Gateway[Cloud Run<br/>Slack Gateway]
    Analyzer[Cloud Run<br/>Incident Analyzer]
    Query[Cloud Run<br/>Query Processor]
    Firestore[(Firestore<br/>incident sessions)]
    BigQuery[(BigQuery<br/>snapshot + lifecycle events + views)]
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

## Requirements We Still Meet

| Plan objective | Current implementation |
| --- | --- |
| Separate Hub and Client projects | Hub project `aegis-hub-2137`, Client project `aegis-client-420` |
| Mostly serverless/PaaS Hub | Cloud Run, Pub/Sub, Firestore, BigQuery, Secret Manager, Vertex AI |
| GKE-based monitored client | `mock-gke-standard` runs `java-api` and `python-api` |
| Cross-project observability | Client Cloud Logging sink publishes to Hub Pub/Sub; Query Processor reads client Cloud Monitoring |
| Slack-based SRE workflow | Slack alerts, `/aegis-latest-incidents`, and app-mention incident follow-ups |
| Conversation memory | Firestore `sessions/{incident_id}` stores incident context and user/model turns |
| Incident history and SLO reporting | BigQuery snapshot table, lifecycle events table, current view, demo report view, SLO report view |
| Infrastructure as code | Terraform stacks under `terraform/aegis-hub` and `terraform/client-agent` |
| Reliability mechanisms | Pub/Sub retries, dead-letter topic, idempotency receipts, service separation, Cloud Run min instances for demo |

## Accepted Deviations

| Original plan or diagram | Current version | Why this is acceptable |
| --- | --- | --- |
| Service called `Metrics Service` | Service is called `Query Processor` | Same responsibility, clearer name. It handles incident questions, latest incidents, Monitoring reads, and Gemini-backed explanations. |
| Slack Gateway directly manages Firestore/Gemini in the old PDF | Slack Gateway is a thin relay; Query Processor owns Firestore sessions, BigQuery, Monitoring, and Gemini for user questions. Gateway writes only short-lived Slack event receipts for idempotency. | Better least-privilege design. Slack Gateway only verifies Slack requests, acknowledges quickly, prevents duplicate Slack retry handling, and posts messages. |
| Incident Analyzer may post directly to Slack | Incident Analyzer sends alert payloads to Slack Gateway | Centralizes Slack token usage and formatting in one service. |
| `/aegis status`, `/aegis explain`, `/aegis help` listed as planned or optional commands | MVP supports `/aegis-latest-incidents` and app mentions with `INC-...` | Keeps the user interface small and fully tested. App mentions cover incident explanation and follow-up use cases. |
| Metrics Service may query Cloud Logging for recent errors | Query Processor mainly uses Firestore incident context and Cloud Monitoring metrics | The error log has already been normalized into Firestore and BigQuery by Incident Analyzer. Direct Cloud Logging reads are not needed for the validated demo path. |
| GKE Autopilot mentioned in early planning | Current client uses one-node GKE Standard with an `e2-medium` spot node | More predictable and cheaper for the course demo. It still demonstrates Kubernetes, Cloud Logging, Cloud Monitoring, and workload metrics. |
| Client diagram showed generic SQL storage | Mock client has no real SQL database | Database behavior is not central to the project. Adding Cloud SQL would increase cost and setup risk without improving the Aegis incident pipeline. |
| Generic `/chaos/*` incidents | Professor demo uses checkout/pricing business failures through `/admin/failures/*` | More realistic and easier to explain. Old chaos endpoints remain only as compatibility/smoke-test paths. |
| One BigQuery incident table | BigQuery has snapshot table, append-only lifecycle table, and reporting views | More robust. BigQuery streaming rows cannot be safely updated immediately, so append-only lifecycle events are the right model. |

## Why We Are Not Adding More Before Submission

The current system already proves the important cloud computing concepts:

- cross-project IAM and observability
- event-driven ingestion with Pub/Sub
- serverless processing with Cloud Run
- analytical storage with BigQuery
- short-lived operational state with Firestore
- Slack ChatOps UX
- AI-assisted incident explanation grounded in deterministic context and metrics
- Terraform-managed infrastructure
- cost-aware start/stop runbooks

Adding Autopilot migration, Cloud SQL, extra slash commands, OOM/crash demos, or
random automatic failures now would increase demo risk more than it would
increase project value.

## How To Present The Adjustments

Use this wording during the presentation:

```text
Our M1 plan described the target architecture. During implementation we kept
the same product goal, but tightened a few service boundaries. The largest
change is that the old Metrics Service became Query Processor and Slack Gateway
became a thin Slack-only relay, with only short-lived event receipts for retry
deduplication. We also chose GKE Standard instead of Autopilot because it was
cheaper and more predictable for a one-node university demo.
The incident pipeline, storage design, Slack workflow, SLO evidence, and
cross-project monitoring goals are still implemented.
```

That is a defensible engineering story: the implementation did not drift
randomly from the plan; it improved the plan where the first version was too
broad for a reliable course demo.
