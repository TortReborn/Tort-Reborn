import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from Events import on_guild_channel_update as events
from Helpers.app_transcript import CLOSED_POLL_STATUS
from Tasks import check_apps

CHANNEL = 1001
UUID = "00000000-0000-0000-0000-000000000001"
CLOSED_AT = datetime.now(timezone.utc) - timedelta(days=6)


@pytest.fixture
def tickets(temp_db, monkeypatch):
    monkeypatch.setattr(events, "DB", lambda: temp_db)
    monkeypatch.setattr(check_apps, "DB", lambda: temp_db)
    monkeypatch.setattr(events, "is_home_guild", lambda _: True)
    monkeypatch.setattr(events, "update_web_poll_embed", AsyncMock())
    return temp_db.cursor


def closed_ticket(cursor, status):
    cursor.execute(
        """INSERT INTO applications (id, application_type, discord_id, discord_username, status, answers,
                                     submitted_at, reviewed_at, channel_id, poll_status, closed_at)
           VALUES (1, 'guild', '99', 'applicant', %s, '{"ign": "Member"}', %s, %s, %s, %s, %s)""",
        (status, CLOSED_AT, CLOSED_AT, CHANNEL, CLOSED_POLL_STATUS, CLOSED_AT))


def channel(category):
    return SimpleNamespace(id=CHANNEL, name="4036-member", guild=SimpleNamespace(id=1),
                           category=SimpleNamespace(name=category), edit=AsyncMock())


def move(before, after, now_in=None):
    client = SimpleNamespace(get_channel=lambda _: channel(now_in or after))
    asyncio.run(events.OnGuildChannelUpdate(client).on_guild_channel_update(channel(before), channel(after)))


def ticket(cursor):
    cursor.execute("SELECT poll_status, closed_at FROM applications WHERE id = 1")
    return cursor.fetchone()


def test_a_ticket_accepted_after_closing_can_auto_close_again(tickets):
    closed_ticket(tickets, "accepted")
    tickets.execute("INSERT INTO discord_links (discord_id, uuid, ign) VALUES (99, %s, 'Member')", (UUID,))
    tickets.execute("INSERT INTO membership_stints (uuid, joined_at) VALUES (%s, NOW())", (UUID,))
    assert check_apps.CheckApps._fetch_auto_close_accepted("guild") == []
    move("Closed Applications", "Invited")
    assert ticket(tickets) == (events.INVITED_STATUS, None)
    assert check_apps.CheckApps._fetch_auto_close_accepted("guild") == [(1, CHANNEL, "99")]


@pytest.mark.parametrize("status", ["pending", "denied", "expired"])
def test_a_ticket_that_was_not_accepted_stays_closed(tickets, status):
    closed_ticket(tickets, status)
    move("Closed Applications", "Invited")
    assert ticket(tickets) == (CLOSED_POLL_STATUS, CLOSED_AT)


def test_moving_an_accepted_ticket_elsewhere_does_not_reopen_it(tickets):
    closed_ticket(tickets, "accepted")
    move("Closed Applications", "Applications")
    assert ticket(tickets) == (CLOSED_POLL_STATUS, CLOSED_AT)


def test_a_slow_close_does_not_mark_a_reopened_ticket_closed(tickets):
    closed_ticket(tickets, "pending")
    move("Applications", "Closed Applications", now_in="Invited")
    events.update_web_poll_embed.assert_not_awaited()
    move("Applications", "Closed Applications")
    events.update_web_poll_embed.assert_awaited_once()
