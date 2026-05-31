#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-aegis-hub-2137}"
DATASET="${DATASET:-aegis_incidents}"
INCIDENTS_TABLE="${INCIDENTS_TABLE:-incidents}"
EVENTS_TABLE="${EVENTS_TABLE:-incident_events}"
KEEP_DEMO_RUN_ID="${KEEP_DEMO_RUN_ID:-}"

incidents_ref="${PROJECT_ID}:${DATASET}.${INCIDENTS_TABLE}"
events_ref="${PROJECT_ID}:${DATASET}.${EVENTS_TABLE}"
sql_incidents="\`${PROJECT_ID}.${DATASET}.${INCIDENTS_TABLE}\`"
sql_events="\`${PROJECT_ID}.${DATASET}.${EVENTS_TABLE}\`"
demo_run_filter="TRUE"

if [[ "${KEEP_DEMO_RUN_ID}" == *"'"* ]]; then
  echo "KEEP_DEMO_RUN_ID cannot contain a single quote." >&2
  exit 2
fi

if [[ -n "${KEEP_DEMO_RUN_ID}" ]]; then
  demo_run_filter="demo_run_id = '${KEEP_DEMO_RUN_ID}'"
fi

has_streaming_buffer() {
  local table_ref="$1"
  bq show --project_id="${PROJECT_ID}" --format=prettyjson "${table_ref}" \
  | python3 -c 'import json,sys; sys.exit(0 if "streamingBuffer" in json.load(sys.stdin) else 1)'
}

if has_streaming_buffer "${incidents_ref}"; then
  cat >&2 <<EOF
BigQuery table ${sql_incidents} still has a streaming buffer.
UPDATE/DELETE/MERGE cannot safely touch recently streamed rows yet.
Wait until bq show no longer reports streamingBuffer, then rerun this script.
EOF
  exit 2
fi

if bq show --project_id="${PROJECT_ID}" "${events_ref}" >/dev/null 2>&1; then
  if has_streaming_buffer "${events_ref}"; then
    cat >&2 <<EOF
BigQuery table ${sql_events} still has a streaming buffer.
UPDATE/DELETE/MERGE cannot safely touch recently streamed rows yet.
Wait until bq show no longer reports streamingBuffer, then rerun this script.
EOF
    exit 2
  fi

  bq query --project_id="${PROJECT_ID}" --use_legacy_sql=false "
DELETE FROM ${sql_events}
WHERE incident_id IN (
  SELECT incident_id
  FROM ${sql_incidents}
  WHERE NOT (
    terminal_status IN ('SUCCESS', 'PARTIAL_SUCCESS')
    AND TRIM(COALESCE(demo_run_id, '')) != ''
    AND ${demo_run_filter}
    AND COALESCE(incident_scope, '') IN ('CUSTOMER_IMPACT', 'DEPENDENCY_SIGNAL')
    AND COALESCE(scenario, '') IN (
      'PYTHON_DOWNSTREAM_TIMEOUT',
      'PYTHON_DOWNSTREAM_5XX',
      'PYTHON_DOWNSTREAM_CONTRACT_REGRESSION',
      'PYTHON_CHECKOUT_CALCULATION_BUG',
      'JAVA_PRICING_5XX'
    )
  )
)"
fi

bq query --project_id="${PROJECT_ID}" --use_legacy_sql=false "
DELETE FROM ${sql_incidents}
WHERE NOT (
  terminal_status IN ('SUCCESS', 'PARTIAL_SUCCESS')
  AND TRIM(COALESCE(demo_run_id, '')) != ''
  AND ${demo_run_filter}
  AND COALESCE(incident_scope, '') IN ('CUSTOMER_IMPACT', 'DEPENDENCY_SIGNAL')
  AND COALESCE(scenario, '') IN (
    'PYTHON_DOWNSTREAM_TIMEOUT',
    'PYTHON_DOWNSTREAM_5XX',
    'PYTHON_DOWNSTREAM_CONTRACT_REGRESSION',
    'PYTHON_CHECKOUT_CALCULATION_BUG',
    'JAVA_PRICING_5XX'
  )
)"
