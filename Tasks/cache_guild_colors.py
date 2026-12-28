import asyncio
import datetime
import json
import aiohttp

from discord.ext import tasks, commands

from Helpers.logger import log, INFO, ERROR
from Helpers.database import DB


def _save_guild_colors(guilds):
    db = DB()
    db.connect()
    try:
        db.cursor.execute("""
            INSERT INTO cache_entries (cache_key, data, expires_at, fetch_count)
            VALUES (%s, %s, %s, 1)
            ON CONFLICT (cache_key)
            DO UPDATE SET
                data = EXCLUDED.data,
                created_at = NOW(),
                expires_at = EXCLUDED.expires_at,
                fetch_count = cache_entries.fetch_count + 1,
                last_error = NULL,
                error_count = 0
        """, ('guildColors', json.dumps(guilds), datetime.datetime.fromtimestamp(0, tz=datetime.timezone.utc)))
        db.connection.commit()
    finally:
        db.close()


class CacheGuildColors(commands.Cog):
    def __init__(self, client):
        self.client = client
        self.cache_guild_colors.start()

    def cog_unload(self):
        self.cache_guild_colors.cancel()

    @tasks.loop(hours=1)
    async def cache_guild_colors(self):
        # Guild restriction: no Discord guild interaction — fetches external API data and caches in DB
        if not self.client.is_ready():
            return

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get('https://athena.wynntils.com/cache/get/guildList') as resp:
                    if resp.status != 200:
                        log(ERROR, f"Failed to fetch from Wynntils API: {resp.status}", context="cache_guild_colors")
                        return
                    guilds = await resp.json()

            await asyncio.to_thread(_save_guild_colors, guilds)

            log(INFO, f"Updated cache with {len(guilds)} guilds", context="cache_guild_colors")

        except Exception as e:
            log(ERROR, f"Error: {e}", context="cache_guild_colors")

    @cache_guild_colors.before_loop
    async def before_cache(self):
        await self.client.wait_until_ready()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.cache_guild_colors.is_running():
            self.cache_guild_colors.start()


def setup(client):
    client.add_cog(CacheGuildColors(client))
