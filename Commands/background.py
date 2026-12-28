
import asyncio

import discord
from discord import SlashCommandGroup, option
from discord.ext import commands
import json

from Helpers.database import DB
from Helpers.variables import HOME_GUILD_IDS

from Helpers.storage import get_background_file


def _public_background_names() -> list[str]:
    db = DB()
    db.connect()
    try:
        db.cursor.execute('SELECT name FROM profile_backgrounds WHERE public = %s', (True,))
        return [row[0] for row in db.cursor.fetchall()]
    finally:
        db.close()


async def get_all_backgrounds(message: discord.AutocompleteContext):
    names = await asyncio.to_thread(_public_background_names)
    return [name for name in names if message.value.lower() in name.lower()]


def _owned_backgrounds(db, user_id: int) -> list[int]:
    """Background ids the user owns, starting with the default everyone has."""
    db.cursor.execute('SELECT owned FROM profile_customization WHERE "user" = %s', (str(user_id),))
    row = db.cursor.fetchone()
    return [0, *(row[0] if row else [])]


def _list_backgrounds(user_id: int, owned_only: bool):
    db = DB()
    db.connect()
    try:
        owned = _owned_backgrounds(db, user_id)
        if owned_only:
            db.cursor.execute('SELECT id, name FROM profile_backgrounds WHERE id = ANY(%s)', (owned,))
        else:
            db.cursor.execute(
                'SELECT id, name FROM profile_backgrounds WHERE id = ANY(%s) OR public = %s', (owned, True)
            )
        return db.cursor.fetchall(), owned
    finally:
        db.close()


def _find_background(user_id: int, name: str):
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT id, public, price, name, description FROM profile_backgrounds WHERE UPPER(name) = UPPER(%s)', (name,)
        )
        return db.cursor.fetchone(), _owned_backgrounds(db, user_id)
    finally:
        db.close()


def _set_active_background(user_id: int, name: str):
    """Returns (background row or None, whether it was set)."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute('SELECT * FROM profile_backgrounds WHERE UPPER(name) = UPPER(%s)', (name,))
        bg = db.cursor.fetchone()
        if not bg:
            return None, False
        owned = _owned_backgrounds(db, user_id)
        if bg[0] not in owned:
            return bg, False
        # Use upsert so first-time users' backgrounds are saved. `owned`
        # is NOT NULL with no default, so it must be supplied on insert;
        # ON CONFLICT only touches `background`, leaving an existing
        # user's owned list untouched.
        db.cursor.execute(
            'INSERT INTO profile_customization ("user", background, owned) VALUES (%s, %s, %s) '
            'ON CONFLICT ("user") DO UPDATE SET background = EXCLUDED.background',
            (str(user_id), bg[0], json.dumps(owned))
        )
        db.connection.commit()
        return bg, True
    finally:
        db.close()


class Background(commands.Cog):
    def __init__(self, client):
        self.client = client

    # Single command group for all background commands
    background_group = SlashCommandGroup('background', 'Background commands', guild_ids=HOME_GUILD_IDS)

    @background_group.command(description="List all available backgrounds")
    async def list(self, message, owned_only: discord.Option(bool, default=False)):
        await message.defer()
        title = 'List of owned profile backgrounds' if owned_only else 'List of available profile backgrounds'
        backgrounds, owned_backgrounds = await asyncio.to_thread(_list_backgrounds, message.author.id, owned_only)
        str_backgrounds = ''
        for bg in backgrounds:
            str_backgrounds += (':white_check_mark: ' if bg[0] in owned_backgrounds else ':white_small_square: ') + f'{bg[1]}\n'

        embed = discord.Embed(title=title, description=str_backgrounds, color=0x3474eb)
        embed.set_footer(text='✅ Owned')
        await message.respond(embed=embed)

    @background_group.command(description="Preview a background")
    @option("background", description="Pick a background to preview", autocomplete=get_all_backgrounds)
    async def preview(self, message, background: str):
        await message.defer()
        bg, owned_backgrounds = await asyncio.to_thread(_find_background, message.author.id, background)
        if not bg:
            embed = discord.Embed(title=':no_entry: Oops! Something did not go as intended.',
                                  description=f'Could not find a background with name `{background}`.\nPlease check your spelling or try again later.',
                                  color=0xe33232)
            await message.respond(embed=embed)
            return

        bg_id = bg[0]
        bg_price = bg[2]
        bg_name = bg[3]
        bg_description = bg[4]

        embed = discord.Embed(title=f'{bg_name} *(preview)*', description=bg_description, color=0x3474eb)

        if bg_price != 0:
            embed.add_field(name='Price', value=str(bg_price))

        if bg_id in owned_backgrounds:
            embed.add_field(name=':white_check_mark: Owned', value=f'You own this background, apply it by using:\n`/background set background:{bg_name}`', inline=False)

        bg_file = await asyncio.to_thread(get_background_file, bg_id)
        embed.set_image(url=f"attachment://{bg_id}.png")

        await message.respond(embed=embed, file=bg_file)

    @background_group.command(name="set", description="Set a background as active")
    @option("background", description="Pick a background to set as your active one.", autocomplete=get_all_backgrounds)
    async def set_background(self, message, background: str):
        await message.defer(ephemeral=True)
        bg, was_set = await asyncio.to_thread(_set_active_background, message.author.id, background)
        if not bg:
            embed = discord.Embed(title=':no_entry: Oops! Something did not go as intended.',
                                  description=f'Could not find a background with name **{background}**.\nPlease check your spelling or try again later.',
                                  color=0xe33232)
            await message.respond(embed=embed)
            return

        bg_id, bg_name = bg[0], bg[1]
        if not was_set:
            embed = discord.Embed(title=':no_entry: Oops! Something did not go as intended.',
                                  description=f'You do not own **{bg_name}** background.\n',
                                  color=0xe33232)
            await message.respond(embed=embed)
            return

        embed = discord.Embed(title=':white_check_mark: Background set!',
                              description=f':frame_photo: **{bg_name}** was set as your active background.',
                              color=0x34eb40)
        bg_file = await asyncio.to_thread(get_background_file, bg_id)
        embed.set_thumbnail(url=f"attachment://{bg_id}.png")
        await message.respond(embed=embed, file=bg_file)

    @commands.Cog.listener()
    async def on_ready(self):
        pass

def setup(client):
    client.add_cog(Background(client))
