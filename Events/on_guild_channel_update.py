import asyncio
import json

import discord
from discord.ext import commands

from Helpers.app_expiry import expire_if_never_joined
from Helpers.database import DB
from Helpers.embed_updater import update_web_poll_embed
from Helpers.variables import CLOSED_CATEGORY_NAME, INVITED_CATEGORY_NAME, is_home_guild

INVITED_STATUS = ":green_circle: Invited"


def reopen_accepted_ticket(channel_id):
    """Clear the closed state of an accepted application. Without this the ticket
    counts as closed while sitting in Invited, so auto-close never moves it back.
    Returns whether a ticket was reopened."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            """UPDATE applications SET closed_at = NULL, poll_status = %s
                WHERE channel_id = %s AND status = 'accepted'
                  AND closed_at IS NOT NULL AND transcribed_at IS NULL""",
            (INVITED_STATUS, channel_id),
        )
        reopened = db.cursor.rowcount > 0
        db.connection.commit()
        return reopened
    finally:
        db.close()


class OnGuildChannelUpdate(commands.Cog):
    def __init__(self, client: discord.Client):
        self.client = client

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.TextChannel, after: discord.TextChannel):
        # Ignore channel updates from external (non-home) guilds
        if not is_home_guild(after.guild.id):
            return

        before_cat = getattr(before, 'category', None)
        after_cat = getattr(after, 'category', None)
        moved_to_closed = (
            after_cat and after_cat.name == CLOSED_CATEGORY_NAME
            and (not before_cat or before_cat.name != CLOSED_CATEGORY_NAME)
        )

        if (before_cat and before_cat.name == CLOSED_CATEGORY_NAME
                and after_cat and after_cat.name == INVITED_CATEGORY_NAME):
            if await asyncio.to_thread(reopen_accepted_ticket, after.id):
                await update_web_poll_embed(self.client, after.id, INVITED_STATUS, 0x3ED63E)
            return

        if not moved_to_closed:
            return

        # When a ticket arrives in Closed Applications, rename based on app type and decision
        db = DB(); db.connect()
        db.cursor.execute(
            "SELECT application_type, status, id, answers, app_number FROM applications WHERE channel_id = %s",
            (after.id,)
        )
        row = db.cursor.fetchone()
        db.close()

        if not row:
            return

        app_type, status, app_id, answers, app_number = row

        # Record when the ticket was first closed (drives auto-transcribe timing),
        # and retire an accepted guild application whose applicant never joined
        # so it stops counting as a pending join on the website (TAQ-77).
        db = DB(); db.connect()
        try:
            db.cursor.execute(
                "UPDATE applications SET closed_at = NOW() WHERE channel_id = %s AND closed_at IS NULL",
                (after.id,),
            )
            expire_if_never_joined(db.cursor, app_id, app_type, status)
            db.connection.commit()
        finally:
            db.close()
        if isinstance(answers, str):
            answers = json.loads(answers)
        ign = (answers.get("ign") or "").strip()
        display_number = app_number if app_number is not None else app_id

        if status == "accepted":
            new_name = f"accepted-{display_number}-{ign}" if app_type == "guild" else f"c-accepted-{display_number}-{ign}"
        elif status == "denied":
            new_name = f"denied-{display_number}-{ign}" if app_type == "guild" else f"c-denied-{display_number}-{ign}"
        else:
            new_name = None

        if new_name and new_name != after.name:
            try:
                await after.edit(name=new_name)
            except Exception:
                pass

        # The rename can wait on a rate limit, long enough for the ticket to be reopened.
        current = self.client.get_channel(after.id)
        current_cat = getattr(current, 'category', None)
        if current_cat and current_cat.name != CLOSED_CATEGORY_NAME:
            return
        await update_web_poll_embed(self.client, after.id, ":red_circle: Closed", 0xD93232)

    @commands.Cog.listener()
    async def on_ready(self):
        pass


def setup(client):
    client.add_cog(OnGuildChannelUpdate(client))
