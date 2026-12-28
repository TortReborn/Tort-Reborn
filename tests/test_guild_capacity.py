import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from Commands import app_commands
from Helpers import guild_capacity
from Helpers.guild_capacity import AcceptError, accept_guild_application

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


@pytest.fixture
def guild(temp_db, monkeypatch):
    monkeypatch.setattr(guild_capacity, "DB", lambda: temp_db)
    return temp_db.cursor


def fill_roster(cursor, members):
    cursor.execute(
        "INSERT INTO guild_roster (uuid, ign, in_game_rank)"
        " SELECT gen_random_uuid(), 'Member' || n, 'recruit' FROM generate_series(1, %s) n", (members,))


def apply(cursor, app_id, status="pending"):
    cursor.execute(
        "INSERT INTO applications (id, application_type, discord_id, discord_username, status, answers, submitted_at)"
        " VALUES (%s, 'guild', %s, 'applicant', %s, '{}', %s)", (app_id, str(app_id), status, NOW))


def status_of(cursor, app_id):
    cursor.execute("SELECT status FROM applications WHERE id = %s", (app_id,))
    return cursor.fetchone()[0]


def test_a_full_guild_refuses_the_accept_and_leaves_it_pending(guild):
    fill_roster(guild, 150)
    apply(guild, 1)
    with pytest.raises(AcceptError, match="150 members and 0 accepted"):
        accept_guild_application(1, NOW)
    assert status_of(guild, 1) == "pending"


def test_an_accepted_applicant_who_has_not_joined_holds_the_last_slot(guild):
    fill_roster(guild, 149)
    apply(guild, 1)
    apply(guild, 2)
    accept_guild_application(1, NOW)
    with pytest.raises(AcceptError, match="149 members and 1 accepted"):
        accept_guild_application(2, NOW)


def test_someone_already_in_the_guild_needs_no_slot(guild):
    fill_roster(guild, 150)
    apply(guild, 1)
    accept_guild_application(1, NOW, already_member=True)
    assert status_of(guild, 1) == "accepted"


def test_an_application_is_only_accepted_once(guild):
    apply(guild, 1, "denied")
    with pytest.raises(AcceptError, match="already been decided"):
        accept_guild_application(1, NOW)
    assert status_of(guild, 1) == "denied"


def test_the_applicant_is_told_nothing_when_there_is_no_slot(monkeypatch):
    def refuse(*args, **kwargs):
        raise AcceptError("No open slot")

    monkeypatch.setattr(app_commands, "accept_guild_application", refuse)
    channel = SimpleNamespace(id=10, guild=SimpleNamespace(emojis=[]), send=AsyncMock())
    ctx = SimpleNamespace(followup=SimpleNamespace(send=AsyncMock()))
    cog = app_commands.WebAppCommands(SimpleNamespace())
    app = {"id": 3, "discord_id": "99", "thread_id": 20, "answers": {}}
    asyncio.run(cog._accept_guild(ctx, channel, app, None, "", NOW))
    channel.send.assert_not_awaited()
    ctx.followup.send.assert_awaited_once_with("No open slot", ephemeral=True)
