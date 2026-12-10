# PostgreSQL backups

An independent PostgreSQL 15 logical backup job and isolated restore checker for Railway.
No Pro subscription is required. These jobs do not provide point-in-time recovery.

`BACKUP_JOB_MODE=backup` counts application tables in an exported read-only snapshot, streams
`pg_dump` through age encryption into a private S3-compatible bucket, and records the ciphertext
checksum, size and snapshot counts. It never writes a plaintext dump to disk. A manifest is the
commit marker; `latest.json` is updated only after a complete upload. The database role needs only
CONNECT, public-schema USAGE and SELECT on application tables and sequences. Apply default SELECT
grants for every role that creates application objects, and reapply grants after a database rebuild.
Use the database's direct private endpoint, bypassing PgBouncer.

`BACKUP_JOB_MODE=check` checks the latest successful snapshot's age on each run and performs a full
restore at UTC hour 04. `FORCE_RESTORE_CHECK=true` forces a restore drill. Decryption and restore
stream into a temporary local PostgreSQL cluster, followed by checksum, byte-size and table-count
comparison. The checker must have no source or production database credentials. It uses temporary
disk for the restored database and deletes it when finished. Each job exits and has a 20-minute
runtime limit. Configure Railway restart policy NEVER and one replica.

## Runtime variables

Both jobs need `BACKUP_BUCKET`, `AWS_ENDPOINT_URL`, `AWS_DEFAULT_REGION`,
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. The bucket remains private. Encryption happens
before upload; do not request unsupported bucket server-side encryption.

The backup job also needs `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`,
`PGSSLMODE=require` and `AGE_RECIPIENT`. The checker needs `AGE_IDENTITY` and optionally
`BACKUP_MAX_AGE_HOURS` (default 2; valid values above 0 through 48). Give the backup job only the
public recipient, and the checker only the private identity and bucket credentials.

Store credentials in private runtime settings. Save a recovery copy of the age identity in a
password manager outside Railway, with the bucket location and recovery instructions. Never put
the key, credentials or a plaintext archive in Git, logs, command arguments or chat.

## Schedule and retention

Choose the loss window explicitly before activation. All times below are UTC.
The selected TAq policy is every 12 hours; schedules remain disabled until cutover.

| Policy | Backup cron | Checker cron | Maximum snapshot age |
| --- | --- | --- | --- |
| Hourly | `17 * * * *` | `47 * * * *` | 2 hours |
| Every 6 hours | `17 */6 * * *` | `47 * * * *` | 7 hours |
| Every 12 hours | `17 */12 * * *` | `47 * * * *` | 13 hours |
| Daily | `17 3 * * *` | `47 * * * *` | 26 hours |

Set `FORCE_RESTORE_CHECK=false` for scheduled checks. At migration cutover, reapply the reader
grants, run a fresh backup and forced restore check, confirm both completion records, then enable
the chosen schedules. Keep schedules unset while this database is only a stale migration rehearsal.
The possible data loss is the age of the latest successful snapshot; outages can extend it beyond
the intended cadence. A failed or stale check exits nonzero. No external notification is configured;
monitor job failures and the last successful restore record, or configure an authorized alert path.

Retention keeps the newest available backup in each hour for 24 hours, each day for 30 days and
each ISO week for 8 weeks, plus the latest backup regardless of age. It removes only complete
archive/manifest pairs in `taq-postgres/v1/runs/`, after a new successful backup. A slower cadence
cannot supply recovery points between actual snapshots. Incomplete/orphan uploads require
inspection; unrelated bucket objects are untouched. All retained data shares the bucket account's
access boundary. A bucket and key in one Railway project do not protect against loss of that entire
project or account; keep the key and a recent encrypted archive outside it for that protection.

## Recovery

1. Fence application writers and preserve the current database before any replacement. Select a
   dated manifest, not just an unverified archive. Fetch its matching encrypted object privately.
2. Verify the encrypted byte size and SHA-256, decrypt using the saved age identity, and restore with
   PostgreSQL 15 `pg_restore --no-owner --no-acl --exit-on-error` into an empty isolated database.
   Supply authentication privately; never pass passwords or the private identity as CLI arguments.
3. Compare every recorded table count and inspect application schema, migrations, sequence positions
   and business totals. Recreate application ownership and grants, which the dump intentionally
   excludes. The automatic restore drill does not prove every authenticated application workflow.
4. Repoint consumers together only after validation. Preserve any writes newer than the chosen
   snapshot before reopening production. Recovery can take longer than the measured restore drill.

For a drill, run the existing checker with `FORCE_RESTORE_CHECK=true`, verify its
`restore_check_completed` event and `taq-postgres/v1/restore-check.json`, then reset the force flag.
The checker cannot restore into production: its destination is a local UNIX socket only.

Run focused tests with `python -m unittest discover -s ops/postgres-backup -p test_backup.py`.
Build and deploy only this directory as the Railway build root using its Dockerfile; it is separate
from the bot's deployment.

Set the Railway start command to `/opt/backup-env/bin/python /app/backup.py`. After changing build,
start or cron settings, upload this directory with `railway up <directory> --path-as-root` so the
deployment captures those settings. Verify a real `railway cron run` or scheduled execution and
its completion event; a successful deployment alone does not prove cron startup works.
