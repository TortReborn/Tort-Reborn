"""
Expired and refused interactions are logged in one line, not reported as crashes.
"""

import os
import sys
import types
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.ext import commands

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import Helpers.interaction_errors as ie

# What Discord sends for /snipe log, before the group hands over to its subcommand.
SNIPE_LOG = [{"name": "log", "type": 1, "options": [
    {"name": "hq", "type": 3, "value": "`Detlas`"},
    {"name": "difficulty", "type": 4, "value": 192},
]}]


def not_found(code=10062):
    return discord.NotFound(types.SimpleNamespace(status=404, reason="Not Found"),
                            {"code": code, "message": "Unknown interaction"})


def context(answered=False, options=SNIPE_LOG):
    response = types.SimpleNamespace(is_done=Mock(return_value=answered), send_message=AsyncMock())
    return types.SimpleNamespace(
        command=types.SimpleNamespace(qualified_name="snipe"), author="Ann",
        selected_options=options, interaction=types.SimpleNamespace(response=response))


@pytest.fixture
def logged(monkeypatch):
    lines = []
    monkeypatch.setattr(ie, "log", lambda level, message, **_: lines.append((level, message)))
    return lines


def test_a_subcommand_option_without_a_value_is_described():
    assert ie.describe_options(SNIPE_LOG) == " log hq:'Detlas' difficulty:192"
    assert ie.describe_options([{"name": "list", "type": 1}]) == " list"
    assert ie.describe_options(None) == ""


@pytest.mark.asyncio
async def test_a_refusal_the_check_already_answered_only_logs(logged):
    ctx = context(answered=True)
    assert await ie.handle_expected_command_error(ctx, discord.CheckFailure("no HQ Team role"))
    ctx.interaction.response.send_message.assert_not_awaited()
    assert logged == [(ie.INFO, "/snipe log hq:'Detlas' difficulty:192 by Ann: refused (no HQ Team role)")]


@pytest.mark.asyncio
async def test_a_refusal_nothing_answered_tells_the_user(logged):
    ctx = context()
    assert await ie.handle_expected_command_error(ctx, commands.MissingPermissions(["administrator"]))
    ctx.interaction.response.send_message.assert_awaited_once()
    assert len(logged) == 1


@pytest.mark.asyncio
async def test_a_refusal_that_expires_before_the_reply_is_still_handled(logged):
    ctx = context()
    ctx.interaction.response.send_message.side_effect = not_found()
    assert await ie.handle_expected_command_error(ctx, discord.CheckFailure("no"))


@pytest.mark.asyncio
async def test_an_expired_command_logs_whether_or_not_it_is_wrapped(logged):
    wrapped = discord.ApplicationCommandInvokeError(not_found())
    wrapped.__cause__ = wrapped.original
    assert await ie.handle_expected_command_error(context(), wrapped)
    assert await ie.handle_expected_command_error(context(), not_found())
    assert [level for level, _ in logged] == [ie.WARN, ie.WARN]


@pytest.mark.asyncio
async def test_a_real_error_is_left_for_the_report(logged):
    wrapped = discord.ApplicationCommandInvokeError(KeyError("x"))
    wrapped.__cause__ = wrapped.original
    assert not await ie.handle_expected_command_error(context(), wrapped)
    assert not await ie.handle_expected_command_error(context(), not_found(10008))
    assert logged == []


@pytest.mark.asyncio
async def test_an_expired_click_names_the_button_and_the_user(logged):
    click = types.SimpleNamespace(user="Ann")
    assert ie.handle_expected_view_error(not_found(), discord.ui.Button(label="Reel again"), click)
    assert ie.handle_expected_view_error(not_found(), discord.ui.Button(emoji="🎣", custom_id="reel"), click)
    assert [message.split(" by ")[0] for _, message in logged] == ['"Reel again" click', '"reel" click']


@pytest.mark.asyncio
async def test_a_real_click_error_keeps_its_traceback(logged):
    assert not ie.handle_expected_view_error(
        KeyError("x"), discord.ui.Button(label="Reel"), types.SimpleNamespace(user="Ann"))
    assert logged == []
