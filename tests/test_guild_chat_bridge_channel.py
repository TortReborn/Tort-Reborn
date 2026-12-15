from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import Tasks.guild_chat_bridge as bridge_module
from Tasks.guild_chat_bridge import GuildChatBridge


@pytest.mark.asyncio
async def test_channel_sync_preserves_other_overrides_and_permission_bits():
    roles = [
        SimpleNamespace(id=bridge_module.BRIDGE_MEMBER_ROLE_ID, name="Member"),
        SimpleNamespace(id=bridge_module.DISHONORED_FISH_ROLE_ID, name="Dishonored Fish"),
        SimpleNamespace(id=3, name="Honored Fish"),
        SimpleNamespace(id=4, name="Retired Chief"),
        SimpleNamespace(id=5, name="Other"),
    ]
    overwrites = {
        role.id: discord.PermissionOverwrite(send_messages=False, attach_files=True)
        for role in roles
    }
    overwrites[roles[1].id].view_channel = True
    overwrites[5].manage_messages = True
    before = {role_id: dict(overwrite) for role_id, overwrite in overwrites.items()}
    guild = SimpleNamespace(roles=roles, get_role=lambda role_id: next(
        (role for role in roles if role.id == role_id), None,
    ))

    async def set_permissions(role, *, overwrite, reason):
        overwrites[role.id] = overwrite

    channel = SimpleNamespace(
        guild=guild,
        topic="Copied topic",
        category_id=10,
        edit=AsyncMock(),
        overwrites_for=lambda role: discord.PermissionOverwrite(**dict(overwrites[role.id])),
        set_permissions=AsyncMock(side_effect=set_permissions),
    )
    bridge = GuildChatBridge.__new__(GuildChatBridge)
    bridge._position_anchor_channel = lambda: SimpleNamespace(category_id=10, position=2)

    await bridge._place_bridge_channel(channel)

    assert channel.edit.call_args_list[0].kwargs == {
        "topic": "Ingame guild chat bridge! Use Verge if you want your messages from ingame to be relayed here",
        "reason": "Sync guild chat bridge channel",
    }
    assert channel.edit.call_args_list[1].kwargs["position"] == 3
    assert channel.set_permissions.call_count == 4
    for role, visible in zip(roles, (True, False, False, False)):
        assert overwrites[role.id].view_channel is visible
        after = dict(overwrites[role.id])
        after["view_channel"] = before[role.id]["view_channel"]
        assert after == before[role.id]
    assert dict(overwrites[5]) == before[5]

    channel.topic = bridge_module.BRIDGE_CHANNEL_TOPIC
    channel.edit.reset_mock()
    channel.set_permissions.reset_mock()
    await bridge._place_bridge_channel(channel)
    channel.set_permissions.assert_not_called()
    channel.edit.assert_awaited_once_with(position=3, reason="Place guild chat bridge channel below guild-general")


@pytest.mark.asyncio
async def test_channel_creation_uses_own_topic_without_cloning(monkeypatch):
    monkeypatch.setattr(bridge_module, "CHANNEL_MANAGEMENT_ENABLED", True)
    channel = SimpleNamespace(name=bridge_module.BRIDGE_CHANNEL_NAME)
    guild = SimpleNamespace(create_text_channel=AsyncMock(return_value=channel))
    anchor = SimpleNamespace(category=object())
    bridge = GuildChatBridge.__new__(GuildChatBridge)
    bridge.client = SimpleNamespace(get_guild=lambda _: guild)
    bridge._channel = lambda: None
    bridge._named_channel = lambda: None
    bridge._position_anchor_channel = lambda: anchor
    bridge._place_bridge_channel = AsyncMock()

    assert await bridge._ensure_bridge_channel() is channel
    guild.create_text_channel.assert_awaited_once_with(
        bridge_module.BRIDGE_CHANNEL_NAME,
        category=anchor.category,
        topic=bridge_module.BRIDGE_CHANNEL_TOPIC,
        reason="Create guild chat bridge channel",
    )
    bridge._place_bridge_channel.assert_awaited_once_with(channel)
