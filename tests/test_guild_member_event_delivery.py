import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import discord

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

    guild_channel, log_channel = Channel(100), Channel(200)
    writes = []
    monkeypatch.setattr(events, 'database', lambda operation, *args: writes.append((operation.__name__, args)))
    monkeypatch.setattr(events, 'is_home_guild', lambda identity: True)
    monkeypatch.setattr(events, 'GUILD_LOG_CHANNEL_ID', 1)
    monkeypatch.setattr(events, 'BOT_LOG_CHANNEL_ID', 2)

    async def leave_prompt(client, channel, leavers, **kwargs):
        embed = discord.Embed(title='Guild Member Departed')
        embed.add_field(name='Rank', value='Angler')
        embed.add_field(name='Discord', value='Linked')
        embed.add_field(name='Honorifics on record', value='none')
        message = await channel.send(embed=embed)
        return [message.id]

    monkeypatch.setattr(events, 'post_leave_prompts', leave_prompt)
    worker = events.GuildMemberEvents.__new__(events.GuildMemberEvents)
    worker.client = SimpleNamespace(get_channel=lambda identity: {1: guild_channel, 2: log_channel}[identity])
    event = {'id': 5, 'uuid': '00000000-0000-0000-0000-000000000001', 'ign': 'Member',
             'kind': 'departure', 'actor': None, 'old_rank': None, 'new_rank': None,
             'source': 'api_poll', 'observed_at': datetime.now(timezone.utc), 'revision': 1,
             'guild_message_id': None, 'log_message_id': None, 'actions_processed': True}
    asyncio.run(worker.process(event))
    assert guild_channel.sent == 1 and log_channel.sent == 1
    assert ('save_message', (5, 'guild', 100)) in writes
    assert ('save_message', (5, 'log', 200)) in writes

    event.update(kind='kick', actor='Chief', source='verge', revision=2, guild_message_id=100, log_message_id=200)
    asyncio.run(worker.process(event))
    assert guild_channel.sent == 1 and log_channel.sent == 1
    edited = guild_channel.messages[100].embeds[0]
    assert edited.title == 'Guild Member Kicked'
    assert {field.name: field.value for field in edited.fields} == {
        'Rank': 'Angler', 'Discord': 'Linked', 'Honorifics on record': 'none', 'By': 'Chief',
    }
    assert all('view' not in edit for edit in guild_channel.messages[100].edits)
    assert ('acknowledge', (5, 2)) in writes
