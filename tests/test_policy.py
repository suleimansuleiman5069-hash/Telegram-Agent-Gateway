import unittest

from policy import SNAPSHOT_TTL_SECONDS, snapshot_is_valid


class SnapshotPolicyTests(unittest.TestCase):
    def test_accepts_matching_unexpired_snapshot(self):
        self.assertTrue(snapshot_is_valid("abc", "abc", 10.0, 10.0 + SNAPSHOT_TTL_SECONDS - 1))

    def test_rejects_mismatched_snapshot_id(self):
        self.assertFalse(snapshot_is_valid("abc", "other", 10.0, 11.0))

    def test_rejects_missing_snapshot_or_timestamp(self):
        self.assertFalse(snapshot_is_valid(None, "abc", 10.0, 11.0))
        self.assertFalse(snapshot_is_valid("abc", "abc", None, 11.0))

    def test_rejects_expired_snapshot(self):
        self.assertFalse(snapshot_is_valid("abc", "abc", 10.0, 10.0 + SNAPSHOT_TTL_SECONDS + 0.01))

    def test_rejects_clock_rollback_and_invalid_ttl(self):
        self.assertFalse(snapshot_is_valid("abc", "abc", 10.0, 9.0))
        self.assertFalse(snapshot_is_valid("abc", "abc", 10.0, 11.0, ttl_seconds=0))


if __name__ == "__main__":
    unittest.main()
