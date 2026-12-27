"""Card collection: the card set, drop odds, reel budget, pearls and trading.

Reels refresh on a fixed six-hour clock shared by everyone. Rather than a task
rewriting every wallet on the hour, the balance is refreshed lazily whenever a
wallet is touched: the current window is derived from the clock and compared
with the one stored on the row. Unused reels bank up to the tank's cap, so
sleeping through a refresh costs nothing while a week away still only leaves a
full bank rather than a huge backlog. Pearl trickle is caught up the same way.

Pearls are entirely separate from shells: nothing converts between them in
either direction, so a jackpot in one economy can never inflate the other.

DB functions here are blocking and expect to be called via asyncio.to_thread,
matching the rest of the bot.
"""

import json
import os
import random
import time
from collections import Counter
from dataclasses import dataclass
from typing import Literal, TypedDict

from psycopg2.extras import execute_values

from Helpers.database import DB, apply_schema

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD_SET_PATH = os.path.join(BASE, "data", "cards.json")
CARD_SETS_PATH = os.path.join(BASE, "data", "card_sets.json")

# ── Reel budget ──────────────────────────────────────────────────────────────
WINDOW_SECONDS = 6 * 60 * 60
REELS_PER_WINDOW = 3

# ── Drop odds ────────────────────────────────────────────────────────────────
# Worked backwards from what a month should feel like at 12 reels a day
# (84 a week, 360 a month): a legendary about weekly, a fabled about monthly,
# and a 1-in-4 chance of a member card somewhere in those thirty days.
#
# Member cards roll independently of the six tiers below, not sharing their pool.
MEMBER_CHANCE = 0.08

# Wynncraft's own rarity names, one rank longer than theirs (extra rung between Rare and Legendary).
TIER_WEIGHTS = {
    "normal": 43.61,
    "unique": 32.82,
    "rare": 21.88,
    "legendary": 1.19,
    "fabled": 0.28,
    "mythic": 0.14,     # half a fabled's chance: the five raid bosses
}

TIER_ORDER = ["member", "mythic", "fabled", "legendary", "rare", "unique",
              "normal"]
CARD_TIERS = ["mythic", "fabled", "legendary", "rare", "unique", "normal"]


@dataclass(frozen=True)
class TradeRateLimit:
    trades: int
    period: Literal["day", "week"]


TRADE_RATE_LIMIT = TradeRateLimit(trades=2, period="day")

TIER_COLORS = {
    "normal": 0xFFFFFF,
    "unique": 0xFFFF55,
    "rare": 0xFF55FF,
    "legendary": 0x55FFFF,
    "fabled": 0xFF5555,
    "mythic": 0xAA00AA,
    "member": 0xD52B80,
}

# ── Pearls ───────────────────────────────────────────────────────────────────
# Every card pays out the moment it is reeled in, duplicates included, so
# there is nothing to scrap and no decision to get wrong. At 12 reels a day
# this averages roughly 460 pearls from pulls plus 150 from the daily, which
# paces the tank ladder at about 3 days for Coastal Waters and six months to
# the Abyss Waters.
PEARLS_PER_PULL = {
    "normal": 10,
    "unique": 25,
    "rare": 60,
    "legendary": 500,
    "fabled": 2500,
    "mythic": 4000,
    "member": 5000,
}


def pull_value(card: dict) -> int:
    """Pearls paid for reeling this card in."""
    if card.get("member"):
        return PEARLS_PER_PULL["member"]
    return PEARLS_PER_PULL.get(card.get("tier"), 0)

# A starred copy fed into a fusion counts as one copy and loses its stars.
MAX_STARS = 4
FUSION_COPIES = {
    "normal": 4, "unique": 3, "rare": 3, "legendary": 3,
    "fabled": 2, "mythic": 2,
}
FUSION_PEARLS = {
    "normal": 25, "unique": 50, "rare": 75, "legendary": 100,
    "fabled": 100, "mythic": 100,
}

RATING = {
    "normal": (1, 1), "unique": (2, 1), "rare": (4, 2),
    "legendary": (8, 4), "fabled": (14, 6), "mythic": (20, 8),
}
LIMITED_RATING = 20

# Not banked like the pearl payout: trade a card out and the bonus goes too.
SET_RATING_SHARE = 0.5

# ── Discard ──────────────────────────────────────────────────────────────────
# Outputs pay no pearls, or a chain of discards would print them. Only unfused
# copies can be discarded, and never a member card.
DISCARD_YIELD = {
    "mythic": ("fabled", 2),
    "fabled": ("legendary", 2),
    "legendary": ("rare", 2),
    "rare": ("unique", 2),
    "unique": ("normal", 2),
}
# Losing one of these to a mis-click is a month of pulls, so they confirm.
DISCARD_CONFIRM_TIERS = {"mythic", "fabled"}

MERGE_INPUTS = 2

# ── Tank tiers ───────────────────────────────────────────────────────────────
# Named after the guild's own rank buckets (see data/embeds/guild_info/
# role_info/guild_ranks.json), all seven of them in the same order, so a tank
# reads like a rank: everyone starts in the Reef and the top tank is the
# Abyss Waters.
#
# The number, not the name, is what a wallet stores, so rungs 1-3 are frozen:
# their cost, bank and trickle are exactly what they were when the
# ladder had five rungs, and the two extra buckets are inserted above them.
# That was checked against live wallets before it went in — every one of them
# sat on rung 1, 2 or 3 and nothing above rung 3 had ever been bought, so
# inserting there cost nobody anything. Moving a rung at or below 3 later
# would silently hand out (or take back) a tank somebody paid for — retire a
# rung instead of renumbering.
TANK_TIERS = {
    1: {"name": "Reef", "cost": 0, "bank": 6, "trickle": 0, "wishes": 2},
    2: {"name": "Coastal Waters", "cost": 2000, "bank": 8, "trickle": 3, "wishes": 3},
    3: {"name": "Azure Ocean", "cost": 8000, "bank": 10, "trickle": 6, "wishes": 6},
    4: {"name": "Blue Sea", "cost": 14000, "bank": 11, "trickle": 8, "wishes": 9},
    5: {"name": "Deep Sea", "cost": 22000, "bank": 12, "trickle": 10, "wishes": 9},
    6: {"name": "Dark Sea", "cost": 32000, "bank": 13, "trickle": 12, "wishes": 12},
    7: {"name": "Abyss Waters", "cost": 45000, "bank": 15, "trickle": 15, "wishes": 15},
}
MAX_TANK = max(TANK_TIERS)
STREAK_SAVE_TIER = 5
STREAK_SAVE_DAYS = 7


def streak_save_days_left(age: int | None) -> int:
    """Days until the streak save is back; 0 means one is ready.

    Mirrors the claim SQL: a save spent on day D is ready again on
    D + STREAK_SAVE_DAYS. Saves never stack, so it is always 0 or 1 of 1.
    """
    if age is None:
        return 0
    return max(0, STREAK_SAVE_DAYS - age)

# ── Daily ────────────────────────────────────────────────────────────────────
# Bait pays in bands rather than a per-day drip, so there is a rung to aim at
# instead of a number that creeps by ten. Each entry is the first day of its
# band and the last one runs forever. Reels land in the bait pocket, held
# apart from the bank -- see bait_reels.
DAILY_TIERS = [
    {"from_day": 1, "reels": 3, "pearls": 50},
    {"from_day": 2, "reels": 4, "pearls": 75},
    {"from_day": 3, "reels": 5, "pearls": 100},
]
MAX_BAIT_REELS = max(t["reels"] for t in DAILY_TIERS)

# ── Wishlist ─────────────────────────────────────────────────────────────────
# Wishes never touch tier odds, only which card is drawn once a tier has
# landed. That is what keeps them safe for the economy: pearls are paid per
# tier, so steering the pick inside a tier cannot change what a reel earns, no
# matter what is wished or how often it changes.
#
# Every rarity can be wished for. Member cards cannot — a single-copy card of a
# named person should never be targetable.
WISH_REDIRECT_CHANCE = 0.25
WISHABLE_TIERS = tuple(CARD_TIERS)   # everything but a member card

# ── Member cards ─────────────────────────────────────────────────────────────
MEMBER_ELIGIBLE_RANKS = ["Swordfish", "Hammerhead", "Sailfish", "Dolphin",
                         "Narwhal", "Hydra"]

# A link row survives someone leaving the guild, so rank alone would keep
# minting cards of people who are long gone. player_activity is written from
# the live roster every day, so appearing in a recent snapshot is what proves
# somebody is still here.
MEMBER_ACTIVE_DAYS = 14
ACTIVE_MEMBER_SQL = (
    "EXISTS (SELECT 1 FROM player_activity pa WHERE pa.uuid = dl.uuid "
    "AND pa.snapshot_date >= CURRENT_DATE - %s)"
)
VISAGE_URL = "https://visage.surgeplay.com/bust/500/{uuid}"

# ── Milestones ───────────────────────────────────────────────────────────────
UNIQUE_MILESTONES = {25: 250, 50: 600, 100: 1500, 200: 4000, 300: 9000}
TIER_COMPLETE_PEARLS = {
    "normal": 3000, "unique": 3500, "rare": 5000, "legendary": 15000,
    "fabled": 40000, "mythic": 25000,
}

SCHEMA = [
    '''
    CREATE TABLE IF NOT EXISTS card_locks (
        "user" BIGINT NOT NULL,
        card VARCHAR(64) NOT NULL,
        PRIMARY KEY ("user", card)
    );
    ''',
    """
    CREATE TABLE IF NOT EXISTS card_wallet (
        "user"       BIGINT      PRIMARY KEY,
        reels        SMALLINT    NOT NULL DEFAULT 3,
        window_idx   BIGINT      NOT NULL DEFAULT 0,
        total_reeled INT         NOT NULL DEFAULT 0,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS card_collection (
        "user"   BIGINT      NOT NULL,
        card     VARCHAR(64) NOT NULL,
        count    INT         NOT NULL DEFAULT 1,
        first_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY ("user", card)
    );
    """,
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS pearls BIGINT NOT NULL DEFAULT 0',
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS tank_tier SMALLINT NOT NULL DEFAULT 1',
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS streak INT NOT NULL DEFAULT 0',
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS last_daily DATE',
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS last_streak_save DATE',
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS last_trickle TIMESTAMPTZ NOT NULL DEFAULT NOW()',
    # Reels from bait sit outside the bank so a full bank cannot swallow them.
    # They never exceed one day's worth, because you cannot bait again while
    # any are unspent.
    'ALTER TABLE card_wallet ADD COLUMN IF NOT EXISTS bait_reels SMALLINT NOT NULL DEFAULT 0',
    'ALTER TABLE card_collection ADD COLUMN IF NOT EXISTS stars SMALLINT NOT NULL DEFAULT 0',
    # Stars live on the copy, not on the card, so a 1★ and a 2★ of the same
    # character are separate stacks that can be held and traded apart.
    '''
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            JOIN pg_class t ON t.oid = i.indrelid
            WHERE t.relname = 'card_collection' AND i.indisprimary
              AND array_length(i.indkey::int2[], 1) = 2
        ) THEN
            ALTER TABLE card_collection DROP CONSTRAINT card_collection_pkey;
            ALTER TABLE card_collection ADD PRIMARY KEY ("user", card, stars);
        END IF;
    END $$;
    ''',
    """
    CREATE TABLE IF NOT EXISTS card_wishlist (
        "user"   BIGINT      NOT NULL,
        card     VARCHAR(64) NOT NULL,
        added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY ("user", card)
    );
    """,
    # One row per eligible member, created the moment their card is minted.
    # A unique index on discord_id is what guarantees "one copy, ever".
    """
    CREATE TABLE IF NOT EXISTS card_members (
        slug       VARCHAR(64) PRIMARY KEY,
        discord_id BIGINT      NOT NULL UNIQUE,
        uuid       UUID,
        ign        VARCHAR(64) NOT NULL,
        rank       VARCHAR(32) NOT NULL,
        owner      BIGINT      NOT NULL,
        retired    BOOLEAN     NOT NULL DEFAULT FALSE,
        minted_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS card_awards (
        "user"     BIGINT      NOT NULL,
        award      VARCHAR(64) NOT NULL,
        pearls     INT         NOT NULL,
        awarded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY ("user", award)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS card_trades (
        trade_id     UUID        PRIMARY KEY,
        from_user    BIGINT      NOT NULL,
        to_user      BIGINT      NOT NULL,
        from_cards   INT         NOT NULL DEFAULT 0,
        to_cards     INT         NOT NULL DEFAULT 0,
        completed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    'ALTER TABLE card_trades ADD COLUMN IF NOT EXISTS from_cards INT NOT NULL DEFAULT 0',
    'ALTER TABLE card_trades ADD COLUMN IF NOT EXISTS to_cards INT NOT NULL DEFAULT 0',
    'CREATE INDEX IF NOT EXISTS card_trades_from_user_at_idx '
    'ON card_trades (from_user, completed_at)',
    'CREATE INDEX IF NOT EXISTS card_trades_to_user_at_idx '
    'ON card_trades (to_user, completed_at)',
    """
    CREATE TABLE IF NOT EXISTS card_pulls (
        id        BIGSERIAL     PRIMARY KEY,
        "user"    BIGINT        NOT NULL,
        card      VARCHAR(64)   NOT NULL,
        tier      VARCHAR(16)   NOT NULL,
        pearls    INT           NOT NULL,
        bait      BOOLEAN       NOT NULL,
        wishes    VARCHAR(64)[] NOT NULL DEFAULT '{}',
        pulled_at TIMESTAMPTZ   NOT NULL DEFAULT NOW()
    )
    """,
    'CREATE INDEX IF NOT EXISTS card_pulls_user_at_idx '
    'ON card_pulls ("user", pulled_at)',
]

_CARD_SET = None

# guild id -> channel id (or None when unrestricted). Cached because the check
# runs on every card command; db_set_card_channel invalidates it.
_CHANNEL_CACHE = {}


# =============================================================================
# Card set
# =============================================================================

def load_card_set(force: bool = False) -> dict:
    """Load data/cards.json once and index it by slug, by tier and by set."""
    global _CARD_SET
    if _CARD_SET is not None and not force:
        return _CARD_SET

    with open(CARD_SET_PATH, encoding="utf-8") as f:
        payload = json.load(f)

    cards = payload["cards"]
    by_slug = {c["slug"]: c for c in cards}
    by_tier = {}
    for c in cards:
        by_tier.setdefault(c["tier"], []).append(c)

    # Named groups from data/card_sets.json. A slug the set no longer has
    # is dropped rather than left to break a completion check later.
    with open(CARD_SETS_PATH, encoding="utf-8") as f:
        sets = json.load(f)["sets"]
    for s in sets:
        s["slugs"] = [x for x in s["slugs"] if x in by_slug]

    _CARD_SET = {
        "cards": cards,
        "by_slug": by_slug,
        "by_tier": by_tier,
        "sets": sets,
        "generated_at": payload.get("generated_at", ""),
    }
    return _CARD_SET


def tier_counts() -> dict:
    return {t: len(v) for t, v in load_card_set()["by_tier"].items()}


def get_card(slug: str) -> dict | None:
    """Static card by slug. Member cards live in the DB — see get_any_card."""
    return load_card_set()["by_slug"].get(slug)


def get_any_card(slug: str) -> dict | None:
    card = get_card(slug)
    if card is not None:
        return card
    return db_get_member_card(slug)


def member_card_dict(row: tuple) -> dict:
    """Shape a card_members row like a card-set entry so renderers agree."""
    slug, discord_id, uuid, ign, rank, owner, retired = row[:7]
    return {
        "slug": slug,
        "name": ign,
        "tier": rank if not retired else rank,
        "rank": rank,
        "member": True,
        "retired": retired,
        "discord_id": discord_id,
        "owner": owner,
        "wiki_url": "",
        "image_url": VISAGE_URL.format(uuid=uuid) if uuid else "",
    }


def is_member_slug(slug: str) -> bool:
    return slug.startswith("member-")


def current_window(now: float | None = None) -> int:
    return int((now if now is not None else time.time()) // WINDOW_SECONDS)


def next_refresh_ts(now: float | None = None) -> int:
    return (current_window(now) + 1) * WINDOW_SECONDS


def bank_cap(tank_tier: int) -> int:
    return TANK_TIERS.get(tank_tier, TANK_TIERS[1])["bank"]


def wish_slots(tank_tier: int) -> int:
    return TANK_TIERS.get(tank_tier, TANK_TIERS[1])["wishes"]


def daily_tier(streak: int) -> dict:
    """What a streak of this length is worth."""
    band = DAILY_TIERS[0]
    for t in DAILY_TIERS:
        if streak >= t["from_day"]:
            band = t
    return band


def next_daily_tier(streak: int) -> dict | None:
    """The band above this streak, or None once it is at the top."""
    for t in DAILY_TIERS:
        if streak < t["from_day"]:
            return t
    return None


def _daily_case_sql(field: str, streak_expr: str) -> str:
    """A CASE over the streak bands, richest arm first.

    The streak is worked out inside the claim's UPDATE, so what it pays has
    to be worked out there too, from the same expression.
    """
    arms = " ".join(f"WHEN {streak_expr} >= {t['from_day']} THEN {t[field]}"
                    for t in reversed(DAILY_TIERS))
    return f"(CASE {arms} ELSE {DAILY_TIERS[0][field]} END)"


def fusion_cost(tier: str) -> tuple[int, int]:
    return FUSION_COPIES[tier], FUSION_PEARLS[tier]


def copies_for(tier: str, star: int) -> int:
    return 1 + star * FUSION_COPIES[tier]


def copies_behind(card: dict, levels: dict) -> int:
    """Every copy a holding stands for, counting those fused into its stars."""
    return sum(count * (copies_for(card["tier"], star) if star else 1)
               for star, count in levels.items())


def tier_max_stars(card: dict | None) -> int:
    """How far this card can be fused. Member cards cannot be fused at all."""
    if not card or card.get("member"):
        return 0
    return MAX_STARS


def card_rating(card: dict | None, best_star: int = 0) -> int:
    if not card:
        return 0
    if card.get("member"):
        return LIMITED_RATING
    base, per_star = RATING[card["tier"]]
    return base + per_star * min(best_star, MAX_STARS)


def plan_fusion(levels: dict, target_star: int, need: int) -> dict | None:
    pool = dict(levels)
    if pool.get(target_star, 0) < 1:
        return None
    pool[target_star] -= 1
    spend = {}
    for star in sorted(pool):
        if star > target_star:
            break
        take = min(pool[star], need)
        if take:
            spend[star] = take
            need -= take
        if not need:
            return spend
    return None


def simulate_fusion(levels: dict, from_star: int, steps: int,
                    copies: int) -> dict | None:
    if from_star + steps > MAX_STARS:
        return None
    after = dict(levels)
    spent = {}
    star = from_star
    for _ in range(steps):
        plan = plan_fusion(after, star, copies)
        if plan is None:
            return None
        for st, n in plan.items():
            after[st] -= n
            spent[st] = spent.get(st, 0) + n
        after[star] -= 1
        after[star + 1] = after.get(star + 1, 0) + 1
        star += 1
    return {"levels": after, "spent": spent, "stars": star}


def highest_fusable_star(card: dict, levels: dict) -> int | None:
    ceiling = tier_max_stars(card)
    if not ceiling:
        return None
    copies, _ = fusion_cost(card["tier"])
    for star in sorted(levels, reverse=True):
        if star < ceiling and simulate_fusion(levels, star, 1, copies):
            return star
    return None


def discard_yield(card: dict | None) -> tuple[str, int] | None:
    """(tier below, how many) a plain copy of this card turns into, or None
    when it cannot be discarded at all."""
    if not card or card.get("member"):
        return None
    return DISCARD_YIELD.get(card.get("tier"))


def _bank_cap_sql(column: str = "tank_tier") -> str:
    """CASE expression so the refresh can cap against the row's own tank."""
    cases = " ".join(f"WHEN {t} THEN {c['bank']}" for t, c in TANK_TIERS.items())
    return f"(CASE {column} {cases} ELSE {TANK_TIERS[1]['bank']} END)"


def _trickle_sql(column: str = "tank_tier") -> str:
    cases = " ".join(f"WHEN {t} THEN {c['trickle']}" for t, c in TANK_TIERS.items())
    return f"(CASE {column} {cases} ELSE 0 END)"


# =============================================================================
# Rolling
# =============================================================================

def roll_tier(rng: random.Random | None = None) -> str:
    r = rng or random
    tiers = list(TIER_WEIGHTS)
    return r.choices(tiers, weights=[TIER_WEIGHTS[t] for t in tiers], k=1)[0]


def roll_card(wishes: set | None = None, rng: random.Random | None = None) -> dict:
    """Roll for a member card first, then pick a tier by weight and a card inside it.

    Wishes only bias the choice *within* a tier, so the rarity curve is
    identical whether or not anything is wishlisted.
    """
    r = rng or random
    if r.random() < MEMBER_CHANCE / 100:
        return {"tier": "member"}
    return roll_in_tier(roll_tier(r), wishes, r)


def roll_in_tier(tier: str, wishes: set | None = None,
                 rng: random.Random | None = None) -> dict:
    """A card from one tier, with the wish redirect applied."""
    r = rng or random
    pool = load_card_set()["by_tier"][tier]
    if wishes:
        wanted = [c for c in pool if c["slug"] in wishes]
        if wanted and r.random() < WISH_REDIRECT_CHANCE:
            return r.choice(wanted)
    return r.choice(pool)


# =============================================================================
# DB — schema
# =============================================================================

def db_ensure_tables():
    db = DB()
    db.connect()
    try:
        apply_schema(db.cursor, SCHEMA)
        db.connection.commit()
    finally:
        db.close()


# =============================================================================
# DB — card channel
# =============================================================================

def _channel_key(guild_id: int) -> str:
    return f"card_channel_{guild_id}"


def db_get_card_channel(guild_id: int) -> int | None:
    """Channel the card commands are confined to, or None for anywhere."""
    if guild_id in _CHANNEL_CACHE:
        return _CHANNEL_CACHE[guild_id]
    db = DB()
    db.connect()
    try:
        db.cursor.execute("SELECT value FROM bot_settings WHERE key = %s",
                          (_channel_key(guild_id),))
        row = db.cursor.fetchone()
    finally:
        db.close()
    value = int(row[0]) if row and str(row[0]).isdigit() else None
    _CHANNEL_CACHE[guild_id] = value
    return value


def db_set_card_channel(guild_id: int, channel_id: int | None):
    """Pin the card commands to a channel, or clear the restriction."""
    db = DB()
    db.connect()
    try:
        if channel_id is None:
            db.cursor.execute("DELETE FROM bot_settings WHERE key = %s",
                              (_channel_key(guild_id),))
        else:
            db.cursor.execute(
                "INSERT INTO bot_settings (key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (_channel_key(guild_id), str(channel_id)))
        db.connection.commit()
    finally:
        db.close()
    _CHANNEL_CACHE[guild_id] = channel_id


# =============================================================================
# DB — wallet
# =============================================================================

def _ensure_wallet(db, user_id: int, window: int):
    db.cursor.execute(
        'INSERT INTO card_wallet ("user", reels, window_idx) VALUES (%s, %s, %s) '
        'ON CONFLICT ("user") DO NOTHING',
        (user_id, REELS_PER_WINDOW, window),
    )


def _refresh_sql() -> str:
    """Catch up reels and pearl trickle in one statement."""
    cap, rate = _bank_cap_sql(), _trickle_sql()
    return (
        'UPDATE card_wallet SET '
        f'  reels = LEAST({cap}, reels + GREATEST(0, %(w)s - window_idx) * %(per)s), '
        '  window_idx = %(w)s, '
        f'  pearls = pearls + {rate} * '
        '      FLOOR(EXTRACT(EPOCH FROM (NOW() - last_trickle)) / 3600)::bigint, '
        '  last_trickle = last_trickle + make_interval(hours => '
        '      FLOOR(EXTRACT(EPOCH FROM (NOW() - last_trickle)) / 3600)::int) '
        'WHERE "user" = %(uid)s '
        'RETURNING reels, pearls, tank_tier, streak, total_reeled, bait_reels, '
        '  CURRENT_DATE - last_streak_save'
    )


def db_get_wallet(user_id: int) -> dict:
    """Wallet with reels and pearls brought up to date."""
    window = current_window()
    db = DB()
    db.connect()
    try:
        _ensure_wallet(db, user_id, window)
        db.cursor.execute(_refresh_sql(), {
            "w": window, "per": REELS_PER_WINDOW, "uid": user_id,
        })
        row = db.cursor.fetchone()
        db.connection.commit()
        if not row:
            return {"reels": 0, "pearls": 0, "tank_tier": 1, "streak": 0,
                    "total_reeled": 0, "bait_reels": 0, "total_reels": 0,
                    "streak_save_age": None}
        return {"reels": row[0], "pearls": row[1], "tank_tier": row[2],
                "streak": row[3], "total_reeled": row[4], "bait_reels": row[5],
                "total_reels": row[0] + row[5],
                # Days since the streak save was last spent; None if never.
                "streak_save_age": row[6]}
    finally:
        db.close()


def db_get_tank_tier(user_id: int) -> int:
    """The tank tier, read only. Unlike db_get_wallet this never creates a
    wallet, so looking at someone's tank does not open one for them; a
    player without a wallet is at the first tier."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT tank_tier FROM card_wallet WHERE "user" = %s', (user_id,))
        row = db.cursor.fetchone()
        return row[0] if row else 1
    finally:
        db.close()


def db_get_ranks(user_ids: list[int]) -> dict[int, str]:
    """Discord id -> TAq rank name, for the ids that are linked members."""
    if not user_ids:
        return {}
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT discord_id, rank FROM discord_links '
            'WHERE discord_id = ANY(%s) AND rank IS NOT NULL',
            (list(user_ids),))
        return {int(uid): rank for uid, rank in db.cursor.fetchall()}
    finally:
        db.close()


def db_get_igns(user_ids: list[int]) -> dict[int, str]:
    """Discord id -> linked Minecraft name, for the ids that are linked."""
    if not user_ids:
        return {}
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT discord_id, ign FROM discord_links WHERE discord_id = ANY(%s)',
            (list(user_ids),))
        return {int(uid): ign for uid, ign in db.cursor.fetchall()}
    finally:
        db.close()


def db_get_balance(user_id: int) -> int:
    return db_get_wallet(user_id)["total_reels"]


@dataclass(frozen=True)
class ReelPlan:
    cards: list[dict]
    members: list[tuple]
    wishes: tuple[str, ...] = ()   # the wishlist the cards were rolled under


class ReelGrant(TypedDict):
    total: int
    count: int
    gained: int
    pearls: int


def db_prepare_reels(user_id: int, limit: int) -> ReelPlan:
    if not 1 <= limit <= 10:
        raise ValueError("Reel count must be between 1 and 10")
    db = DB()
    db.connect()
    try:
        window = current_window()
        _ensure_wallet(db, user_id, window)
        db.cursor.execute(_refresh_sql(), {
            "w": window, "per": REELS_PER_WINDOW, "uid": user_id,
        })
        wallet = db.cursor.fetchone()
        count = min(limit, wallet[0] + wallet[5]) if wallet else 0
        cards, members = [], []
        if count:
            db.cursor.execute('SELECT card FROM card_wishlist WHERE "user" = %s',
                              (user_id,))
            wishes = {row[0] for row in db.cursor.fetchall()}
            candidates = None
            for _ in range(count):
                card = roll_card(wishes=wishes)
                if card.get("tier") == "member":
                    if candidates is None:
                        candidates = _unminted_members(db)
                    if candidates:
                        member = random.choice(candidates)
                        candidates.remove(member)
                        members.append(member)
                        discord_id, ign, uuid, rank = member
                        card = member_card_dict((member_slug(ign), discord_id,
                                                 uuid, ign, rank, user_id, False))
                    else:
                        card = roll_card(wishes=wishes)
                        if card.get("tier") == "member":
                            card = roll_in_tier(roll_tier(), wishes)
                cards.append(card)
        db.connection.commit()
        return ReelPlan(cards, members, tuple(sorted(wishes)) if count else ())
    finally:
        db.close()


def db_complete_reels(user_id: int, plan: ReelPlan) -> ReelGrant | None:
    count = len(plan.cards)
    if not 1 <= count <= 10:
        raise ValueError("Reel count must be between 1 and 10")
    amounts = Counter(card["slug"] for card in plan.cards)
    window = current_window()
    fresh = (f'LEAST({_bank_cap_sql("w.tank_tier")}, w.reels + '
             'GREATEST(0, %(w)s - w.window_idx) * %(per)s)')
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'WITH locked AS ('
            '    SELECT "user", bait_reels FROM card_wallet '
            '    WHERE "user" = %(uid)s FOR UPDATE'
            ') '
            'UPDATE card_wallet w SET '
            f'  reels = {fresh} - GREATEST(0, %(count)s - l.bait_reels), '
            '  bait_reels = GREATEST(0, w.bait_reels - %(count)s), '
            '  window_idx = %(w)s, '
            '  total_reeled = w.total_reeled + %(count)s, '
            '  pearls = w.pearls + %(pearls)s '
            'FROM locked l '
            'WHERE w."user" = l."user" '
            f'  AND ({fresh} + l.bait_reels) >= %(count)s '
            'RETURNING w.reels + w.bait_reels, w.pearls, l.bait_reels',
            {"uid": user_id, "w": window, "per": REELS_PER_WINDOW,
             "count": count, "pearls": sum(pull_value(c) for c in plan.cards)})
        wallet = db.cursor.fetchone()
        if wallet is None:
            db.connection.rollback()
            return None
        for member in plan.members:
            if _insert_member_card(db, member, user_id) is None:
                raise ValueError("Limited card was minted by another pull")
        execute_values(
            db.cursor,
            'INSERT INTO card_collection ("user", card, stars, count) VALUES %s '
            'ON CONFLICT ("user", card, stars) '
            'DO UPDATE SET count = card_collection.count + EXCLUDED.count',
            [(user_id, slug, 0, amount) for slug, amount in sorted(amounts.items())])
        last = plan.cards[-1]
        db.cursor.execute(
            'SELECT stars, count FROM card_collection '
            'WHERE "user" = %s AND card = %s AND count > 0',
            (user_id, last["slug"]))
        copies = copies_behind(last, dict(db.cursor.fetchall()))
        # Bait reels are spent before banked ones, so they cover the first cards.
        bait = min(wallet[2], count)
        execute_values(
            db.cursor,
            'INSERT INTO card_pulls ("user", card, tier, pearls, bait, wishes) '
            'VALUES %s',
            [(user_id, c["slug"], "member" if c.get("member") else c["tier"],
              pull_value(c), i < bait, list(plan.wishes))
             for i, c in enumerate(plan.cards)])
        db.connection.commit()
        return {"total": wallet[0], "pearls": wallet[1],
                "count": copies, "gained": pull_value(last)}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def db_reset_all_reels() -> int:
    """Testing helper: refill everyone to a full bank for the current window.

    Sets window_idx forward too, so the next natural refresh still lands on
    schedule rather than immediately topping people up again.
    """
    window = current_window()
    cap = _bank_cap_sql()
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            f'UPDATE card_wallet SET reels = {cap}, window_idx = %s', (window,))
        n = db.cursor.rowcount
        db.connection.commit()
        return n
    finally:
        db.close()


def db_grant_reels(user_id: int, amount: int) -> int:
    """Add reels from guild activity. Respects the tank's bank cap."""
    window = current_window()
    cap = _bank_cap_sql()
    db = DB()
    db.connect()
    try:
        _ensure_wallet(db, user_id, window)
        db.cursor.execute(
            f'UPDATE card_wallet SET reels = LEAST({cap}, reels + %s) '
            'WHERE "user" = %s RETURNING reels',
            (amount, user_id),
        )
        row = db.cursor.fetchone()
        db.connection.commit()
        return row[0] if row else 0
    finally:
        db.close()


def db_add_pearls(user_id: int, amount: int) -> int:
    db = DB()
    db.connect()
    try:
        _ensure_wallet(db, user_id, current_window())
        db.cursor.execute(
            'UPDATE card_wallet SET pearls = pearls + %s WHERE "user" = %s '
            'RETURNING pearls', (amount, user_id))
        row = db.cursor.fetchone()
        db.connection.commit()
        return row[0] if row else 0
    finally:
        db.close()


def db_spend_pearls(user_id: int, amount: int) -> int | None:
    """Deduct pearls, or return None if the balance is short."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'UPDATE card_wallet SET pearls = pearls - %s '
            'WHERE "user" = %s AND pearls >= %s RETURNING pearls',
            (amount, user_id, amount))
        row = db.cursor.fetchone()
        db.connection.commit()
        return row[0] if row else None
    finally:
        db.close()


def db_next_daily_reset() -> int:
    """Unix time of the next daily rollover.

    Asked of Postgres rather than worked out here, because the claim itself
    turns on CURRENT_DATE: whatever timezone the database is set to, this
    lands on the same boundary the claim will.
    """
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            "SELECT EXTRACT(EPOCH FROM (CURRENT_DATE + 1)::timestamptz)::bigint")
        return int(db.cursor.fetchone()[0])
    finally:
        db.close()


def db_claim_daily(user_id: int) -> dict:
    """Claim the daily.

    Returns {"ok": True, ...} or {"ok": False, "reason": ...} where the reason
    is "claimed" (already had it today) or "unspent" (bait reels still in
    hand). Unspent bait blocks the next claim on purpose: it caps the pocket
    at one day's worth without needing a cap, and it keeps bait from becoming
    a second bank people sit on.

    Streak continuation, saving and payouts use the same SQL expression so
    concurrent claims cannot spend the save or pay the daily twice.
    """
    window = current_window()
    save_streak = (
        '(tank_tier >= %(save_tier)s AND streak > 0 '
        'AND last_daily = CURRENT_DATE - 2 '
        'AND (last_streak_save IS NULL '
        'OR last_streak_save <= CURRENT_DATE - %(save_days)s))')
    new_streak = (f'(CASE WHEN last_daily = CURRENT_DATE - 1 OR {save_streak} '
                  'THEN streak + 1 ELSE 1 END)')
    db = DB()
    db.connect()
    try:
        _ensure_wallet(db, user_id, window)
        # Bring the bank and the passive pearls current first, in the same
        # transaction, so the numbers reported back are the real ones.
        db.cursor.execute(_refresh_sql(), {
            "w": window, "per": REELS_PER_WINDOW, "uid": user_id,
        })
        db.cursor.execute(
            'UPDATE card_wallet SET '
            f'  streak = {new_streak}, '
            f'  last_streak_save = CASE WHEN {save_streak} THEN CURRENT_DATE '
            '    ELSE last_streak_save END, '
            '  last_daily = CURRENT_DATE, '
            f'  pearls = pearls + {_daily_case_sql("pearls", new_streak)}, '
            f'  bait_reels = {_daily_case_sql("reels", new_streak)} '
            '    + CASE WHEN tank_tier = %(max_tank)s THEN 1 ELSE 0 END '
            'WHERE "user" = %(uid)s '
            '  AND (last_daily IS NULL OR last_daily < CURRENT_DATE) '
            '  AND bait_reels = 0 '
            'RETURNING streak, pearls, reels, bait_reels, last_streak_save = CURRENT_DATE, '
            '  tank_tier, CURRENT_DATE - last_streak_save',
            {"uid": user_id, "max_tank": MAX_TANK,
             "save_tier": STREAK_SAVE_TIER, "save_days": STREAK_SAVE_DAYS},
        )
        row = db.cursor.fetchone()
        if not row:
            # Two things can block a claim; say which one it was.
            db.cursor.execute(
                'SELECT last_daily >= CURRENT_DATE, bait_reels '
                'FROM card_wallet WHERE "user" = %s', (user_id,))
            state = db.cursor.fetchone()
            db.connection.commit()
            today, held = (state[0], state[1]) if state else (True, 0)
            return {"ok": False, "bait_reels": held,
                    "reason": "claimed" if today else "unspent"}

        db.connection.commit()
        streak = row[0]
        return {
            "ok": True,
            "streak": streak,
            "pearls": row[1],
            "reels": row[2],
            "bait_reels": row[3],
            "total_reels": row[2] + row[3],
            "gained": daily_tier(streak)["pearls"],
            "streak_saved": bool(row[4]),
            "tank_tier": row[5],
            "streak_save_age": row[6],
        }
    finally:
        db.close()


def db_upgrade_tank(user_id: int, to_tier: int) -> bool:
    """Buy the next tank tier. Cost and tier check happen in one statement."""
    cost = TANK_TIERS[to_tier]["cost"]
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'UPDATE card_wallet SET pearls = pearls - %s, tank_tier = %s '
            'WHERE "user" = %s AND pearls >= %s AND tank_tier = %s',
            (cost, to_tier, user_id, cost, to_tier - 1))
        ok = db.cursor.rowcount > 0
        db.connection.commit()
        return ok
    finally:
        db.close()


# =============================================================================
# DB — collection
# =============================================================================

class CardLocked(Exception):
    pass


def _check_card_locks(db, user_id: int, slugs: list[str]):
    db.cursor.execute('SELECT pg_advisory_xact_lock(%s)', (user_id,))
    db.cursor.execute(
        'SELECT card FROM card_locks WHERE "user" = %s AND card = ANY(%s)',
        (user_id, slugs))
    if db.cursor.fetchone():
        raise CardLocked


def db_set_card_lock(user_id: int, slug: str, locked: bool) -> bool:
    db = DB()
    db.connect()
    try:
        db.cursor.execute('SELECT pg_advisory_xact_lock(%s)', (user_id,))
        db.cursor.execute(
            'SELECT 1 FROM card_collection '
            'WHERE "user" = %s AND card = %s AND count > 0', (user_id, slug))
        if not db.cursor.fetchone():
            db.connection.rollback()
            return False
        if locked:
            db.cursor.execute(
                'INSERT INTO card_locks ("user", card) VALUES (%s, %s) '
                'ON CONFLICT ("user", card) DO NOTHING', (user_id, slug))
        else:
            db.cursor.execute(
                'DELETE FROM card_locks WHERE "user" = %s AND card = %s',
                (user_id, slug))
        db.connection.commit()
        return True
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def db_get_collection(user_id: int) -> dict:
    """slug -> {"total": copies at every level, "levels": {star: count}}."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT card, stars, count, EXISTS ('
            'SELECT 1 FROM card_locks l WHERE l."user" = c."user" AND l.card = c.card) '
            'FROM card_collection c '
            'WHERE "user" = %s AND count > 0 ORDER BY card, stars',
            (user_id,))
        out = {}
        for card, stars, count, locked in db.cursor.fetchall():
            e = out.setdefault(card, {"total": 0, "levels": {}, "locked": locked})
            e["levels"][stars] = count
            e["total"] += count
        return out
    finally:
        db.close()


def db_get_owners(slug: str) -> list:
    """Everyone holding this card, most copies first.

    Copies are summed across star levels, so a 1★ counts as one card here
    even though it is three plain ones fused; best is the top level held.
    Member cards live in the same table, so the one holder shows up the same
    way.
    """
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT "user", SUM(count), MAX(stars) FROM card_collection '
            'WHERE card = %s AND count > 0 GROUP BY "user" '
            'ORDER BY SUM(count) DESC, MAX(stars) DESC, "user"',
            (slug,))
        return [{"user": r[0], "copies": int(r[1]), "best": r[2]}
                for r in db.cursor.fetchall()]
    finally:
        db.close()


def db_get_entry(user_id: int, slug: str) -> dict | None:
    """One card's holdings, or None if none are held at any level."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT stars, count FROM card_collection '
            'WHERE "user" = %s AND card = %s AND count > 0 ORDER BY stars',
            (user_id, slug))
        rows = db.cursor.fetchall()
        if not rows:
            return None
        levels = {r[0]: r[1] for r in rows}
        return {"levels": levels, "total": sum(levels.values()),
                "best": max(levels)}
    finally:
        db.close()


def db_fuse(user_id: int, slug: str, from_star: int, steps: int,
            copies: int, pearls: int, expect: dict | None = None) -> dict | None:
    total_pearls = pearls * steps
    db = DB()
    db.connect()
    try:
        _check_card_locks(db, user_id, [slug])
        db.cursor.execute(
            'SELECT stars, count FROM card_collection '
            'WHERE "user" = %s AND card = %s AND count > 0 FOR UPDATE',
            (user_id, slug))
        before = {r[0]: r[1] for r in db.cursor.fetchall()}
        played = simulate_fusion(before, from_star, steps, copies)
        if played is None or (expect is not None and played["spent"] != expect):
            db.connection.rollback()
            return None
        after, spent, star = played["levels"], played["spent"], played["stars"]

        db.cursor.execute(
            'UPDATE card_wallet SET pearls = pearls - %s '
            'WHERE "user" = %s AND pearls >= %s RETURNING pearls',
            (total_pearls, user_id, total_pearls))
        prow = db.cursor.fetchone()
        if not prow:
            db.connection.rollback()
            return None

        for st in set(before) | set(after):
            if after.get(st, 0) == before.get(st, 0):
                continue
            db.cursor.execute(
                'INSERT INTO card_collection ("user", card, stars, count) '
                'VALUES (%s, %s, %s, %s) '
                'ON CONFLICT ("user", card, stars) '
                'DO UPDATE SET count = EXCLUDED.count',
                (user_id, slug, st, after.get(st, 0)))
        db.cursor.execute(
            'DELETE FROM card_collection WHERE "user" = %s AND count <= 0',
            (user_id,))
        db.connection.commit()
        return {"stars": star, "pearls": prow[0], "spent": spent,
                "levels": {st: n for st, n in after.items() if n > 0}}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


class TradeDoneResult(TypedDict):
    status: Literal["completed", "already_completed"]


class TradeChangedResult(TypedDict):
    status: Literal["changed"]
    owner: int
    slug: str
    star: int
    needed: int
    available: int


class TradeLimitedResult(TypedDict):
    status: Literal["limited"]
    owner: int
    used: int
    limit: int
    period: Literal["day", "week"]


TradeResult = TradeDoneResult | TradeChangedResult | TradeLimitedResult


def _trade_usage(db: DB, user_id: int, period: str) -> int:
    db.cursor.execute(
        "SELECT COUNT(*) FROM card_trades "
        "WHERE completed_at >= "
        "date_trunc(%s, CURRENT_TIMESTAMP AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' "
        "AND (from_user = %s OR to_user = %s)",
        (period, user_id, user_id))
    return db.cursor.fetchone()[0]


def db_trade(trade_id: str, from_user: int, to_user: int,
             give: list[tuple[str, int, int]],
             want: list[tuple[str, int, int]]) -> TradeResult:
    if from_user == to_user or not give or not want:
        raise ValueError("A trade needs two players and cards on both sides")

    transfers = []
    seen = set()
    for owner, recipient, stacks in (
            (from_user, to_user, give), (to_user, from_user, want)):
        for slug, star, count in stacks:
            if count < 1:
                raise ValueError("Trade counts must be positive")
            key = (owner, slug, star)
            if key in seen:
                raise ValueError("A trade cannot repeat the same stack")
            seen.add(key)
            transfers.append((owner, slug, star, count, recipient))

    db = DB()
    db.connect()
    try:
        # Serialize both players, in stable order, so simultaneous offers cannot
        # pass the allowance check together.
        for user_id in sorted((from_user, to_user)):
            db.cursor.execute('SELECT pg_advisory_xact_lock(%s)', (user_id,))

        db.cursor.execute('SELECT 1 FROM card_trades WHERE trade_id = %s',
                          (trade_id,))
        if db.cursor.fetchone():
            db.connection.rollback()
            return {"status": "already_completed"}

        for owner, stacks in ((from_user, give), (to_user, want)):
            _check_card_locks(db, owner, [slug for slug, _, _ in stacks])

        debit_rows = [(owner, slug, star, count)
                      for owner, slug, star, count, _ in transfers]
        execute_values(
            db.cursor,
            'SELECT c."user", c.card, c.stars, c.count '
            'FROM card_collection c '
            'JOIN (VALUES %s) AS v("user", card, stars, amount) '
            '  ON c."user" = v."user" AND c.card = v.card '
            ' AND c.stars = v.stars '
            'ORDER BY c."user", c.card, c.stars FOR UPDATE OF c',
            debit_rows)
        held = {(row[0], row[1], row[2]): row[3]
                for row in db.cursor.fetchall()}
        for owner, slug, star, count in debit_rows:
            available = held.get((owner, slug, star), 0)
            if available < count:
                db.connection.rollback()
                return {"status": "changed", "owner": owner, "slug": slug,
                        "star": star, "needed": count, "available": available}

        sent = {from_user: sum(count for _, _, count in give),
                to_user: sum(count for _, _, count in want)}
        policy = TRADE_RATE_LIMIT
        for owner in sorted(sent):
            used = _trade_usage(db, owner, policy.period)
            if used >= policy.trades:
                db.connection.rollback()
                return {"status": "limited", "owner": owner, "used": used,
                        "limit": policy.trades,
                        "period": policy.period}

        # Commit the receipt with the transfer so replays cannot move cards twice.
        db.cursor.execute(
            'INSERT INTO card_trades '
            '(trade_id, from_user, to_user, from_cards, to_cards) '
            'VALUES (%s, %s, %s, %s, %s) '
            'ON CONFLICT (trade_id) DO NOTHING RETURNING trade_id',
            (trade_id, from_user, to_user, sent[from_user], sent[to_user]))
        if not db.cursor.fetchone():
            db.connection.rollback()
            return {"status": "already_completed"}

        execute_values(
            db.cursor,
            'UPDATE card_collection AS c SET count = c.count - v.amount '
            'FROM (VALUES %s) AS v("user", card, stars, amount) '
            'WHERE c."user" = v."user" AND c.card = v.card '
            'AND c.stars = v.stars',
            debit_rows)
        credit_rows = [(recipient, slug, star, count)
                       for _, slug, star, count, recipient in transfers]
        execute_values(
            db.cursor,
            'INSERT INTO card_collection ("user", card, stars, count) VALUES %s '
            'ON CONFLICT ("user", card, stars) DO UPDATE '
            'SET count = card_collection.count + EXCLUDED.count',
            credit_rows)
        member_rows = [(recipient, slug)
                       for _, slug, _, _, recipient in transfers
                       if is_member_slug(slug)]
        if member_rows:
            execute_values(
                db.cursor,
                'UPDATE card_members AS m SET owner = v.owner '
                'FROM (VALUES %s) AS v(owner, slug) WHERE m.slug = v.slug',
                member_rows)
        db.cursor.execute(
            'DELETE FROM card_collection WHERE count <= 0 AND "user" IN (%s, %s)',
            (from_user, to_user))
        db.connection.commit()
        return {"status": "completed"}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def db_discard(user_id: int, slug: str, count: int, outputs: list) -> dict | None:
    """Give up `count` plain copies of `slug` and bank `outputs` in their place.

    The outputs are rolled by the caller; this only makes the swap hold
    together. The copies leave and the outputs arrive in one transaction, and
    the decrement is guarded on the count, so a double-click cannot discard
    the same copies twice or bank two sets of outputs for one.

    Returns {"left": plain copies remaining, "new": slugs first seen here},
    or None when the copies were not there.
    """
    db = DB()
    db.connect()
    try:
        _check_card_locks(db, user_id, [slug])
        db.cursor.execute(
            'UPDATE card_collection SET count = count - %s '
            'WHERE "user" = %s AND card = %s AND stars = 0 AND count >= %s '
            'RETURNING count',
            (count, user_id, slug, count))
        row = db.cursor.fetchone()
        if not row:
            db.connection.rollback()
            return None

        added = {}
        for out in outputs:
            added[out] = added.get(out, 0) + 1
        db.cursor.execute(
            'SELECT card FROM card_collection '
            'WHERE "user" = %s AND card = ANY(%s) AND count > 0',
            (user_id, list(added)))
        new = set(added) - {r[0] for r in db.cursor.fetchall()}
        for out, n in added.items():
            db.cursor.execute(
                'INSERT INTO card_collection ("user", card, stars, count) '
                'VALUES (%s, %s, 0, %s) '
                'ON CONFLICT ("user", card, stars) '
                'DO UPDATE SET count = card_collection.count + %s',
                (user_id, out, n, n))
        db.cursor.execute(
            'DELETE FROM card_collection WHERE "user" = %s AND count <= 0',
            (user_id,))
        db.connection.commit()
        return {"left": row[0], "new": new}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def db_merge(user_id: int, inputs: list, output: str) -> dict | None:
    spent = {}
    for slug in inputs:
        spent[slug] = spent.get(slug, 0) + 1
    db = DB()
    db.connect()
    try:
        _check_card_locks(db, user_id, list(spent))
        db.cursor.execute(
            'SELECT 1 FROM card_collection '
            'WHERE "user" = %s AND card = %s AND count > 0', (user_id, output))
        is_new = db.cursor.fetchone() is None
        left = {}
        for slug, n in spent.items():
            db.cursor.execute(
                'UPDATE card_collection SET count = count - %s '
                'WHERE "user" = %s AND card = %s AND stars = 0 AND count >= %s '
                'RETURNING count', (n, user_id, slug, n))
            row = db.cursor.fetchone()
            if not row:
                db.connection.rollback()
                return None
            left[slug] = row[0]
        db.cursor.execute(
            'INSERT INTO card_collection ("user", card, stars) VALUES (%s, %s, 0) '
            'ON CONFLICT ("user", card, stars) '
            'DO UPDATE SET count = card_collection.count + 1',
            (user_id, output))
        db.cursor.execute(
            'DELETE FROM card_collection WHERE "user" = %s AND count <= 0',
            (user_id,))
        db.connection.commit()
        if output in left:
            left[output] += 1
        return {"left": left, "new": is_new}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


# =============================================================================
# DB — wishlist
# =============================================================================

def db_get_wishes(user_id: int) -> list:
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT card FROM card_wishlist WHERE "user" = %s ORDER BY added_at',
            (user_id,))
        return [r[0] for r in db.cursor.fetchall()]
    finally:
        db.close()


def is_wishable(card: dict | None) -> bool:
    if not card or card.get("member"):
        return False
    return card.get("tier") in WISHABLE_TIERS


def db_add_wish(user_id: int, slug: str, limit: int) -> str:
    """'added', 'full', or 'duplicate'."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT COUNT(*), COUNT(*) FILTER (WHERE card = %s) '
            'FROM card_wishlist WHERE "user" = %s', (slug, user_id))
        total, already = db.cursor.fetchone()
        if already:
            return "duplicate"
        if total >= limit:
            return "full"
        db.cursor.execute(
            'INSERT INTO card_wishlist ("user", card) VALUES (%s, %s) '
            'ON CONFLICT DO NOTHING', (user_id, slug))
        db.connection.commit()
        return "added"
    finally:
        db.close()


def db_remove_wish(user_id: int, slug: str) -> bool:
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'DELETE FROM card_wishlist WHERE "user" = %s AND card = %s',
            (user_id, slug))
        ok = db.cursor.rowcount > 0
        db.connection.commit()
        return ok
    finally:
        db.close()


# =============================================================================
# DB — member cards
# =============================================================================

def db_get_member_card(slug: str) -> dict | None:
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT slug, discord_id, uuid::text, ign, rank, owner, retired '
            'FROM card_members WHERE slug = %s', (slug,))
        row = db.cursor.fetchone()
        return member_card_dict(row) if row else None
    finally:
        db.close()


def db_get_member_cards(slugs: list | None = None) -> dict:
    db = DB()
    db.connect()
    try:
        if slugs is not None:
            if not slugs:
                return {}
            db.cursor.execute(
                'SELECT slug, discord_id, uuid::text, ign, rank, owner, retired '
                'FROM card_members WHERE slug = ANY(%s)', (list(slugs),))
        else:
            db.cursor.execute(
                'SELECT slug, discord_id, uuid::text, ign, rank, owner, retired '
                'FROM card_members')
        return {r[0]: member_card_dict(r) for r in db.cursor.fetchall()}
    finally:
        db.close()


def member_slug(ign: str) -> str:
    return "member-" + "".join(
        ch if ch.isalnum() else "-" for ch in ign.lower())[:50]


def _unminted_members(db) -> list:
    db.cursor.execute(
        'SELECT dl.discord_id, dl.ign, dl.uuid::text, dl.rank '
        'FROM discord_links dl '
        'WHERE dl.rank = ANY(%s) AND EXISTS (SELECT 1 FROM guild_roster gr WHERE gr.uuid = dl.uuid) '
        f'  AND {ACTIVE_MEMBER_SQL} '
        '  AND dl.discord_id NOT IN (SELECT discord_id FROM card_members)',
        (MEMBER_ELIGIBLE_RANKS, MEMBER_ACTIVE_DAYS))
    return db.cursor.fetchall()


def _insert_member_card(db, member: tuple, owner_id: int) -> dict | None:
    discord_id, ign, uuid, rank = member
    db.cursor.execute(
        'INSERT INTO card_members (slug, discord_id, uuid, ign, rank, owner) '
        'VALUES (%s, %s, %s, %s, %s, %s) '
        'ON CONFLICT (discord_id) DO NOTHING '
        'RETURNING slug, discord_id, uuid::text, ign, rank, owner, retired',
        (member_slug(ign), discord_id, uuid, ign, rank, owner_id))
    row = db.cursor.fetchone()
    return member_card_dict(row) if row else None


def draw_limited(candidates: list, inputs: list, rng: random.Random | None = None):
    r = rng or random
    tickets = [("new", c) for c in candidates] + [("kept", i) for i in inputs]
    return r.choice(tickets)


def db_count_unminted() -> int:
    db = DB()
    db.connect()
    try:
        return len(_unminted_members(db))
    finally:
        db.close()


def db_merge_limited(user_id: int, slugs: list, rng: random.Random | None = None) -> dict:
    if len(slugs) != MERGE_INPUTS or len(set(slugs)) != MERGE_INPUTS:
        return {"reason": "changed"}
    db = DB()
    db.connect()
    try:
        _check_card_locks(db, user_id, slugs)
        db.cursor.execute(
            'SELECT card FROM card_collection '
            'WHERE "user" = %s AND card = ANY(%s) AND stars = 0 AND count >= 1 '
            'FOR UPDATE', (user_id, slugs))
        held = {r[0] for r in db.cursor.fetchall()}
        db.cursor.execute(
            'SELECT slug, discord_id, uuid::text, ign, rank, owner, retired '
            'FROM card_members WHERE slug = ANY(%s) FOR UPDATE', (slugs,))
        inputs = {r[0]: member_card_dict(r) for r in db.cursor.fetchall()}
        if held != set(slugs) or set(inputs) != set(slugs):
            db.connection.rollback()
            return {"reason": "changed"}

        candidates = _unminted_members(db)
        pool = len(candidates)
        if not candidates:
            db.connection.rollback()
            return {"reason": "empty"}

        card, kept = None, False
        while card is None:
            kind, pick = draw_limited(candidates, slugs, rng)
            if kind == "kept":
                card, kept = inputs[pick], True
                break
            card = _insert_member_card(db, pick, user_id)
            if card is None:
                candidates.remove(pick)

        lost = [s for s in slugs if s != card["slug"]]
        db.cursor.execute(
            'DELETE FROM card_members WHERE slug = ANY(%s)', (lost,))
        db.cursor.execute(
            'DELETE FROM card_collection WHERE card = ANY(%s)', (lost,))
        if kept:
            db.cursor.execute(
                'UPDATE card_members SET owner = %s WHERE slug = %s',
                (user_id, card["slug"]))
        else:
            db.cursor.execute(
                'INSERT INTO card_collection ("user", card, stars) '
                'VALUES (%s, %s, 0)', (user_id, card["slug"]))
        db.connection.commit()
        return {"card": card, "kept": kept, "pool": pool, "lost": lost}
    except Exception:
        db.connection.rollback()
        raise
    finally:
        db.close()


def pool_entry(ign: str, uuid: str, rank: str, discord_id: int,
               owner: int | None, retired: bool) -> dict:
    """A pool member shaped like a card so the renderer can draw them."""
    return {
        "slug": member_slug(ign), "name": ign, "tier": rank, "rank": rank,
        "member": True, "retired": bool(retired),
        "discord_id": discord_id, "owner": owner,
        "minted": owner is not None,
        "wiki_url": "",
        "image_url": VISAGE_URL.format(uuid=uuid) if uuid else "",
    }


def db_get_pool() -> list:
    """Everyone eligible for a member card, ranked highest first.

    Left joins the minted cards so the list can show which are still up for
    grabs and who holds the rest.
    """
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT dl.ign, dl.uuid::text, dl.rank, dl.discord_id, '
            '       cm.owner, COALESCE(cm.retired, FALSE) '
            'FROM discord_links dl '
            'LEFT JOIN card_members cm ON cm.discord_id = dl.discord_id '
            'WHERE dl.rank = ANY(%s) AND EXISTS (SELECT 1 FROM guild_roster gr WHERE gr.uuid = dl.uuid) '
            f'  AND {ACTIVE_MEMBER_SQL} '
            'ORDER BY array_position(%s::text[], dl.rank) DESC, lower(dl.ign)',
            (MEMBER_ELIGIBLE_RANKS, MEMBER_ACTIVE_DAYS, MEMBER_ELIGIBLE_RANKS))
        return [pool_entry(*r) for r in db.cursor.fetchall()]
    finally:
        db.close()


def db_count_eligible_members() -> tuple[int, int]:
    """(minted, eligible) — how much of the member pool is already out there."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute('SELECT COUNT(*) FROM card_members')
        minted = db.cursor.fetchone()[0]
        db.cursor.execute(
            'SELECT COUNT(*) FROM discord_links dl '
            'WHERE dl.rank = ANY(%s) AND EXISTS (SELECT 1 FROM guild_roster gr WHERE gr.uuid = dl.uuid) '
            f'  AND {ACTIVE_MEMBER_SQL}',
            (MEMBER_ELIGIBLE_RANKS, MEMBER_ACTIVE_DAYS))
        return minted, db.cursor.fetchone()[0]
    finally:
        db.close()


def db_retire_departed_members() -> int:
    """Mark cards of members who are no longer eligible as Retired."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'UPDATE card_members SET retired = TRUE '
            'WHERE NOT retired AND discord_id NOT IN ('
            '  SELECT dl.discord_id FROM discord_links dl '
            '  WHERE dl.rank = ANY(%s) AND EXISTS (SELECT 1 FROM guild_roster gr WHERE gr.uuid = dl.uuid) '
            f'    AND {ACTIVE_MEMBER_SQL})',
            (MEMBER_ELIGIBLE_RANKS, MEMBER_ACTIVE_DAYS))
        n = db.cursor.rowcount
        db.connection.commit()
        return n
    finally:
        db.close()


# =============================================================================
# DB — milestones and leaderboard
# =============================================================================

def db_award_once(user_id: int, award: str, pearls: int) -> bool:
    """Grant a one-time award. False if it was already given."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'INSERT INTO card_awards ("user", award, pearls) VALUES (%s, %s, %s) '
            'ON CONFLICT DO NOTHING', (user_id, award, pearls))
        if db.cursor.rowcount == 0:
            db.connection.rollback()
            return False
        db.cursor.execute(
            'UPDATE card_wallet SET pearls = pearls + %s WHERE "user" = %s',
            (pearls, user_id))
        db.connection.commit()
        return True
    finally:
        db.close()


def collection_rating(collection: dict) -> int:
    total = 0
    for slug, entry in collection.items():
        if is_member_slug(slug):
            total += LIMITED_RATING
        else:
            total += card_rating(get_card(slug), max(entry["levels"]))
    for p in set_progress(collection):
        if p["complete"]:
            total += set_rating(p["set"])
    return total


def rank_collections(collections: dict) -> list:
    rows = []
    for user, collection in collections.items():
        rows.append({
            "user": user,
            "rating": collection_rating(collection),
            "uniques": len(collection),
            "limited": sum(1 for s in collection if is_member_slug(s)),
            "sets": sum(p["complete"] for p in set_progress(collection)),
            "copies": sum(e["total"] for e in collection.values()),
        })
    rows.sort(key=_standing_key, reverse=True)
    rank = 0
    for i, row in enumerate(rows):
        if i == 0 or _standing_key(row) != _standing_key(rows[i - 1]):
            rank = i + 1
        row["rank"] = rank
    return rows


def _standing_key(row: dict) -> tuple:
    return (row["rating"], row["uniques"], row["copies"])


def standing_rank(user_id: int, collection: dict, standings: list) -> int | None:
    """The user's leaderboard place from their live collection.

    The other rows may be a cached read; the user's own numbers are always
    current, so the place agrees with the Rating shown beside it. None for an
    empty tank, which the leaderboard leaves out.
    """
    if not collection:
        return None
    mine = (collection_rating(collection), len(collection),
            sum(e["total"] for e in collection.values()))
    return 1 + sum(1 for r in standings
                   if r["user"] != user_id and _standing_key(r) > mine)


STANDINGS_TTL = 120
_STANDINGS: tuple[float, list] = (0.0, [])


def db_standings(max_age: float = 0) -> list:
    """Every collection, ranked. Reuses a result younger than max_age."""
    global _STANDINGS
    read_at, cached = _STANDINGS
    if max_age and cached and time.time() - read_at < max_age:
        return cached

    db = DB()
    db.connect()
    try:
        db.cursor.execute(
            'SELECT "user", card, stars, count FROM card_collection WHERE count > 0')
        collections = {}
        for user, card, stars, count in db.cursor.fetchall():
            entry = collections.setdefault(user, {}).setdefault(
                card, {"total": 0, "levels": {}})
            entry["levels"][stars] = count
            entry["total"] += count
    finally:
        db.close()
    ranked = rank_collections(collections)
    _STANDINGS = (time.time(), ranked)
    return ranked


def check_milestones(user_id: int, collection: dict) -> list:
    """Award unique-count, tier-completion and set milestones.

    Returns the awards this call paid out as (kind, subject, pearls), where
    kind is "unique", "tier" or "set" and subject is the threshold, the tier
    or the set itself. The caller decides how each kind is announced.
    """
    earned = []
    static = load_card_set()
    owned_static = {s for s in collection if not is_member_slug(s)}

    for threshold, pearls in sorted(UNIQUE_MILESTONES.items()):
        if len(owned_static) >= threshold:
            if db_award_once(user_id, f"unique-{threshold}", pearls):
                earned.append(("unique", threshold, pearls))

    for tier, pearls in TIER_COMPLETE_PEARLS.items():
        pool = static["by_tier"].get(tier, [])
        if pool and all(c["slug"] in owned_static for c in pool):
            if db_award_once(user_id, f"tier-{tier}", pearls):
                earned.append(("tier", tier, pearls))

    for p in set_progress(collection):
        if p["complete"] and p["set"]["pearls"]:
            if db_award_once(user_id, f"set-{p['set']['id']}", p["set"]["pearls"]):
                earned.append(("set", p["set"], p["set"]["pearls"]))

    return earned


# ── Sets ─────────────────────────────────────────────────────────────────────
# A set is complete with one copy of every card at any level, the same rule
# as a tier. Membership is by slug, so a card can count toward several sets.

def sets_of(slug: str) -> list:
    """The sets this card belongs to, in file order."""
    return [s for s in load_card_set()["sets"] if slug in s["slugs"]]


def set_rating(card_set: dict) -> int:
    return int(SET_RATING_SHARE
               * sum(card_rating(get_card(slug)) for slug in card_set["slugs"]))


def set_progress(collection: dict) -> list:
    """One entry per set: the set, what is owned, what is missing.

    Empty sets are skipped: with nothing to collect they would read as
    complete and pay out on the first pull.
    """
    out = []
    for s in load_card_set()["sets"]:
        if not s["slugs"]:
            continue
        missing = [x for x in s["slugs"] if x not in collection]
        out.append({
            "set": s,
            "owned": len(s["slugs"]) - len(missing),
            "total": len(s["slugs"]),
            "missing": missing,
            "complete": not missing,
        })
    return out
