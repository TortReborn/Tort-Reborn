"""Card collection commands for the main guild.

The loop: /reel pulls cards and every pull pays pearls, duplicates included;
pearls buy star fusion and tank upgrades. Wishes bias which legendary or
fabled you land. Nothing here touches shells; the two economies never meet.
"""

import asyncio
import uuid
from dataclasses import dataclass

import discord
from discord.commands import SlashCommandGroup, slash_command
from discord.ext import commands

from Helpers import card_copy as ctext
from Helpers import card_list_render as cardlist
from Helpers import card_panels as panels
from Helpers import card_theme
from Helpers import cards as cardlib
from Helpers.card_render import card_file, spread_file
from Helpers.logger import ERROR, SYSTEM, log
from Helpers.pagination import (LazyImagePaginator, add_paginator_buttons,
                                respond_paginator)
from Helpers.variables import CARD_PING_ROLE_ID, TAQ_GUILD_IDS

POOL_PER_PAGE = 20

# /tank admin set-channel is deliberately exempt from the channel check. It is
# the command that fixes a wrong setting, so gating it behind the setting would
# lock the guild out of its own configuration.
CHANNEL_EXEMPT = {"set-channel"}
HISTORY_LINES = 12   # session pulls listed above the current card


class WrongCardChannel(discord.CheckFailure):
    """Raised when a card command is used outside the configured channel."""

    def __init__(self, channel_id: int):
        self.channel_id = channel_id
        super().__init__(f"Use <#{channel_id}>")


async def _channel_allowed(ctx: discord.ApplicationContext) -> bool:
    """Card commands run in one channel per guild, once one is configured."""
    if ctx.guild is None:
        return True
    if ctx.command is not None and ctx.command.name in CHANNEL_EXEMPT:
        return True
    wanted = await asyncio.to_thread(cardlib.db_get_card_channel, ctx.guild.id)
    if wanted is None or ctx.channel_id == wanted:
        return True
    raise WrongCardChannel(wanted)


async def _channel_error(ctx: discord.ApplicationContext, error: Exception):
    """Answer a wrong-channel attempt quietly instead of as a crash."""
    if not isinstance(error, WrongCardChannel):
        raise error
    embed = _notice(f"Use <#{error.channel_id}>")
    try:
        if ctx.response.is_done():
            await ctx.followup.send(embed=embed, ephemeral=True)
        else:
            await ctx.respond(embed=embed, ephemeral=True)
    except discord.HTTPException:
        pass


def _tier_label(tier: str) -> str:
    return ctext.tier_label(tier)


def _tier_of(card: dict | None) -> str:
    """The tier a card sorts and filters under; member cards are their own."""
    if not card:
        return ""
    return "member" if card.get("member") else card["tier"]


# One filter list for every command that narrows by tier, member cards first.
TIER_CHOICES = [discord.OptionChoice(_tier_label(t), t)
                for t in cardlib.TIER_ORDER]
LEADERBOARD_SIZE = 15
OWNERS_SHOWN = 20      # /card owners lists this many holders before "+N more"

# Drawn-table layouts. The panel's content runs from x=38 to x=962.
_Col = panels.Col
SET_COLS = [_Col("", 60, kind="check"),
            _Col("SET", 100, width=360),
            _Col("PROGRESS", 490, kind="bar", width=220),
            _Col("OWNED", 790, "ma"),
            _Col("RATING", 905, "ma")]
LEADERBOARD_COLS = [_Col("#", 62, "ma"),
                    _Col("PLAYER", 110, width=300),
                    _Col("RATING", 480, "ma"),
                    _Col("CARDS", 600, "ma"),
                    _Col("SETS", 710, "ma"),
                    _Col(ctext.LIMITED.upper(), 815, "ma"),
                    _Col("COPIES", 915, "ma")]
OWNER_COLS = [_Col("#", 62, "ma"),
              _Col("PLAYER", 110, width=450),
              _Col("COPIES", 680, "ma"),
              _Col("BEST", 850, kind="stars")]


def _places(rows: list, key) -> list[int]:
    """Shared places: rows that tie on key share a number, as on the board."""
    places, place = [], 0
    for i, row in enumerate(rows):
        if i == 0 or key(row) != key(rows[i - 1]):
            place = i + 1
        places.append(place)
    return places
# A Limited card's holder follows its name ("Viola, Held by Thundderr"), so
# the plain cards that make up most of the list carry no empty column.
POOL_COLS = [_Col("RARITY", cardlist.BADGE_X, kind="badge"),
             _Col("CARD", cardlist.NAME_X, width=640),
             _Col("OWNED", 900, kind="check")]


def _notice(text: str) -> discord.Embed:
    """A short service reply — errors, empties, confirmations — as an embed,
    so every answer the bot gives shares one look."""
    return discord.Embed(description=text, color=ctext.ACCENT)


async def _send_table(ctx, stem: str, title: str, stats: list,
                      cols: list, rows: list, *, note: str | None = None,
                      per_page: int = panels.ROWS_PER_PAGE,
                      ephemeral: bool = False, name_title: bool = False):
    """Send a drawn table, paged lazily when it runs past one page."""
    def render(index):
        return panels.table_file(stem, title, stats, cols, rows, index, note,
                                 per_page=per_page, name_title=name_title)

    total = panels.page_count(rows, per_page)
    if total == 1:
        return await ctx.followup.send(
            ephemeral=ephemeral,
            file=await asyncio.to_thread(render, 0))
    paginator = LazyImagePaginator(total, render, timeout=180)
    add_paginator_buttons(paginator)
    await paginator.prepare()
    await respond_paginator(paginator, ctx.interaction)


def _wish_rows(wishes: list) -> list:
    rows = []
    for slug in wishes:
        c = cardlib.get_card(slug)
        if c:
            rows.append([c["tier"], (c["name"], panels.tier_color(c["tier"]))])
    return rows


async def _names(ctx, user_ids) -> dict[int, str]:
    """Names to draw on an image, which cannot carry mentions.

    The linked IGN wherever there is one, so every screen names players the
    same way. Unlinked players get their Discord name, or the bare id when the
    bot cannot see them at all.
    """
    ids = list(dict.fromkeys(user_ids))
    names = await asyncio.to_thread(cardlib.db_get_igns, ids) if ids else {}
    for uid in ids:
        if uid not in names:
            member = ctx.guild.get_member(uid) if ctx.guild else None
            user = member or ctx.bot.get_user(uid)
            names[uid] = user.display_name if user else f"User {uid}"
    return names


async def _name(ctx, user) -> str:
    """One player's name for an image: the linked IGN, else the Discord name."""
    igns = await asyncio.to_thread(cardlib.db_get_igns, [user.id])
    return igns.get(user.id) or user.display_name


def _stars(n: int) -> str:
    return "★" * n if n > 1 else ""


def _resolve(name: str) -> dict | None:
    """Find a card by display name across the set and the minted member cards."""
    wanted = name.strip().lower()
    for c in cardlib.load_card_set()["cards"]:
        if c["name"].lower() == wanted:
            return c
    for c in cardlib.db_get_member_cards().values():
        if c["name"].lower() == wanted:
            return c
    return None


def _level_label(card: dict, star: int) -> str:
    """How a level reads: blank when plain, stars below the top, Max at it."""
    if star <= 0:
        return ""
    return "Max" if star >= cardlib.tier_max_stars(card) else "★" * star


def _max_costs() -> str:
    """Unfused copies behind a Max card, tier by tier.

    Grouped where tiers agree, so the line stays short as ceilings move: it
    reads off FUSION_COPIES rather than repeating what is in it.
    """
    groups = {}
    for tier in cardlib.CARD_TIERS:
        copies = cardlib.copies_for(tier, cardlib.MAX_STARS)
        groups.setdefault(copies, []).append(tier)

    parts = []
    for copies, tiers in groups.items():
        parts.append(f"**{copies}** "
                     + "/".join(_tier_label(t) for t in tiers))
    return ", ".join(parts)


def _rating_table() -> str:
    limited = cardlib.card_rating({"member": True})
    rows = [f"{ctext.LIMITED:<11}{limited:>5}{'-':>7}{limited:>6}"]
    for tier in cardlib.CARD_TIERS:
        card = {"tier": tier}
        base = cardlib.card_rating(card)
        per = cardlib.card_rating(card, 1) - base
        rows.append(f"{_tier_label(tier):<11}{base:>5}{f'+{per}':>7}"
                    f"{cardlib.card_rating(card, cardlib.MAX_STARS):>6}")
    header = f"{'Tier':<11}{'Base':>5}{'Star':>7}{'Max':>6}"
    return "```\n" + header + "\n" + "\n".join(rows) + "\n```"


def _star_name(card: dict, star: int) -> str:
    label = _level_label(card, star)
    return f"{card['name']} {label}".strip() if label else card["name"]


def _pile_name(card: dict, star: int, count: int) -> str:
    name = _star_name(card, star)
    return f"{name} ×{count}" if count > 1 else name


def _stack_label(card: dict, star: int, count: int, show_tier=False) -> str:
    """How one stack reads in a picker: the card, its level, how many."""
    label = _level_label(card, star)
    name = card["name"]
    if show_tier:
        name += f" ({_tier_label(_tier_of(card))})"
    return f"{name}{' ' + label if label else ''} ×{count}"


def _parse_stack(value: str) -> tuple[str, int] | None:
    """Pull the slug and star back out of a picker value."""
    if ":" not in value:
        return None
    slug, _, star = value.rpartition(":")
    return (slug, int(star)) if star.isdigit() else None


async def _held_stacks(user_id: int, typed: str = "", resolve_member=True,
                       unlocked_only=False):
    owned = await asyncio.to_thread(cardlib.db_get_collection, user_id)
    if not owned:
        return []
    members = await asyncio.to_thread(
        cardlib.db_get_member_cards,
        [s for s in owned if cardlib.is_member_slug(s)]) if resolve_member else {}

    out = []
    for slug, entry in owned.items():
        if unlocked_only and entry.get("locked"):
            continue
        card = cardlib.get_card(slug) or members.get(slug)
        if not card or typed not in card["name"].lower():
            continue
        for star, count in sorted(entry["levels"].items()):
            out.append((card, star, count))
    return out


async def _stack_choices(user_id: int, typed: str, resolve_member=True,
                         keep=None, by_copies=False, show_tier=False,
                         unlocked_only=False):
    """Every stack a user holds, one entry per star level."""
    stacks = await _held_stacks(user_id, typed, resolve_member, unlocked_only)
    if keep:
        stacks = [s for s in stacks if keep(*s)]
    if by_copies:
        stacks.sort(key=lambda s: (-s[2], s[0]["name"].lower()))
    else:
        stacks.sort(key=lambda s: _stack_label(*s).lower())
    return [discord.OptionChoice(name=_stack_label(card, star, count, show_tier),
                                 value=f"{card['slug']}:{star}")
            for card, star, count in stacks[:25]]


async def _autocomplete_stacks(ctx: discord.AutocompleteContext):
    try:
        return await _stack_choices(ctx.interaction.user.id,
                                    (ctx.value or "").lower())
    except Exception:
        return []


async def _autocomplete_owned(ctx: discord.AutocompleteContext, locked=None):
    try:
        owned = await asyncio.to_thread(cardlib.db_get_collection,
                                        ctx.interaction.user.id)
    except Exception:
        return []
    if not owned:
        return []
    members = await asyncio.to_thread(
        cardlib.db_get_member_cards,
        [s for s in owned if cardlib.is_member_slug(s)])

    typed = (ctx.value or "").lower()
    names = []
    for slug, entry in owned.items():
        if locked is not None and bool(entry.get("locked")) != locked:
            continue
        card = cardlib.get_card(slug) or members.get(slug)
        if card and typed in card["name"].lower():
            names.append(card["name"])
    return sorted(names)[:25]


async def _autocomplete_lockable(ctx: discord.AutocompleteContext):
    return await _autocomplete_owned(ctx, locked=False)


async def _autocomplete_locked(ctx: discord.AutocompleteContext):
    return await _autocomplete_owned(ctx, locked=True)


async def _autocomplete_discardable(ctx: discord.AutocompleteContext):
    """Plain stacks of anything that has a tier below it, deepest first."""
    try:
        return await _stack_choices(
            ctx.interaction.user.id, (ctx.value or "").lower(),
            resolve_member=False, by_copies=True, unlocked_only=True,
            keep=lambda card, star, count: (
                star == 0 and bool(cardlib.discard_yield(card))))
    except Exception:
        return []


async def _autocomplete_fusable(ctx: discord.AutocompleteContext):
    try:
        stacks = await _held_stacks(ctx.interaction.user.id,
                                    (ctx.value or "").lower(),
                                    resolve_member=False, unlocked_only=True)
    except Exception:
        return []

    cards = {}
    levels = {}
    for card, star, count in stacks:
        cards[card["slug"]] = card
        levels.setdefault(card["slug"], {})[star] = count

    out = []
    for slug, card in cards.items():
        star = cardlib.highest_fusable_star(card, levels[slug])
        if star is None:
            continue
        choice = discord.OptionChoice(
            name=_stack_label(card, star, levels[slug][star], show_tier=True),
            value=slug)
        out.append((star, choice))
    out.sort(key=lambda entry: (-entry[0], entry[1].name.lower()))
    return [choice for _, choice in out[:25]]


async def _autocomplete_mergeable(ctx: discord.AutocompleteContext):
    try:
        first = _parse_stack((ctx.options or {}).get("first") or "")
        wanted = None
        if first:
            card = cardlib.get_card(first[0]) or await asyncio.to_thread(
                cardlib.db_get_member_card, first[0])
            wanted = _tier_of(card)
        return await _stack_choices(
            ctx.interaction.user.id, (ctx.value or "").lower(),
            by_copies=True, show_tier=True, unlocked_only=True,
            keep=lambda card, star, count: (
                star == 0 and (not wanted or _tier_of(card) == wanted)))
    except Exception:
        return []


async def _autocomplete_pool(ctx: discord.AutocompleteContext):
    """Everything obtainable: member cards first, then the card set."""
    typed = (ctx.value or "").lower()
    try:
        members = [p["name"] for p in await asyncio.to_thread(cardlib.db_get_pool)
                   if typed in p["name"].lower()]
    except Exception as e:
        # The list must still answer, but a member silently missing from it
        # reads as "I'm not in the pool", so say what actually happened.
        log(ERROR, f"Pool autocomplete lost the members: {e!r}", context="cards")
        members = []
    cards = sorted(c["name"] for c in cardlib.load_card_set()["cards"]
                   if typed in c["name"].lower())
    return (sorted(members) + cards)[:25]


def _find_card(name: str) -> dict | None:
    """A card from the set by display name. Member cards live in the DB."""
    wanted = name.strip().lower()
    for c in cardlib.load_card_set()["cards"]:
        if c["name"].lower() == wanted:
            return c
    return None


def _pool_entries(tier: str | None, set_id: str | None = None) -> list:
    """Everything that can drop, rarest first, narrowed by tier and set.

    Member cards lead because they are the rarest thing in the game; the card
    set follows in tier order, alphabetical inside each tier. A set never
    holds a member card, so naming one leaves them out.
    """
    out = []
    if tier in (None, "member") and set_id is None:
        out += cardlib.db_get_pool()
    cards = cardlib.load_card_set()["cards"]
    if set_id is not None:
        wanted = next((s["slugs"] for s in cardlib.load_card_set()["sets"]
                       if s["id"] == set_id), [])
        cards = [c for c in cards if c["slug"] in wanted]
    if tier != "member":
        wanted = [c for c in cards if tier is None or c["tier"] == tier]
        order = {t: i for i, t in enumerate(cardlib.CARD_TIERS)}
        out += sorted(wanted, key=lambda c: (order[c["tier"]], c["name"]))
    return out


def _set_choices() -> list:
    return [discord.OptionChoice(s["name"], s["id"])
            for s in cardlib.load_card_set()["sets"]]


NO_SET = 999      # sorts cards in no set below the ones in one


def _set_gaps(owned: dict) -> dict:
    """Missing slug -> (cards still needed, set name) for its nearest set."""
    gaps = {}
    for p in cardlib.set_progress(owned):
        if p["complete"]:
            continue
        for slug in p["missing"]:
            if slug not in gaps or len(p["missing"]) < gaps[slug][0]:
                gaps[slug] = (len(p["missing"]), p["set"]["name"])
    return gaps


def _wish_suggestions(owned: dict, wished: set, typed: str) -> list:
    """Set finishers, then cards you lack, then your thinnest stacks."""
    gaps = _set_gaps(owned)
    rows = []
    for card in cardlib.load_card_set()["cards"]:
        slug = card["slug"]
        if slug in wished or not cardlib.is_wishable(card):
            continue
        if typed and typed not in card["name"].lower():
            continue
        copies = owned.get(slug, {}).get("total", 0)
        left, set_name = gaps.get(slug, (NO_SET, None))
        if set_name:
            label = (f"{card['name']} (completes {set_name})" if left == 1
                     else f"{card['name']} ({left} left in {set_name})")
        else:
            label = f"{card['name']} ×{copies}" if copies else card["name"]
        rows.append((copies, left, card["name"].lower(), label, card["name"]))
    rows.sort()
    return [(label, name) for _, _, _, label, name in rows]


def _wished_choices(owned: dict, wished: list, typed: str) -> list:
    """Wished cards, the ones you already hold most of first."""
    rows = []
    for slug in wished:
        card = cardlib.get_card(slug)
        if not card or typed not in card["name"].lower():
            continue
        copies = owned.get(slug, {}).get("total", 0)
        label = f"{card['name']} ×{copies}" if copies else card["name"]
        rows.append((-copies, card["name"].lower(), label, card["name"]))
    rows.sort()
    return [(label, name) for _, _, label, name in rows]


async def _autocomplete_wishable(ctx: discord.AutocompleteContext):
    """Any card in the set, the useful ones first. Member cards never."""
    typed = (ctx.value or "").lower()
    user = ctx.interaction.user.id
    try:
        owned = await asyncio.to_thread(cardlib.db_get_collection, user)
        wished = set(await asyncio.to_thread(cardlib.db_get_wishes, user))
    except Exception:
        owned, wished = {}, set()
    return [discord.OptionChoice(name=label[:100], value=name)
            for label, name in _wish_suggestions(owned, wished, typed)[:25]]


async def _autocomplete_wished(ctx: discord.AutocompleteContext):
    user = ctx.interaction.user.id
    try:
        wished = await asyncio.to_thread(cardlib.db_get_wishes, user)
        owned = await asyncio.to_thread(cardlib.db_get_collection, user)
    except Exception:
        return []
    return [discord.OptionChoice(name=label[:100], value=name)
            for label, name in _wished_choices(owned, wished,
                                               (ctx.value or "").lower())[:25]]


# Card art and dialogue come from the Wynncraft Wiki, credited by a link
# directly above the card. Member cards are rendered from Minecraft skins
# instead, so they carry no link.


def _wiki_line(card: dict) -> str | None:
    """The source, as a link sitting immediately above the card image.

    A footer would put it below the art but Discord does not render links
    there, so the description is the closest spot that stays clickable.
    """
    url = card.get("wiki_url")
    if not url or card.get("member"):
        return None
    return ctext.wiki(card)


def _card_description(card: dict) -> str | None:
    """Wiki link plus the sets the card counts toward, if any."""
    bits = [_wiki_line(card)]
    if not card.get("member"):
        names = [s["name"] for s in cardlib.sets_of(card["slug"])]
        if names:
            bits.append(f"-# {ctext.plural(len(names), 'Set')}: {', '.join(names)}")
    return "\n".join(b for b in bits if b) or None


def _set_bar(owned: int, total: int, width: int = 10) -> str:
    filled = round(width * owned / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def _set_line(p: dict) -> str:
    mark = "✓" if p["complete"] else " "
    return (f"`{mark} {_set_bar(p['owned'], p['total'])} {p['owned']:>2}/{p['total']:<2}` "
            f"**{p['set']['name']}**")


LANDING = "__sets__"   # the select value that returns to the overview


class SetPickView(discord.ui.View):
    """Pick a set to see its cards; the viewer's missing ones are dimmed.

    Every pick edits the one message rather than posting another, so browsing
    six sets leaves one message in the channel, not seven. The first option
    brings the overview back.
    """

    def __init__(self, owner_id: int, target: discord.abc.User, progress: list,
                 owned: set, landing_png: bytes,
                 landing_alt: str | None = None):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.target = target
        self.progress = {p["set"]["id"]: p for p in progress}
        self.owned = owned
        self.landing_png = landing_png
        self.landing_alt = landing_alt
        self.message = None
        self.pick.options = [discord.SelectOption(
            label="Sets", value=LANDING, description="Back to every set")]
        self.pick.options += [
            discord.SelectOption(
                label=p["set"]["name"], value=p["set"]["id"],
                description=f"{p['owned']}/{p['total']}, "
                            f"+{cardlib.set_rating(p['set'])} Rating",
                emoji="✅" if p["complete"] else None)
            for p in progress]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_notice("Use `/card sets`"), ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        try:
            if self.message:
                await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    @discord.ui.select(placeholder="Open set", min_values=1, max_values=1)
    async def pick(self, select: discord.ui.Select,
                   interaction: discord.Interaction):
        # One edit per swap. Discord briefly stretches the old image into the
        # new one's frame while the new one loads; clearing it first instead
        # leaves an empty message for longer, which reads worse.
        if select.values[0] == LANDING:
            return await interaction.response.edit_message(
                content=None, embed=None,
                file=panels.as_file(self.landing_png, "sets", self.landing_alt),
                attachments=[], view=self)
        await interaction.response.defer()
        p = self.progress[select.values[0]]
        s = p["set"]
        cards = [cardlib.get_card(x) for x in s["slugs"]]
        stats = [("Owned", f"{p['owned']}/{p['total']}"),
                 ("Reward", f"+{s['pearls']:,} Pearls, "
                            f"+{cardlib.set_rating(s)} Rating")]
        png = await asyncio.to_thread(
            lambda: panels.to_png(panels.render_set(
                s["name"], stats, cards, self.owned)))
        # The image dims what is missing; only the alt text names it, for
        # screen readers.
        who = "You" if self.target.id == self.owner_id else self.target.display_name
        if p["complete"]:
            state = f"{who}: complete"
        else:
            names = ", ".join(cardlib.get_card(x)["name"] for x in p["missing"])
            state = f"{who}: missing {names}"
        alt = panels.alt_text(s["name"], stats, [state])
        await interaction.edit_original_response(
            content=None, embed=None,
            file=panels.as_file(png, "set", alt), attachments=[], view=self)


def _credit(card: dict, *bits) -> str:
    """Footer text: what the command wants to report, nothing more."""
    return ctext.credit(*bits)


def _card_color(card: dict) -> int:
    if card.get("member"):
        return cardlib.TIER_COLORS["member"]
    return cardlib.TIER_COLORS.get(card["tier"], 0xFFFFFF)


def _card_embed(card: dict, copies: int, remaining: int, filename: str,
                who: str, stars: int = 0, gained: int = 0) -> discord.Embed:
    # The card art already prints the name, the tier or rank, the star level
    # and the member badge, so the embed adds nothing but what the art cannot
    # show: who rolled it, and what it means for your collection.
    embed = discord.Embed(color=_card_color(card),
                          description=_wiki_line(card))
    embed.set_author(name=f"{who}'s reel")
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=_credit(
        card,
        ctext.copy_label(copies),
        f"+{gained:,} Pearls" if gained else None,
        f"{ctext.count(remaining, 'Reel')} left"))
    return embed


def _history_content(history: list) -> str:
    """The session's earlier pulls, one line each, above the current card."""
    lines = []
    shown = history[-HISTORY_LINES:]
    if len(history) > HISTORY_LINES:
        lines.append(f"-# +{len(history) - HISTORY_LINES} earlier")
    for c in shown:
        tier = _tier_label(_tier_of(c))
        lines.append(f"-# {tier}: {discord.utils.escape_markdown(c['name'])}")
    refresh = cardlib.next_refresh_ts()
    lines.append(f"-# {ctext.next_line('Reels refresh', refresh)}")
    return "\n".join(lines)


async def _do_reel(user_id: int, who: str):
    embed, file, info, cards = await _do_reels(user_id, who, 1)
    return embed, file, info, cards[-1] if cards else None


async def _do_reels(user_id: int, who: str, limit: int):
    card, file, stage = None, None, "prepare"
    try:
        plan = await asyncio.to_thread(cardlib.db_prepare_reels, user_id, limit)
        if not plan.cards:
            return None, None, "out", None
        card = plan.cards[-1]
        stage = "render"
        file = await asyncio.to_thread(card_file, card, None, 0,
                                       cardlib.tier_max_stars(card))
        stage = "grant"
        result = await asyncio.to_thread(cardlib.db_complete_reels, user_id, plan)
        if result is None:
            file.close()
            balance = await asyncio.to_thread(cardlib.db_get_balance, user_id)
            return None, None, "out" if balance <= 0 else "failed", None
    except Exception as e:
        if file is not None:
            file.close()
        slug = card.get("slug") if card else None
        log(ERROR, f"Reel failed at {stage} for {user_id} ({slug}): {e}",
            context="cards")
        return None, None, ("render" if stage == "render" else "failed"), None

    remaining = result["total"]
    embed = _card_embed(card, result["count"], remaining, file.filename, who,
                        gained=result["gained"])
    return embed, file, remaining, plan.cards


def _failure_text(reason: str) -> str:
    return ctext.render_failed() if reason == "render" else ctext.reel_failed()


def _milestone_embed(user, kind: str, subject, pearls: int) -> discord.Embed:
    """One payout, in a form that cannot be scrolled past by accident.

    A set completion is worth up to a month of pulls, so it gets the same
    weight as the card that finished it.
    """
    reward = f"**+{pearls:,}** Pearls"
    if kind == "set":
        title, color = f"Set complete: {subject['name']}", ctext.ACCENT
        reward += f", **+{cardlib.set_rating(subject)}** Rating"
    elif kind == "tier":
        title = f"Every {_tier_label(subject)} card"
        color = cardlib.TIER_COLORS.get(subject, ctext.ACCENT)
    else:
        title, color = f"{subject} unique cards", ctext.ACCENT
    return discord.Embed(
        title=title,
        description=f"{user.mention}\n{reward}",
        color=color)


async def _announce_and_reward(channel, user, cards: list[dict]):
    try:
        collection = await asyncio.to_thread(cardlib.db_get_collection, user.id)
        earned = await asyncio.to_thread(cardlib.check_milestones, user.id,
                                         collection)
    except Exception as e:
        log(ERROR, f"Post-reel rewards failed: {e}", context="cards")
        earned = []

    notices = [discord.Embed(
        title="Limited card found",
        description=f"{user.mention} pulled **{discord.utils.escape_markdown(card['name'])}** ({card['rank']})",
        color=cardlib.TIER_COLORS["member"])
        for card in cards if card.get("member")]
    notices.extend(_milestone_embed(user, *award) for award in earned)
    for embed in notices:
        try:
            await channel.send(embed=embed)
        except Exception as e:
            log(ERROR, f"Post-reel notice failed: {e}", context="cards")


class ReelCoordinator:
    def __init__(self):
        self._locks = {}
        self._views = {}

    def lock(self, user_id: int) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    def register(self, view):
        self._views.setdefault(view.owner_id, set()).add(view)

    def unregister(self, view):
        views = self._views.get(view.owner_id)
        if views is None:
            return
        views.discard(view)
        if not views:
            self._views.pop(view.owner_id, None)

    async def update_views(self, user_id: int, *, busy: bool = False,
                           exhausted: bool = False, skip=None):
        views = tuple(self._views.get(user_id, ()))
        for view in views:
            if busy:
                view.set_busy()
            else:
                view.set_exhausted(exhausted)

        async def edit(view):
            if view is skip or view.message is None:
                return
            try:
                await view.message.edit(view=view)
            except discord.HTTPException:
                pass

        await asyncio.gather(*(edit(view) for view in views))


class ReelView(discord.ui.View):
    """Reel again without retyping the command.

    Keyed to whoever ran /reel: anyone else pressing it is told to run their
    own, so a card in a busy channel can't be rerolled out from under someone.
    """

    def __init__(self, coordinator: ReelCoordinator, owner_id: int,
                 owner_name: str, card: dict,
                 exhausted: bool = False):
        super().__init__(timeout=900)
        self.coordinator = coordinator
        self.owner_id = owner_id
        self.owner_name = owner_name
        self.message = None
        self.history = []         # everything rerolled past this session
        self.current = card       # shown on the card image right now
        self.set_exhausted(exhausted)
        self.coordinator.register(self)

    def set_busy(self):
        self.reel_again.disabled = True
        self.reel_again.label = "Reeling..."
        self.reel_ten.disabled = True

    def set_exhausted(self, exhausted: bool):
        self.reel_again.disabled = exhausted
        self.reel_again.label = "No Reels" if exhausted else "Reel again"
        self.reel_ten.disabled = exhausted

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_notice("Run your own `/reel`"),
                ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        self.coordinator.unregister(self)
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Reel again", style=discord.ButtonStyle.primary,
                       emoji="\N{FISHING POLE AND FISH}")
    async def reel_again(self, button: discord.ui.Button,
                         interaction: discord.Interaction):
        await self._reel(interaction, 1)

    @discord.ui.button(label="Reel 10", style=discord.ButtonStyle.secondary)
    async def reel_ten(self, button: discord.ui.Button,
                       interaction: discord.Interaction):
        await self._reel(interaction, 10)

    async def _reel(self, interaction: discord.Interaction, limit: int):
        # Acknowledge before any work. A pull renders an image and makes
        # several database round trips, which at a reel refresh can outlast
        # Discord's three-second window; a reply that fails after the card is
        # banked makes a paid reel look eaten.
        await interaction.response.defer()
        async with self.coordinator.lock(self.owner_id):
            await self.coordinator.update_views(
                self.owner_id, busy=True, skip=self)
            try:
                await interaction.edit_original_response(view=self)
                cards = await self._run_reel(interaction, limit)
            except Exception:
                await self.coordinator.update_views(
                    self.owner_id, exhausted=False, skip=self)
                try:
                    await interaction.edit_original_response(view=self)
                except discord.HTTPException:
                    pass
                raise
        if cards:
            await _announce_and_reward(interaction.channel, interaction.user, cards)

    async def _run_reel(self, interaction: discord.Interaction, limit: int):
        if limit == 1:
            embed, file, info, card = await _do_reel(
                self.owner_id, self.owner_name)
            cards = [card] if card else None
        else:
            embed, file, info, cards = await _do_reels(
                self.owner_id, self.owner_name, limit)

        if embed is None:
            if info == "out":
                await self.coordinator.update_views(
                    self.owner_id, exhausted=True, skip=self)
                refresh = cardlib.next_refresh_ts()
                await interaction.edit_original_response(view=self)
                await interaction.followup.send(
                    embed=_notice(ctext.no_reels(refresh)),
                    ephemeral=True)
                return
            await self.coordinator.update_views(
                self.owner_id, exhausted=False, skip=self)
            await interaction.edit_original_response(view=self)
            await interaction.followup.send(
                embed=_notice(_failure_text(info)), ephemeral=True)
            return

        for pulled_card in cards:
            if self.current is not None:
                self.history.append(self.current)
            self.current = pulled_card

        remaining, card = info, cards[-1]
        await self.coordinator.update_views(
            self.owner_id,
            exhausted=remaining == 0,
            skip=self)
        try:
            # attachments=[] drops the previous card image; the new file
            # replaces it.
            await interaction.edit_original_response(
                content=_history_content(self.history),
                embed=embed, file=file, attachments=[], view=self)
        except discord.HTTPException as e:
            log(ERROR, f"Reel reply failed for {self.owner_id}; "
                f"{card['slug']} is banked: {e}", context="cards")
            try:
                await interaction.followup.send(
                    embed=_notice(ctext.pull_unshown(discord.utils.escape_markdown(card["name"]))),
                    ephemeral=True)
            except discord.HTTPException:
                pass
        return cards


@dataclass(frozen=True)
class TradeLine:
    card: dict
    star: int
    count: int

    def name(self) -> str:
        return _pile_name(self.card, self.star, self.count)

    def entry(self) -> tuple[str, int, int]:
        return self.card["slug"], self.star, self.count


def _lines_text(lines, sep="\n", limit=None) -> str:
    names = [discord.utils.escape_markdown(line.name()) for line in lines]
    text = sep.join(names)
    if limit is None or len(text) <= limit:
        return text
    shown = []
    for i, name in enumerate(names):
        suffix = f"{sep}+{len(names) - i} more"
        candidate = sep.join(shown + [name]) + suffix
        if len(candidate) > limit:
            return sep.join(shown) + f"{sep}+{len(names) - i} more"
        shown.append(name)
    return sep.join(shown)


def _trade_overview_text(lines: list[TradeLine], recipient_owned: set[str],
                         limit=1024) -> str:
    rows = []
    for tier in cardlib.TIER_ORDER:
        group = [line for line in lines if _tier_of(line.card) == tier]
        if not group:
            continue
        header = f"**{_tier_label(tier)}**"
        for i, line in enumerate(group):
            owned = ("Owned" if line.card["slug"] in recipient_owned
                     else "Not owned")
            rows.append(([header] if i == 0 else [])
                        + [f"{discord.utils.escape_markdown(line.name())} ({owned})"])

    rendered = []
    shown = 0
    for row in rows:
        candidate = "\n".join(rendered + row)
        remaining = len(lines) - shown - 1
        if remaining:
            candidate += f"\n+{remaining} more"
        if len(candidate) > limit:
            return "\n".join(rendered + [f"+{len(lines) - shown} more"])
        rendered.extend(row)
        shown += 1
    return "\n".join(rendered)


@dataclass
class TradeBrowseState:
    scope: str = "spares"
    tier: str | None = None
    sort: str = "copies"
    search: str = ""
    page: int = 0


def _spare_stacks(stacks: list) -> list:
    by_slug = {}
    for card, star, count in stacks:
        by_slug.setdefault(card["slug"], []).append((card, star, count))

    out = []
    for group in by_slug.values():
        reserve_star = max(star for _, star, count in group if count > 0)
        reserved = False
        for card, star, count in sorted(group, key=lambda s: -s[1]):
            available = count
            if star == reserve_star and not reserved:
                available -= 1
                reserved = True
            if available > 0:
                out.append((card, star, available))
    return out


class TradeAmountModal(discord.ui.Modal):
    def __init__(self, builder, side: str, card: dict, star: int,
                 held: int, current: int):
        super().__init__(title=_star_name(card, star)[:45])
        self.builder = builder
        self.side = side
        self.card = card
        self.star = star
        self.held = held
        self.amount = discord.ui.InputText(
            label=f"How many (0 removes, up to {held})", value=str(current),
            max_length=len(str(held)))
        self.add_item(self.amount)

    async def callback(self, interaction: discord.Interaction):
        text = self.amount.value.strip()
        if not text.isdigit() or not 0 <= int(text) <= self.held:
            return await interaction.response.send_message(
                embed=_notice(f"Pick 0 to {self.held}"), ephemeral=True)
        self.builder.side = self.side
        self.builder.set_line(self.side, self.card, self.star, int(text))
        await interaction.response.edit_message(
            embed=self.builder.embed(), view=self.builder)


class TradeSearchModal(discord.ui.Modal):
    def __init__(self, builder):
        super().__init__(title="Search cards")
        self.builder = builder
        self.side = builder.side
        current = builder.filters[self.side].search
        self.query = discord.ui.InputText(
            label="Card name (leave blank to clear)", value=current,
            required=False, max_length=64)
        self.add_item(self.query)

    async def callback(self, interaction: discord.Interaction):
        self.builder.side = self.side
        state = self.builder.filters[self.side]
        state.search = self.query.value.strip().lower()
        state.page = 0
        self.builder._layout()
        await interaction.response.edit_message(
            embed=self.builder.embed(), view=self.builder)


class TradeBuilderView(discord.ui.View):
    PICKER_SIZE = 25
    LINES_PER_SIDE = 25
    SCOPES = ("spares", "all")
    SORTS = ("copies", "rarity", "name")

    def __init__(self, proposer: discord.User, target: discord.User,
                 mine: list, theirs: list, interaction: discord.Interaction):
        super().__init__(timeout=1800)
        self.proposer = proposer
        self.target = target
        self.stacks = {"give": mine, "want": theirs}
        self.lines = {"give": {}, "want": {}}
        self.filters = {"give": TradeBrowseState(),
                        "want": TradeBrowseState()}
        self.side = "give"
        self.reviewing = False
        self.interaction = interaction
        self._layout()

    def _owner_cards(self, side: str) -> str:
        return "your cards" if side == "give" else f"{self.target.display_name}'s cards"

    def embed(self) -> discord.Embed:
        title = (f"Review trade with {discord.utils.escape_markdown(self.target.display_name)}" if self.reviewing
                 else f"Trade with {discord.utils.escape_markdown(self.target.display_name)}")
        embed = discord.Embed(title=title,
                              color=ctext.ACCENT)
        if not self.reviewing:
            scope = self.filters[self.side].scope
            embed.description = {
                "spares": "Spare cards, keeping the best copy",
                "all": "Every card, including the last copy",
            }[scope]
        for side, title in (("give", "Your side"),
                            ("want", f"{discord.utils.escape_markdown(self.target.display_name)}'s side")):
            lines = list(self.lines[side].values())
            copies = sum(line.count for line in lines)
            embed.add_field(
                name=f"{title}: {len(lines)} stacks, {copies} cards",
                value=_lines_text(lines, limit=1024) or "Nothing yet",
                inline=True)
        if self.reviewing:
            embed.set_footer(text="Check both sides before posting")
        else:
            state = self.filters[self.side]
            _, _, pages = self._page_data()
            bits = [state.scope.title(), state.sort.title()]
            if state.tier:
                bits.append(_tier_label(state.tier))
            if state.search:
                bits.append(f'Search: {state.search}')
            bits.append(f"Page {state.page + 1}/{pages}")
            embed.set_footer(
                text=f"Picking from {self._owner_cards(self.side)}, "
                     + ", ".join(bits))
        return embed

    def set_line(self, side: str, card: dict, star: int, count: int):
        key = (card["slug"], star)
        if count == 0:
            self.lines[side].pop(key, None)
        else:
            self.lines[side][key] = TradeLine(card, star, count)
        self._layout()

    def _scoped_stacks(self, side: str) -> list:
        state = self.filters[side]
        stacks = self.stacks[side]
        if state.scope == "all":
            return list(stacks)
        return _spare_stacks(stacks)

    def _filtered_stacks(self, side: str) -> list:
        state = self.filters[side]
        stacks = self._scoped_stacks(side)
        if state.tier:
            stacks = [s for s in stacks if _tier_of(s[0]) == state.tier]
        if state.search:
            stacks = [s for s in stacks
                      if state.search in s[0]["name"].lower()]
        tier_index = {tier: i for i, tier in enumerate(cardlib.TIER_ORDER)}
        if state.sort == "copies":
            stacks.sort(key=lambda s: (-s[2], tier_index.get(_tier_of(s[0]), 9),
                                       s[0]["name"].lower(), -s[1]))
        elif state.sort == "rarity":
            stacks.sort(key=lambda s: (tier_index.get(_tier_of(s[0]), 9),
                                       s[0]["name"].lower(), -s[1]))
        else:
            stacks.sort(key=lambda s: (s[0]["name"].lower(), -s[1]))
        return stacks

    def _page_data(self):
        state = self.filters[self.side]
        stacks = self._filtered_stacks(self.side)
        pages = max(1, -(-len(stacks) // self.PICKER_SIZE))
        state.page = min(state.page, pages - 1)
        start = state.page * self.PICKER_SIZE
        return stacks[start:start + self.PICKER_SIZE], stacks, pages

    def _available(self, side: str, slug: str, star: int) -> int:
        return next((count for card, level, count in self._scoped_stacks(side)
                     if card["slug"] == slug and level == star), 0)

    def _add_button(self, label, callback, row, style=discord.ButtonStyle.secondary,
                    disabled=False):
        button = discord.ui.Button(label=label, style=style, row=row,
                                   disabled=disabled)
        button.callback = callback
        self.add_item(button)

    def _layout(self):
        self.clear_items()
        if self.reviewing:
            self._add_button("Back", self._back, 0)
            self._add_button("Post trade", self._send, 0,
                             style=discord.ButtonStyle.success)
            self._add_button("Cancel", self._cancel, 0,
                             style=discord.ButtonStyle.danger)
            return

        shown, _, pages = self._page_data()
        state = self.filters[self.side]
        room = self.LINES_PER_SIDE - len(self.lines[self.side])

        placeholder = f"Add or edit from {self._owner_cards(self.side)}"
        if pages > 1:
            placeholder += f", page {state.page + 1} of {pages}"
        options = [discord.SelectOption(
            label=_stack_label(card, star, count)[:100],
            value=f"{card['slug']}:{star}",
            description=_tier_label(_tier_of(card)))
            for card, star, count in shown]
        if not options:
            options = [discord.SelectOption(label="No matching cards",
                                            value="__none__")]
        picker = discord.ui.Select(
            placeholder=placeholder, row=0,
            min_values=1, max_values=max(1, min(len(options), room or 1)),
            options=options, disabled=not shown)
        picker.callback = self._picked
        self.add_item(picker)

        tier_picker = discord.ui.Select(
            placeholder="Rarity", row=1,
            options=[discord.SelectOption(
                label="All rarities", value="all", default=state.tier is None)]
            + [discord.SelectOption(
                label=_tier_label(tier), value=tier, default=state.tier == tier)
               for tier in cardlib.TIER_ORDER])
        tier_picker.callback = self._tier_changed
        self.add_item(tier_picker)

        placed = list(self.lines[self.side].values())
        if placed:
            remover = discord.ui.Select(
                placeholder=("Remove from your side" if self.side == "give"
                             else f"Remove from {self.target.display_name}'s side"),
                row=2, max_values=len(placed),
                options=[discord.SelectOption(
                    label=line.name()[:100],
                    value=f"{line.card['slug']}:{line.star}")
                    for line in placed])
            remover.callback = self._removed
            self.add_item(remover)

        other = "want" if self.side == "give" else "give"
        self._add_button(f"Browse {self._owner_cards(other)}", self._flip, 3)
        self._add_button(f"Scope: {state.scope.title()}", self._cycle_scope, 3)
        self._add_button(f"Sort: {state.sort.title()}", self._cycle_sort, 3)
        self._add_button("Previous", self._previous, 3,
                         disabled=state.page == 0)
        self._add_button("Next", self._next, 3,
                         disabled=state.page == pages - 1)

        search_label = f"Search: {state.search}" if state.search else "Search"
        self._add_button(search_label[:80], self._search, 4)
        ready = bool(self.lines["give"] and self.lines["want"])
        self._add_button("Review", self._review, 4,
                         style=discord.ButtonStyle.success, disabled=not ready)
        self._add_button("Cancel", self._cancel, 4,
                         style=discord.ButtonStyle.danger)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.proposer.id:
            await interaction.response.send_message(
                embed=_notice("Not your trade"), ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        try:
            await self.interaction.edit_original_response(view=None)
        except discord.HTTPException:
            pass

    async def _redraw(self, interaction: discord.Interaction):
        self._layout()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def _picked(self, interaction: discord.Interaction):
        lines = self.lines[self.side]
        values = [value for value in interaction.data["values"]
                  if value != "__none__"]
        if len(values) == 1:
            slug, star = _parse_stack(values[0])
            line = lines.get((slug, star))
            if line:
                return await interaction.response.send_modal(
                    TradeAmountModal(
                        self, self.side, line.card, star,
                        self._available(self.side, slug, star), line.count))

        for value in values:
            slug, star = _parse_stack(value)
            if (slug, star) in lines:
                continue
            if len(lines) >= self.LINES_PER_SIDE:
                break
            card, _, _ = next(s for s in self.stacks[self.side]
                              if s[0]["slug"] == slug and s[1] == star)
            lines[(slug, star)] = TradeLine(card, star, 1)
        await self._redraw(interaction)

    async def _removed(self, interaction: discord.Interaction):
        for value in interaction.data["values"]:
            self.lines[self.side].pop(_parse_stack(value), None)
        await self._redraw(interaction)

    async def _tier_changed(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        state = self.filters[self.side]
        state.tier = None if value == "all" else value
        state.page = 0
        await self._redraw(interaction)

    async def _previous(self, interaction: discord.Interaction):
        self.filters[self.side].page -= 1
        await self._redraw(interaction)

    async def _next(self, interaction: discord.Interaction):
        self.filters[self.side].page += 1
        await self._redraw(interaction)

    async def _flip(self, interaction: discord.Interaction):
        self.side = "want" if self.side == "give" else "give"
        await self._redraw(interaction)

    async def _cycle_scope(self, interaction: discord.Interaction):
        state = self.filters[self.side]
        state.scope = self.SCOPES[(self.SCOPES.index(state.scope) + 1)
                                  % len(self.SCOPES)]
        state.page = 0
        await self._redraw(interaction)

    async def _cycle_sort(self, interaction: discord.Interaction):
        state = self.filters[self.side]
        state.sort = self.SORTS[(self.SORTS.index(state.sort) + 1)
                                % len(self.SORTS)]
        state.page = 0
        await self._redraw(interaction)

    async def _search(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TradeSearchModal(self))

    async def _review(self, interaction: discord.Interaction):
        self.reviewing = True
        await self._redraw(interaction)

    async def _back(self, interaction: discord.Interaction):
        self.reviewing = False
        await self._redraw(interaction)

    async def _cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(
            embed=_notice("Trade cancelled"), view=None)

    async def _current_collections(self) -> dict[int, dict]:
        mine, theirs = await asyncio.gather(
            asyncio.to_thread(cardlib.db_get_collection, self.proposer.id),
            asyncio.to_thread(cardlib.db_get_collection, self.target.id))
        return {self.proposer.id: mine, self.target.id: theirs}

    def _shortfall(self, give: list, want: list,
                   collections: dict[int, dict]) -> str | None:
        for user, lines in ((self.proposer, give), (self.target, want)):
            owned = collections[user.id]
            for line in lines:
                levels = owned.get(line.card["slug"], {}).get("levels", {})
                if levels.get(line.star, 0) < line.count:
                    who = ("You lack" if user.id == self.proposer.id
                           else f"{discord.utils.escape_markdown(user.display_name)} lacks")
                    return f"{who} **{discord.utils.escape_markdown(line.name())}**"
        return None

    async def _send(self, interaction: discord.Interaction):
        await interaction.response.defer()
        give = list(self.lines["give"].values())
        want = list(self.lines["want"].values())
        if not give or not want:
            self.reviewing = False
            self._layout()
            await interaction.edit_original_response(
                embed=self.embed(), view=self)
            return await interaction.followup.send(
                embed=_notice("Pick cards for both sides"), ephemeral=True)
        collections = await self._current_collections()
        shortfall = self._shortfall(give, want, collections)
        if shortfall:
            return await interaction.followup.send(
                embed=_notice(shortfall), ephemeral=True)
        trade = TradeView(
            self.proposer, self.target, give, want,
            proposer_owned=set(collections[self.proposer.id]),
            target_owned=set(collections[self.target.id]))
        trade.message = await interaction.channel.send(
            content=self.target.mention, embed=trade.embed(), view=trade)
        self.stop()
        await interaction.edit_original_response(
            embed=_notice(f"Sent to {discord.utils.escape_markdown(self.target.display_name)}"), view=None)


class TradeView(discord.ui.View):
    def __init__(self, proposer: discord.User, target: discord.User,
                 give: list[TradeLine], want: list[TradeLine],
                 trade_id: str | None = None,
                 proposer_owned: set[str] | None = None,
                 target_owned: set[str] | None = None):
        super().__init__(timeout=300)
        self.proposer = proposer
        self.target = target
        self.give = give
        self.want = want
        self.proposer_owned = proposer_owned or set()
        self.target_owned = target_owned or set()
        self.trade_id = trade_id or str(uuid.uuid4())
        self.message = None
        self.state = "pending"
        self.lock = asyncio.Lock()

    def embed(self) -> discord.Embed:
        embed = discord.Embed(title="Trade", color=ctext.ACCENT)
        embed.add_field(name=f"{discord.utils.escape_markdown(self.proposer.display_name)}'s side",
                        value=_trade_overview_text(
                            self.give, self.target_owned), inline=True)
        embed.add_field(name=f"{discord.utils.escape_markdown(self.target.display_name)}'s side",
                        value=_trade_overview_text(
                            self.want, self.proposer_owned), inline=True)
        embed.set_footer(text="Recipient only, 5 min")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(
                embed=_notice("Not your trade"), ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.state != "pending" or self.message is None:
            return
        async with self.lock:
            if self.state != "pending":
                return
            self.state = "expired"
            self._disable()
            try:
                await self.message.edit(content="-# Trade expired", view=self)
            except discord.HTTPException:
                pass

    def _disable(self, disabled=True):
        for child in self.children:
            child.disabled = disabled

    def _done_text(self):
        return (f"Trade done\n"
                f"{self.proposer.mention} got **{_lines_text(self.want, ', ')}**\n"
                f"{self.target.mention} got **{_lines_text(self.give, ', ')}**")

    async def _edit(self, interaction, text=None, content=None):
        try:
            await interaction.edit_original_response(
                content=content, embed=_notice(text) if text else self.embed(),
                view=self)
        except discord.HTTPException as e:
            log(ERROR, f"Trade {self.trade_id} reply failed: {e}",
                context="cards")

    def _changed_text(self, result):
        lines = self.give if result["owner"] == self.proposer.id else self.want
        line = next((line for line in lines
                     if line.card["slug"] == result["slug"]
                     and line.star == result["star"]), None)
        owner = ("You" if result["owner"] == self.target.id
                 else discord.utils.escape_markdown(self.proposer.display_name))
        card = discord.utils.escape_markdown(line.name()) if line else result["slug"]
        return f"Trade changed\n{owner} no longer has **{card}**"

    def _limited_text(self, result):
        owner = ("You" if result["owner"] == self.target.id
                 else discord.utils.escape_markdown(self.proposer.display_name))
        period = "today" if result["period"] == "day" else "this week"
        return (f"Trade limit reached\n{owner} already completed "
                f"**{result['used']}/{result['limit']} trades** {period}")

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, button: discord.ui.Button,
                     interaction: discord.Interaction):
        await interaction.response.defer()
        async with self.lock:
            if self.state == "completed":
                self._disable()
                return await self._edit(interaction, self._done_text())
            if self.state != "pending":
                return
            self.state = "processing"
            self._disable()
            await self._edit(interaction, "Trading cards…")
            try:
                result = await asyncio.to_thread(
                    cardlib.db_trade, self.trade_id,
                    self.proposer.id, self.target.id,
                    [line.entry() for line in self.give],
                    [line.entry() for line in self.want])
            except cardlib.CardLocked:
                self.state = "locked"
                return await self._edit(interaction, "Card locked\nUse /card unlock first")
            except Exception as e:
                self.state = "pending"
                self._disable(False)
                log(ERROR, f"Trade {self.trade_id} failed: {e}", context="cards")
                await self._edit(interaction,
                                 content="-# Trade failed, try again")
                return
            if result["status"] == "changed":
                self.state = "changed"
                return await self._edit(interaction, self._changed_text(result))
            if result["status"] == "limited":
                self.state = "limited"
                return await self._edit(interaction, self._limited_text(result))
            if result["status"] not in ("completed", "already_completed"):
                self.state = "pending"
                self._disable(False)
                log(ERROR, f"Trade {self.trade_id} returned {result!r}",
                    context="cards")
                return await self._edit(
                    interaction, content="-# Trade failed, try again")
            self.state = "completed"
            await self._edit(interaction, self._done_text())
        # Trading for the last missing card is how most sets will get finished.
        for user in (self.proposer, self.target):
            await _announce_and_reward(interaction.channel, user, [])

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.secondary)
    async def decline(self, button: discord.ui.Button,
                      interaction: discord.Interaction):
        await interaction.response.defer()
        async with self.lock:
            if self.state == "completed":
                self._disable()
                return await self._edit(interaction, self._done_text())
            if self.state != "pending":
                return
            self.state = "declined"
            self._disable()
            await self._edit(interaction, "Trade declined")


def _yield_line() -> str:
    """The discard table in one line, read off DISCARD_YIELD."""
    return ", ".join(f"{_tier_label(t)} → {n} {_tier_label(below)}"
                      for t, (below, n) in cardlib.DISCARD_YIELD.items())


async def _do_discard(user_id: int, card: dict, count: int):
    """Roll the outputs, make the swap, and build the reveal.

    Returns (embed, file, outputs) or (None, None, None) when the copies were
    gone by the time the write ran.
    """
    below, per = cardlib.discard_yield(card)
    outputs = [cardlib.roll_in_tier(below) for _ in range(count * per)]

    try:
        result = await asyncio.to_thread(cardlib.db_discard, user_id, card["slug"],
                                         count, [c["slug"] for c in outputs])
    except cardlib.CardLocked:
        return _notice("Card locked\nUse /card unlock first"), None, []
    if result is None:
        return None, None, None

    file = await asyncio.to_thread(spread_file, outputs)
    tally = {}
    for c in outputs:
        tally[c["slug"]] = tally.get(c["slug"], 0) + 1
    by_slug = {c["slug"]: c for c in outputs}
    lines = []
    for slug, n in sorted(tally.items(), key=lambda kv: by_slug[kv[0]]["name"]):
        mark = " New" if slug in result["new"] else ""
        lines.append(f"{n}× **{by_slug[slug]['name']}**{mark}")

    embed = discord.Embed(
        title=f"Discarded {count}× {card['name']}",
        description=(f"**{len(outputs)}** {_tier_label(below)}"
                     f"{'' if len(outputs) == 1 else 's'}\n"
                     + "\n".join(lines)),
        color=cardlib.TIER_COLORS[below])
    embed.set_image(url=f"attachment://{file.filename}")
    embed.set_footer(text=_credit(
        card,
        f"{result['left']} Plain left",
        f"{len(result['new'])} New" if result["new"] else None))
    return embed, file, outputs


async def _do_fuse(
    user_id: int, card: dict, from_star: int, expect: dict | None = None,
) -> tuple[discord.ui.DesignerView, discord.File] | tuple[discord.Embed | None, None]:
    feed, per_pearls = cardlib.fusion_cost(card["tier"])
    try:
        result = await asyncio.to_thread(cardlib.db_fuse, user_id, card["slug"],
                                         from_star, 1, feed, per_pearls, expect)
    except cardlib.CardLocked:
        return _notice("Card locked\nUse /card unlock first"), None
    if result is None:
        return None, None

    ceiling = cardlib.tier_max_stars(card)
    to_star = result["stars"]
    file = await asyncio.to_thread(card_file, card, None, to_star, ceiling)
    spent = "\n".join(
        f"-{n} {ctext.level_name(_level_label(card, st))}"
        for st, n in sorted(result["spent"].items()))
    summary = (f"{spent}\n-{per_pearls:,} Pearls\n"
               f"{result['pearls']:,} Pearls left")
    if to_star >= ceiling:
        summary = f"**Max**\n{summary}"
    line = _wiki_line(card)
    if line:
        summary = f"{summary}\n{line}"
    title = f"{card['name']} {_level_label(card, to_star)}".strip()
    heading = discord.utils.escape_mentions(discord.utils.escape_markdown(title))
    footer = _credit(card, f"{cardlib.copies_for(card['tier'], to_star)} copies behind")
    container = discord.ui.Container(
        discord.ui.TextDisplay(f"**{heading}**\n{summary}"),
        discord.ui.MediaGallery(discord.MediaGalleryItem(
            f"attachment://{file.filename}", description=title)),
        discord.ui.TextDisplay(f"-# {footer}"),
        colour=cardlib.TIER_COLORS[card["tier"]],
    )
    return discord.ui.DesignerView(container, timeout=None, store=False), file


class FuseView(discord.ui.View):
    def __init__(self, owner_id: int, card: dict, from_star: int, spend: dict):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.card = card
        self.from_star = from_star
        self.spend = spend
        self.message = None
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_notice("Not your fusion"), ephemeral=True)
            return False
        if self.done:
            await interaction.response.defer()
            return False
        return True

    async def on_timeout(self):
        if self.done or self.message is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(content="-# Fusion expired", view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Fuse", style=discord.ButtonStyle.danger)
    async def confirm(self, button: discord.ui.Button,
                      interaction: discord.Interaction):
        self.done = True
        await interaction.response.defer()
        receipt, file = await _do_fuse(self.owner_id, self.card, self.from_star,
                                       self.spend)
        if isinstance(receipt, discord.ui.DesignerView):
            return await interaction.edit_original_response(
                content=None, embed=None, file=file, attachments=[], view=receipt)
        await interaction.edit_original_response(
            content=None, embed=receipt or _notice("Copies changed\nTry again"),
            view=None)

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.secondary)
    async def cancel(self, button: discord.ui.Button,
                     interaction: discord.Interaction):
        self.done = True
        await interaction.response.edit_message(
            content=None, embed=_notice(f"Kept **{self.card['name']}**"),
            view=None)


async def _do_merge(user_id: int, cards: list):
    tier = cards[0]["tier"]
    wishes = set(await asyncio.to_thread(cardlib.db_get_wishes, user_id))
    out = cardlib.roll_in_tier(tier, wishes)
    try:
        result = await asyncio.to_thread(cardlib.db_merge, user_id,
                                         [c["slug"] for c in cards], out["slug"])
    except cardlib.CardLocked:
        return _notice("Card locked\nUse /card unlock first"), None
    if result is None:
        return None, None

    file = await asyncio.to_thread(card_file, out, None, 0,
                                   cardlib.tier_max_stars(out))
    embed = discord.Embed(
        title=out["name"],
        description=(f"-{cards[0]['name']}\n-{cards[1]['name']}"
                     + ("\nNew" if result["new"] else "")),
        color=cardlib.TIER_COLORS[tier])
    embed.set_image(url=f"attachment://{file.filename}")
    embed.set_footer(text=_credit(out, f"{_tier_label(tier)} merge"))
    return embed, file


async def _do_merge_limited(user_id: int, cards: list):
    try:
        result = await asyncio.to_thread(cardlib.db_merge_limited, user_id,
                                         [c["slug"] for c in cards])
    except cardlib.CardLocked:
        return _notice("Card locked\nUse /card unlock first"), None, None
    if "reason" in result:
        text = ("No unminted Limited cards left" if result["reason"] == "empty"
                else "Cards changed\nTry again")
        return _notice(text), None, None

    card = result["card"]
    file = await asyncio.to_thread(card_file, card, None, 0, 0)
    if result["kept"]:
        lost = next(c["name"] for c in cards if c["slug"] in result["lost"])
        title, body = f"{discord.utils.escape_markdown(card['name'])} came back", f"Lost **{discord.utils.escape_markdown(lost)}**"
    else:
        title = discord.utils.escape_markdown(card["name"])
        body = f"Lost **{discord.utils.escape_markdown(cards[0]['name'])}** and **{discord.utils.escape_markdown(cards[1]['name'])}**"
    embed = discord.Embed(title=title, description=body,
                          color=cardlib.TIER_COLORS["member"])
    embed.set_image(url=f"attachment://{file.filename}")
    embed.set_footer(text=_credit(card, f"{result['pool']} unminted in the draw"))
    return embed, file, None if result["kept"] else card


class LimitedMergeView(discord.ui.View):
    def __init__(self, owner_id: int, cards: list):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.cards = cards
        self.message = None
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_notice("Not your merge"), ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.done or self.message is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(content="-# Merge expired", view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Merge", style=discord.ButtonStyle.danger)
    async def confirm(self, button: discord.ui.Button,
                      interaction: discord.Interaction):
        self.done = True
        await interaction.response.defer()
        embed, file, announce = await _do_merge_limited(self.owner_id, self.cards)
        await interaction.edit_original_response(
            content=None, embed=embed, file=file, attachments=[], view=None)
        await _announce_and_reward(interaction.channel, interaction.user,
                                   [announce] if announce else [])

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.secondary)
    async def cancel(self, button: discord.ui.Button,
                     interaction: discord.Interaction):
        self.done = True
        await interaction.response.edit_message(
            content=None, embed=_notice("Kept both Limited cards"), view=None)


class DiscardView(discord.ui.View):
    """Confirm before a fabled or mythic goes. Owner only, one shot."""

    def __init__(self, owner_id: int, card: dict, count: int):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.card = card
        self.count = count
        self.message = None
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=_notice("Not your discard"), ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.done or self.message is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(content="-# Discard expired", view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Discard", style=discord.ButtonStyle.danger)
    async def confirm(self, button: discord.ui.Button,
                      interaction: discord.Interaction):
        self.done = True
        await interaction.response.defer()
        embed, file, _ = await _do_discard(self.owner_id, self.card, self.count)
        if embed is None:
            return await interaction.edit_original_response(
                content=None,
                embed=_notice("Copies changed"), view=None)
        await interaction.edit_original_response(
            content=None, embed=embed, file=file, attachments=[], view=None)
        await _announce_and_reward(interaction.channel, interaction.user, [])

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.secondary)
    async def cancel(self, button: discord.ui.Button,
                     interaction: discord.Interaction):
        self.done = True
        await interaction.response.edit_message(
            content=None, embed=_notice(f"Kept **{self.card['name']}**"),
            view=None)


class Cards(commands.Cog):
    # /reel and /bait stay at the top level because they are run constantly.
    tank = SlashCommandGroup(name="tank", description=ctext.TANK,
                             guild_ids=TAQ_GUILD_IDS)
    admin = tank.create_subgroup(name="admin",
                                 description=ctext.ADMIN)
    card = SlashCommandGroup(name="card", description=ctext.CARD,
                             guild_ids=TAQ_GUILD_IDS)
    wish = card.create_subgroup(name="wishlist",
                                description=ctext.WISH)

    def __init__(self, client):
        self.client = client
        self.reels = ReelCoordinator()

    async def cog_check(self, ctx: discord.ApplicationContext) -> bool:
        return await _channel_allowed(ctx)

    async def cog_command_error(self, ctx: discord.ApplicationContext,
                                error: Exception):
        await _channel_error(ctx, error)

    @commands.Cog.listener()
    async def on_ready(self):
        await asyncio.to_thread(cardlib.db_ensure_tables)
        try:
            cs = cardlib.load_card_set()
            log(SYSTEM, f"Card set loaded: {len(cs['cards'])} cards",
                context="cards")
        except Exception as e:
            log(ERROR, f"Card set failed to load: {e}", context="cards")

    # ── /reel ────────────────────────────────────────────────────────────────

    @slash_command(name="reel",
                   description=ctext.REEL,
                   guild_ids=TAQ_GUILD_IDS)
    async def reel(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        who = ctx.author.display_name
        async with self.reels.lock(ctx.author.id):
            await self.reels.update_views(ctx.author.id, busy=True)
            try:
                embed, file, info, card = await _do_reel(ctx.author.id, who)
            except Exception:
                await self.reels.update_views(ctx.author.id, exhausted=False)
                raise

            if embed is None:
                exhausted = info == "out"
                await self.reels.update_views(
                    ctx.author.id, exhausted=exhausted)
                if exhausted:
                    refresh = cardlib.next_refresh_ts()
                    return await ctx.followup.send(
                        embed=_notice(ctext.no_reels(refresh)),
                        ephemeral=True)
                return await ctx.followup.send(
                    embed=_notice(_failure_text(info)), ephemeral=True)

            view = ReelView(self.reels, ctx.author.id, who, card,
                            exhausted=(info == 0))
            await self.reels.update_views(
                ctx.author.id, exhausted=(info == 0), skip=view)
            # wait=True so the view can disable its own button when it times out.
            view.message = await ctx.followup.send(
                content=_history_content([]),
                embed=embed, file=file, view=view, wait=True)
        await _announce_and_reward(ctx.channel, ctx.author, [card])

    # ── /bait ────────────────────────────────────────────────────────────────

    @slash_command(name="bait",
                   description=ctext.BAIT,
                   guild_ids=TAQ_GUILD_IDS)
    async def bait(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        result = await asyncio.to_thread(cardlib.db_claim_daily, ctx.author.id)

        if not result["ok"]:
            if result["reason"] == "unspent":
                held = result["bait_reels"]
                return await ctx.followup.send(
                    embed=_notice(f"Spend your **{held}** bait reel"
                                  f"{'' if held == 1 else 's'} first"),
                    ephemeral=True)
            reset = await asyncio.to_thread(cardlib.db_next_daily_reset)
            return await ctx.followup.send(
                embed=_notice(f"Bait already used, more <t:{reset}:R>"),
                ephemeral=True)

        # Two numbers and the streak. What bait reels are and where passive
        # pearls come from belong in /tank help, not in every claim.
        streak = result["streak"]
        embed = discord.Embed(
            title="Bait",
            description=(f"**+{result['bait_reels']}** Reels, "
                         f"**+{result['gained']:,}** Pearls"),
            color=ctext.ACCENT)
        footer = (f"{streak} Day Streak" if cardlib.next_daily_tier(streak)
                  else "Max Streak")
        if result["streak_saved"]:
            footer += " (saved)"
        if result.get("tank_tier", 0) >= cardlib.STREAK_SAVE_TIER:
            left = cardlib.streak_save_days_left(result.get("streak_save_age"))
            footer += (", Streak save 1/1" if not left else
                       f", Streak save 0/1 (back in {ctext.count(left, 'day')})")
        embed.set_footer(text=footer)
        reset = await asyncio.to_thread(cardlib.db_next_daily_reset)
        await ctx.followup.send(
            content=f"-# {ctext.next_line('Bait refresh', reset)}", embed=embed)

    @tank.command(name="help", description=ctext.HELP)
    async def tank_help(self, ctx: discord.ApplicationContext):
        await ctx.defer(ephemeral=True)
        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        cs = cardlib.load_card_set()
        cap = cardlib.bank_cap(wallet["tank_tier"])
        pct = int(cardlib.WISH_REDIRECT_CHANCE * 100)
        set_pct = int(cardlib.SET_RATING_SHARE * 100)

        embed = discord.Embed(
            title="Tank help",
            description=(
                f"**{len(cs['cards'])}** Wynncraft cards\n"
                "Reeling cards gives you Pearls"),
            color=ctext.ACCENT)

        embed.add_field(
            name="Basics",
            value=(f"`/reel` Pull a card\n"
                   f"**{cardlib.REELS_PER_WINDOW}** Reels every 6h\n"
                   f"Bank: **{cap}** (Reels you can store before a refresh "
                   "goes to waste)\n\n"
                   "`/bait` Claim daily Reels and Pearls (stronger with streak)\n"
                   f"Caps at **{cardlib.MAX_BAIT_REELS}** Reels and "
                   f"**{cardlib.DAILY_TIERS[-1]['pearls']}** Pearls\n"
                   f"+1 daily Reel at {cardlib.TANK_TIERS[cardlib.MAX_TANK]['name']} Tank Tier\n\n"
                   "`/tank ping` Toggle refresh pings"),
            inline=False)
        embed.add_field(
            name="Streak save",
            value=(f"Tank Tier {cardlib.STREAK_SAVE_TIER} "
                   f"({cardlib.TANK_TIERS[cardlib.STREAK_SAVE_TIER]['name']}) "
                   f"saves your streak on one missed bait day every {cardlib.STREAK_SAVE_DAYS} days"),
            inline=False)
        embed.add_field(
            name="Your tank",
            value=("`/tank profile` View balance and stats\n"
                   "`/tank list` View tank and its contents\n"
                   "`/tank view` View a specific card in your tank\n"
                   "`/tank upgrade` Upgrade for a bigger bank, Passive Pearls "
                   "and more wishes\n"
                   "`/tank leaderboard` View top collectors by Rating"),
            inline=False)
        embed.add_field(
            name="Rating",
            value=("Your score on `/tank leaderboard`\n"
                   f"{_rating_table()}\n"
                   "Only your highest starred copy of a card counts\n"
                   f"Complete a set: gain **+{set_pct}%** of its cards' "
                   "base values on top"),
            inline=False)
        embed.add_field(
            name="Card actions",
            value=("`/card fuse` Feed a card its own copies for a star\n"
                   f"Max costs: {_max_costs()}\n"
                   "`/card merge` Merge two plain cards of a rarity into a "
                   "new roll (wishlist applies)\n"
                   "`/card discard` Discard plain dupes into lower-tier rolls "
                   "(wishlist does not apply)\n"
                   f"{_yield_line()}\n"
                   f"`/card trade` Complete up to "
                   f"**{cardlib.TRADE_RATE_LIMIT.trades} trades per "
                   f"{cardlib.TRADE_RATE_LIMIT.period}** (resets at 00:00 UTC)\n"
                   "`/card sets` View progress in card sets"),
            inline=False)
        embed.add_field(
            name="Card catalogue",
            value=("`/card list` View all cards\n"
                   "`/card view` Preview a card\n"
                   "`/card owners` View who holds a card\n"
                   "`/card rates` View the odds\n"
                   "`/card lock` Protect a card\n"
                   "`/card unlock` Remove its lock"),
            inline=False)
        embed.add_field(
            name="Wishes",
            value=(f"`/card wishlist add` Target a card\n"
                   f"**{pct}%** of that tier can become it "
                   "(does not apply to Limited)"),
            inline=False)

        refresh = cardlib.next_refresh_ts()
        embed.set_footer(
            text=f"{wallet['total_reels']} Reel"
                 f"{'' if wallet['total_reels'] == 1 else 's'}, "
                 f"{wallet['pearls']:,} Pearls")
        await ctx.followup.send(
            content=f"-# {ctext.next_line('Next', refresh)}", embed=embed)

    # ── /tank view ───────────────────────────────────────────────────────────

    @tank.command(name="view", description="View a specific card in your tank")
    async def tank_view(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Owned card",
                             autocomplete=_autocomplete_owned),
    ):
        await ctx.defer()
        match = await asyncio.to_thread(_resolve, card)
        entry = match and await asyncio.to_thread(
            cardlib.db_get_entry, ctx.author.id, match["slug"])
        # Whether the name is a card they have not pulled, a member whose card
        # is unminted, or a typo, the answer is the same: it is not in here.
        if not entry:
            return await ctx.followup.send(
                embed=_notice(f"**{discord.utils.escape_markdown(card.strip())}** isn't in your tank"),
                ephemeral=True)

        stars = entry["best"]
        file = await asyncio.to_thread(card_file, match, None, stars,
                                       cardlib.tier_max_stars(match))
        embed = discord.Embed(color=_card_color(match),
                              description=_card_description(match))
        embed.set_image(url=f"attachment://{file.filename}")
        held = "" if match.get("member") else ", ".join(
            f"{c}× {ctext.level_name(_level_label(match, st))}"
            for st, c in sorted(entry["levels"].items()))
        embed.set_footer(text=_credit(match, held))
        await ctx.followup.send(embed=embed, file=file)

    # ── /tank list ───────────────────────────────────────────────────────────

    @tank.command(name="list", description="View tank and its contents")
    async def tank_list(
        self, ctx: discord.ApplicationContext,
        member: discord.Option(
            discord.Member,
            description="Player",
            required=False, default=None),
        tier: discord.Option(
            str, description="Tier",
            required=False, default=None, choices=TIER_CHOICES),
        sort: discord.Option(
            str, description="Order",
            required=False, default="tier",
            choices=[discord.OptionChoice("Tier", "tier"),
                     discord.OptionChoice("Stars", "stars"),
                     discord.OptionChoice("Copies", "copies"),
                     discord.OptionChoice("Name", "name")]),
    ):
        await ctx.defer()
        target = member or ctx.author
        mine = target.id == ctx.author.id

        owned = await asyncio.to_thread(cardlib.db_get_collection, target.id)
        rating = cardlib.collection_rating(owned)
        everything = owned
        if tier:
            members = await asyncio.to_thread(
                cardlib.db_get_member_cards,
                [s for s in owned if cardlib.is_member_slug(s)])
            owned = {slug: e for slug, e in owned.items()
                     if _tier_of(cardlib.get_card(slug) or members.get(slug)) == tier}
        cs = cardlib.load_card_set()
        # Only read a wallet for the viewer. db_get_wallet creates the row it
        # reads, so asking for someone else's would open a tank they may never
        # have played, and their pearls are not the viewer's business anyway.
        wallet = (await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
                  if mine else None)

        if not owned:
            if tier:
                whose = "your" if mine else f"{discord.utils.escape_markdown(target.display_name)}'s"
                return await ctx.followup.send(
                    embed=_notice(f"No {_tier_label(tier)} cards "
                                  f"in {whose} tank"),
                    ephemeral=True)
            if not mine:
                return await ctx.followup.send(
                    embed=_notice(f"{discord.utils.escape_markdown(target.display_name)} has no cards"),
                    ephemeral=True)
            return await ctx.followup.send(
                embed=_notice(f"Empty tank\n{wallet['total_reels']} Reel"
                              f"{'' if wallet['total_reels'] == 1 else 's'} ready"),
                ephemeral=True)

        members = await asyncio.to_thread(
            cardlib.db_get_member_cards,
            [s for s in owned if cardlib.is_member_slug(s)])

        rows = []
        for slug, entry in owned.items():
            c = cardlib.get_card(slug) or members.get(slug)
            if c:
                rows.append((c, entry))

        total_copies = sum(e["total"] for _, e in rows)
        # Limited cards sit outside the static set, so they count on their own
        # rather than inflating a fraction whose total cannot include them.
        limited = 0
        if tier == "member":
            have = len(rows)
            of = len(await asyncio.to_thread(cardlib.db_get_pool))
        else:
            limited = sum(1 for c, _ in rows if c.get("member"))
            have = len(rows) - limited
            of = (cardlib.tier_counts().get(tier, 0) if tier
                  else len(cs["cards"]))
        standings = await asyncio.to_thread(cardlib.db_standings,
                                            cardlib.STANDINGS_TTL)
        # The live collection places the user, so the place matches the Rating.
        place = cardlib.standing_rank(target.id, everything, standings)

        what = f"{_tier_label(tier)} Cards" if tier else "Cards"
        stats = [(f"{have}/{of}", what)]
        if limited:
            stats.append((str(limited), ctext.LIMITED))
        stats += [(str(total_copies), "Copies"),
                 (f"{rating:,} (#{place})" if place else f"{rating:,}",
                  "Rating")]
        if mine:
            stats.append((f"{wallet['pearls']:,}", "Pearls"))
        else:
            spares = sum(e["total"] - 1 for _, e in rows if e["total"] > 1)
            stats.append((str(spares), ctext.plural(spares, "Spare")))

        stacks = cardlist.build_stacks(rows, sort)
        tank_tier = (wallet["tank_tier"] if mine else
                     await asyncio.to_thread(cardlib.db_get_tank_tier, target.id))
        look = card_theme.look(tank_tier)
        tank_name = cardlib.TANK_TIERS[tank_tier]["name"]
        # The tier badge names the tank on the image; the alt text says it.
        title = f"{await _name(ctx, target)}'s tank"
        alt_title = f"{title} ({tank_name})"

        def render(index):
            return cardlist.page_file(stacks, index, title, stats, look,
                                      alt_title)

        total = cardlist.page_count(stacks)
        if total == 1:
            return await ctx.followup.send(
                file=await asyncio.to_thread(render, 0))
        paginator = LazyImagePaginator(total, render, timeout=180)
        add_paginator_buttons(paginator)
        await paginator.prepare()
        await respond_paginator(paginator, ctx.interaction)

    @card.command(name="sets", description="View progress in card sets")
    async def card_sets(
        self, ctx: discord.ApplicationContext,
        member: discord.Option(
            discord.Member,
            description="Player",
            required=False, default=None),
    ):
        await ctx.defer()
        target = member or ctx.author
        mine = target.id == ctx.author.id
        owned = await asyncio.to_thread(cardlib.db_get_collection, target.id)
        progress = cardlib.set_progress(owned)
        if not progress:
            return await ctx.followup.send(embed=_notice("No sets yet"),
                                           ephemeral=True)
        progress.sort(key=lambda p: (not p["complete"],
                                     -p["owned"] / p["total"], p["set"]["name"]))
        done = sum(p["complete"] for p in progress)
        earned = sum(cardlib.set_rating(p["set"])
                     for p in progress if p["complete"])
        stats = [(f"{done}/{len(progress)}", "Complete")]
        if earned:
            stats.append((f"+{earned}", "Rating"))
        rows = [[p["complete"],
                 (p["set"]["name"], panels.ACCENT if p["complete"] else panels.WHITE),
                 (p["owned"], p["total"]),
                 f"{p['owned']}/{p['total']}",
                 f"+{cardlib.set_rating(p['set'])}"]
                for p in progress]
        title = "Your sets" if mine else f"{await _name(ctx, target)}'s sets"
        png = await asyncio.to_thread(
            lambda: panels.to_png(panels.render_table(
                title, stats, SET_COLS, rows, 0, None,
                per_page=max(1, len(rows)), name_title=not mine)))
        alt = panels.table_alt(title, stats, SET_COLS, rows, 0,
                               max(1, len(rows)))
        view = SetPickView(ctx.author.id, target, progress, set(owned), png,
                           alt)
        view.message = await ctx.followup.send(
            file=panels.as_file(png, "sets", alt), view=view)

    # ── /tank profile ────────────────────────────────────────────────────────

    @tank.command(name="profile",
                  description="View balance and stats")
    async def tank_profile(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        owned = await asyncio.to_thread(cardlib.db_get_collection, ctx.author.id)
        wishes = await asyncio.to_thread(cardlib.db_get_wishes, ctx.author.id)
        cs = cardlib.load_card_set()

        tier = wallet["tank_tier"]
        spec = cardlib.TANK_TIERS[tier]
        copies = sum(e["total"] for e in owned.values()) if owned else 0

        reels_value = f"{wallet['reels']}/{spec['bank']}"
        if wallet["bait_reels"]:
            reels_value += f" + {wallet['bait_reels']} Bait"
        limited = sum(1 for s in owned if cardlib.is_member_slug(s))
        cards_value = f"{len(owned) - limited}/{len(cs['cards'])}"
        rating = cardlib.collection_rating(owned)

        # Long-term standing first, then collection, spending, and the daily streak.
        tiles = [("Rating", f"{rating:,}"),
                 ("Cards", cards_value)]
        progress = cardlib.set_progress(owned)
        if progress:
            tiles.append(("Sets", f"{sum(p['complete'] for p in progress)}"
                                  f"/{len(progress)}"))
        tiles += [("Copies", f"{copies:,}"),
                  ("Pulled", f"{wallet['total_reeled']:,}"),
                  ("Reels", reels_value),
                  ("Pearls", f"{wallet['pearls']:,}"),
                  ("Passive Pearls", ctext.passive_value(spec["trickle"])),
                  ("Streak", f"{wallet['streak']} day"
                             f"{'' if wallet['streak'] == 1 else 's'}"),
                  # Always shown, even at 0, so every tank fills the same four
                  # rows and the depth meter beside them never changes height.
                  (ctext.LIMITED, str(limited))]
        if tier >= cardlib.STREAK_SAVE_TIER:
            left = cardlib.streak_save_days_left(wallet.get("streak_save_age"))
            tiles.append(("Streak save", "1/1 ready" if not left else
                          f"0/1, back in {ctext.count(left, 'day')}"))
        if tier == cardlib.MAX_TANK:
            tiles.append(("Bait bonus", "+1 daily Reel"))

        note = None
        if tier < cardlib.MAX_TANK:
            nxt = cardlib.TANK_TIERS[tier + 1]
            note = panels.upgrade_note(nxt["name"], wallet["pearls"],
                                       nxt["cost"])

        standings = await asyncio.to_thread(cardlib.db_standings,
                                            cardlib.STANDINGS_TTL)
        place = cardlib.standing_rank(ctx.author.id, owned, standings)
        # The tier badge names the tank on the image; the alt text says it.
        subtitle = f"Rank: #{place}" if place else "Rank: Unranked"

        name = await _name(ctx, ctx.author)
        wish_rows = _wish_rows(wishes)
        image = await asyncio.to_thread(
            panels.render_profile,
            f"{name}'s tank",
            subtitle, tiles,
            f"Wishes ({len(wishes)}/{spec['wishes']})", wish_rows,
            note, card_theme.look(tier))
        png = await asyncio.to_thread(panels.to_png, image)
        alt = panels.alt_text(
            f"{name}'s tank, {spec['name']} (Tier {tier}), "
            f"{subtitle}",
            [(v, label) for label, v in tiles],
            [panels.wish_alt(f"Wishes ({len(wishes)}/{spec['wishes']})", [],
                             wish_rows, 0),
             "".join(t for t, _ in note) if note else ""])
        await ctx.followup.send(file=panels.as_file(png, "profile", alt))

    # ── /tank ping ───────────────────────────────────────────────────────────

    @tank.command(name="ping",
                  description="Toggle refresh pings")
    async def tank_ping(self, ctx: discord.ApplicationContext):
        await ctx.defer(ephemeral=True)
        role = ctx.guild.get_role(CARD_PING_ROLE_ID) if CARD_PING_ROLE_ID else None
        if role is None:
            return await ctx.followup.send(
                embed=_notice("No reel ping role set"))
        me = ctx.guild.me
        if not me or not me.guild_permissions.manage_roles or role >= me.top_role:
            return await ctx.followup.send(
                embed=_notice(f"Move {role.mention} below my top role"))

        reason = f"/tank ping by {ctx.author} ({ctx.author.id})"
        try:
            if role in ctx.author.roles:
                await ctx.author.remove_roles(role, reason=reason)
                return await ctx.followup.send(
                    embed=_notice("Reel pings off"))
            await ctx.author.add_roles(role, reason=reason)
        except discord.Forbidden:
            return await ctx.followup.send(
                embed=_notice(f"I can't hand out {role.mention}"))
        refresh = cardlib.next_refresh_ts()
        await ctx.followup.send(
            embed=_notice("Reel pings on\n"
                          + ctext.next_line("Next", refresh)))

    # ── /tank upgrade ────────────────────────────────────────────────────────

    @tank.command(name="upgrade",
                  description="Upgrade for a bigger bank, Passive Pearls and more wishes")
    async def tank_upgrade(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        tier = wallet["tank_tier"]
        if tier >= cardlib.MAX_TANK:
            return await ctx.followup.send(
                embed=_notice("Tank already maxed"),
                ephemeral=True)

        nxt = cardlib.TANK_TIERS[tier + 1]
        if wallet["pearls"] < nxt["cost"]:
            return await ctx.followup.send(
                embed=_notice(
                    f"{nxt['name']} costs {nxt['cost']:,} Pearls — you have "
                    f"{wallet['pearls']:,}"), ephemeral=True)

        ok = await asyncio.to_thread(cardlib.db_upgrade_tank, ctx.author.id,
                                     tier + 1)
        if not ok:
            return await ctx.followup.send(
                embed=_notice("Upgrade changed\nTry again"),
                ephemeral=True)

        embed = discord.Embed(
            title=f"Tank: {nxt['name']}",
            description=(f"Bank: **{nxt['bank']}**\n"
                         f"Passive Pearls: **{ctext.per_hour(nxt['trickle'])}**\n"
                         f"Wishes: **{nxt['wishes']}**"),
            color=ctext.ACCENT)
        if tier + 1 == cardlib.MAX_TANK:
            embed.add_field(name="Bait bonus", value="+1 daily Reel")
        if tier + 1 == cardlib.STREAK_SAVE_TIER:
            embed.add_field(name="Streak save",
                            value=f"One missed day every {cardlib.STREAK_SAVE_DAYS} days")
        if tier + 1 < cardlib.MAX_TANK:
            after = cardlib.TANK_TIERS[tier + 2]
            embed.set_footer(
                text=f"Next: {after['name']} for {after['cost']:,} Pearls")
        await ctx.followup.send(embed=embed)

    # ── /tank leaderboard ────────────────────────────────────────────────────

    @tank.command(name="leaderboard",
                  description="View top collectors by Rating")
    async def tank_leaderboard(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        standings = await asyncio.to_thread(cardlib.db_standings)
        if not standings:
            return await ctx.followup.send(embed=_notice("No tanks yet"),
                                           ephemeral=True)
        cs = cardlib.load_card_set()
        of = len(cs["cards"])
        set_total = len(cardlib.set_progress({}))
        mine = next((r for r in standings if r["user"] == ctx.author.id), None)

        ranks = await asyncio.to_thread(cardlib.db_get_ranks,
                                        [r["user"] for r in standings])
        names = await _names(ctx, [r["user"] for r in standings])
        rows = []
        for r in standings:
            name = names[r["user"]]
            limited = r.get("limited", 0)
            color = panels.rank_text_color(ranks.get(r["user"]))
            rows.append([
                # Gold, silver, bronze; the number still says the place.
                (str(r["rank"]), panels.MEDALS.get(r["rank"], panels.WHITE)),
                (name, color),
                f"{r['rating']:,}",
                f"{r['uniques'] - limited}/{of}",
                f"{r.get('sets', 0)}/{set_total}",
                str(limited) if limited else "-",
                f"{r['copies']:,}"])

        # An empty tank is not on the board; say so, as the profile does.
        stats = [("Unranked", "Your rank")]
        if mine:
            stats = [(f"#{mine['rank']}", "Your rank"),
                      (f"{mine['rating']:,}", "Your rating")]
        await _send_table(ctx, "leaderboard", "Top tanks", stats,
                          LEADERBOARD_COLS, rows,
                          per_page=LEADERBOARD_SIZE)

    async def _set_card_lock(self, ctx, name: str, locked: bool):
        await ctx.defer(ephemeral=True)
        card = await asyncio.to_thread(_resolve, name)
        if not card or not await asyncio.to_thread(
                cardlib.db_set_card_lock, ctx.author.id, card["slug"], locked):
            return await ctx.followup.send(embed=_notice("Card isn't in your tank"))
        state = "Locked" if locked else "Unlocked"
        text = f"{state} **{discord.utils.escape_markdown(card['name'])}**"
        await ctx.followup.send(embed=_notice(text))

    @card.command(name="lock", description="Protect every copy of a card from being used or traded")
    async def card_lock(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Card to lock",
                             autocomplete=_autocomplete_lockable),
    ):
        await self._set_card_lock(ctx, card, True)

    @card.command(name="unlock", description="Allow a locked card to be used or traded")
    async def card_unlock(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Card to unlock",
                             autocomplete=_autocomplete_locked),
    ):
        await self._set_card_lock(ctx, card, False)

    @card.command(
        name="fuse",
        description="Feed copies into a card for its next star")
    async def card_fuse(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Card to raise",
                             autocomplete=_autocomplete_fusable),
    ):
        await ctx.defer()
        slug = card

        match = cardlib.get_card(slug) or await asyncio.to_thread(
            cardlib.db_get_member_card, slug)
        if match is None:
            return await ctx.followup.send(embed=_notice("Card missing"),
                                           ephemeral=True)
        if match.get("member"):
            return await ctx.followup.send(
                embed=_notice("Member cards cannot fuse"),
                ephemeral=True)
        entry = await asyncio.to_thread(cardlib.db_get_entry, ctx.author.id, slug)
        levels = (entry or {}).get("levels", {})
        ceiling = cardlib.tier_max_stars(match)
        from_star = cardlib.highest_fusable_star(match, levels)
        if from_star is None and levels and not any(
                star < ceiling and count for star, count in levels.items()):
            return await ctx.followup.send(
                embed=_notice(f"**{match['name']}** is maxed"),
                ephemeral=True)

        per_stars, per_pearls = cardlib.fusion_cost(match["tier"])
        if from_star is None:
            target = max(
                (star for star, count in levels.items()
                 if star < ceiling and count),
                default=0)
            spare = max(0, sum(
                count for star, count in levels.items() if star <= target) - 1)
            return await ctx.followup.send(
                embed=_notice(f"Need **{per_stars}** other copies\n"
                              f"You have {spare}"),
                ephemeral=True)

        played = cardlib.simulate_fusion(levels, from_star, 1, per_stars)
        if played is None:
            return await ctx.followup.send(
                embed=_notice("Copies changed\nTry again"),
                ephemeral=True)

        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        if wallet["pearls"] < per_pearls:
            return await ctx.followup.send(
                embed=_notice(f"Need **{per_pearls:,}** Pearls\n"
                              f"You have {wallet['pearls']:,}"),
                ephemeral=True)

        starred = {st: n for st, n in played["spent"].items() if st > 0}
        if starred:
            lost = ", ".join(f"{n}× {_star_name(match, st)}"
                             for st, n in sorted(starred.items()))
            view = FuseView(ctx.author.id, match, from_star, played["spent"])
            view.message = await ctx.followup.send(
                embed=_notice(f"Fusing **{match['name']}** spends {lost}\n"
                              "Their stars are lost"),
                view=view, wait=True)
            return

        receipt, file = await _do_fuse(ctx.author.id, match, from_star,
                                       played["spent"])
        if isinstance(receipt, discord.ui.DesignerView):
            return await ctx.followup.send(view=receipt, file=file)
        if receipt is None:
            return await ctx.followup.send(
                embed=_notice("Copies changed\nTry again"),
                ephemeral=True)
        await ctx.followup.send(embed=receipt)

    @card.command(
        name="discard",
        description="Discard plain dupes into lower-tier rolls")
    async def card_discard(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Plain copies",
                             autocomplete=_autocomplete_discardable),
        count: discord.Option(
            int, description="Amount",
            required=False, default=1, min_value=1),
    ):
        await ctx.defer()
        picked = _parse_stack(card)
        if picked is None:
            return await ctx.followup.send(
                embed=_notice("Pick from the list"),
                ephemeral=True)
        slug, star = picked
        if cardlib.is_member_slug(slug):
            return await ctx.followup.send(
                embed=_notice("Member cards cannot discard"),
                ephemeral=True)
        match = cardlib.get_card(slug)
        if match is None:
            return await ctx.followup.send(embed=_notice("Card missing"),
                                           ephemeral=True)
        if star != 0:
            return await ctx.followup.send(
                embed=_notice(
                    f"Only Plain copies\n{_level_label(match, star)} is fused"),
                ephemeral=True)
        yld = cardlib.discard_yield(match)
        if yld is None:
            return await ctx.followup.send(
                embed=_notice("Commons cannot discard"), ephemeral=True)
        below, per = yld

        entry = await asyncio.to_thread(cardlib.db_get_entry, ctx.author.id, slug)
        have = (entry or {}).get("levels", {}).get(0, 0)
        if have < 1:
            return await ctx.followup.send(
                embed=_notice(f"No plain **{match['name']}**"),
                ephemeral=True)
        if count > have:
            return await ctx.followup.send(
                embed=_notice(f"Only **{have}** Plain "
                              f"cop{'y' if have == 1 else 'ies'}"),
                ephemeral=True)

        total = count * per
        if match["tier"] in cardlib.DISCARD_CONFIRM_TIERS:
            view = DiscardView(ctx.author.id, match, count)
            view.message = await ctx.followup.send(
                embed=_notice(
                    f"Discard **{count}× {match['name']}**\n"
                    f"Get **{total}** {_tier_label(below)}"
                    f"{'' if total == 1 else 's'}"),
                view=view, wait=True)
            return

        embed, file, _ = await _do_discard(ctx.author.id, match, count)
        if embed is None:
            return await ctx.followup.send(
                embed=_notice("Copies changed"),
                ephemeral=True)
        await ctx.followup.send(embed=embed, file=file)
        await _announce_and_reward(ctx.channel, ctx.author, [])

    @card.command(
        name="merge",
        description="Merge two plain cards of a rarity into a new roll")
    async def card_merge(
        self, ctx: discord.ApplicationContext,
        first: discord.Option(str, description="First card",
                              autocomplete=_autocomplete_mergeable),
        second: discord.Option(str, description="Second card",
                               autocomplete=_autocomplete_mergeable),
    ):
        await ctx.defer()
        picks = [_parse_stack(first), _parse_stack(second)]
        if None in picks:
            return await ctx.followup.send(embed=_notice("Pick both cards"),
                                           ephemeral=True)
        if any(star != 0 for _, star in picks):
            return await ctx.followup.send(embed=_notice("Only Plain copies"),
                                           ephemeral=True)
        slugs = [slug for slug, _ in picks]

        cards = []
        for slug in slugs:
            found = cardlib.get_card(slug) or await asyncio.to_thread(
                cardlib.db_get_member_card, slug)
            if found is None:
                return await ctx.followup.send(embed=_notice("Card missing"),
                                               ephemeral=True)
            cards.append(found)
        if _tier_of(cards[0]) != _tier_of(cards[1]):
            return await ctx.followup.send(
                embed=_notice("Pick two cards of one rarity"), ephemeral=True)

        owned = await asyncio.to_thread(cardlib.db_get_collection, ctx.author.id)
        for card in cards:
            have = owned.get(card["slug"], {}).get("levels", {}).get(0, 0)
            if have < slugs.count(card["slug"]):
                return await ctx.followup.send(
                    embed=_notice(f"Not enough Plain **{discord.utils.escape_markdown(card['name'])}**"),
                    ephemeral=True)

        if cards[0].get("member"):
            if cards[0]["slug"] == cards[1]["slug"]:
                return await ctx.followup.send(
                    embed=_notice("Pick two different Limited cards"),
                    ephemeral=True)
            pool = await asyncio.to_thread(cardlib.db_count_unminted)
            if pool == 0:
                return await ctx.followup.send(
                    embed=_notice("No unminted Limited cards left"),
                    ephemeral=True)
            chance = pool / (pool + cardlib.MERGE_INPUTS)
            view = LimitedMergeView(ctx.author.id, cards)
            view.message = await ctx.followup.send(
                embed=_notice(
                    f"Merge **{discord.utils.escape_markdown(cards[0]['name'])}** and **{discord.utils.escape_markdown(cards[1]['name'])}**\n"
                    f"**{chance:.0%}** chance of a new Limited card\n"
                    "Otherwise one of them comes back and the other is lost"),
                view=view, wait=True)
            return

        embed, file = await _do_merge(ctx.author.id, cards)
        if embed is None:
            return await ctx.followup.send(
                embed=_notice("Merge changed\nTry again"), ephemeral=True)
        await ctx.followup.send(embed=embed, file=file)
        await _announce_and_reward(ctx.channel, ctx.author, [])

    @card.command(name="trade", description="Trade cards with other collectors")
    async def card_trade(
        self, ctx: discord.ApplicationContext,
        member: discord.Option(discord.Member, description="Player"),
    ):
        await ctx.defer(ephemeral=True)
        if member.id == ctx.author.id:
            return await ctx.followup.send(embed=_notice("Pick someone else"),
                                           ephemeral=True)
        if member.bot:
            return await ctx.followup.send(embed=_notice("Bots have no tank"),
                                           ephemeral=True)

        mine = await _held_stacks(ctx.author.id, unlocked_only=True)
        theirs = await _held_stacks(member.id, unlocked_only=True)
        if not mine:
            return await ctx.followup.send(embed=_notice("You have no unlocked cards"),
                                           ephemeral=True)
        if not theirs:
            return await ctx.followup.send(
                embed=_notice(f"{discord.utils.escape_markdown(member.display_name)} has no unlocked cards"),
                ephemeral=True)

        view = TradeBuilderView(ctx.author, member, mine, theirs,
                                ctx.interaction)
        await ctx.followup.send(embed=view.embed(), view=view, ephemeral=True)

    # ── /tank admin ──────────────────────────────────────────────────────────

    @admin.command(name="set-channel",
                   description="Set card channel")
    @commands.has_permissions(administrator=True)
    async def tank_set_channel(
        self, ctx: discord.ApplicationContext,
        channel: discord.Option(
            discord.TextChannel,
            description="Channel",
            required=False, default=None),
    ):
        await ctx.defer(ephemeral=True)
        await asyncio.to_thread(cardlib.db_set_card_channel, ctx.guild.id,
                                channel.id if channel else None)
        if channel is None:
            return await ctx.followup.send(
                embed=_notice("Card channel cleared"))
        await ctx.followup.send(
            embed=_notice(f"Card channel: {channel.mention}"))

    @card.command(name="view",
                  description="Preview a card")
    async def card_view(
        self, ctx: discord.ApplicationContext,
        name: discord.Option(str, description="Card",
                             autocomplete=_autocomplete_pool),
    ):
        await ctx.defer()
        wanted = name.strip().lower()
        entries = await asyncio.to_thread(cardlib.db_get_pool)
        member = next((p for p in entries if p["name"].lower() == wanted), None)
        card = member or _find_card(name)
        if card is None:
            return await ctx.followup.send(
                embed=_notice(f"No drop named **{discord.utils.escape_markdown(name.strip())}**"),
                ephemeral=True)

        entry = await asyncio.to_thread(cardlib.db_get_entry, ctx.author.id,
                                        card["slug"])
        stars = entry["best"] if entry else 0
        file = await asyncio.to_thread(card_file, card, None, stars,
                                       cardlib.tier_max_stars(card))

        embed = discord.Embed(color=_card_color(card),
                              description=_card_description(card))
        embed.set_image(url=f"attachment://{file.filename}")

        if member:
            if card["retired"]:
                state = "Retired"
            elif card["minted"]:
                state = f"Held by <@{card['owner']}>"
            else:
                state = "Unminted"
            embed.add_field(name="Status", value=state, inline=False)

        owners = await asyncio.to_thread(cardlib.db_get_owners, card["slug"])
        embed.set_footer(text=_credit(
            card,
            f"You own {entry['total']}" if entry else "Not owned",
            ctext.count(len(owners), "owner")))
        await ctx.followup.send(embed=embed, file=file)

    @card.command(name="owners", description="View who holds a card")
    async def card_owners(
        self, ctx: discord.ApplicationContext,
        name: discord.Option(str, description="Card",
                             autocomplete=_autocomplete_pool),
    ):
        await ctx.defer()
        # Same lookup as /card view, so an unminted member answers "nobody"
        # rather than "no such card".
        wanted = name.strip().lower()
        entries = await asyncio.to_thread(cardlib.db_get_pool)
        card = (next((p for p in entries if p["name"].lower() == wanted), None)
                or _find_card(name))
        if card is None:
            return await ctx.followup.send(
                embed=_notice(f"No drop named **{discord.utils.escape_markdown(name.strip())}**"),
                ephemeral=True)

        owners = await asyncio.to_thread(cardlib.db_get_owners, card["slug"])
        if not owners:
            return await ctx.followup.send(
                embed=_notice(f"Nobody holds **{discord.utils.escape_markdown(card['name'])}** yet"),
                ephemeral=True)

        max_stars = cardlib.tier_max_stars(card)
        shown = owners[:OWNERS_SHOWN]
        ranks = await asyncio.to_thread(cardlib.db_get_ranks,
                                        [o["user"] for o in shown])
        places = _places(shown, lambda o: (o["copies"], o["best"]))
        names = await _names(ctx, [o["user"] for o in shown])
        rows = []
        for place, o in zip(places, shown):
            name = names[o["user"]]
            rows.append([
                (str(place), panels.MEDALS.get(place, panels.WHITE)),
                (name, panels.rank_text_color(ranks.get(o["user"]))),
                str(o["copies"]),
                (o["best"], max_stars)])
        more = len(owners) - OWNERS_SHOWN
        total = sum(o["copies"] for o in owners)
        stats = [(_tier_label(_tier_of(card)), "Rarity"),
                 (str(len(owners)), ctext.plural(len(owners), "Owner")),
                 (str(total), "In circulation")]
        await _send_table(
            ctx, "owners", card["name"], stats, OWNER_COLS, rows,
            note=f"+{more} more" if more > 0 else None,
            per_page=OWNERS_SHOWN, name_title=True)

    @card.command(name="list", description="View all cards")
    async def card_list(
        self, ctx: discord.ApplicationContext,
        tier: discord.Option(
            str, description="Tier",
            required=False, default=None, choices=TIER_CHOICES),
        card_set: discord.Option(
            str, name="set", description="Set",
            required=False, default=None, choices=_set_choices()),
        show: discord.Option(
            str, description="Which cards",
            required=False, default="all",
            choices=[discord.OptionChoice("All", "all"),
                     discord.OptionChoice("Missing", "missing"),
                     discord.OptionChoice("Owned", "owned")]),
    ):
        await ctx.defer()
        entries = await asyncio.to_thread(_pool_entries, tier, card_set)
        owned = await asyncio.to_thread(cardlib.db_get_collection, ctx.author.id)
        if show == "missing":
            entries = [e for e in entries if e["slug"] not in owned]
        elif show == "owned":
            entries = [e for e in entries if e["slug"] in owned]
        if not entries:
            return await ctx.followup.send(embed=_notice("Nothing here"),
                                           ephemeral=True)

        have = sum(1 for e in entries if e["slug"] in owned)
        members = sum(1 for e in entries if e.get("member"))

        names = await _names(
            ctx, {e["owner"] for e in entries
                  if e.get("member") and e["minted"] and not e["retired"]})
        rows = []
        for e in entries:
            status = ""
            if e.get("member"):
                if e["retired"]:
                    status = "Retired"
                elif e["minted"]:
                    status = f"Held by {names[e['owner']]}"
                # An unminted card has no holder; nothing follows its name.
            row_tier = cardlist.display_tier(e)
            name = [(e["name"], panels.tier_color(row_tier))]
            if status:
                name.append((f", {status}", panels.DIM))
            rows.append([row_tier, name, e["slug"] in owned])

        stats = [(str(len(entries)), "Cards"), (str(have), "Owned")]
        if members:
            stats.append((str(members), ctext.LIMITED))
        filters = [b for b in (
            _tier_label(tier) if tier else None,
            next((s["name"] for s in cardlib.load_card_set()["sets"]
                  if s["id"] == card_set), None) if card_set else None,
            show.capitalize() if show != "all" else None) if b]
        title = "Pool" + (f": {', '.join(filters)}" if filters else "")
        await _send_table(
            ctx, "pool", title, stats, POOL_COLS, rows,
            per_page=POOL_PER_PAGE)

    @card.command(name="rates", description="View the odds")
    async def card_rates(self, ctx: discord.ApplicationContext):
        await ctx.defer()
        counts = cardlib.tier_counts()
        entries = await asyncio.to_thread(cardlib.db_get_pool)
        unminted = sum(1 for p in entries if not p["minted"])

        rows = []
        for tier in cardlib.TIER_ORDER:
            if tier == "member":
                weight, pool = cardlib.MEMBER_CHANCE, unminted
            else:
                weight, pool = cardlib.TIER_WEIGHTS[tier], counts.get(tier, 0)
            # Odds of one specific card: the tier has to land, then that card
            # has to be the pick inside it.
            one = f"1 in {round(pool / (weight / 100)):,}" if pool else "-"
            rows.append(f"{_tier_label(tier):<11}{weight:>8.2f}%{pool:>7}{one:>15}")

        table = ("```\n"
                 + f"{'Tier':<11}{'Rate':>9}{'Cards':>7}{'Specific Card':>15}\n"
                 + "\n".join(rows) + "\n```")

        per_day = cardlib.REELS_PER_WINDOW * (24 * 3600 // cardlib.WINDOW_SECONDS)
        pct = int(cardlib.WISH_REDIRECT_CHANCE * 100)
        embed = discord.Embed(
            title="Rates",
            description=table,
            color=ctext.ACCENT)
        embed.add_field(
            name=f"Expected rates with {per_day} Reels a day:",
            value=("Legendary weekly\n"
                   "Fabled monthly\n"
                   "Mythic bi-monthly\n"
                   f"{ctext.LIMITED} every 4 months"),
            inline=False)
        embed.add_field(
            name="Wishlist",
            value=(f"{pct}% chance to get a wishlisted card in a given tier\n"
                   f"{ctext.LIMITED} cards cannot be wished for"),
            inline=False)
        embed.set_footer(
            text=f"{unminted}/{len(entries)} {ctext.LIMITED} cards available")
        await ctx.followup.send(embed=embed)

    @wish.command(
        name="add",
        description="Target a card")
    async def wish_add(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Card",
                             autocomplete=_autocomplete_wishable),
    ):
        await ctx.defer(ephemeral=True)
        match = await asyncio.to_thread(_resolve, card)
        if match is None:
            return await ctx.followup.send(
                embed=_notice(f"No card named **{discord.utils.escape_markdown(card)}**"))
        if not cardlib.is_wishable(match):
            return await ctx.followup.send(
                embed=_notice("Member cards cannot be wished"))

        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        limit = cardlib.wish_slots(wallet["tank_tier"])
        outcome = await asyncio.to_thread(cardlib.db_add_wish, ctx.author.id,
                                          match["slug"], limit)
        if outcome == "duplicate":
            return await ctx.followup.send(embed=_notice(
                f"**{match['name']}** is already on your wishlist"))
        if outcome == "full":
            # Wishes made before a tank lost slots are kept, so a list can sit
            # over the limit; say how many must go before one can be added.
            used = len(await asyncio.to_thread(cardlib.db_get_wishes, ctx.author.id))
            if used > limit:
                over = used - limit + 1
                return await ctx.followup.send(embed=_notice(
                    f"{used}/{limit} wish {ctext.plural(limit, 'slot')} used. "
                    f"Remove {over} to add another"))
            return await ctx.followup.send(embed=_notice(
                "Wish slot already used" if limit == 1
                else f"All {limit} wish slots already used"))
        pct = int(cardlib.WISH_REDIRECT_CHANCE * 100)
        used = len(await asyncio.to_thread(cardlib.db_get_wishes, ctx.author.id))
        await ctx.followup.send(embed=_notice(
            f"Wishing for **{match['name']}**. When you obtain a "
            f"{_tier_label(match['tier'])} there is a {pct}% chance "
            f"it will pull from your wishlist directly. {used}/{limit} "
            f"{ctext.plural(limit, 'slot')} used"))

    @wish.command(name="remove", description="Stop targeting a card")
    async def wish_remove(
        self, ctx: discord.ApplicationContext,
        card: discord.Option(str, description="Wished card",
                             autocomplete=_autocomplete_wished),
    ):
        await ctx.defer(ephemeral=True)
        match = await asyncio.to_thread(_resolve, card)
        if match is None:
            return await ctx.followup.send(
                embed=_notice(f"No card named **{discord.utils.escape_markdown(card)}**"))
        ok = await asyncio.to_thread(cardlib.db_remove_wish, ctx.author.id,
                                     match["slug"])
        await ctx.followup.send(embed=_notice(
            f"Removed **{discord.utils.escape_markdown(match['name'])}**" if ok
            else f"**{discord.utils.escape_markdown(match['name'])}** not wished"))

    @wish.command(name="list", description="View your wishlist")
    async def wish_list(self, ctx: discord.ApplicationContext):
        await ctx.defer(ephemeral=True)
        wishes = await asyncio.to_thread(cardlib.db_get_wishes, ctx.author.id)
        wallet = await asyncio.to_thread(cardlib.db_get_wallet, ctx.author.id)
        limit = cardlib.wish_slots(wallet["tank_tier"])
        pct = int(cardlib.WISH_REDIRECT_CHANCE * 100)
        tier = wallet["tank_tier"]
        stats = [(f"{len(wishes)}/{limit}", "Wishes")]
        rows = _wish_rows(wishes)
        tank_name = cardlib.TANK_TIERS[tier]["name"]
        image = await asyncio.to_thread(
            panels.render_wishes, "Your wishes", stats, rows, limit,
            f"{pct}% chance to get a wishlisted card in a given tier",
            card_theme.look(tier))
        png = await asyncio.to_thread(panels.to_png, image)
        await ctx.followup.send(
            file=panels.as_file(png, "wishes",
                                panels.wish_alt(f"Your wishes ({tank_name})",
                                                stats, rows, limit)),
            ephemeral=True)


def setup(client):
    client.add_cog(Cards(client))
