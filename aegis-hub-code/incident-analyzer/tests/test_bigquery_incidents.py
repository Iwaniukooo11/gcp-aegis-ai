import unittest

from app.integrations.bigquery_incidents import (
    build_incident_event,
    build_incident_row,
    classify_incident_scope,
)


class BigQueryIncidentModelTests(unittest.TestCase):
    def test_scope_classification_marks_checkout_as_customer_impact(self) -> None:
        self.assertEqual(
            classify_incident_scope("python-api", "/api/checkout", "java-api"),
            "CUSTOMER_IMPACT",
        )

    def test_scope_classification_marks_java_signal_as_dependency(self) -> None:
        self.assertEqual(
            classify_incident_scope("java-api", "/api/pricing", ""),
            "DEPENDENCY_SIGNAL",
        )

    def test_build_incident_row_keeps_business_fields(self) -> None:
        row = build_incident_row(
            incident_id="INC-2026-123456",
            idempotency_key="idem-1",
            event_id="event-1",
            source_log_insert_id="insert-1",
            client_project_id="aegis-client-420",
            correlation_id="checkout-001",
            demo_run_id="demo-final-001",
            resource_type="k8s_container",
            cluster_name="client-cluster",
            namespace="default",
            service_name="python-api",
            pod_name="python-api-123",
            severity="ERROR",
            scenario="PYTHON_DOWNSTREAM_TIMEOUT",
            incident_scope="CUSTOMER_IMPACT",
            error_type="DownstreamTimeoutError",
            short_message="Checkout failed because java-api pricing request exceeded configured timeout",
            stack_trace_preview="Checkout failed because java-api pricing request exceeded configured timeout",
            http_method="GET",
            path="/api/checkout",
            status_code=504,
            upstream_service="java-api",
            labels_json="{}",
            ai_summary="Checkout could not fetch pricing.",
            ai_recommendation="Check java-api pricing latency.",
            terminal_status="SUCCESS",
            slack_channel="C123",
            slack_message_ts="1710000000.000100",
            first_alert_sent_at="2026-05-31T10:00:01+00:00",
            hub_received_at="2026-05-31T10:00:00+00:00",
            log_timestamp="2026-05-31T09:59:59Z",
        )

        self.assertEqual(row["correlation_id"], "checkout-001")
        self.assertEqual(row["demo_run_id"], "demo-final-001")
        self.assertEqual(row["scenario"], "PYTHON_DOWNSTREAM_TIMEOUT")
        self.assertEqual(row["incident_scope"], "CUSTOMER_IMPACT")
        self.assertEqual(row["http_method"], "GET")
        self.assertEqual(row["path"], "/api/checkout")
        self.assertEqual(row["status_code"], 504)
        self.assertEqual(row["upstream_service"], "java-api")
        self.assertEqual(row["created_at"], "2026-05-31T09:59:59+00:00")

    def test_build_incident_event_keeps_lifecycle_fields(self) -> None:
        event = build_incident_event(
            incident_id="INC-2026-123456",
            event_type="SLACK_ALERT_SENT",
            idempotency_key="idem-1",
            client_project_id="aegis-client-420",
            service_name="python-api",
            scenario="PYTHON_DOWNSTREAM_TIMEOUT",
            incident_scope="CUSTOMER_IMPACT",
            severity="ERROR",
            error_type="DownstreamTimeoutError",
            correlation_id="checkout-001",
            demo_run_id="demo-final-001",
            details={"slack_channel": "C123"},
            event_timestamp="2026-05-31T10:00:01+00:00",
        )

        self.assertEqual(event["incident_id"], "INC-2026-123456")
        self.assertEqual(event["event_type"], "SLACK_ALERT_SENT")
        self.assertEqual(event["incident_scope"], "CUSTOMER_IMPACT")
        self.assertEqual(event["correlation_id"], "checkout-001")
        self.assertEqual(event["demo_run_id"], "demo-final-001")
        self.assertIn('"slack_channel": "C123"', event["details_json"])


if __name__ == "__main__":
    unittest.main()
