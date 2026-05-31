import unittest

from app.integrations.bigquery_incidents import (
    _build_latest_incidents_query,
    build_incident_event,
)


class LatestIncidentsQueryTests(unittest.TestCase):
    def test_latest_incidents_uses_current_view_and_realistic_scope_filter(self) -> None:
        query = _build_latest_incidents_query("`project.dataset.incidents_current_v`")

        self.assertIn("FROM `project.dataset.incidents_current_v`", query)
        self.assertIn("terminal_status IN ('SUCCESS', 'PARTIAL_SUCCESS')", query)
        self.assertIn(
            "COALESCE(incident_scope, 'SERVICE_SIGNAL') IN ('CUSTOMER_IMPACT', 'DEPENDENCY_SIGNAL')",
            query,
        )
        self.assertIn(
            "severity IN ('ERROR', 'CRITICAL', 'ALERT', 'EMERGENCY')",
            query,
        )
        self.assertNotIn("service_name = 'python-api'", query)
        self.assertNotIn("STARTS_WITH(short_message, 'Checkout failed')", query)
        self.assertNotIn("'java-api', 'python-api', 'python-worker'", query)

    def test_query_event_preserves_incident_context(self) -> None:
        event = build_incident_event(
            incident_id="INC-2026-123456",
            event_type="USER_QUERY_ANSWERED",
            session={
                "client_project_id": "aegis-client-420",
                "service_name": "python-api",
                "scenario": "PYTHON_DOWNSTREAM_TIMEOUT",
                "incident_scope": "CUSTOMER_IMPACT",
                "severity": "ERROR",
                "error_type": "DownstreamTimeoutError",
                "correlation_id": "checkout-001",
                "demo_run_id": "demo-final-001",
            },
            details={"metrics_fetched": True},
        )

        self.assertEqual(event["incident_id"], "INC-2026-123456")
        self.assertEqual(event["event_type"], "USER_QUERY_ANSWERED")
        self.assertEqual(event["service_name"], "python-api")
        self.assertEqual(event["scenario"], "PYTHON_DOWNSTREAM_TIMEOUT")
        self.assertEqual(event["incident_scope"], "CUSTOMER_IMPACT")
        self.assertEqual(event["correlation_id"], "checkout-001")
        self.assertEqual(event["demo_run_id"], "demo-final-001")
        self.assertIn('"metrics_fetched": true', event["details_json"])


if __name__ == "__main__":
    unittest.main()
