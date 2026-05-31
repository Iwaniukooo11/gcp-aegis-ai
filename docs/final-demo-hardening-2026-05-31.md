# Final Demo Hardening - 2026-05-31

This note records the final reliability and data-cleanup work for the professor
demo.

## Cloud Run Warm Mode

Hub Cloud Run services support a shared Terraform variable:

```text
cloud_run_min_instances
```

For the demo, set it to `1` so Slack commands, Slack mentions, Incident
Analyzer, and Query Processor avoid cold-start delays:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=1"
```

After the demo, set it back to `0`:

```bash
cd terraform/aegis-hub
terraform apply -var="cloud_run_min_instances=0"
```

## Incident Data Cleanup

Before cleanup, the production BigQuery incidents table was copied to:

```text
aegis-hub-2137.aegis_incidents.incidents_backup_pre_demo_20260531_205128
```

The active table was then cleaned to keep only realistic, customer-facing
checkout dependency failures:

```sql
terminal_status = 'SUCCESS'
service_name = 'python-api'
error_type IN ('DownstreamTimeoutError', 'DownstreamBadResponseError')
STARTS_WITH(short_message, 'Checkout failed')
```

This removes old startup false positives, direct `/chaos/*` smoke tests, and
other historical rehearsal noise from the professor-facing dataset.

Cleanup result:

```text
backup rows: 821
deleted rows from active table: 819
remaining checkout demo rows after live verification: 4
```

Fresh rows may briefly be undeletable when BigQuery still has them in the
streaming buffer. The Query Processor applies the same checkout-only filter, so
`/aegis-latest-incidents` stays clean even while a new upstream debug row is
waiting to leave the streaming buffer.

## Demo-Visible Incidents

The intended visible incidents are:

```text
Checkout pricing latency      -> DownstreamTimeoutError     -> HTTP 504
Pricing unavailable checkout  -> DownstreamBadResponseError -> HTTP 502
```

Verified demo incidents:

```text
INC-2026-314396 -> DownstreamTimeoutError
INC-2026-012931 -> DownstreamBadResponseError
INC-2026-053923 -> DownstreamTimeoutError
INC-2026-567060 -> DownstreamTimeoutError
```

Direct `java-api` rows from the optional pricing-unavailable scenario are valid
internal evidence, but they are hidden from the latest-incidents Slack command
because the presentation should focus on customer checkout impact.

## Slack Cleanup

The current Slack bot installation was cleaned of old noisy messages:

```text
delete candidates found: 70
deleted by current bot token: 58
left because Slack returned cant_delete_message: 12
```

The undeletable messages belong to old bot installations, not the current
Aegis AI app. Current Aegis messages now show the checkout incidents and the
fresh `/aegis-latest-incidents` result. Do not scroll back into old archived
history during the professor demo.

Verified Slack command output:

```text
/aegis-latest-incidents 5
-> 4 recent checkout incidents
-> no /chaos incidents
-> no INFO/startup false positives
-> no direct java-api row
```

Verified Slack incident thread:

```text
INC-2026-314396
CPU near incident time: 0.52% of container CPU limit
Memory near incident time: 54.7 MiB
Root cause candidates point to java-api pricing latency/timeout.
```

## Verification Checklist

Use this before the professor demo:

```bash
bq query --project_id=aegis-hub-2137 --use_legacy_sql=false '
SELECT incident_id, service_name, error_type, short_message, slack_message_ts, created_at
FROM `aegis-hub-2137.aegis_incidents.incidents`
WHERE
  terminal_status = "SUCCESS"
  AND service_name = "python-api"
  AND error_type IN ("DownstreamTimeoutError", "DownstreamBadResponseError")
  AND STARTS_WITH(short_message, "Checkout failed")
ORDER BY created_at DESC
LIMIT 10'
```

Then in Slack:

```text
/aegis-latest-incidents 5
@Aegis AI INC-YYYY-NNNNNN what happened and were CPU or memory high?
```

Expected behavior:

- Slack latest list contains only checkout dependency incidents
- incident alert text names `python-api`, `/api/checkout`, and `java-api`
- follow-up answer uses Firestore incident context
- CPU and memory facts come from Cloud Monitoring
- normal CPU/RAM is reported as evidence against resource exhaustion, not as a
  root cause
