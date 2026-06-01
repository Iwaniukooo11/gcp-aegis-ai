from datetime import datetime, timezone
import unittest

from app.integrations.metric_plan import (
    format_metric_facts_line,
    remove_unsupported_resource_pressure_candidates,
    supplement_metric_plan_for_question,
    summarize_metric_results,
    validate_metric_summary,
)


class MetricSummaryTests(unittest.TestCase):
    def test_cumulative_cpu_is_rendered_as_average_cores_with_units(self) -> None:
        metric_results = {
            "kubernetes.io/container/cpu/core_usage_time": [
                {
                    "points": [
                        {"end_time": "2026-05-31T16:26:00Z", "value": 16.0},
                        {"end_time": "2026-05-31T16:25:00Z", "value": 10.0},
                    ]
                }
            ]
        }

        summary = summarize_metric_results(
            metric_results,
            datetime(2026, 5, 31, 16, 25, 45, tzinfo=timezone.utc),
        )
        facts = format_metric_facts_line("was cpu high?", summary)

        self.assertIn("CPU near incident time", facts)
        self.assertIn("~0.1 cores", facts)
        self.assertNotIn("16.0", facts)

    def test_memory_zero_sample_uses_nearest_nonzero_sample(self) -> None:
        metric_results = {
            "kubernetes.io/container/memory/used_bytes": [
                {
                    "points": [
                        {"end_time": "2026-05-31T16:25:00Z", "value": 0},
                        {"end_time": "2026-05-31T16:26:00Z", "value": 7340032},
                    ]
                },
                {
                    "points": [
                        {"end_time": "2026-05-31T16:25:00Z", "value": 12288},
                        {"end_time": "2026-05-31T16:26:00Z", "value": 12288},
                    ]
                }
            ]
        }

        summary = summarize_metric_results(
            metric_results,
            datetime(2026, 5, 31, 16, 25, 15, tzinfo=timezone.utc),
        )
        facts = format_metric_facts_line("was memory high?", summary)

        self.assertIn("Memory near incident time", facts)
        self.assertIn("7.0 MiB", facts)
        self.assertNotIn("0.0 MiB", facts)

    def test_memory_limit_zero_percent_is_suppressed_when_used_bytes_exist(self) -> None:
        summary = validate_metric_summary(
            {
                "memory_utilization": {
                    "status": "ok",
                    "used_bytes": 58_300_000,
                    "display": "55.6 MiB",
                },
                "memory_limit_utilization": {
                    "status": "ok",
                    "utilization_percent": 0.0,
                    "display": "0.0% of container memory limit",
                },
            }
        )

        facts = format_metric_facts_line("what was memory usage?", summary)

        self.assertIn("55.6 MiB", facts)
        self.assertNotIn("0.0% of container memory limit", facts)
        self.assertEqual(summary["memory_limit_utilization"]["status"], "suppressed")

    def test_memory_limit_zero_percent_is_suppressed_without_used_bytes(self) -> None:
        summary = validate_metric_summary(
            {
                "memory_limit_utilization": {
                    "status": "ok",
                    "utilization_percent": 0.0,
                    "display": "0.0% of container memory limit",
                },
            }
        )

        facts = format_metric_facts_line("what happened?", summary)

        self.assertIsNone(facts)
        self.assertEqual(summary["memory_limit_utilization"]["status"], "suppressed")

    def test_memory_limit_plan_also_fetches_memory_used_bytes(self) -> None:
        plan = {
            "window_minutes": 30,
            "metrics": [{"type": "memory_limit_utilization"}],
            "rationale": "model wanted memory pressure check",
        }

        supplemented = supplement_metric_plan_for_question(
            plan,
            "is this related to checkout failures?",
            {
                "service_name": "java-api",
                "cluster_name": "mock-gke-standard",
                "namespace": "aegis-demo",
                "pod_name": "java-api-pod",
            },
        )

        metric_types = {metric["metric_type"] for metric in supplemented["metrics"]}
        self.assertIn("kubernetes.io/container/memory/limit_utilization", metric_types)
        self.assertIn("kubernetes.io/container/memory/used_bytes", metric_types)

    def test_general_question_gets_deterministic_cpu_and_memory_facts(self) -> None:
        summary = validate_metric_summary(
            {
                "cpu_utilization": {
                    "status": "ok",
                    "display": "1.19% of container CPU limit",
                },
                "memory_utilization": {
                    "status": "ok",
                    "used_bytes": 131_203_072,
                    "display": "125.1 MiB",
                },
                "memory_limit_utilization": {
                    "status": "ok",
                    "utilization_percent": 0.0,
                    "display": "0.0% of container memory limit",
                },
            }
        )

        facts = format_metric_facts_line("is this related to checkout failures?", summary)

        self.assertIn("CPU near incident time: *1.19% of container CPU limit*", facts)
        self.assertIn("Memory near incident time: *125.1 MiB*", facts)
        self.assertNotIn("0.0% of container memory limit", facts)

    def test_normal_resource_metrics_remove_contradicted_resource_pressure_candidates(self) -> None:
        analysis = {
            "root_cause_candidates": [
                "python-api CPU overload caused slow checkout",
                "java-api pricing dependency was slow or unavailable",
            ],
            "confidence": "medium",
            "additional_signals_needed": [],
        }
        summary = {
            "cpu_utilization": {
                "status": "ok",
                "display": "0.43% of container CPU limit",
                "utilization_percent": 0.43,
            },
            "memory_utilization": {
                "status": "ok",
                "used_bytes": 58_300_000,
                "display": "55.6 MiB",
            },
        }

        updated = remove_unsupported_resource_pressure_candidates(analysis, summary)

        self.assertEqual(
            updated["root_cause_candidates"],
            ["java-api pricing dependency was slow or unavailable"],
        )


if __name__ == "__main__":
    unittest.main()
