import asyncio

import discord

from Helpers.database import DB
from Helpers.member_removal import meets_floor

# Same tiers as the website: exec dashboard is Hammerhead+, its senior pages Narwhal+.
EXEC_FLOOR_RANK = 'Hammerhead'
SENIOR_FLOOR_RANK = 'Narwhal'


def _linked_rank(discord_id: int) -> str | None:
    db = DB()
    db.connect()
    try:
        db.cursor.execute("SELECT rank FROM discord_links WHERE discord_id = %s", (int(discord_id),))
        row = db.cursor.fetchone()
        return row[0] if row else None
    finally:
        db.close()


async def has_rank_floor(discord_id: int, floor: str = EXEC_FLOOR_RANK) -> bool:
    """True if this Discord user's linked TAq rank is at or above ``floor``."""
    rank = await asyncio.to_thread(_linked_rank, discord_id)
    return meets_floor(rank, floor)


async def require_executive(ctx: discord.ApplicationContext, floor: str = EXEC_FLOOR_RANK) -> bool:
    """True if the caller's linked TAq rank is at or above ``floor``; otherwise replies
    privately and returns False.

    Call before ctx.defer() so the refusal can be ephemeral.
    """
    if await has_rank_floor(ctx.author.id, floor):
        return True
    await ctx.respond(f"This command needs the TAq rank {floor} or higher.", ephemeral=True)
    return False
