import unittest

from app.integrations.vertex import classify_incident, format_slack_alert, normalize_log


class CheckoutDependencyClassificationTests(unittest.TestCase):
    def test_structured_incident_normalization_uses_payload_without_gemini(self) -> None:
        result = normalize_log(
            {
                "severity": "ERROR",
                "jsonPayload": {
                    "incident_candidate": True,
                    "service_name": "python-api",
                    "error_type": "CheckoutCalculationError",
                    "message": "Checkout failed because checkout discount calculation produced invalid total",
                    "stack_trace_preview": "CheckoutCalculationError: invalid total",
                },
            }
        )

        self.assertEqual(result["service_name"], "python-api")
        self.assertEqual(result["error_type"], "CheckoutCalculationError")
        self.assertEqual(result["severity"], "ERROR")
        self.assertIn("discount calculation", result["short_message"])

    def test_checkout_timeout_uses_business_dependency_summary(self) -> None:
        result = classify_incident(
            {"error_type": "DownstreamTimeoutError"},
            {
                "jsonPayload": {
                    "path": "/api/checkout",
                    "upstream_service": "java-api",
                    "error_type": "DownstreamTimeoutError",
                    "message": "Checkout failed because java-api pricing request exceeded configured timeout",
                }
            },
        )

        self.assertIn("Customer checkout failed", result["ai_summary"])
        self.assertIn("java-api pricing dependency", result["ai_summary"])
        self.assertNotIn("chaos", result["ai_summary"].lower())
        self.assertNotIn("chaos", result["ai_recommendation"].lower())

    def test_checkout_calculation_bug_does_not_blame_java_dependency(self) -> None:
        result = classify_incident(
            {"error_type": "CheckoutCalculationError"},
            {
                "jsonPayload": {
                    "path": "/api/checkout",
                    "upstream_service": "java-api",
                    "service_name": "python-api",
                    "scenario": "PYTHON_CHECKOUT_CALCULATION_BUG",
                    "error_type": "CheckoutCalculationError",
                    "message": "Checkout failed because checkout discount calculation produced invalid total",
                }
            },
        )

        self.assertIn("checkout calculation", result["ai_summary"])
        self.assertIn("python-api", result["ai_summary"])
        self.assertNotIn("java-api pricing dependency returned an error", result["ai_summary"])

    def test_contract_regression_mentions_malformed_pricing_response(self) -> None:
        result = classify_incident(
            {"error_type": "DownstreamMalformedResponseError"},
            {
                "jsonPayload": {
                    "path": "/api/checkout",
                    "upstream_service": "java-api",
                    "service_name": "python-api",
                    "scenario": "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION",
                    "error_type": "DownstreamMalformedResponseError",
                    "message": "Checkout failed because java-api pricing returned malformed response",
                }
            },
        )

        self.assertIn("malformed pricing response", result["ai_summary"])
        self.assertIn("response contract", result["ai_recommendation"])

    def test_java_pricing_signal_mentions_dependency_signal(self) -> None:
        result = classify_incident(
            {"error_type": "PricingUnavailableException"},
            {
                "jsonPayload": {
                    "path": "/api/pricing",
                    "service_name": "java-api",
                    "scenario": "JAVA_PRICING_5XX",
                    "error_type": "PricingUnavailableException",
                    "message": "Pricing backend returned HTTP 503",
                }
            },
        )

        self.assertIn("pricing backend returned HTTP 503", result["ai_summary"])
        self.assertIn("python-api checkout failures", result["ai_recommendation"])

    def test_slack_alert_format_is_deterministic(self) -> None:
        result = format_slack_alert(
            "INC-2026-123456",
            {
                "service_name": "python-api",
                "severity": "ERROR",
                "error_type": "CheckoutCalculationError",
            },
            {
                "ai_summary": "Customer checkout failed inside python-api.",
                "ai_recommendation": "Inspect checkout calculation logic.",
            },
        )

        self.assertIn("*INC-2026-123456*", result)
        self.assertIn("*Summary:* Customer checkout failed inside python-api.", result)
        self.assertIn("@aegis-bot INC-2026-123456", result)
        self.assertNotIn("chaos", result.lower())


if __name__ == "__main__":
    unittest.main()
