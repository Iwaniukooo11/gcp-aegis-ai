import unittest

from app.integrations.incident_context import (
    build_incident_context,
    classify_question_intent,
    classify_question_intents,
    format_context_block,
    format_time_answer,
)


class IncidentContextTests(unittest.TestCase):
    def test_context_formats_utc_and_warsaw_incident_time(self) -> None:
        context = build_incident_context(
            {
                "incident_id": "INC-2026-569533",
                "service_name": "python-api",
                "scenario": "PYTHON_CHECKOUT_CALCULATION_BUG",
                "log_timestamp": "2026-05-31T22:27:12.338335778Z",
                "http_method": "GET",
                "path": "/api/checkout",
                "status_code": 500,
                "pod_name": "python-api-abc",
                "namespace": "aegis-demo",
                "cluster_name": "mock-gke-standard",
                "correlation_id": "demo-checkout-calculation-1",
            }
        )

        answer = format_time_answer(context)

        self.assertIn("2026-05-31 22:27:12 UTC", answer)
        self.assertIn("2026-06-01 00:27:12 CEST", answer)
        self.assertIn("PYTHON_CHECKOUT_CALCULATION_BUG", answer)
        self.assertIn("HTTP 500", answer)

    def test_context_block_includes_stable_debug_fields(self) -> None:
        context = build_incident_context(
            {
                "incident_id": "INC-2026-141656",
                "service_name": "python-api",
                "scenario": "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION",
                "created_at": "2026-05-31T22:08:50.986376+00:00",
                "path": "/api/checkout",
                "upstream_service": "java-api",
                "pod_name": "python-api-123",
            }
        )

        block = format_context_block(context)

        self.assertIn("INC-2026-141656", block)
        self.assertIn("java-api", block)
        self.assertIn("python-api-123", block)

    def test_question_intent_detects_time_and_metric_questions(self) -> None:
        self.assertEqual(classify_question_intent("what exact time did it happen?"), "time")
        self.assertEqual(classify_question_intent("show cpu and memory"), "metrics")
        self.assertEqual(classify_question_intent("which pod was this?"), "context")

    def test_question_intent_treats_absurd_polish_cause_as_off_topic(self) -> None:
        question = "Czy ten błąd spowodowały wielbłądy?"

        self.assertEqual(classify_question_intent(question), "off_topic")
        self.assertEqual(classify_question_intents(question)["is_off_topic"], True)


if __name__ == "__main__":
    unittest.main()
