import asyncio
import time
from io import BytesIO

import discord
from discord.commands import slash_command
from discord.ext import commands

from Helpers import telemetry
from Helpers.classes import PlayerStats
from Helpers.functions import getPlayerProfileDatav3
from Helpers.progress_card import (character_label, is_complete, pick_character,
                                   render_progress_card, sorted_characters)
from Helpers.rate_limiter import external_rate_limit
from Helpers.storage import get_background_file

COMPLETIONIST_BG = 7
# Autocomplete must answer within 3 seconds; a player's characters are kept
# for a minute so each keystroke doesn't refetch the profile.
CHOICES_TTL = 60
CHOICES_WAIT = 2.5
_characters: dict = {}


def _fetch_characters(name: str) -> dict:
    """The player's characters by id, cached. Blocking."""
    key = name.lower()
    hit = _characters.get(key)
    if hit and time.monotonic() - hit[0] < CHOICES_TTL:
        return hit[1]
    pdata = getPlayerProfileDatav3(name)
    chars = (pdata or {}).get("characters") or {}
    _characters[key] = (time.monotonic(), chars)
    return chars


async def character_choices(ctx: discord.AutocompleteContext):
    """The characters of the player named in the same command, most complete
    first, filtered by what has been typed."""
    name = (ctx.options.get("name") or "").strip()
    if not name:
        return []
    try:
        # A slow API answers nothing now; the cache is still filled for the
        # next keystroke.
        chars = await asyncio.wait_for(asyncio.to_thread(_fetch_characters, name), CHOICES_WAIT)
    except asyncio.TimeoutError:
        return []
    typed = (ctx.value or "").lower()
    choices = []
    for cid, ch in sorted_characters(chars):
        label = character_label(ch)
        if typed in label.lower():
            choices.append(discord.OptionChoice(name=label[:100], value=cid))
    return choices[:25]


def _card_file(player, ch) -> discord.File:
    """Render the card to a PNG attachment. Blocking."""
    card = render_progress_card(player, ch)
    buf = BytesIO()
    card.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename=f"progress{int(time.time())}.png")


def _error(text: str) -> discord.Embed:
    return discord.Embed(title=':no_entry: Something went wrong', description=text, color=0xe33232)


class Progress(commands.Cog):
    def __init__(self, client):
        self.client = client

    @slash_command(
        description="Displays a character's Wynncraft progress",
        integration_types={discord.IntegrationType.guild_install, discord.IntegrationType.user_install},
        contexts={discord.InteractionContextType.guild, discord.InteractionContextType.bot_dm, discord.InteractionContextType.private_channel},
    )
    @external_rate_limit()
    async def progress(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Player name", required=True),
        character: discord.Option(str, "Character; defaults to the most complete one",
                                   required=False, default=None, autocomplete=character_choices),
    ):
        await ctx.defer()
        player = await asyncio.to_thread(PlayerStats, name, 7, False)
        safe_name = discord.utils.escape_markdown(name)
        if player.error:
            await ctx.followup.send(embed=_error(f'Could not find a player with name **{safe_name}**!'),
                                    ephemeral=True)
            return

        picked = pick_character(player.characters, character)
        if picked is None:
            if not player.characters:
                text = f"**{safe_name}** has no characters to show, or their profile is private."
            else:
                text = (f"**{safe_name}** has no character called "
                        f"**{discord.utils.escape_markdown(character)}**.")
            await ctx.followup.send(embed=_error(text), ephemeral=True)
            return

        _, ch = picked
        card = await asyncio.to_thread(_card_file, player, ch)
        with telemetry.track("discord.send"):
            await ctx.followup.send(file=card)

        # Completionist background: the player's own linked account, on a
        # character at 100% content completion.
        if (player.linked and str(ctx.author.id) == str(player.discord) and is_complete(ch)
                and COMPLETIONIST_BG not in player.backgrounds_owned):
            unlocked = await asyncio.to_thread(player.unlock_background, 'Completitionist')
            if unlocked:
                embed = discord.Embed(title=':tada: New background unlocked!',
                                      description=f'<@{player.discord}> unlocked the **Completitionist** background!',
                                      color=0x34eb40)
                embed.set_thumbnail(url=f"attachment://{COMPLETIONIST_BG}.png")
                bg_file = await asyncio.to_thread(get_background_file, COMPLETIONIST_BG)
                await ctx.followup.send(embed=embed, file=bg_file)


def setup(client):
    client.add_cog(Progress(client))
