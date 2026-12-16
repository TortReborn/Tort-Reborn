import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from Tasks import guild_member_events as events


def test_late_kick_details_edit_the_existing_leave_prompt_and_keep_its_controls(monkeypatch):
    class Message:
        def __init__(self, identity, embed):
            self.id = identity
            self.embeds = [embed]
            self.edits = []

        async def edit(self, **kwargs):
            self.edits.append(kwargs)
            self.embeds = [kwargs['embed']]

    class Channel:
        guild = SimpleNamespace(id=1)

        def __init__(self, identity):
            self.identity = identity
            self.messages = {}
            self.sent = 0

        async def send(self, **kwargs):
            self.sent += 1
            message = Message(self.identity, kwargs['embed'])
            self.messages[message.id] = message
            return message

        async def fetch_message(self, identity):
            return self.messages[identity]

    guild_channel = Channel(100)
    writes = []
    monkeypatch.setattr(events, 'database', lambda operation, *args: writes.append((operation.__name__, args)))
    monkeypatch.setattr(events, 'is_home_guild', lambda identity: identity == 1)
    monkeypatch.setattr(events, 'GUILD_LOG_CHANNEL_ID', 1)

    async def leave_prompt(client, channel, leavers, **kwargs):
        embed = discord.Embed(title='Guild Member Departed')
        embed.add_field(name='Rank', value='Angler')
        embed.add_field(name='Discord', value='Linked')
        embed.add_field(name='Honorifics on record', value='none')
        message = await channel.send(embed=embed)
        return [message.id]

    monkeypatch.setattr(events, 'post_leave_prompts', leave_prompt)
    worker = events.GuildMemberEvents.__new__(events.GuildMemberEvents)
    worker.client = SimpleNamespace(get_channel=lambda identity: {1: guild_channel}[identity])
    event = {'id': 5, 'uuid': '00000000-0000-0000-0000-000000000001', 'ign': 'Member',
             'kind': 'departure', 'actor': None, 'old_rank': None, 'new_rank': None,
             'source': 'api_poll', 'observed_at': datetime.now(timezone.utc), 'revision': 1,
             'guild_message_id': None, 'actions_processed': True}
    asyncio.run(worker.process(event))
    assert guild_channel.sent == 1
    assert writes == [('save_message', (5, 100)), ('acknowledge', (5, 1))]

    event.update(kind='kick', actor='Chief', source='verge', revision=2, guild_message_id=100)
    asyncio.run(worker.process(event))
    assert guild_channel.sent == 1
    edited = guild_channel.messages[100].embeds[0]
    assert edited.title == 'Guild Member Kicked'
    assert {field.name: field.value for field in edited.fields} == {
        'Rank': 'Angler', 'Discord': 'Linked', 'Honorifics on record': 'none', 'By': 'Chief',
    }
    assert all('view' not in edit for edit in guild_channel.messages[100].edits)
    assert ('acknowledge', (5, 2)) in writes


@pytest.mark.parametrize('guild_channel', [None, SimpleNamespace(guild=SimpleNamespace(id=3))])
def test_missing_or_untrusted_guild_log_retries_without_acknowledging(monkeypatch, guild_channel):
    writes = []
    log_channel = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(events, 'database', lambda operation, *args: writes.append((operation.__name__, args)))
    monkeypatch.setattr(events, 'is_home_guild', lambda identity: identity == 1)
    monkeypatch.setattr(events, 'GUILD_LOG_CHANNEL_ID', 1)
    worker = events.GuildMemberEvents.__new__(events.GuildMemberEvents)
    worker.client = SimpleNamespace(get_channel=lambda identity: {1: guild_channel, 2: log_channel}[identity])
    asyncio.run(worker.process({'id': 5, 'actions_processed': True}))
    assert writes == [('retry_event', (5,))]
    log_channel.send.assert_not_awaited()


@pytest.mark.parametrize('secondary_available', [False, True])
def test_secondary_logging_cannot_block_consecutive_guild_events(monkeypatch, secondary_available):
    guild_channel = SimpleNamespace(guild=SimpleNamespace(id=1), send=AsyncMock(return_value=SimpleNamespace(id=100)))
    secondary = SimpleNamespace(send=AsyncMock(side_effect=RuntimeError('Secondary logging failed')))
    channels = {1: guild_channel, 2: secondary if secondary_available else None}
    requested = []
    writes = []
    monkeypatch.setattr(events, 'database', lambda operation, *args: writes.append((operation.__name__, args)))
    monkeypatch.setattr(events, 'is_home_guild', lambda identity: identity == 1)
    monkeypatch.setattr(events, 'GUILD_LOG_CHANNEL_ID', 1)

    def get_channel(identity):
        requested.append(identity)
        return channels[identity]

    worker = events.GuildMemberEvents.__new__(events.GuildMemberEvents)
    worker.client = SimpleNamespace(get_channel=get_channel)
    for event_id in (5, 6):
        asyncio.run(worker.process({
            'id': event_id, 'kind': 'rank', 'ign': 'Member', 'actor': 'Chief',
            'old_rank': 'RECRUIT', 'new_rank': 'CAPTAIN', 'source': 'verge',
            'observed_at': datetime.now(timezone.utc), 'revision': 1,
            'guild_message_id': None, 'actions_processed': True,
        }))
    assert requested == [1, 1]
    assert guild_channel.send.await_count == 2
    assert writes == [
        ('save_message', (5, 100)), ('acknowledge', (5, 1)),
        ('save_message', (6, 100)), ('acknowledge', (6, 1)),
    ]
    secondary.send.assert_not_awaited()


def test_guild_log_delivery_failure_still_retries_the_event(monkeypatch):
    event = {'id': 5, 'kind': 'rank', 'ign': 'Member', 'actor': 'Chief',
             'old_rank': 'RECRUIT', 'new_rank': 'CAPTAIN', 'source': 'verge',
             'observed_at': datetime.now(timezone.utc), 'revision': 1,
             'guild_message_id': None, 'actions_processed': True}
    guild_channel = SimpleNamespace(guild=SimpleNamespace(id=1), send=AsyncMock(side_effect=OSError()))
    writes = []

    def database(operation, *args):
        if operation is events.pending_events:
            return [event]
        writes.append((operation.__name__, args))

    monkeypatch.setattr(events, 'database', database)
    monkeypatch.setattr(events, 'is_home_guild', lambda identity: identity == 1)
    worker = events.GuildMemberEvents.__new__(events.GuildMemberEvents)
    worker.client = SimpleNamespace(get_channel=lambda identity: guild_channel)
    asyncio.run(worker.events())
    assert writes == [('retry_event', (5,))]
