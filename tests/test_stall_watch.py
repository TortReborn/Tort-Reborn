"""Stalls are explained, and slow replies to Discord are timed."""

import asyncio
import gc
import json
import os
import sys
import time
import types

import aiohttp
import discord
import pytest
import pytest_asyncio
from aiohttp import web
from discord.http import Route

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from Helpers import discord_timing, stall_watch, telemetry
from Tasks import loop_lag

TOKEN = "secret-interaction-token"


@pytest.fixture
def lines(monkeypatch, capsys):
    monkeypatch.setenv("LATENCY_TELEMETRY", "1")

    def read(kind):
        out = capsys.readouterr().out
        assert TOKEN not in out
        return [r for r in map(json.loads, out.splitlines()) if r["type"] == kind]
    return read


async def watched(work):
    watch = stall_watch.StallWatch()
    watch.start(asyncio.get_running_loop())
    try:
        await asyncio.sleep(0.2)
        await work()
        await asyncio.sleep(0.3)
    finally:
        watch.stop()
    assert watch._on_gc not in gc.callbacks


@pytest.mark.asyncio
async def test_a_stall_names_the_code_that_caused_it(lines):
    def slow_lookup():
        password = "hunter2"
        time.sleep(0.6)
        return password

    async def work():
        slow_lookup()

    await watched(work)
    (stall,) = lines("loop_stall")
    assert 400 <= stall["blocked_ms"] <= 1200
    assert "slow_lookup" in stall["stacks"][0]["at"][0]
    assert stall["stacks"][0]["at"][0].startswith("tests/test_stall_watch.py:")
    assert "hunter2" not in json.dumps(stall)


@pytest.mark.asyncio
async def test_waiting_and_short_pauses_are_not_stalls(lines):
    async def work():
        await asyncio.to_thread(time.sleep, 0.5)
        time.sleep(0.1)

    await watched(work)
    assert lines("loop_stall") == []


@pytest.mark.asyncio
async def test_other_threads_are_listed(lines):
    def background_job():
        time.sleep(0.8)

    async def work():
        job = asyncio.create_task(asyncio.to_thread(background_job))
        await asyncio.sleep(0.05)
        time.sleep(0.5)
        await job

    await watched(work)
    (stall,) = lines("loop_stall")
    assert any("background_job" in call for call in stall["threads"])


@pytest_asyncio.fixture
async def discord_api(monkeypatch):
    """A stand-in for Discord that takes `delay` seconds and answers with each status in turn."""
    api = types.SimpleNamespace(delay=0.0, statuses=[204])

    async def handle(request):
        await asyncio.sleep(api.delay)
        status = api.statuses.pop(0) if len(api.statuses) > 1 else api.statuses[0]
        return web.json_response({"code": 10062, "message": "Unknown"}, status=status) if status >= 400 else web.Response(status=status)

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(Route, "API_BASE_URL", f"http://localhost:{port}")
    monkeypatch.setattr(discord_timing, "_installed", False)
    monkeypatch.setattr(discord_timing.AsyncWebhookAdapter, "request", discord_timing.AsyncWebhookAdapter.request)
    async with aiohttp.ClientSession() as session:
        discord_timing.install(types.SimpleNamespace(http=types.SimpleNamespace(_HTTPClient__session=session)))
        adapter = discord_timing.AsyncWebhookAdapter()
        api.ack = lambda: adapter.create_interaction_response(
            discord.utils.time_snowflake(discord.utils.utcnow()), TOKEN, session=session, type=5)
        yield api
    await runner.cleanup()


@pytest.mark.asyncio
async def test_a_quick_reply_is_added_to_the_command_only(discord_api, lines):
    sample = telemetry.begin("online")
    await discord_api.ack()
    telemetry.finish()
    assert sample.buckets["discord_ack"]["n"] == 1
    assert lines("discord_slow") == []


@pytest.mark.asyncio
async def test_a_slow_reply_shows_where_the_time_went(discord_api, lines, monkeypatch):
    monkeypatch.setattr(discord_timing, "SLOW_ACK_MS", 200)
    discord_api.delay = 0.3
    await discord_api.ack()
    (slow,) = lines("discord_slow")
    assert slow["route"] == "POST " + discord_timing.ACK_PATH
    assert slow["ms"] >= 300 and slow["status"] == 204 and slow["tries"] == 1
    assert {"age_ms", "wait_ms", "dns_ms", "connect_ms"} <= slow.keys()
    assert "error" not in slow


@pytest.mark.asyncio
async def test_a_retried_reply_counts_its_tries(discord_api, lines):
    discord_api.statuses = [502, 204]
    await discord_api.ack()
    (slow,) = lines("discord_slow")
    assert slow["tries"] == 2 and slow["ms"] >= 1000


@pytest.mark.asyncio
async def test_a_failed_reply_is_logged_and_still_raises(discord_api, lines):
    discord_api.statuses = [404]
    with pytest.raises(discord.NotFound):
        await discord_api.ack()
    (slow,) = lines("discord_slow")
    assert slow["status"] == 404 and slow["error"] == "NotFound"


@pytest.mark.asyncio
async def test_the_cog_starts_both_and_stops_the_watcher(monkeypatch):
    monkeypatch.setenv("LATENCY_TELEMETRY", "1")
    installed = []
    monkeypatch.setattr(loop_lag.discord_timing, "install", installed.append)

    async def ready():
        pass

    client = types.SimpleNamespace(wait_until_ready=ready)
    cog = loop_lag.LoopLag(client)
    await asyncio.sleep(0.05)
    assert installed == [client] and cog._watch._thread.is_alive()
    cog.cog_unload()
    await asyncio.to_thread(cog._watch._thread.join, 2)
    assert not cog._watch._thread.is_alive()
