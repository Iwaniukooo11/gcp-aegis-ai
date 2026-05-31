import unittest

from app.integrations.bigquery_incidents import _build_latest_incidents_query


class LatestIncidentsQueryTests(unittest.TestCase):
    def test_latest_incidents_is_filtered_to_checkout_dependency_failures(self) -> None:
        query = _build_latest_incidents_query("`project.dataset.incidents`")

        self.assertIn("service_name = 'python-api'", query)
        self.assertIn(
            "error_type IN ('DownstreamTimeoutError', 'DownstreamBadResponseError')",
            query,
        )
        self.assertIn("STARTS_WITH(short_message, 'Checkout failed')", query)
        self.assertNotIn("'java-api', 'python-api', 'python-worker'", query)


if __name__ == "__main__":
    unittest.main()
