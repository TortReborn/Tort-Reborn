import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Tasks import check_apps

CHANNEL = 1001
CLOSED = SimpleNamespace(name="Closed Applications")
OPEN = SimpleNamespace(name="Guild Applications")


@pytest.fixture
def cursor(temp_db, monkeypatch):
    monkeypatch.setattr(check_apps, "DB", lambda: temp_db)
    return temp_db.cursor


def status_after_check(cursor, *, status="pending", app_type="guild", closed_hours_ago=25, category=CLOSED):
    closed_at = None
    if closed_hours_ago is not None:
        closed_at = datetime.now(timezone.utc) - timedelta(hours=closed_hours_ago)
    cursor.execute(
        """INSERT INTO applications (id, application_type, discord_id, discord_username, status, answers,
                                     channel_id, closed_at)
           VALUES (1, %s, '99', 'applicant', %s, '{"ign": "Member"}', %s, %s)""",
        (app_type, status, CHANNEL, closed_at))
    channel = SimpleNamespace(category=category) if category else None
    cog = SimpleNamespace(
        client=SimpleNamespace(get_channel=lambda _: channel),
        _fetch_undecided=check_apps.CheckApps._fetch_undecided,
        _db_expire_undecided=check_apps.CheckApps._db_expire_undecided,
    )
    asyncio.run(check_apps.CheckApps._expire_undecided(cog, CLOSED))
    cursor.execute("SELECT status FROM applications WHERE id = 1")
    return cursor.fetchone()[0]


@pytest.mark.parametrize("app_type", ["guild", "community"])
def test_an_application_closed_without_a_decision_expires(cursor, app_type):
    assert status_after_check(cursor, app_type=app_type) == "expired"


def test_an_application_whose_closed_channel_was_deleted_expires(cursor):
    assert status_after_check(cursor, category=None) == "expired"


def test_a_ticket_closed_by_mistake_can_still_be_accepted_the_same_day(cursor):
    assert status_after_check(cursor, closed_hours_ago=23) == "pending"


def test_an_open_ticket_does_not_expire(cursor):
    assert status_after_check(cursor, closed_hours_ago=None) == "pending"


def test_a_ticket_moved_back_out_of_closed_does_not_expire(cursor):
    assert status_after_check(cursor, category=OPEN) == "pending"


@pytest.mark.parametrize("status", ["accepted", "denied"])
def test_a_decided_application_keeps_its_status(cursor, status):
    assert status_after_check(cursor, status=status) == status


def test_a_decision_made_after_the_fetch_wins(cursor):
    status_after_check(cursor, status="accepted")
    assert check_apps.CheckApps._db_expire_undecided(1) is False
