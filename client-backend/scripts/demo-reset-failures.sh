#!/usr/bin/env bash
set -euo pipefail

JAVA_API_URL="${JAVA_API_URL:-http://localhost:8080}"
PYTHON_API_URL="${PYTHON_API_URL:-http://localhost:8000}"

echo "resetting java-api demo failures"
curl -fsS -X POST "${JAVA_API_URL}/admin/failures/reset"
echo

echo "current java-api failure status"
curl -fsS "${JAVA_API_URL}/admin/failures"
echo

echo "resetting python-api demo failures"
curl -fsS -X POST "${PYTHON_API_URL}/admin/failures/reset"
echo

echo "current python-api failure status"
curl -fsS "${PYTHON_API_URL}/admin/failures"
echo
