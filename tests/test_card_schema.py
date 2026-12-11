import re

from Helpers import cards as cardlib


def test_startup_schema_never_rewrites_rows():
    # SCHEMA runs on every bot start, so a data rewrite here repeats forever.
    # TAQ-242: an award rename in this list promoted awards on every restart.
    for stmt in cardlib.SCHEMA:
        assert not re.search(r"\b(UPDATE|DELETE)\b", stmt, re.IGNORECASE), stmt
