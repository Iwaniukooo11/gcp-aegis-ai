# Aegis AI Presentation

Render the reveal.js deck from this directory:

```bash
quarto render index.qmd
```

Preview while editing:

```bash
quarto preview index.qmd
```

## Slide Outline

1. **Aegis AI** - title, project promise, and core GCP services.
2. **What We Will Prove** - talk arc for problem, architecture, reliability, and demo.
3. **The Problem** - why cross-project incident context matters.
4. **Product Story** - client checkout failure becomes an actionable Slack investigation.
5. **Current Architecture** - Aegis Hub Project, Client Project, and trust boundary.
6. **Incident Scenarios** - deterministic checkout/pricing incidents used in the live demo.
7. **Incident Pipeline** - Cloud Logging sink, Pub/Sub, analyzer, storage, and Slack.
8. **Hub Service Boundaries** - Slack Gateway, Incident Analyzer, and Query Processor.
9. **Slack Operator Experience** - latest incidents and incident-specific follow-up.
10. **Guarded AI Behavior** - incident-scoped answers, off-topic handling, and metric facts.
11. **Storage And Reporting** - Firestore sessions, BigQuery snapshots, lifecycle events, and views.
12. **Reliability And SLO Evidence** - measured SLI/SLO results from the validated demo run.
13. **Security And Least Privilege** - isolated projects, narrow service accounts, and secrets.
14. **Cost And Operations** - runbook-controlled startup/shutdown and warm Cloud Run for demo.
15. **Plan Alignment** - accepted implementation changes from the original course plan.
16. **Live Demo Flow** - the exact sequence to run during the end-to-end demo.
17. **Implementation Workstreams** - how responsibilities split across the project.
18. **Closing** - final takeaway and project value.

Speaker notes are embedded in `index.qmd` using Quarto reveal.js note blocks.
