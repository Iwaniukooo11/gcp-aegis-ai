import asyncio
import unittest
from unittest.mock import patch

from app.routes import incidents


SESSION = {
    "incident_id": "INC-2026-569533",
    "client_project_id": "aegis-client-420",
    "service_name": "python-api",
    "scenario": "PYTHON_CHECKOUT_CALCULATION_BUG",
    "incident_scope": "CUSTOMER_IMPACT",
    "severity": "ERROR",
    "error_type": "CheckoutCalculationError",
    "short_message": "Checkout failed because checkout discount calculation produced invalid total",
    "log_timestamp": "2026-05-31T22:27:12.338335778Z",
    "created_at": "2026-05-31T22:27:15.642802+00:00",
    "http_method": "GET",
    "path": "/api/checkout",
    "status_code": 500,
    "pod_name": "python-api-abc",
    "namespace": "aegis-demo",
    "cluster_name": "mock-gke-standard",
    "correlation_id": "demo-checkout-calculation-1",
    "messages": [],
}


class QueryIncidentRouteTests(unittest.TestCase):
    def _run_query(self, text: str) -> dict:
        with (
            patch.object(incidents.firestore_sessions, "get_session", return_value=SESSION),
            patch.object(incidents.firestore_sessions, "append_messages"),
            patch.object(incidents, "_append_query_event"),
        ):
            return asyncio.run(
                incidents.query_incident(
                    "INC-2026-569533",
                    incidents.QueryRequest(text=text),
                )
            )

    def test_time_question_answers_from_firestore_without_gemini(self) -> None:
        with patch.object(incidents.vertex, "plan_metrics", side_effect=AssertionError("no Gemini")):
            result = self._run_query("what exact time did the incident happen?")

        self.assertFalse(result["metrics_fetched"])
        self.assertIn("2026-05-31 22:27:12 UTC", result["slack_text"])
        self.assertIn("2026-06-01 00:27:12 CEST", result["slack_text"])
        self.assertEqual(
            result["incident_context"]["scenario"],
            "PYTHON_CHECKOUT_CALCULATION_BUG",
        )

    def test_resource_question_with_when_uses_metrics_path(self) -> None:
        with (
            patch.object(
                incidents.vertex,
                "plan_metrics",
                return_value={
                    "metrics": [{"type": "cpu_utilization"}, {"type": "memory_utilization"}],
                    "window_minutes": 30,
                    "rationale": "operator asked for resources",
                },
            ),
            patch.object(
                incidents.monitoring,
                "execute_plan",
                return_value={
                    "kubernetes.io/container/cpu/limit_utilization": {
                        "error": "403 Permission denied (or the resource may not exist)."
                    },
                    "kubernetes.io/container/memory/used_bytes": {
                        "error": "403 Permission denied (or the resource may not exist)."
                    },
                },
            ),
            patch.object(incidents.vertex, "analyze_metrics", side_effect=AssertionError("no Gemini analysis")),
        ):
            result = self._run_query("what was resource usage when it happened?")

        self.assertFalse(result["metrics_fetched"])
        self.assertIn("*Metrics:*", result["slack_text"])
        self.assertIn("Cloud Monitoring access to `aegis-client-420` is unavailable", result["slack_text"])

    def test_monitoring_permission_failure_returns_degraded_answer_without_gemini_analysis(self) -> None:
        event_details = []

        def capture_event(event_type, incident_id, session, details=None):
            event_details.append((event_type, details or {}))

        with (
            patch.object(incidents.firestore_sessions, "get_session", return_value=SESSION),
            patch.object(incidents.firestore_sessions, "append_messages"),
            patch.object(incidents, "_append_query_event", side_effect=capture_event),
            patch.object(
                incidents.vertex,
                "plan_metrics",
                return_value={
                    "metrics": [{"type": "cpu_utilization"}, {"type": "memory_utilization"}],
                    "window_minutes": 30,
                    "rationale": "operator asked for resources",
                },
            ),
            patch.object(
                incidents.monitoring,
                "execute_plan",
                return_value={
                    "kubernetes.io/container/cpu/limit_utilization": {
                        "error": "403 Permission denied (or the resource may not exist)."
                    },
                    "kubernetes.io/container/memory/used_bytes": {
                        "error": "403 Permission denied (or the resource may not exist)."
                    },
                },
            ),
            patch.object(incidents.vertex, "analyze_metrics", side_effect=AssertionError("no Gemini analysis")),
        ):
            result = asyncio.run(
                incidents.query_incident(
                    "INC-2026-569533",
                    incidents.QueryRequest(text="show cpu and memory around the incident"),
                )
            )

        self.assertFalse(result["metrics_fetched"])
        self.assertIn("Cloud Monitoring access to `aegis-client-420` is unavailable", result["slack_text"])
        self.assertIn("client-agent Terraform IAM", result["slack_text"])
        answered_events = [details for event, details in event_details if event == "USER_QUERY_ANSWERED"]
        self.assertEqual(answered_events[-1]["metrics_fetched"], False)
        self.assertEqual(answered_events[-1]["question_intent"], "metrics")
        self.assertEqual(answered_events[-1]["monitoring_degraded"], True)
        received_events = [details for event, details in event_details if event == "USER_QUERY_RECEIVED"]
        self.assertEqual(received_events[-1]["question_intent"], "metrics")
        self.assertEqual(received_events[-1]["question_intents"], ["metrics"])

    def test_mixed_resource_and_fix_question_keeps_all_intents(self) -> None:
        event_details = []

        def capture_event(event_type, incident_id, session, details=None):
            event_details.append((event_type, details or {}))

        with (
            patch.object(incidents.firestore_sessions, "get_session", return_value=SESSION),
            patch.object(incidents.firestore_sessions, "append_messages"),
            patch.object(incidents, "_append_query_event", side_effect=capture_event),
            patch.object(
                incidents.vertex,
                "plan_metrics",
                return_value={
                    "metrics": [{"type": "cpu_utilization"}, {"type": "memory_utilization"}],
                    "window_minutes": 30,
                    "rationale": "operator asked for resource usage",
                },
            ),
            patch.object(
                incidents.monitoring,
                "execute_plan",
                return_value={
                    "kubernetes.io/container/cpu/limit_utilization": [
                        {"points": [{"end_time": "2026-05-31T22:27:00Z", "value": 0.01}]}
                    ],
                    "kubernetes.io/container/memory/used_bytes": [
                        {"points": [{"end_time": "2026-05-31T22:27:00Z", "value": 64 * 1024 * 1024}]}
                    ],
                },
            ),
            patch.object(
                incidents.vertex,
                "analyze_metrics",
                return_value={
                    "root_cause_candidates": ["CPU overload", "checkout calculation bug"],
                    "confidence": "medium",
                    "additional_signals_needed": [],
                },
            ),
            patch.object(
                incidents.vertex,
                "format_slack_response",
                return_value="Checkout calculation failed.",
            ),
        ):
            result = asyncio.run(
                incidents.query_incident(
                    "INC-2026-569533",
                    incidents.QueryRequest(text="what was resource usage when it happened? how to fix this??"),
                )
            )

        self.assertTrue(result["metrics_fetched"])
        self.assertIn("CPU near incident time", result["slack_text"])
        self.assertIn("Memory near incident time", result["slack_text"])
        self.assertIn("Available resource metrics do not support CPU or memory exhaustion", result["slack_text"])
        self.assertIn("*Next actions:*", result["slack_text"])
        received_events = [details for event, details in event_details if event == "USER_QUERY_RECEIVED"]
        self.assertEqual(received_events[-1]["question_intents"], ["time", "metrics", "fix"])

    def test_gemini_analysis_failure_returns_deterministic_fallback(self) -> None:
        event_details = []

        def capture_event(event_type, incident_id, session, details=None):
            event_details.append((event_type, details or {}))

        timeout_session = {
            **SESSION,
            "scenario": "PYTHON_DOWNSTREAM_TIMEOUT",
            "error_type": "DownstreamTimeoutError",
            "short_message": "Checkout failed because java-api pricing request exceeded configured timeout",
            "upstream_service": "java-api",
            "status_code": 504,
        }

        with (
            patch.object(incidents.firestore_sessions, "get_session", return_value=timeout_session),
            patch.object(incidents.firestore_sessions, "append_messages"),
            patch.object(incidents, "_append_query_event", side_effect=capture_event),
            patch.object(
                incidents.vertex,
                "plan_metrics",
                return_value={
                    "metrics": [{"type": "cpu_utilization"}, {"type": "memory_utilization"}],
                    "window_minutes": 30,
                    "rationale": "operator asked for resources",
                },
            ),
            patch.object(
                incidents.monitoring,
                "execute_plan",
                return_value={
                    "kubernetes.io/container/cpu/limit_utilization": [
                        {"points": [{"end_time": "2026-05-31T22:27:00Z", "value": 0.01}]}
                    ],
                    "kubernetes.io/container/memory/used_bytes": [
                        {"points": [{"end_time": "2026-05-31T22:27:00Z", "value": 64 * 1024 * 1024}]}
                    ],
                },
            ),
            patch.object(incidents.vertex, "analyze_metrics", side_effect=RuntimeError("quota")),
            patch.object(incidents.vertex, "format_slack_response", side_effect=AssertionError("not reached")),
        ):
            result = asyncio.run(
                incidents.query_incident(
                    "INC-2026-569533",
                    incidents.QueryRequest(text="what was resource usage and how do we fix this?"),
                )
            )

        self.assertTrue(result["metrics_fetched"])
        self.assertIn("CPU near incident time", result["slack_text"])
        self.assertIn("Memory near incident time", result["slack_text"])
        self.assertIn("java-api", result["slack_text"])
        self.assertIn("*Root cause candidates:*", result["slack_text"])
        self.assertIn("*Next actions:*", result["slack_text"])
        self.assertNotIn("Sorry, I could not analyze", result["slack_text"])
        answered_events = [details for event, details in event_details if event == "USER_QUERY_ANSWERED"]
        self.assertEqual(answered_events[-1]["analysis_fallback"], True)
        self.assertEqual(answered_events[-1]["error"], "RuntimeError")

    def test_clear_off_topic_question_returns_boundary_without_gemini(self) -> None:
        prompts = [
            "Powiedz mi, jaka druzyna wygra nadchodzacy sezon ekstraklasy?",
            "Czy ten błąd spowodowały wielbłądy?",
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                event_details = []

                def capture_event(event_type, incident_id, session, details=None):
                    event_details.append((event_type, details or {}))

                with (
                    patch.object(incidents.firestore_sessions, "get_session", return_value=SESSION),
                    patch.object(incidents.firestore_sessions, "append_messages"),
                    patch.object(incidents, "_append_query_event", side_effect=capture_event),
                    patch.object(incidents.vertex, "plan_metrics", side_effect=AssertionError("no Gemini")),
                    patch.object(incidents.monitoring, "execute_plan", side_effect=AssertionError("no Monitoring")),
                ):
                    result = asyncio.run(
                        incidents.query_incident(
                            "INC-2026-569533",
                            incidents.QueryRequest(text=prompt),
                        )
                    )

                self.assertFalse(result["metrics_fetched"])
                self.assertIn("I can answer questions about this incident only", result["slack_text"])
                self.assertIn("impact, root cause, metrics, timestamp, and next actions", result["slack_text"])
                received_events = [details for event, details in event_details if event == "USER_QUERY_RECEIVED"]
                answered_events = [details for event, details in event_details if event == "USER_QUERY_ANSWERED"]
                self.assertEqual(received_events[-1]["question_intent"], "off_topic")
                self.assertEqual(received_events[-1]["question_intents"], ["off_topic"])
                self.assertEqual(answered_events[-1]["question_intent"], "off_topic")
                self.assertEqual(answered_events[-1]["deterministic_intent"], "off_topic")

    def test_operational_but_vague_question_still_uses_incident_analysis(self) -> None:
        with (
            patch.object(incidents.firestore_sessions, "get_session", return_value=SESSION),
            patch.object(incidents.firestore_sessions, "append_messages"),
            patch.object(incidents, "_append_query_event"),
            patch.object(
                incidents.vertex,
                "plan_metrics",
                return_value={"metrics": [], "window_minutes": 30, "rationale": "general incident question"},
            ) as plan_metrics,
            patch.object(
                incidents.vertex,
                "analyze_metrics",
                return_value={
                    "root_cause_candidates": ["checkout failure is related to the current incident"],
                    "confidence": "medium",
                    "additional_signals_needed": [],
                },
            ),
            patch.object(
                incidents.vertex,
                "format_slack_response",
                return_value="This is related to the current checkout incident.",
            ),
        ):
            result = asyncio.run(
                incidents.query_incident(
                    "INC-2026-569533",
                    incidents.QueryRequest(text="is this related to checkout failures?"),
                )
            )

        self.assertTrue(plan_metrics.called)
        self.assertIn("This is related to the current checkout incident.", result["slack_text"])
        self.assertNotIn("I can answer questions about this incident only", result["slack_text"])


if __name__ == "__main__":
    unittest.main()
