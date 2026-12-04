import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from Tasks import sync_discord_colors


GUILD_ID = 1


def make_cog(chunk_requests):
    cog = sync_discord_colors.SyncDiscordColors.__new__(sync_discord_colors.SyncDiscordColors)
    cog.client = SimpleNamespace(_connection=SimpleNamespace(_chunk_requests=chunk_requests))
    return cog


def make_guild(chunk):
    return SimpleNamespace(id=GUILD_ID, chunked=False, chunk=chunk, get_member=lambda _id: None)


def test_hung_chunk_times_out_and_drops_the_stale_request(monkeypatch):
    monkeypatch.setattr(sync_discord_colors, "CHUNK_TIMEOUT_SECONDS", 0.01)
    stored_colors = MagicMock(return_value={})
    monkeypatch.setattr(sync_discord_colors, "stored_colors", stored_colors)
    chunk_requests = {GUILD_ID: object()}
    cog = make_cog(chunk_requests)

    async def never_answers():
        await asyncio.Event().wait()

    asyncio.run(cog._sync_members(make_guild(never_answers)))

    assert GUILD_ID not in chunk_requests
    stored_colors.assert_not_called()


def test_completed_chunk_continues_to_member_sync(monkeypatch):
    stored_colors = MagicMock(return_value={})
    monkeypatch.setattr(sync_discord_colors, "stored_colors", stored_colors)
    cog = make_cog({})

    async def answers():
        return None

    asyncio.run(cog._sync_members(make_guild(answers)))

    stored_colors.assert_called_once()
