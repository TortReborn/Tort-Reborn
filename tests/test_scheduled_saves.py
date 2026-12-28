"""
Scheduled saves write the same rows as before without holding up the event loop.
"""

import asyncio
import datetime
import json
import os
import sys
import time
import types
from unittest.mock import AsyncMock, Mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from Helpers import database
from Tasks import cache_guild_colors as colors
from Tasks import update_member_data as umd

U1 = "065fc385-f9c1-4e7f-96b3-8674a65c509f"
U2 = "165fc385-f9c1-4e7f-96b3-8674a65c509f"
U3 = "265fc385-f9c1-4e7f-96b3-8674a65c509f"
DAY = datetime.date(2026, 12, 20)
HOUR = datetime.datetime.now(datetime.timezone.utc).replace(minute=0, second=0, microsecond=0)


@pytest.fixture
def db(temp_db, monkeypatch):
    monkeypatch.setattr(umd, "_db_connect_with_retry", lambda *a, **k: temp_db)
    return temp_db


def member(uuid, playtime=10.5, contributed=100, wars=5):
    return {"uuid": uuid, "name": "x", "playtime": playtime, "contributed": contributed, "wars": wars}


def daily_rows(cur, day=DAY):
    cur.execute("SELECT uuid::text, playtime, contributed, wars, raids, shells FROM player_activity "
                "WHERE snapshot_date = %s ORDER BY uuid", (day,))
    return cur.fetchall()


def test_daily_snapshot_saves_api_shell_and_raid_counts(db):
    cur = db.cursor
    cur.execute("INSERT INTO discord_links (discord_id, ign, uuid) VALUES (1, 'a', %s::uuid), (2, 'b', %s::uuid)", (U1, U2))
    cur.execute('INSERT INTO shells ("user", shells) VALUES (1, 40)')
    cur.execute("INSERT INTO uncollected_raids (uuid, uncollected_raids, collected_raids) VALUES (%s::uuid, 3, 4)", (U1,))
    assert umd._write_daily_snapshot_sync([member(U1), member(U2), member(U3)], DAY) == 3
    assert daily_rows(cur) == [(U1, 10.5, 100, 5, 7, 40), (U2, 10.5, 100, 5, 0, 0), (U3, 10.5, 100, 5, 0, 0)]


def test_daily_snapshot_carries_hidden_stats_and_keeps_unknown_wars_null(db):
    cur = db.cursor
    cur.execute("INSERT INTO membership_stints (uuid, joined_at, source) VALUES (%s::uuid, '2026-01-01T00:00:00Z', 'live')", (U1,))
    cur.execute("INSERT INTO player_activity (uuid, playtime, contributed, wars, snapshot_date) "
                "VALUES (%s::uuid, 8, 90, 4, '2026-12-19')", (U1,))
    umd._write_daily_snapshot_sync([member(U1, None, None, None), member(U2, None, None, None)], DAY)
    assert daily_rows(cur) == [(U1, 8, 90, 4, 0, 0), (U2, 0, 0, None, 0, 0)]


def test_a_repeated_snapshot_updates_instead_of_duplicating(db):
    umd._write_daily_snapshot_sync([member(U1, 1)], DAY)
    assert umd._write_daily_snapshot_sync([member(U1, 2), member(U1, 3)], DAY) == 1
    assert daily_rows(db.cursor)[0][1] == 3
    assert umd._daily_snapshot_count_sync(DAY) == 1
    assert umd._write_daily_snapshot_sync([], DAY) == 0


def test_hourly_snapshot_copies_the_cache_and_prunes_old_rows(db):
    cur = db.cursor
    assert umd._write_hourly_snapshot_sync(HOUR) == 0
    old = HOUR - datetime.timedelta(days=database.HOURLY_RETENTION_DAYS + 1)
    database.write_hourly_activity_snapshot_with_db(db, [member(U3)], old)
    cached = [member(U1), member(U2, 2.5, 7, None), {"name": "no uuid"}]
    cur.execute("INSERT INTO cache_entries (cache_key, data, expires_at) VALUES ('guildData', %s, NOW())",
                (json.dumps({"members": cached}),))
    for _ in range(2):
        assert umd._write_hourly_snapshot_sync(HOUR) == 3
    cur.execute("SELECT uuid::text, snapshot_at, playtime, contributed, wars FROM player_activity_hourly ORDER BY uuid")
    assert cur.fetchall() == [(U1, HOUR, 10.5, 100, 5), (U2, HOUR, 2.5, 7, None)]


def test_guild_colours_are_saved(temp_db, monkeypatch):
    monkeypatch.setattr(colors, "DB", lambda: temp_db)
    for guilds in ([{"name": "A"}], [{"name": "B"}]):
        colors._save_guild_colors(guilds)
    temp_db.cursor.execute("SELECT data, fetch_count FROM cache_entries WHERE cache_key = 'guildColors'")
    assert temp_db.cursor.fetchall() == [([{"name": "B"}], 2)]


async def longest_gap(work):
    """Run work and return the longest the loop went without a turn."""
    worst, done = 0.0, False

    async def heartbeat():
        nonlocal worst
        last = time.perf_counter()
        while not done:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            worst, last = max(worst, now - last), now

    beat = asyncio.create_task(heartbeat())
    await asyncio.sleep(0)
    await work
    done = True
    await beat
    return worst


def slow_db():
    cursor = types.SimpleNamespace(execute=lambda *a: time.sleep(0.6), fetchone=lambda: [0], fetchall=lambda: [])
    return types.SimpleNamespace(cursor=cursor, connect=lambda: None, close=lambda: None,
                                 connection=types.SimpleNamespace(commit=lambda: None))


@pytest.fixture
def slow(monkeypatch):
    monkeypatch.setattr(umd, "_db_connect_with_retry", lambda *a, **k: slow_db())
    monkeypatch.setattr(umd, "DB", slow_db)
    monkeypatch.setattr(umd, "log", Mock())
    monkeypatch.setattr(umd, "execute_values", lambda *a, **k: time.sleep(0.6), raising=False)
    guild = types.SimpleNamespace(all_members=[{"uuid": U1, "name": "a", "contributed": 1, "rank": "recruit"}],
                                  members={"total": 1, "owner": {"a": {}}}, online=1)
    monkeypatch.setattr(umd, "Guild", lambda *a: guild)
    monkeypatch.setattr(umd, "getPlayerDatav3", lambda *a: {"uuid": U1, "username": "a", "playtime": 1})
    return umd.UpdateMemberData(types.SimpleNamespace(change_presence=AsyncMock()))


@pytest.mark.asyncio
async def test_a_slow_hourly_save_does_not_block_the_loop(slow):
    assert await longest_gap(slow.hourly_activity_snapshot.coro(slow)) < 0.4


@pytest.mark.asyncio
async def test_a_slow_daily_save_does_not_block_the_loop(slow, monkeypatch):
    monkeypatch.setattr(umd, "_refresh_playtime_daily_sync", Mock())
    assert await longest_gap(slow.daily_activity_snapshot.coro(slow)) < 0.4


@pytest.mark.asyncio
async def test_a_slow_member_cache_save_does_not_block_the_loop(slow, monkeypatch):
    monkeypatch.setattr(umd, "_write_current_snapshot_sync", Mock())
    monkeypatch.setattr(slow, "_sync_roster_table", lambda members, now: members)
    monkeypatch.setattr(slow, "_sync_member_igns", lambda members: [])
    monkeypatch.setattr(slow, "_fetch_unlinked_with_app", lambda: [])
    monkeypatch.setattr(slow, "_process_graid_queue", AsyncMock())
    assert await longest_gap(slow.update_member_data.coro(slow)) < 0.4
    assert slow.previous_data[U1]["contributed"] == 1
