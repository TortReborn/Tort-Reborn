import asyncio
import time
from io import BytesIO

import discord
from discord.commands import slash_command
from discord.ext import commands

from Helpers import telemetry
from Helpers.classes import PlayerStats
from Helpers.progress_card import (character_label, is_complete, render_overview_card,
                                   render_progress_card, sorted_characters)
from Helpers.rate_limiter import external_rate_limit
from Helpers.storage import get_background_file

COMPLETIONIST_BG = 7
OVERVIEW = "overview"
VIEW_TIMEOUT = 600
MAX_OPTIONS = 25   # Discord's limit for one select menu


def _png(image, stem: str) -> discord.File:
    buf = BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename=f"{stem}{int(time.time())}.png")


def _overview_file(player) -> discord.File:
    """Blocking: avatar fetch and Pillow."""
    return _png(render_overview_card(player), "progress")


def _character_file(player, ch) -> discord.File:
    """Blocking: avatar fetch and Pillow."""
    return _png(render_progress_card(player, ch), "progress")


def _error(text: str) -> discord.Embed:
    return discord.Embed(title=':no_entry: Something went wrong', description=text, color=0xe33232)


class CharacterSelect(discord.ui.Select):
    def __init__(self, player, selected: str = OVERVIEW):
        options = [discord.SelectOption(label="All characters", value=OVERVIEW,
                                        default=selected == OVERVIEW)]
        for cid, ch in sorted_characters(player.characters)[:MAX_OPTIONS - 1]:
            options.append(discord.SelectOption(label=character_label(ch)[:100], value=cid,
                                                default=selected == cid))
        super().__init__(placeholder="Choose a character", options=options)

    async def callback(self, interaction: discord.Interaction):
        await self.view.show(interaction, self.values[0])


class ProgressView(discord.ui.View):
    """The overview and one card per character, switched with the menu.
    Only the person who ran the command can switch."""

    def __init__(self, player, author_id: int):
        super().__init__(timeout=VIEW_TIMEOUT, disable_on_timeout=True)
        self.player = player
        self.author_id = author_id
        self.add_item(CharacterSelect(player))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Only the person who ran this command can switch characters. Run `/progress` to get your own.",
            ephemeral=True)
        return False

    async def show(self, interaction: discord.Interaction, choice: str):
        await interaction.response.defer()
        ch = self.player.characters.get(choice)
        if ch is None:
            card = await asyncio.to_thread(_overview_file, self.player)
            choice = OVERVIEW
        else:
            card = await asyncio.to_thread(_character_file, self.player, ch)
        # Rebuild the menu so the chosen entry shows as selected.
        self.clear_items()
        self.add_item(CharacterSelect(self.player, choice))
        await interaction.edit_original_response(file=card, attachments=[], view=self)
        if ch is not None:
            await _maybe_unlock_completionist(interaction, self.player, ch)


async def _maybe_unlock_completionist(interaction: discord.Interaction, player, ch):
    """Completionist background: the player's own linked account, opening a
    character at 100% content completion."""
    if not (player.linked and str(interaction.user.id) == str(player.discord) and is_complete(ch)
            and COMPLETIONIST_BG not in player.backgrounds_owned):
        return
    if not await asyncio.to_thread(player.unlock_background, 'Completitionist'):
        return
    player.backgrounds_owned.append(COMPLETIONIST_BG)
    embed = discord.Embed(title=':tada: New background unlocked!',
                          description=f'<@{player.discord}> unlocked the **Completitionist** background!',
                          color=0x34eb40)
    embed.set_thumbnail(url=f"attachment://{COMPLETIONIST_BG}.png")
    bg_file = await asyncio.to_thread(get_background_file, COMPLETIONIST_BG)
    await interaction.followup.send(embed=embed, file=bg_file)


class Progress(commands.Cog):
    def __init__(self, client):
        self.client = client

    @slash_command(
        description="Displays a player's Wynncraft progress, character by character",
        integration_types={discord.IntegrationType.guild_install, discord.IntegrationType.user_install},
        contexts={discord.InteractionContextType.guild, discord.InteractionContextType.bot_dm, discord.InteractionContextType.private_channel},
    )
    @external_rate_limit()
    async def progress(self, ctx: discord.ApplicationContext,
                       name: discord.Option(str, "Player name", required=True)):
        await ctx.defer()
        player = await asyncio.to_thread(PlayerStats, name, 7, False)
        safe_name = discord.utils.escape_markdown(name)
        if player.error:
            await ctx.followup.send(embed=_error(f'Could not find a player with name **{safe_name}**!'),
                                    ephemeral=True)
            return
        if not player.characters:
            # The API sends null when the player hides their characters, and
            # an empty list when there are none.
            if player.characters is None:
                embed = discord.Embed(title=':lock: Characters are private',
                                      description=f"**{safe_name}** keeps their characters private, "
                                                  "so there's no progress to show.",
                                      color=0x8ea3cc)
            else:
                embed = _error(f"**{safe_name}** has no characters yet.")
            await ctx.followup.send(embed=embed, ephemeral=True)
            return

        card = await asyncio.to_thread(_overview_file, player)
        with telemetry.track("discord.send"):
            await ctx.followup.send(file=card, view=ProgressView(player, ctx.author.id))


def setup(client):
    client.add_cog(Progress(client))
