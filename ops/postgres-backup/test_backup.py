import datetime as dt
import unittest
from unittest.mock import MagicMock, patch

from backup import prune, restore_check, retained


UTC = dt.timezone.utc


def key(when, suffix="000000000000"):
    return "taq-postgres/v1/runs/" + when.strftime("%Y%m%dT%H%M%SZ") + "-" + suffix + ".json"


class RetentionTest(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 11, 29, 12, tzinfo=UTC)

    def test_preserves_latest_when_every_backup_is_old(self):
        older = key(self.now - dt.timedelta(days=100))
        latest = key(self.now - dt.timedelta(days=90))
        self.assertEqual(retained([older, latest], self.now), {latest})

    def test_preserves_hourly_daily_and_weekly_recovery_points(self):
        hourly = [key(self.now - dt.timedelta(hours=h)) for h in range(24)]
        daily = [key(self.now - dt.timedelta(days=d)) for d in range(2, 30)]
        weekly = [key(self.now - dt.timedelta(weeks=w)) for w in range(5, 8)]
        self.assertEqual(retained(hourly + daily + weekly, self.now), set(hourly + daily + weekly))

    def test_keeps_newest_backup_for_each_time_bucket(self):
        early = key(self.now - dt.timedelta(days=2, minutes=10))
        late = key(self.now - dt.timedelta(days=2))
        self.assertEqual(retained([early, late], self.now), {late})

    def test_ignores_unrelated_objects(self):
        self.assertEqual(retained(["other-project/backup.json", "taq-postgres/v1/latest.json"], self.now), set())

    def test_does_not_prune_backups_with_future_timestamps(self):
        future = key(self.now + dt.timedelta(days=2))
        self.assertIn(future, retained([future], self.now))

    @patch.dict("os.environ", {"BACKUP_BUCKET": "test-backups"})
    def test_prune_deletes_only_old_complete_pairs_in_owned_namespace(self):
        latest = key(self.now)
        old = key(self.now - dt.timedelta(days=90))
        orphan = key(self.now - dt.timedelta(days=95))[:-5] + ".dump.age"
        keys = [latest, latest[:-5] + ".dump.age", old, old[:-5] + ".dump.age", orphan, "other-project/old.json"]
        storage = MagicMock()
        storage.get_paginator.return_value.paginate.return_value = [{"Contents": [{"Key": value} for value in keys]}]
        storage.delete_objects.return_value = {}
        self.assertEqual(prune(storage, self.now), 1)
        deleted = storage.delete_objects.call_args.kwargs["Delete"]["Objects"]
        self.assertEqual({item["Key"] for item in deleted}, {old, old[:-5] + ".dump.age"})

    @patch("backup.get_json")
    def test_stale_backup_is_rejected_before_starting_restore(self, get_json):
        stale = (dt.datetime.now(UTC) - dt.timedelta(hours=3)).isoformat()
        get_json.side_effect = [{"manifest": key(self.now)}, {"created_at": stale}]
        with patch("backup.local_command") as command:
            with self.assertRaisesRegex(RuntimeError, "configured freshness limit"):
                restore_check(MagicMock())
            command.assert_not_called()

    @patch("backup.get_json", return_value={"manifest": "other-project/backup.json"})
    def test_restore_rejects_external_archive_namespace(self, get_json):
        with self.assertRaisesRegex(RuntimeError, "outside the backup namespace"):
            restore_check(MagicMock())

    @patch.dict("os.environ", {"BACKUP_MAX_AGE_HOURS": "26", "FORCE_RESTORE_CHECK": "false"})
    @patch("backup.get_json")
    def test_daily_policy_accepts_yesterdays_backup_without_starting_restore(self, get_json):
        now = self.now

        class FixedDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        manifest = key(self.now - dt.timedelta(hours=24))
        get_json.side_effect = [{"manifest": manifest}, {
            "created_at": (self.now - dt.timedelta(hours=24)).isoformat(),
            "archive": manifest[:-5] + ".dump.age",
        }]
        with patch("backup.dt.datetime", FixedDatetime), patch("backup.local_command") as command:
            restore_check(MagicMock())
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
