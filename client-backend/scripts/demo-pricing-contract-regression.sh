#!/usr/bin/env bash
set -euo pipefail

JAVA_API_URL="${JAVA_API_URL:-http://localhost:8080}"
PYTHON_API_URL="${PYTHON_API_URL:-http://localhost:8000}"
FAILURE_SECONDS="${FAILURE_SECONDS:-60}"
CORRELATION_ID="${CORRELATION_ID:-demo-pricing-contract-$(date +%s)}"
DEMO_RUN_ID="${DEMO_RUN_ID:-manual-demo-$(date +%Y%m%d-%H%M%S)}"

response_file="$(mktemp)"

reset_demo_failures() {
  curl -fsS -X POST "${JAVA_API_URL}/admin/failures/reset" >/dev/null
  curl -fsS -X POST "${PYTHON_API_URL}/admin/failures/reset" >/dev/null
}

trap 'reset_demo_failures >/dev/null 2>&1 || true; rm -f "${response_file}"' EXIT

echo "resetting existing demo failures"
reset_demo_failures

echo "enabling pricing contract regression on java-api for ${FAILURE_SECONDS}s"
curl -fsS -X POST "${JAVA_API_URL}/admin/failures/pricing-contract-regression?seconds=${FAILURE_SECONDS}"
echo

echo "triggering checkout incident with X-Correlation-ID: ${CORRELATION_ID}, X-Demo-Run-ID: ${DEMO_RUN_ID}"
http_status="$(
  curl -sS \
    -o "${response_file}" \
    -w "%{http_code}" \
    -H "X-Correlation-ID: ${CORRELATION_ID}" \
    -H "X-Demo-Run-ID: ${DEMO_RUN_ID}" \
    "${PYTHON_API_URL}/api/checkout"
)"

cat "${response_file}"
echo

if [[ "${http_status}" != "502" ]]; then
  echo "expected checkout HTTP 502, got ${http_status}" >&2
  exit 1
fi

echo "ok: pricing contract regression incident generated (${CORRELATION_ID})"
