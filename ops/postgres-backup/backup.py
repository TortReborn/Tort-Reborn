import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
import psycopg2
from psycopg2 import sql


PREFIX = "taq-postgres/v1/"
RUN_KEY = re.compile(r"^taq-postgres/v1/runs/(\d{8}T\d{6}Z)-[0-9a-f]{12}\.json$")
UTC = dt.timezone.utc


def log(event, **values):
    print(json.dumps({"event": event, **values}), flush=True)


def process_environment():
    return {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TZ") if key in os.environ}


class DigestReader(io.RawIOBase):
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self):
        return True

    def read(self, size=-1):
        data = self.stream.read(size)
        self.digest.update(data)
        self.size += len(data)
        return data


def client():
    return boto3.client(
        "s3", endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "virtual"},
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
            connect_timeout=15, read_timeout=90, retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def put_json(storage, key, value):
    storage.put_object(Bucket=os.environ["BACKUP_BUCKET"], Key=key,
                       Body=json.dumps(value, separators=(",", ":")).encode(), ContentType="application/json")


def get_json(storage, key):
    response = storage.get_object(Bucket=os.environ["BACKUP_BUCKET"], Key=key)
    try:
        if response["ContentLength"] > 256_000:
            raise RuntimeError("Backup metadata exceeds expected size")
        return json.loads(response["Body"].read())
    finally:
        response["Body"].close()


def table_counts(connection):
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind='r' ORDER BY c.relname
        """)
        tables = cursor.fetchall()
        if not tables:
            raise RuntimeError("Application database has no tables")
        cursor.execute(sql.SQL(" UNION ALL ").join(
            sql.SQL("SELECT {}::text,count(*) FROM {}.{}").format(
                sql.Literal(schema + "." + table), sql.Identifier(schema), sql.Identifier(table),
            ) for schema, table in tables
        ))
        return dict(cursor.fetchall())


def drain_errors(process):
    def drain():
        while process.stderr.read(8192):
            pass
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    return thread


def retained(keys, now):
    dated = []
    for key in keys:
        match = RUN_KEY.fullmatch(key)
        if match:
            when = dt.datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            dated.append((when, key))
    dated.sort(reverse=True)
    keep = {dated[0][1]} if dated else set()
    hours, days, weeks = set(), set(), set()
    for when, key in dated:
        age = now - when
        hour, day, week = when.replace(minute=0, second=0), when.date(), when.isocalendar()[:2]
        if age <= dt.timedelta(hours=24) and hour not in hours:
            keep.add(key)
            hours.add(hour)
        if age <= dt.timedelta(days=30) and day not in days:
            keep.add(key)
            days.add(day)
        if age <= dt.timedelta(weeks=8) and week not in weeks:
            keep.add(key)
            weeks.add(week)
    return keep


def prune(storage, now):
    keys = set()
    for page in storage.get_paginator("list_objects_v2").paginate(
        Bucket=os.environ["BACKUP_BUCKET"], Prefix=PREFIX + "runs/",
    ):
        keys.update(row["Key"] for row in page.get("Contents", []))
    complete = {key for key in keys if RUN_KEY.fullmatch(key) and key[:-5] + ".dump.age" in keys}
    keep = retained(complete, now)
    removed = 0
    for manifest in sorted(complete - keep):
        result = storage.delete_objects(Bucket=os.environ["BACKUP_BUCKET"], Delete={
            "Objects": [{"Key": manifest}, {"Key": manifest[:-5] + ".dump.age"}], "Quiet": True,
        })
        if result.get("Errors"):
            raise RuntimeError("Backup retention deletion failed")
        removed += 1
    return removed


def backup(storage):
    started = time.monotonic()
    now = dt.datetime.now(UTC)
    base = PREFIX + "runs/" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12]
    archive = base + ".dump.age"
    connection = psycopg2.connect(connect_timeout=20, application_name="taq-db-backup")
    dump = encrypt = None
    uploaded = False
    try:
        connection.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with connection.cursor() as cursor:
            cursor.execute("SET idle_in_transaction_session_timeout=0")
            cursor.execute("SET TIME ZONE 'UTC'")
            cursor.execute("SELECT current_database(),current_setting('server_version_num')::int,pg_export_snapshot()")
            database, version, snapshot = cursor.fetchone()
        if database != "tortreborn" or version // 10000 != 15:
            raise RuntimeError("Backup database or PostgreSQL version differs from configuration")
        counts = table_counts(connection)
        log("backup_started", tables=len(counts))
        environment = process_environment()
        environment.update({key: os.environ[key] for key in (
            "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLMODE",
        )})
        environment["PGOPTIONS"] = "-c statement_timeout=900000"
        dump = subprocess.Popen([
            "pg_dump", "--format=custom", "--compress=6", "--no-owner", "--no-acl", "--no-password",
            "--lock-wait-timeout=30s", "--snapshot=" + snapshot,
        ], env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        encrypt = subprocess.Popen(["age", "--encrypt", "--recipient", os.environ["AGE_RECIPIENT"]],
                                   env=process_environment(), stdin=dump.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        dump.stdout.close()
        readers = [drain_errors(dump), drain_errors(encrypt)]
        data = DigestReader(encrypt.stdout)
        storage.upload_fileobj(data, os.environ["BACKUP_BUCKET"], archive,
                               ExtraArgs={"ContentType": "application/octet-stream"},
                               Config=TransferConfig(max_concurrency=2, multipart_chunksize=8 * 1024 * 1024))
        uploaded = True
        if dump.wait() or encrypt.wait():
            raise RuntimeError("Database export or encryption failed")
        for reader in readers:
            reader.join()
        size = storage.head_object(Bucket=os.environ["BACKUP_BUCKET"], Key=archive)["ContentLength"]
        if size != data.size:
            raise RuntimeError("Uploaded backup size differs from encrypted stream")
        metadata = {
            "format": "pg_dump-custom+age-v1", "created_at": now.isoformat(), "database": database,
            "postgres_version": version, "archive": archive, "ciphertext_bytes": size,
            "ciphertext_sha256": data.digest.hexdigest(), "table_counts": counts,
        }
        manifest = base + ".json"
        put_json(storage, manifest, metadata)
        uploaded = False
        put_json(storage, PREFIX + "latest.json", {"manifest": manifest, "created_at": now.isoformat()})
        removed = prune(storage, now)
        result = {"ciphertext_bytes": size, "tables": len(counts), "rows": sum(counts.values()),
                  "seconds": round(time.monotonic() - started, 2), "pruned": removed}
        log("backup_completed", **result)
        return result
    finally:
        connection.close()
        for process in (dump, encrypt):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if uploaded:
            storage.delete_object(Bucket=os.environ["BACKUP_BUCKET"], Key=archive)


def local_command(command, environment):
    result = subprocess.run(command, env=environment, capture_output=True, timeout=120, check=False)
    if result.returncode:
        raise RuntimeError("Isolated PostgreSQL setup failed: " + command[0])


def restore_check(storage):
    started = time.monotonic()
    latest = get_json(storage, PREFIX + "latest.json")
    if not RUN_KEY.fullmatch(latest["manifest"]):
        raise RuntimeError("Latest backup points outside the backup namespace")
    metadata = get_json(storage, latest["manifest"])
    created = dt.datetime.fromisoformat(metadata["created_at"])
    maximum_age = float(os.getenv("BACKUP_MAX_AGE_HOURS", "2"))
    if not 0 < maximum_age <= 48:
        raise RuntimeError("Backup freshness limit must be between zero and 48 hours")
    if dt.datetime.now(UTC) - created > dt.timedelta(hours=maximum_age):
        raise RuntimeError("Latest successful backup is older than the configured freshness limit")
    if metadata["archive"] != latest["manifest"][:-5] + ".dump.age":
        raise RuntimeError("Backup archive does not match its commit marker")
    if os.getenv("FORCE_RESTORE_CHECK") != "true" and dt.datetime.now(UTC).hour != 4:
        log("backup_freshness_passed", snapshot_at=metadata["created_at"])
        return
    if metadata["format"] != "pg_dump-custom+age-v1" or metadata["postgres_version"] // 10000 != 15:
        raise RuntimeError("Backup format or PostgreSQL version is unsupported")
    with tempfile.TemporaryDirectory(prefix="taq-restore-") as temporary:
        root = Path(temporary)
        environment = process_environment()
        environment.update(PGHOST=str(root), PGPORT="5433", PGUSER="restore_check", PGDATABASE="postgres", PGSSLMODE="disable")
        directory = str(root / "data")
        local_command(["initdb", "-D", directory, "-U", "restore_check", "--encoding=UTF8", "--locale=C.UTF-8", "--auth=trust"], environment)
        options = "-c listen_addresses='' -k " + str(root) + " -p 5433 -c shared_buffers=32MB -c max_connections=10 -c log_min_error_statement=panic"
        local_command(["pg_ctl", "-D", directory, "-l", str(root / "postgres.log"), "-o", options, "-w", "start"], environment)
        decrypt = restore = response = None
        try:
            with psycopg2.connect(host=str(root), port=5433, user="restore_check", dbname="postgres") as connection:
                with connection.cursor() as cursor:
                    cursor.execute("CREATE ROLE backup_restore_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
                    cursor.execute("ALTER DATABASE postgres OWNER TO backup_restore_owner")
            environment["PGUSER"] = "backup_restore_owner"
            read_key, write_key = os.pipe()
            try:
                os.write(write_key, os.environ["AGE_IDENTITY"].encode() + b"\n")
            finally:
                os.close(write_key)
            try:
                decrypt = subprocess.Popen(["age", "--decrypt", "--identity", "/proc/self/fd/" + str(read_key)],
                                           env=process_environment(), pass_fds=(read_key,), stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            finally:
                os.close(read_key)
            restore = subprocess.Popen(["pg_restore", "--exit-on-error", "--no-owner", "--no-acl", "--dbname=postgres"],
                                       env=environment, stdin=decrypt.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            decrypt.stdout.close()
            readers = [drain_errors(decrypt), drain_errors(restore)]
            response = storage.get_object(Bucket=os.environ["BACKUP_BUCKET"], Key=metadata["archive"])
            digest, size = hashlib.sha256(), 0
            for chunk in iter(lambda: response["Body"].read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
                decrypt.stdin.write(chunk)
            decrypt.stdin.close()
            if decrypt.wait() or restore.wait():
                raise RuntimeError("Backup decryption or isolated restore failed")
            for reader in readers:
                reader.join()
            if digest.hexdigest() != metadata["ciphertext_sha256"] or size != metadata["ciphertext_bytes"]:
                raise RuntimeError("Backup checksum or size does not match metadata")
            with psycopg2.connect(host=str(root), port=5433, user="restore_check", dbname="postgres") as connection:
                if table_counts(connection) != metadata["table_counts"]:
                    raise RuntimeError("Restored table counts do not match the source snapshot")
            result = {"snapshot_at": metadata["created_at"], "tables": len(metadata["table_counts"]),
                      "rows": sum(metadata["table_counts"].values()), "seconds": round(time.monotonic() - started, 2)}
            put_json(storage, PREFIX + "restore-check.json", {"verified_at": dt.datetime.now(UTC).isoformat(), **result})
            log("restore_check_completed", **result)
        finally:
            if response:
                response["Body"].close()
            for process in (decrypt, restore):
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait()
            local_command(["pg_ctl", "-D", directory, "-m", "immediate", "-w", "stop"], environment)


def timeout(signum, frame):
    raise TimeoutError("Backup job exceeded its runtime limit")


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(1200)
    try:
        storage = client()
        mode = os.getenv("BACKUP_JOB_MODE", "backup")
        if mode == "check":
            restore_check(storage)
        elif mode == "backup":
            backup(storage)
        else:
            raise RuntimeError("Unknown backup job mode")
    except Exception as error:
        values = {"error": type(error).__name__}
        if isinstance(error, RuntimeError):
            values["reason"] = str(error)
        if hasattr(error, "response"):
            values["code"] = error.response.get("Error", {}).get("Code", "unknown")
        log("backup_job_failed", **values)
        raise SystemExit(1)
