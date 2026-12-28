"""Command and button failures that are not faults in the bot.

These get one log line instead of a traceback.
"""

import discord
from discord.ext import commands

from Helpers.logger import log, INFO, WARN
from Helpers.mentions import fence_safe

UNKNOWN_INTERACTION = 10062


def describe_options(options):
    """The chosen options as ' name:value' text.

    A group refused before its subcommand runs still holds the subcommand as an
    option, which has nested options and no value.
    """
    text = ''
    for opt in options or []:
        if 'value' in opt:
            text += f' {opt["name"]}:{fence_safe(opt["value"])}'
        else:
            text += f' {opt["name"]}{describe_options(opt.get("options"))}'
    return text


def is_expired(error):
    """Whether Discord's 3-second window to answer was missed."""
    cause = error.__cause__ if isinstance(error, discord.ApplicationCommandInvokeError) else error
    return isinstance(cause, discord.NotFound) and cause.code == UNKNOWN_INTERACTION


async def handle_expected_command_error(ctx, error):
    """Log an expired or refused command. False means it is a real error."""
    command = f'/{ctx.command.qualified_name}{describe_options(ctx.selected_options)} by {ctx.author}'

    if is_expired(error):
        log(WARN, f'{command}: interaction expired before the bot answered', context='commands')
        return True

    if isinstance(error, (discord.CheckFailure, commands.CheckFailure)):
        log(INFO, f'{command}: refused ({error})', context='commands')
        # Most checks explain themselves; without any reply Discord shows
        # "The application did not respond".
        if not ctx.interaction.response.is_done():
            try:
                await ctx.interaction.response.send_message(
                    ":no_entry: You don't have permission to use this command.", ephemeral=True)
            except discord.HTTPException:
                pass
        return True

    return False


def handle_expected_view_error(error, item, interaction):
    """Log an expired button or menu click. False means it is a real error."""
    if not is_expired(error):
        return False
    name = getattr(item, 'label', None) or getattr(item, 'placeholder', None) or item.custom_id
    log(WARN, f'"{name}" click by {interaction.user}: interaction expired before the bot answered',
        context='views')
    return True
