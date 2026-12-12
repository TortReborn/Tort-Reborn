from Helpers.database import apply_schema


class _RecordingCursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        return self._cursor.execute(sql, params)

    def fetchone(self):
        return self._cursor.fetchone()


STATEMENTS = [
    "ALTER TABLE apply_schema_probe ADD COLUMN IF NOT EXISTS score INT NOT NULL DEFAULT 0",
    "CREATE INDEX IF NOT EXISTS apply_schema_probe_score_idx ON apply_schema_probe (score)",
]


def test_applies_missing_and_skips_present(_dev_db):
    cur = _dev_db.cursor
    cur.execute("DROP TABLE IF EXISTS pg_temp.apply_schema_probe")
    cur.execute("CREATE TEMP TABLE apply_schema_probe (id INT PRIMARY KEY)")

    apply_schema(cur, STATEMENTS)

    cur.execute("SELECT score FROM apply_schema_probe")
    cur.execute("SELECT to_regclass('apply_schema_probe_score_idx')")
    assert cur.fetchone()[0] is not None

    recording = _RecordingCursor(cur)
    apply_schema(recording, STATEMENTS)

    ran = [s for s in recording.statements if s in STATEMENTS]
    assert ran == []

    cur.execute("DROP TABLE pg_temp.apply_schema_probe")
