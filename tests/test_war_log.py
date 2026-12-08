"""Tests for resolving logged wars against territory ownership.

A war row only carries the defender's prefix from the tower boss bar, so the
match is territory + prefix + a time window around the capture, and anything
the sweep cannot tie to a capture must not be reported as a win.
"""

import datetime

import pytest

from Helpers import war_log


def _utc(hour, minute, second=0):
    return datetime.datetime(2026, 12, 8, hour, minute, second, tzinfo=datetime.timezone.utc)


def _ms(moment):
    return int(moment.timestamp() * 1000)


def _change(old_owner, old_prefix, new_owner, acquired):
    return {
        "old": {"owner": old_owner, "prefix": old_prefix, "acquired": "2026-12-08T20:44:20Z"},
        "new": {"owner": new_owner, "prefix": "Fish", "acquired": acquired},
    }


def _terr(owner, acquired, hq=False):
    return {"guild": {"name": owner, "prefix": "Mood"}, "acquired": acquired, "hq": hq}


class FakeCursor:
    def __init__(self, rows, updates, returning):
        self.rows = list(rows)
        self.updates = updates
        self.returning = list(returning)
        self.calls = []
        self.rowcount = 0

    def execute(self, sql, params=None):
        statement = " ".join(sql.split())
        self.calls.append((statement, params))
        self.rowcount = self.updates if statement.startswith("UPDATE") else 0

    def fetchone(self):
        return self.returning.pop(0) if self.returning else None

    def fetchall(self):
        return self.rows


class FakeDB:
    def __init__(self, rows=(), updates=1, returning=()):
        self.cursor = FakeCursor(rows, updates, returning)
        self.connection = type("Conn", (), {"commit": lambda self: None})()
        self.closed = False

    def connect(self):
        return self

    def close(self):
        self.closed = True


@pytest.fixture
def fake_db(monkeypatch):
    created = []

    def factory(rows=(), updates=1, returning=()):
        def make():
            db = FakeDB(rows, updates, returning)
            created.append(db)
            return db
        monkeypatch.setattr(war_log, "DB", make)
        return created
    return factory


def test_only_our_captures_become_candidates():
    changes = {
        "Big Mushroom Cave": _change("Shades", "Mood", "The Aquarium", "2026-12-08T22:57:47Z"),
        "Detlas Suburbs": _change("The Aquarium", "Fish", "Shades", "2026-12-08T23:10:19Z"),
    }
    captures = war_log.captures_from_changes(changes, {})

    assert [capture.territory for capture in captures] == ["Big Mushroom Cave"]
    assert captures[0].defender_guild == "Shades"
    assert captures[0].defender_prefix == "Mood"


def test_headquarters_comes_from_the_snapshot_before_the_capture():
    changes = {"Waterfall Cave": _change("Shades", "Mood", "The Aquarium", "2026-12-08T22:57:47Z")}
    previous = {"Waterfall Cave": _terr("Shades", "2026-12-08T20:00:00Z", hq=True)}

    assert war_log.captures_from_changes(changes, previous)[0].defender_hq is True
    assert war_log.captures_from_changes(changes, {})[0].defender_hq is False


def test_a_season_start_claim_has_no_defender_to_credit():
    changes = {"Ragni Plains": _change(None, None, "The Aquarium", "2026-12-08T22:57:47Z")}

    assert war_log.captures_from_changes(changes, {}) == []


def test_the_capture_window_allows_lag_but_not_a_later_war():
    war_end = _ms(_utc(22, 57, 47))

    assert war_log.capture_matches_war(_utc(22, 57, 47), war_end)
    assert war_log.capture_matches_war(_utc(23, 0, 30), war_end)
    assert war_log.capture_matches_war(_utc(22, 57, 20), war_end)
    assert not war_log.capture_matches_war(_utc(23, 5, 0), war_end)
    assert not war_log.capture_matches_war(_utc(22, 55, 0), war_end)


def test_confirming_a_capture_matches_on_territory_prefix_and_window(fake_db):
    created = fake_db(returning=[("11111111-1111-1111-1111-111111111111", 1300, 0.5, 390000, 2, False)],
                      rows=[("Kenji121",)])
    changes = {"Big Mushroom Cave": _change("Shades", "Mood", "The Aquarium", "2026-12-08T22:57:47Z")}

    summary = war_log.confirm_captures(changes, {})["Big Mushroom Cave"]
    assert summary.participants == ["Kenji121"] and summary.warrers == 2

    statement, params = created[0].cursor.calls[0]
    captured_ms = _ms(_utc(22, 57, 47))
    assert "outcome = 'won'" in statement
    assert params[1:] == (
        "Shades", False, "Big Mushroom Cave", "Mood",
        captured_ms - war_log.CAPTURE_LAG_MS, captured_ms + war_log.CAPTURE_SKEW_MS, captured_ms,
    )
    assert created[0].closed


def test_a_war_on_a_territory_we_do_not_hold_is_lost():
    assert war_log.sweep_outcome(_ms(_utc(22, 57, 47)), None,
                                 _terr("Shades", "2026-12-08T23:10:19Z")) == ("lost", None)


def test_a_win_survives_losing_the_territory_back():
    outcome, captured_at = war_log.sweep_outcome(
        _ms(_utc(22, 57, 47)), _utc(22, 57, 47), _terr("Shades", "2026-12-08T23:10:19Z"))

    assert outcome == "won"
    assert captured_at == _utc(22, 57, 47)


def test_a_capture_the_bot_never_logged_is_read_off_current_ownership():
    outcome, captured_at = war_log.sweep_outcome(
        _ms(_utc(22, 57, 47)), None, _terr("The Aquarium", "2026-12-08T22:57:47Z"))

    assert outcome == "won"
    assert captured_at == _utc(22, 57, 47)


def test_holding_a_territory_from_an_older_capture_proves_nothing():
    assert war_log.sweep_outcome(_ms(_utc(22, 57, 47)), None,
                                 _terr("The Aquarium", "2026-12-08T19:00:00Z")) == ("unconfirmed", None)
    assert war_log.sweep_outcome(_ms(_utc(22, 57, 47)), None, None) == ("unconfirmed", None)


def test_the_sweep_only_touches_wars_past_the_grace_period(fake_db):
    now = _ms(_utc(23, 30))
    created = fake_db(rows=[("11111111-1111-1111-1111-111111111111",
                             "Big Mushroom Cave", _ms(_utc(22, 57, 47)), None, None)])

    resolved = war_log.sweep_pending(
        {"Big Mushroom Cave": _terr("Shades", "2026-12-08T23:10:19Z")}, now_ms=now)

    assert resolved == {"lost": 1}
    select, params = created[0].cursor.calls[0]
    assert "w.outcome = 'pending' AND w.ended_at < %s" in select
    assert params == ("The Aquarium", war_log.CAPTURE_SKEW_MS, war_log.CAPTURE_LAG_MS,
                      now - war_log.SWEEP_GRACE_MS)


def test_the_sweep_credits_the_defender_from_the_exchange(fake_db):
    created = fake_db(rows=[("11111111-1111-1111-1111-111111111111",
                             "Big Mushroom Cave", _ms(_utc(22, 57, 47)),
                             _utc(22, 57, 47), "Shades")])

    assert war_log.sweep_pending({}, now_ms=_ms(_utc(23, 30))) == {"won": 1}

    update, params = created[0].cursor.calls[1]
    assert params == ("won", _utc(22, 57, 47), "Shades", "11111111-1111-1111-1111-111111111111")


def test_the_footer_names_who_warred_and_the_tower_it_was():
    summary = war_log.WarSummary(difficulty=1900, attack_speed=0.5, health=2_280_000,
                                 warrers=1, participants=["NinjaBR_"], defender_hq=False)

    assert war_log.war_footer(summary) == "Fought by NinjaBR_\n1.9K tower · 0.50x · 2.28M HP"


def test_warrers_without_verge_are_counted_not_named():
    summary = war_log.WarSummary(difficulty=57_000, attack_speed=4.7, health=12_100_000,
                                 warrers=5, participants=["Kenji121", "tls123"], defender_hq=True)

    assert war_log.war_footer(summary) == (
        "Fought by Kenji121, tls123 +3 more\nHQ · 57K tower · 4.70x · 12.1M HP")
