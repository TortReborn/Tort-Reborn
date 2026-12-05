import asyncio

import discord
from discord.ext import commands, tasks

from Helpers.database import DB
from Helpers.guild_member_events import event_embed_text
from Helpers.leave_prompts import post_leave_prompts
from Helpers.logger import ERROR, log
from Helpers.variables import GUILD_LOG_CHANNEL_ID, BOT_LOG_CHANNEL_ID, is_home_guild


def database(operation, *args):
    db = DB()
    db.connect()
    try:
        result = operation(db.cursor, *args)
        db.connection.commit()
        return result
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def pending_events(cursor):
    cursor.execute("SELECT to_regclass('guild_member_events') IS NOT NULL")
    if not cursor.fetchone()[0]:
        return []
    cursor.execute("""WITH pending AS (
                        SELECT id FROM guild_member_events
                         WHERE (announced_revision<revision OR NOT actions_processed)
                           AND (delivery_until IS NULL OR delivery_until<now())
                         ORDER BY id LIMIT 20 FOR UPDATE SKIP LOCKED)
                      UPDATE guild_member_events e SET delivery_until=now()+interval '5 minutes'
                       FROM pending p WHERE e.id=p.id
                      RETURNING e.id,e.kind,e.uuid::text,e.ign,e.actor,e.old_rank,e.new_rank,e.observed_at,
                                e.source,e.revision,e.guild_message_id,e.log_message_id,e.actions_processed""")
    fields = [column[0] for column in cursor.description]
    return sorted((dict(zip(fields, row)) for row in cursor.fetchall()), key=lambda event: event['id'])


def save_message(cursor, event_id, destination, message_id):
    column = 'guild_message_id' if destination == 'guild' else 'log_message_id'
    cursor.execute(f"UPDATE guild_member_events SET {column}=%s WHERE id=%s", (message_id, event_id))


def acknowledge(cursor, event_id, revision):
    cursor.execute("UPDATE guild_member_events SET announced_revision=%s,delivery_until=NULL WHERE id=%s",
                   (revision, event_id))


def actions_processed(cursor, event_id):
    cursor.execute("UPDATE guild_member_events SET actions_processed=true WHERE id=%s", (event_id,))


def retry_event(cursor, event_id):
    cursor.execute("UPDATE guild_member_events SET delivery_until=now()+interval '10 seconds' WHERE id=%s", (event_id,))


def clean_kick_list(cursor, uuid):
    cursor.execute("DELETE FROM kick_list WHERE replace(uuid,'-','')=replace(%s,'-','')", (uuid,))


def build_event_embed(event):
    title, detail, actor = event_embed_text(event)
    embed = discord.Embed(title=title, timestamp=event['observed_at'],
                          color=0x00FF00 if event['kind'] == 'join' else 0x0000FF if event['kind'] == 'rank' else 0xFF0000)
    embed.description = f"**{discord.utils.escape_markdown(event['ign'])}**"
    if detail:
        embed.add_field(name='Change' if event['kind'] == 'rank' else 'Details', value=detail, inline=False)
    if actor:
        embed.add_field(name='By', value=discord.utils.escape_markdown(actor), inline=True)
    embed.set_footer(text='Observed in game' if event['source'] == 'verge' else 'Roster update')
    return embed


class GuildMemberEvents(commands.Cog):
    def __init__(self, client):
        self.client = client
        self.events.start()

    def cog_unload(self):
        self.events.cancel()

    @tasks.loop(seconds=2)
    async def events(self):
        try:
            for event in await asyncio.to_thread(database, pending_events):
                try:
                    await self.process(event)
                except Exception as error:
                    await asyncio.to_thread(database, retry_event, event['id'])
                    log(ERROR, f"Event {event['id']}: {type(error).__name__}", context='guild_member_events')
        except Exception as error:
            log(ERROR, type(error).__name__, context='guild_member_events')

    @events.before_loop
    async def ready(self):
        await self.client.wait_until_ready()

    async def process(self, event):
        if not event['actions_processed']:
            if event['kind'] == 'join':
                updater = self.client.get_cog('UpdateMemberData')
                if updater is None:
                    return
                await updater._auto_register_joined_member(event['uuid'], event['ign'])
            elif event['kind'] in ('leave', 'kick', 'departure'):
                from Helpers.recruiting import void_pending_recruit
                from Tasks.kick_list_tracker import refresh_kick_list_message
                await asyncio.to_thread(void_pending_recruit, event['ign'], event['uuid'])
                await asyncio.to_thread(database, clean_kick_list, event['uuid'])
                await refresh_kick_list_message(self.client)
            await asyncio.to_thread(database, actions_processed, event['id'])
        for destination, channel_id in [('guild', GUILD_LOG_CHANNEL_ID), ('log', BOT_LOG_CHANNEL_ID)]:
            channel = self.client.get_channel(channel_id)
            if channel is None or not is_home_guild(channel.guild.id):
                await asyncio.to_thread(database, retry_event, event['id'])
                return
            message_id = event[f'{destination}_message_id']
            embed = build_event_embed(event)
            if message_id:
                try:
                    message = await channel.fetch_message(message_id)
                except discord.NotFound:
                    message = None
                if message is not None:
                    if destination == 'guild' and event['kind'] in ('leave', 'kick', 'departure') and message.embeds:
                        original = message.embeds[0].copy()
                        original.title = embed.title
                        original.timestamp = embed.timestamp
                        for index in reversed(range(len(original.fields))):
                            if original.fields[index].name in ('By', 'Details'):
                                original.remove_field(index)
                        for field in embed.fields:
                            original.add_field(name=field.name, value=field.value, inline=field.inline)
                        original.set_footer(text=embed.footer.text)
                        embed = original
                    await message.edit(embed=embed)
                    continue
            if destination == 'guild' and event['kind'] in ('leave', 'kick', 'departure'):
                ids = await post_leave_prompts(self.client, channel, [(event['uuid'], event['ign'], event['old_rank'])],
                                                fallback_embed=embed, now=event['observed_at'], event=event)
                message_id = ids[0]
            else:
                message_id = (await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())).id
            await asyncio.to_thread(database, save_message, event['id'], destination, message_id)
        await asyncio.to_thread(database, acknowledge, event['id'], event['revision'])


def setup(client):
    client.add_cog(GuildMemberEvents(client))
