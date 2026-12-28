"""
Commands that look things up or draw images do it off the event loop, and still
behave the same.
"""

import asyncio
import json
import os
import sys
import time
import types
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from discord.ext import pages
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from Commands import activity, aspects, background, leaderboard, online, shell, snipe, top_wars, treasury
from Tasks import check_apps, territory_tracker

U1 = "065fc385-f9c1-4e7f-96b3-8674a65c509f"
U2 = "165fc385-f9c1-4e7f-96b3-8674a65c509f"
U3 = "265fc385-f9c1-4e7f-96b3-8674a65c509f"
SLOW = 0.5


def slow(result=None):
    def work(*args, **kwargs):
        time.sleep(SLOW)
        return result
    return work


def make_ctx():
    ctx = MagicMock()
    ctx.author.id = 1
    ctx.defer = ctx.respond = ctx.followup.send = AsyncMock()
    ctx.response.defer = ctx.interaction.response.defer = AsyncMock()
    return ctx


def callback(command):
    return getattr(command.callback, "__wrapped__", command.callback)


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


def slow_leaderboard(mp):
    mp.setattr(leaderboard, "DB", MagicMock())
    mp.setattr(leaderboard, "get_current_guild_data_with_db", slow({}))
    return callback(leaderboard.Leaderboard.xp)(leaderboard.Leaderboard(None), make_ctx(), "7 Days", None)


def slow_online(mp):
    mp.setattr(online, "Guild", slow())
    mp.setattr(online.Online, "_draw_card", slow(None))
    mp.setattr(online.discord, "File", Mock())
    return callback(online.Online.online)(online.Online(None), make_ctx(), "TAq")


def slow_activity(mp):
    mp.setattr(activity.Activity, "_build_pages", slow([activity.Page(content="x")]))
    return callback(activity.Activity.activity)(activity.Activity(None), make_ctx(), "Playtime", 7)


def slow_baltop(mp):
    mp.setattr(shell.Shell, "_baltop_pages", slow([shell.Page(content="x")]))
    return callback(shell.Shell.baltop)(shell.Shell(None), make_ctx())


def slow_treasury(mp):
    mp.setattr(treasury, "get_territory_data", slow({}))
    return callback(treasury.Treasury.treasury)(treasury.Treasury(None), make_ctx())


def slow_top_wars(mp):
    mp.setattr(top_wars, "get_wars_in_range", slow({}))
    cog = next(c for c in vars(top_wars).values() if isinstance(c, type) and hasattr(c, "top_wars"))
    return callback(cog.top_wars)(cog(None), make_ctx(), 1, None)


def slow_snipe_list(mp):
    mp.setattr(snipe, "DB", MagicMock())
    mp.setattr(snipe, "_season_clause", slow(("", [])))
    mp.setattr(snipe, "_get_guild_color_map", AsyncMock(return_value={}))
    mp.setattr(snipe, "_generate_list_card", slow(Image.new("RGBA", (1, 1))))
    mp.setattr(snipe, "respond_paginator", AsyncMock())
    return callback(snipe.SnipeTracker.snipe_list)(snipe.SnipeTracker(None), make_ctx(), "Newest", 0)


def slow_background_preview(mp):
    mp.setattr(background, "_find_background", slow(((1, True, 0, "Reef", ""), [0])))
    mp.setattr(background, "get_background_file", slow(Mock()))
    return callback(background.Background.preview)(background.Background(None), make_ctx(), "Reef")


def slow_aspect_queue(mp):
    mp.setattr(aspects, "DB", MagicMock())
    mp.setattr(aspects.aspect_db, "get_uncollected_aspects", slow([(U1, 2)]))
    mp.setattr(aspects, "Guild", slow(types.SimpleNamespace(all_members=[{"uuid": U1, "name": "a"}])))
    return callback(aspects.AspectDistribution.queue)(aspects.AspectDistribution(None), make_ctx())


def slow_check_apps(mp):
    mp.setattr(check_apps, "_load_pending_leaves", slow(([], [])))
    return check_apps.CheckApps.check_guild_leave.coro(check_apps.CheckApps(None))


@pytest.mark.asyncio
@pytest.mark.parametrize("start", [
    slow_leaderboard, slow_online, slow_activity, slow_baltop, slow_treasury, slow_top_wars,
    slow_snipe_list, slow_background_preview, slow_aspect_queue, slow_check_apps,
])
async def test_slow_work_does_not_block_the_loop(start, monkeypatch):
    monkeypatch.setattr(pages.Paginator, "respond", AsyncMock())
    began = time.perf_counter()
    assert await longest_gap(start(monkeypatch)) < SLOW * 0.7
    assert time.perf_counter() - began >= SLOW


# ---------- /aspects distribute ----------


@pytest.fixture
def distribution(temp_db, monkeypatch):
    cur = temp_db.cursor
    cur.execute("INSERT INTO aspect_queue (id, queue, marker) VALUES (1, %s, 0)", (json.dumps([U1, U2, U3]),))
    members = [{"uuid": u, "name": n, "joined": "2024-01-01T00:00:00Z"} for u, n in ((U1, "a"), (U2, "b"), (U3, "c"))]
    monkeypatch.setattr(aspects, "DB", lambda: temp_db)
    monkeypatch.setattr(aspects, "Guild", lambda *a: types.SimpleNamespace(all_members=members))
    monkeypatch.setattr(aspects.aspect_db, "rebuild_queue", aspects.aspect_db.get_queue_state)
    monkeypatch.setattr(aspects, "require_executive", AsyncMock(return_value=True))

    async def avatar(self, uuid):
        await asyncio.sleep(0.05)

    monkeypatch.setattr(aspects.AspectDistribution, "get_avatar", avatar)
    return cur


def given(cur):
    cur.execute("SELECT distributions FROM distribution_log ORDER BY id")
    return [[entry["ign"] for entry in row[0]] for row in cur.fetchall()]


async def distribute(cog, amount):
    ctx = make_ctx()
    await callback(aspects.AspectDistribution.distribute)(cog, ctx, amount)
    return ctx


@pytest.mark.asyncio
async def test_distribute_takes_uncollected_aspects_before_the_rotation(distribution):
    distribution.execute(
        "INSERT INTO uncollected_raids (uuid, uncollected_raids, collected_raids, uncollected_aspects) VALUES (%s, 0, 0, 2)", (U3,))
    ctx = await distribute(aspects.AspectDistribution(None), 3)
    assert given(distribution) == [["c", "c", "a"]]
    distribution.execute("SELECT uncollected_aspects FROM uncollected_raids")
    assert distribution.fetchone() == (0,)
    assert ctx.followup.send.await_args.kwargs["file"].filename == "distribution.png"


@pytest.mark.asyncio
async def test_two_distributions_at_once_do_not_pick_the_same_member(distribution):
    cog = aspects.AspectDistribution(None)
    await asyncio.gather(distribute(cog, 1), distribute(cog, 1))
    assert given(distribution) == [["a"], ["b"]]
    distribution.execute("SELECT marker FROM aspect_queue")
    assert distribution.fetchone() == (2,)


@pytest.mark.asyncio
async def test_aspect_blacklist_replies(distribution):
    distribution.execute("INSERT INTO discord_links (discord_id, ign, uuid) VALUES (5, 'a', %s)", (U1,))
    cog = aspects.AspectDistribution(None)

    async def reply(command, user_id):
        ctx = make_ctx()
        await callback(command)(cog, ctx, types.SimpleNamespace(id=user_id, display_name="a"))
        return ctx.followup.send.await_args.args[0]

    add, remove = cog.blacklist_add, cog.blacklist_remove
    assert "no linked game UUID" in await reply(add, 6)
    assert "Added **a**" in await reply(add, 5)
    assert "Already blacklisted" in await reply(add, 5)
    assert "Removed **a**" in await reply(remove, 5)
    assert "wasn't on" in await reply(remove, 5)


# ---------- scheduled checks ----------


@pytest.mark.parametrize("row, expected", [(None, True), ((True,), True), ((False,), False)])
def test_attack_pings_follow_the_toggle(row, expected, monkeypatch):
    db = MagicMock()
    db.cursor.fetchone.return_value = row
    monkeypatch.setattr(territory_tracker, "DB", lambda: db)
    assert territory_tracker._attack_pings_enabled(1) is expected


def test_attack_pings_stay_on_when_the_setting_cannot_be_read(monkeypatch):
    monkeypatch.setattr(territory_tracker, "DB", Mock(side_effect=RuntimeError))
    assert territory_tracker._attack_pings_enabled(1) is True


@pytest.mark.asyncio
async def test_a_pending_applicant_who_left_is_cleared_and_announced(monkeypatch):
    thread = MagicMock(archived=False, send=AsyncMock())
    client = MagicMock(get_channel=Mock(return_value=thread))
    cleared = Mock()
    monkeypatch.setattr(check_apps, "_linked_uuid", Mock(return_value=U1))
    monkeypatch.setattr(check_apps, "_clear_pending_leave", cleared)
    monkeypatch.setattr(check_apps, "getPlayerDatav3", Mock(return_value={}))
    monkeypatch.setattr(check_apps, "classify_pending_leave", Mock(return_value="left"))
    await check_apps.CheckApps(client)._check_pending_leave(7, 1, 2, "ign", 3)
    cleared.assert_called_once_with(7)
    assert "has left their guild" in thread.send.await_args.args[0]
