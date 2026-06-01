import unittest

from app.integrations import firestore_sessions


class FirestoreSessionTests(unittest.TestCase):
    def test_stamp_messages_preserves_duplicate_content_as_distinct_maps(self) -> None:
        messages = [
            {"role": "model", "content": "same answer"},
            {"role": "model", "content": "same answer"},
        ]

        stamped_a = firestore_sessions.stamp_messages(messages[:1], "2026-06-01T08:45:00+00:00")
        stamped_b = firestore_sessions.stamp_messages(messages[1:], "2026-06-01T08:46:00+00:00")

        self.assertEqual(stamped_a[0]["content"], stamped_b[0]["content"])
        self.assertNotEqual(stamped_a[0], stamped_b[0])
        self.assertEqual(stamped_a[0]["created_at"], "2026-06-01T08:45:00+00:00")
        self.assertEqual(stamped_b[0]["created_at"], "2026-06-01T08:46:00+00:00")


if __name__ == "__main__":
    unittest.main()
