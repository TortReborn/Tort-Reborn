"""Runtime code must not run table-locking DDL except through apply_schema.

ALTER TABLE takes ACCESS EXCLUSIVE and CREATE INDEX takes SHARE before Postgres
checks IF NOT EXISTS, so a no-op statement on a busy table still queues behind
long reads and stalls every query after it, the nightly pg_dump included
(TAQ-247). Idempotent schema setup goes through Helpers.database.apply_schema,
which skips statements whose column or index already exists. Anything else
belongs in a one-off migration, not in code the bot runs.
"""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {"tests", "scripts", "venv", ".venv", "docs", "__pycache__", ".git"}
LOCKING_DDL = re.compile(
    r"^\s*(ALTER\s+TABLE|CREATE\s+(UNIQUE\s+)?INDEX|DROP\s+(TABLE|INDEX)|LOCK\s+TABLE|TRUNCATE|REINDEX|VACUUM|CLUSTER)\b",
    re.IGNORECASE,
)


def _runtime_files():
    for path in ROOT.rglob("*.py"):
        if not SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            yield path


def _is_apply_schema(node):
    func = node.func
    return (isinstance(func, ast.Name) and func.id == "apply_schema") or (
        isinstance(func, ast.Attribute) and func.attr == "apply_schema")


def offenders_in(source, filename="<string>"):
    tree = ast.parse(source, filename=filename)
    allowed = set()       # ids of string nodes that reach apply_schema
    passed_names = set()  # variables handed to apply_schema in this module
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_apply_schema(node):
            for arg in node.args:
                if isinstance(arg, ast.Name):
                    passed_names.add(arg.id)
                allowed.update(id(n) for n in ast.walk(arg))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in passed_names for t in node.targets):
            allowed.update(id(n) for n in ast.walk(node.value))

    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and LOCKING_DDL.match(node.value) and id(node) not in allowed
    ]


def test_no_locking_ddl_outside_apply_schema():
    offenders = [
        f"{path.relative_to(ROOT)}:{line}"
        for path in _runtime_files()
        for line in offenders_in(path.read_text(encoding="utf-8"), str(path))
    ]
    assert not offenders, (
        "Table-locking DDL in runtime code; route it through "
        "Helpers.database.apply_schema or a one-off migration:\n  " + "\n  ".join(offenders)
    )


def test_guard_catches_the_patterns_it_exists_for():
    direct = 'db.cursor.execute("ALTER TABLE t ALTER COLUMN c DROP NOT NULL")'
    looped = 'SCHEMA = ["ALTER TABLE t ADD COLUMN IF NOT EXISTS c INT"]\nfor s in SCHEMA:\n    cur.execute(s)'
    index = 'cur.execute("""\n    CREATE INDEX IF NOT EXISTS i ON t (c)\n""")'
    assert offenders_in(direct) == [1]
    assert offenders_in(looped) == [1]
    assert offenders_in(index) == [1]

    via_list = 'SCHEMA = ["ALTER TABLE t ADD COLUMN IF NOT EXISTS c INT"]\napply_schema(cur, SCHEMA)'
    inline = 'apply_schema(db.cursor, ["CREATE INDEX IF NOT EXISTS i ON t (c)"])'
    assert offenders_in(via_list) == []
    assert offenders_in(inline) == []
