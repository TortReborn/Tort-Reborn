import discord

from Helpers.variables import EXECUTIVE_ROLE_ID


async def require_executive(ctx: discord.ApplicationContext) -> bool:
    """True if the caller holds the Executive role; otherwise replies privately and returns False.

    Call before ctx.defer() so the refusal can be ephemeral.
    """
    roles = getattr(ctx.author, "roles", None) or []
    if any(role.id == EXECUTIVE_ROLE_ID for role in roles):
        return True
    await ctx.respond("You need the Executive role to use this command.", ephemeral=True)
    return False
