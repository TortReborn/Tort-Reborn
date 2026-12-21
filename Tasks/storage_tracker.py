import asyncio

import discord
from discord.ext import tasks, commands

from Helpers.database import DB
from Helpers.logger import log, ERROR
from Helpers.variables import STORAGE_TRACKER_CHANNEL_ID, is_home_guild

MESSAGE_ID_SETTING = "storage_tracker_message_id"
RESOURCES = (
    ("Tomes", "tomes"),
    ("Emeralds", "emeralds"),
    ("Aspects", "aspects"),
)


def _fetch_storage_sync() -> dict | None:
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            "SELECT tomes_current, tomes_max, emeralds_current, emeralds_max, "
            "aspects_current, aspects_max, reporter_name, reported_at "
            "FROM guild_storage_state"
        )
        row = db.cursor.fetchone()
    finally:
        db.close()
    if row is None:
        return None
    return {
        "tomes": (row[0], row[1]),
        "emeralds": (row[2], row[3]),
        "aspects": (row[4], row[5]),
        "reporter": row[6],
        "reported_at": row[7],
    }


def _get_setting_sync(key: str) -> str | None:
    db = DB()
    db.connect()
    try:
        db.cursor.execute("SELECT value FROM bot_settings WHERE key = %s", (key,))
        row = db.cursor.fetchone()
        return row[0] if row else None
    finally:
        db.close()


def _set_setting_sync(key: str, value: str):
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            "INSERT INTO bot_settings (key, value) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, value),
        )
        db.connection.commit()
    finally:
        db.close()


def build_storage_embed(storage: dict | None) -> discord.Embed:
    embed = discord.Embed(title="Guild Storage", color=0x2ECC71)
    if storage is None:
        embed.description = "No storage report yet."
        return embed

    for label, key in RESOURCES:
        current, maximum = storage[key]
        percent = current * 100 / maximum
        embed.add_field(name=label, value=f"{current:,} / {maximum:,} ({percent:.0f}%)", inline=False)

    stamp = int(storage["reported_at"].timestamp())
    embed.add_field(name="Last scan", value=f"<t:{stamp}:R> by {storage['reporter']}", inline=False)
    return embed


_NOT_SHOWN = object()


class StorageTracker(commands.Cog):
    def __init__(self, client: discord.Bot):
        self.client = client
        self._shown_reported_at = _NOT_SHOWN

    @tasks.loop(minutes=2)
    async def storage_loop(self):
        try:
            await self._update_message()
        except Exception as e:
            log(ERROR, f"error: {e!r}", context="storage_tracker")

    async def _update_message(self):
        if STORAGE_TRACKER_CHANNEL_ID is None:
            return
        channel = self.client.get_channel(STORAGE_TRACKER_CHANNEL_ID)
        if channel is None:
            return
        if not channel.guild or not is_home_guild(channel.guild.id):
            log(ERROR, f"Storage tracker channel {STORAGE_TRACKER_CHANNEL_ID} not in home guild - skipping", context="storage_tracker")
            return

        storage = await asyncio.to_thread(_fetch_storage_sync)
        reported_at = storage["reported_at"] if storage else None
        if reported_at == self._shown_reported_at:
            return

        embed = build_storage_embed(storage)
        raw_id = await asyncio.to_thread(_get_setting_sync, MESSAGE_ID_SETTING)
        message_id = int(raw_id) if raw_id else None

        if message_id:
            try:
                msg = await channel.fetch_message(message_id)
                await msg.edit(embed=embed)
                self._remember(storage)
                return
            except discord.NotFound:
                pass
            except Exception as e:
                log(ERROR, f"Failed to edit storage message: {e!r}", context="storage_tracker")
                return

        msg = await channel.send(embed=embed)
        await asyncio.to_thread(_set_setting_sync, MESSAGE_ID_SETTING, str(msg.id))
        self._remember(storage)

    def _remember(self, storage: dict | None):
        self._shown_reported_at = storage["reported_at"] if storage else None

    @storage_loop.before_loop
    async def before_loop(self):
        await self.client.wait_until_ready()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.storage_loop.is_running():
            self.storage_loop.start()


def setup(client):
    client.add_cog(StorageTracker(client))
