
import asyncio
import json
import os
import random
import sys
import types
import uuid
from io import BytesIO

import discord
import pytest
from discord.webhook.async_ import handle_message_parameters

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import Commands.cards as cmd
from Helpers import cards as cardlib
from scripts import refund_old_fusions

USER = 111111111111111111
OTHER = 222222222222222222


def card(slug, tier):
    return {"slug": slug, "name": slug, "tier": tier}


def collection(**stacks):
    return {slug: {"total": sum(levels.values()), "levels": levels}
            for slug, levels in stacks.items()}


def test_max_rating_per_rarity_matches_the_proposal():
    maxed = {t: cardlib.card_rating(card("x", t), cardlib.MAX_STARS)
             for t in cardlib.CARD_TIERS}
    assert maxed == {"normal": 5, "unique": 6, "rare": 12, "legendary": 24,
                     "fabled": 38, "mythic": 52}


def test_unstarred_rating_is_the_base_points():
    base = {t: cardlib.card_rating(card("x", t)) for t in cardlib.CARD_TIERS}
    assert base == {"normal": 1, "unique": 2, "rare": 4, "legendary": 8,
                    "fabled": 14, "mythic": 20}


def test_a_limited_card_is_flat():
    limited = {"slug": "member-x", "member": True, "tier": "Hydra"}
    assert cardlib.card_rating(limited, 0) == cardlib.LIMITED_RATING == 20
    assert cardlib.card_rating(limited, 4) == 20


def test_a_maxed_mythic_outranks_a_limited():
    assert cardlib.card_rating(card("x", "mythic"), 4) > cardlib.LIMITED_RATING


def test_only_the_best_star_of_a_card_counts(monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "rare"))
    owned = collection(annihilation={0: 5, 2: 1, 3: 1})
    assert cardlib.collection_rating(owned) == 4 + 2 * 3


def test_duplicates_do_not_add_points(monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "unique"))
    assert cardlib.collection_rating(collection(a={0: 1})) == \
        cardlib.collection_rating(collection(a={0: 9}))


def test_a_card_the_set_dropped_is_worth_nothing(monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: None)
    assert cardlib.collection_rating(collection(gone={0: 1})) == 0


def test_limited_cards_count_in_a_collection():
    assert cardlib.collection_rating(collection(**{"member-x": {0: 1}})) == 20


def test_standings_order_by_rating_then_uniques_then_copies(monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "normal"))
    ranked = cardlib.rank_collections({
        1: collection(a={0: 1}, b={0: 1}),
        2: collection(a={2: 1}),
        3: collection(a={0: 1}, b={0: 1}),
        4: collection(a={0: 5}),
    })
    by_user = {r["user"]: r["rank"] for r in ranked}
    assert by_user == {2: 1, 1: 2, 3: 2, 4: 4}


def test_every_rarity_fuses_to_the_same_ceiling():
    for tier in cardlib.CARD_TIERS:
        assert cardlib.tier_max_stars(card("x", tier)) == 4
    assert cardlib.tier_max_stars({"member": True}) == 0
    assert cardlib.tier_max_stars(None) == 0


def test_copies_behind_a_maxed_card():
    behind = {t: cardlib.copies_for(t, cardlib.MAX_STARS)
              for t in cardlib.CARD_TIERS}
    assert behind == {"normal": 17, "unique": 13, "rare": 13, "legendary": 13,
                      "fabled": 9, "mythic": 9}


def test_a_plain_card_is_one_copy():
    assert cardlib.copies_for("rare", 0) == 1


def test_step_pearls_by_rarity():
    steps = {t: cardlib.fusion_cost(t)[1] for t in cardlib.CARD_TIERS}
    assert steps == {"normal": 25, "unique": 50, "rare": 75, "legendary": 100,
                     "fabled": 100, "mythic": 100}


def test_a_normal_asks_for_four_copies_a_step():
    assert {t: cardlib.fusion_cost(t)[0] for t in cardlib.CARD_TIERS} == {
        "normal": 4, "unique": 3, "rare": 3, "legendary": 3,
        "fabled": 2, "mythic": 2}


def test_pearls_leave_room_for_the_tank_ladder():
    by_tier = cardlib.load_card_set()["by_tier"]
    fusing = sum(len(by_tier[t]) * cardlib.MAX_STARS * cardlib.fusion_cost(t)[1]
                 for t in ("normal", "unique", "rare"))
    ladder = sum(spec["cost"] for spec in cardlib.TANK_TIERS.values())
    assert fusing + ladder < 300_000


def test_plan_spends_the_lowest_stars_first():
    assert cardlib.plan_fusion({0: 2, 1: 2, 3: 1}, 1, 3) == {0: 2, 1: 1}


def test_plan_never_spends_a_card_above_the_target_star():
    assert cardlib.plan_fusion({0: 2, 1: 1, 2: 1}, 1, 3) is None
    assert cardlib.plan_fusion({0: 2, 1: 2, 2: 5}, 1, 3) == {0: 2, 1: 1}


def test_the_target_is_never_its_own_feed():
    assert cardlib.plan_fusion({0: 3}, 0, 3) is None
    assert cardlib.plan_fusion({0: 4}, 0, 3) == {0: 3}


def test_plan_needs_the_target_stack():
    assert cardlib.plan_fusion({0: 9}, 2, 3) is None


def test_a_starred_copy_feeds_as_a_single_copy():
    assert cardlib.plan_fusion({0: 1, 2: 3}, 2, 3) == {0: 1, 2: 2}


def test_simulation_runs_each_step_on_what_the_last_left():
    played = cardlib.simulate_fusion({0: 9}, 0, 2, 3)
    assert played["stars"] == 2
    assert played["spent"] == {0: 6}
    assert played["levels"] == {0: 2, 1: 0, 2: 1}


def test_simulation_fails_when_a_later_step_is_short():
    assert cardlib.simulate_fusion({0: 4}, 0, 2, 3) is None


def test_simulation_stops_at_the_ceiling():
    assert cardlib.simulate_fusion({3: 1, 0: 9}, 3, 2, 3) is None
    assert cardlib.simulate_fusion({3: 1, 0: 3}, 3, 1, 3)["stars"] == 4


def test_fusion_chooses_the_highest_eligible_star():
    normal = card("bob", "normal")
    assert cardlib.highest_fusable_star(normal, {0: 4, 3: 1}) == 3
    assert cardlib.highest_fusable_star(normal, {0: 4, 1: 1}) == 1
    assert cardlib.highest_fusable_star(normal, {0: 4}) is None
    assert cardlib.highest_fusable_star(normal, {4: 5}) is None


@pytest.mark.asyncio
async def test_fuse_picker_lists_each_card_once_highest_star_first(monkeypatch):
    monkeypatch.setattr(cardlib, "db_get_collection", lambda user_id: collection(
        plain={0: 5},
        high={0: 4, 3: 1},
        short={0: 4},
        mid={0: 4, 1: 1},
        maxed={4: 5},
    ))
    monkeypatch.setattr(cardlib, "get_card",
                        lambda slug: card(slug, "normal"))
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="",
    )

    choices = await cmd._autocomplete_fusable(ctx)

    assert [choice.value for choice in choices] == ["high", "mid", "plain"]
    assert all(choice.name.startswith(f"{choice.value} (Normal)")
               for choice in choices)


@pytest.mark.asyncio
async def test_high_star_fuse_survives_the_picker_limit(monkeypatch):
    owned = {f"plain-{n:02d}": {0: 5} for n in range(25)}
    owned["high"] = {0: 4, 3: 1}
    monkeypatch.setattr(cardlib, "db_get_collection",
                        lambda user_id: collection(**owned))
    monkeypatch.setattr(cardlib, "get_card",
                        lambda slug: card(slug, "normal"))
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="",
    )

    choices = await cmd._autocomplete_fusable(ctx)

    assert len(choices) == 25
    assert choices[0].value == "high"


@pytest.mark.asyncio
async def test_discard_picker_leads_with_the_deepest_stack(monkeypatch):
    owned = {f"plain-{n:02d}": {0: 1} for n in range(30)}
    owned["zzz-deep"] = {0: 9}
    monkeypatch.setattr(cardlib, "db_get_collection",
                        lambda user_id: collection(**owned))
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "unique"))
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="",
    )

    choices = await cmd._autocomplete_discardable(ctx)

    assert len(choices) == 25
    assert choices[0].value == "zzz-deep:0", "most copies first, not A-Z"


@pytest.mark.asyncio
async def test_merge_picker_leads_with_the_deepest_stack(monkeypatch):
    owned = {f"plain-{n:02d}": {0: 1} for n in range(30)}
    owned["zzz-deep"] = {0: 9}
    monkeypatch.setattr(cardlib, "db_get_collection",
                        lambda user_id: collection(**owned))
    monkeypatch.setattr(cardlib, "db_get_member_cards", lambda slugs: {})
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "unique"))
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="", options={},
    )

    choices = await cmd._autocomplete_mergeable(ctx)

    assert len(choices) == 25
    assert choices[0].value == "zzz-deep:0"
    assert choices[0].name == "zzz-deep (Unique) ×9"


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", cardlib.CARD_TIERS)
async def test_fuse_and_merge_candidates_show_rarity(monkeypatch, tier):
    monkeypatch.setattr(cardlib, "db_get_collection",
                        lambda user_id: collection(candidate={0: 10}))
    monkeypatch.setattr(cardlib, "db_get_member_cards", lambda slugs: {})
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, tier))
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="cand", options={},
    )

    fused = await cmd._autocomplete_fusable(ctx)
    merged = await cmd._autocomplete_mergeable(ctx)

    assert [(c.name, c.value) for c in fused] == [
        (f"candidate ({tier.capitalize()}) ×10", "candidate")]
    assert [(c.name, c.value) for c in merged] == [
        (f"candidate ({tier.capitalize()}) ×10", "candidate:0")]


@pytest.mark.asyncio
async def test_merge_second_candidate_keeps_rarity_filter_and_limited_label(monkeypatch):
    limited = {"slug": "member-player", "name": "Player", "tier": "Hydra",
               "member": True}
    monkeypatch.setattr(cardlib, "db_get_collection", lambda user_id: collection(
        **{"member-player": {0: 1}, "other": {0: 8}}))
    monkeypatch.setattr(cardlib, "db_get_member_cards",
                        lambda slugs: {limited["slug"]: limited})
    monkeypatch.setattr(cardlib, "db_get_member_card", lambda slug: limited)
    monkeypatch.setattr(cardlib, "get_card",
                        lambda slug: card(slug, "rare") if slug == "other" else None)
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="", options={"first": "member-player:0"},
    )

    choices = await cmd._autocomplete_mergeable(ctx)

    assert [(c.name, c.value) for c in choices] == [
        ("Player (Limited) ×1", "member-player:0")]


def test_a_mythic_needs_two_copies_a_step():
    feed, _ = cardlib.fusion_cost("mythic")
    assert feed == cardlib.fusion_cost("fabled")[0] == 2
    played = cardlib.simulate_fusion({0: 9}, 0, 4, feed)
    assert played["stars"] == 4
    assert played["levels"] == {0: 0, 1: 0, 2: 0, 3: 0, 4: 1}


def test_every_discard_gives_two_of_the_tier_below():
    for tier, (below, n) in cardlib.DISCARD_YIELD.items():
        assert n == 2
        assert cardlib.CARD_TIERS.index(below) == cardlib.CARD_TIERS.index(tier) + 1


@pytest.mark.asyncio
async def test_a_discard_ignores_the_wishlist(monkeypatch):
    rolled = []

    def roll(tier, *wishes):
        rolled.append(wishes)
        return {"slug": "x", "name": "X", "tier": tier}

    def no_wishes(uid):
        raise AssertionError("a discard must not read the wishlist")

    monkeypatch.setattr(cardlib, "roll_in_tier", roll)
    monkeypatch.setattr(cardlib, "db_get_wishes", no_wishes)
    monkeypatch.setattr(cardlib, "db_discard",
                        lambda uid, slug, count, outs: {"left": 0, "new": set()})
    monkeypatch.setattr(cmd, "spread_file",
                        lambda cards: types.SimpleNamespace(filename="x.png"))

    embed, file, outputs = await cmd._do_discard(USER, card("big", "legendary"), 2)
    assert embed is not None and len(outputs) == 4
    assert rolled == [()] * 4


def test_a_limited_merge_takes_two_cards():
    assert cardlib.MERGE_INPUTS == 2


def test_the_draw_gives_every_ticket_equal_odds():
    rng = random.Random(7)
    candidates = [(i, f"m{i}", None, "Hydra") for i in range(8)]
    kept = sum(cardlib.draw_limited(candidates, ["a", "b"], rng)[0] == "kept"
               for _ in range(5000))
    assert abs(kept - 5000 * 2 / 10) < 150


def test_the_draw_can_return_an_input():
    kind, pick = cardlib.draw_limited([], ["a", "b"], random.Random(1))
    assert kind == "kept" and pick in ("a", "b")


def test_old_star_levels_cost_what_they_used_to():
    assert [refund_old_fusions.old_pearls(s, "rare") for s in range(1, 5)] == \
        [100, 600, 2700, 10800]


def test_a_mythic_paid_double():
    assert refund_old_fusions.old_pearls(1, "mythic") == 200


def test_refund_is_the_gap_between_old_and_new_price():
    tiers = {"a": "normal", "b": "mythic", "c": None, "d": "rare"}
    pearls = refund_old_fusions.refund_for(
        [("a", 1, 2), ("a", 2, 1), ("b", 1, 1), ("c", 1, 1), ("d", 1, 3)],
        tiers.get)
    assert pearls == 2 * 75 + (600 - 50) + (200 - 100) + 3 * 25


def test_a_price_that_did_not_drop_refunds_nothing():
    assert refund_old_fusions.refund_for(
        [("d", 1, 5)], lambda slug: "legendary") == 0


def test_nothing_starred_refunds_nothing():
    assert refund_old_fusions.refund_for([], lambda slug: None) == 0


class TxDB:

    def __init__(self, connection):
        self.connection = connection
        self.cursor = connection.cursor()

    def connect(self):
        pass

    def close(self):
        pass


@pytest.fixture
def card_db(monkeypatch):
    from tests.conftest import _dev_connection
    conn = _dev_connection()
    if conn is None:
        pytest.skip("local dev database unreachable (DB_* in .env must point at loopback)")
    cur = conn.cursor()
    cur.execute("""
        CREATE TEMP TABLE card_locks (
            "user" BIGINT NOT NULL, card VARCHAR(64) NOT NULL,
            PRIMARY KEY ("user", card));
        CREATE TEMP TABLE card_collection (
            "user" BIGINT NOT NULL, card VARCHAR(64) NOT NULL,
            count INT NOT NULL DEFAULT 1, stars SMALLINT NOT NULL DEFAULT 0,
            first_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY ("user", card, stars));
        CREATE TEMP TABLE card_wallet (
            "user" BIGINT PRIMARY KEY, pearls BIGINT NOT NULL DEFAULT 0);
        CREATE TEMP TABLE card_awards (
            "user" BIGINT NOT NULL, award VARCHAR(64) NOT NULL,
            pearls INT NOT NULL, awarded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY ("user", award));
        CREATE TEMP TABLE card_trades (
            trade_id UUID PRIMARY KEY, from_user BIGINT NOT NULL,
            to_user BIGINT NOT NULL, from_cards INT NOT NULL DEFAULT 0,
            to_cards INT NOT NULL DEFAULT 0,
            completed_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
        CREATE TEMP TABLE card_members (
            slug VARCHAR(64) PRIMARY KEY, discord_id BIGINT NOT NULL UNIQUE,
            uuid UUID, ign VARCHAR(64) NOT NULL, rank VARCHAR(32) NOT NULL,
            owner BIGINT NOT NULL, retired BOOLEAN NOT NULL DEFAULT FALSE,
            minted_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
        CREATE TEMP TABLE discord_links (
            discord_id BIGINT, ign VARCHAR(64), uuid UUID, rank VARCHAR(32));
        CREATE TEMP TABLE guild_roster (uuid UUID);
        CREATE TEMP TABLE player_activity (uuid UUID, snapshot_date DATE);
    """)
    conn.commit()
    db = TxDB(conn)
    monkeypatch.setattr(cardlib, "DB", lambda: db)
    monkeypatch.setattr(refund_old_fusions, "DB", lambda: db, raising=False)
    yield cur
    conn.rollback()
    conn.close()


def give(cur, user, slug, count, stars=0):
    cur.execute('INSERT INTO card_collection ("user", card, stars, count) '
                'VALUES (%s, %s, %s, %s)', (user, slug, stars, count))
    cur.connection.commit()


def trade(give_stacks, want_stacks, trade_id=None):
    return cardlib.db_trade(
        trade_id or str(uuid.uuid4()), USER, OTHER, give_stacks, want_stacks)


def held(cur, user, slug):
    cur.execute('SELECT stars, count FROM card_collection '
                'WHERE "user" = %s AND card = %s ORDER BY stars', (user, slug))
    return dict(cur.fetchall())


def pearls(cur, user):
    cur.execute('SELECT pearls FROM card_wallet WHERE "user" = %s', (user,))
    return cur.fetchone()[0]


def fund(cur, user, amount):
    cur.execute('INSERT INTO card_wallet ("user", pearls) VALUES (%s, %s)',
                (user, amount))
    cur.connection.commit()


def test_fusion_raises_one_copy_and_charges_the_step(card_db):
    give(card_db, USER, "bob", 4)
    fund(card_db, USER, 100)
    result = cardlib.db_fuse(USER, "bob", 0, 1, 3, 15)
    assert result["stars"] == 1 and result["pearls"] == 85
    assert held(card_db, USER, "bob") == {1: 1}


def test_fusion_feeds_from_every_star_level(card_db):
    give(card_db, USER, "bob", 1, stars=0)
    give(card_db, USER, "bob", 1, stars=1)
    give(card_db, USER, "bob", 2, stars=2)
    fund(card_db, USER, 100)
    result = cardlib.db_fuse(USER, "bob", 2, 1, 3, 15)
    assert result["spent"] == {0: 1, 1: 1, 2: 1}
    assert held(card_db, USER, "bob") == {3: 1}


def test_a_batch_of_steps_is_charged_per_step(card_db):
    give(card_db, USER, "bob", 8)
    fund(card_db, USER, 100)
    result = cardlib.db_fuse(USER, "bob", 0, 2, 3, 15)
    assert result["stars"] == 2 and result["pearls"] == 70
    assert held(card_db, USER, "bob") == {0: 1, 2: 1}


def test_short_copies_leave_everything_as_it_was(card_db):
    give(card_db, USER, "bob", 3)
    fund(card_db, USER, 100)
    assert cardlib.db_fuse(USER, "bob", 0, 1, 3, 15) is None
    assert held(card_db, USER, "bob") == {0: 3}
    assert pearls(card_db, USER) == 100


def test_higher_stars_cannot_cover_short_fusion_material(card_db):
    give(card_db, USER, "bob", 1)
    give(card_db, USER, "bob", 3, stars=2)
    fund(card_db, USER, 100)
    assert cardlib.db_fuse(USER, "bob", 0, 1, 3, 15) is None
    assert held(card_db, USER, "bob") == {0: 1, 2: 3}
    assert pearls(card_db, USER) == 100


def test_short_pearls_undo_the_copies(card_db):
    give(card_db, USER, "bob", 4)
    fund(card_db, USER, 10)
    assert cardlib.db_fuse(USER, "bob", 0, 1, 3, 15) is None
    assert held(card_db, USER, "bob") == {0: 4}
    assert pearls(card_db, USER) == 10


def test_fusion_aborts_when_the_copies_it_would_spend_changed(card_db):
    give(card_db, USER, "bob", 3)
    give(card_db, USER, "bob", 1, stars=1)
    fund(card_db, USER, 100)
    assert cardlib.db_fuse(USER, "bob", 1, 1, 3, 15,
                           expect={0: 2, 1: 1}) is None
    assert held(card_db, USER, "bob") == {0: 3, 1: 1}
    assert pearls(card_db, USER) == 100


def test_fusion_goes_ahead_when_the_planned_copies_still_match(card_db):
    give(card_db, USER, "bob", 3)
    give(card_db, USER, "bob", 1, stars=1)
    fund(card_db, USER, 100)
    result = cardlib.db_fuse(USER, "bob", 1, 1, 3, 15, expect={0: 3})
    assert result["spent"] == {0: 3}


def test_fusion_never_passes_the_ceiling(card_db):
    give(card_db, USER, "bob", 1, stars=4)
    give(card_db, USER, "bob", 9)
    fund(card_db, USER, 100)
    assert cardlib.db_fuse(USER, "bob", 4, 1, 3, 15) is None


def test_discard_only_marks_cards_never_held_at_any_star_as_new(card_db):
    give(card_db, USER, "a", 1)
    give(card_db, USER, "starred", 1, stars=1)
    result = cardlib.db_discard(USER, "a", 1, ["starred", "fresh", "fresh"])
    assert result["new"] == {"fresh"}
    assert held(card_db, USER, "starred") == {0: 1, 1: 1}
    assert held(card_db, USER, "fresh") == {0: 2}


def test_merge_swaps_two_plain_cards_for_one(card_db):
    give(card_db, USER, "a", 1)
    give(card_db, USER, "b", 1)
    result = cardlib.db_merge(USER, ["a", "b"], "c")
    assert result["new"] is True
    assert held(card_db, USER, "a") == {} and held(card_db, USER, "c") == {0: 1}


def test_merge_can_hand_back_a_card_just_spent(card_db):
    give(card_db, USER, "a", 1)
    give(card_db, USER, "b", 1)
    result = cardlib.db_merge(USER, ["a", "b"], "a")
    assert result["new"] is False
    assert held(card_db, USER, "a") == {0: 1} and held(card_db, USER, "b") == {}


def test_merge_of_one_card_twice_needs_two_copies(card_db):
    give(card_db, USER, "a", 1)
    assert cardlib.db_merge(USER, ["a", "a"], "c") is None
    assert held(card_db, USER, "a") == {0: 1}


def test_merge_only_spends_plain_copies(card_db):
    give(card_db, USER, "a", 1, stars=1)
    give(card_db, USER, "b", 1)
    assert cardlib.db_merge(USER, ["a", "b"], "c") is None
    assert held(card_db, USER, "b") == {0: 1}


def eligible(cur, discord_id, ign):
    uuid = f"00000000-0000-0000-0000-{discord_id:012d}"
    cur.execute("INSERT INTO discord_links VALUES (%s, %s, %s, 'Hydra')",
                (discord_id, ign, uuid))
    cur.execute("INSERT INTO guild_roster VALUES (%s)", (uuid,))
    cur.execute("INSERT INTO player_activity VALUES (%s, CURRENT_DATE)", (uuid,))
    cur.connection.commit()


def seed_member(cur, n, holder=USER, retired=False):
    slug = f"member-m{n}"
    cur.execute("INSERT INTO card_members (slug, discord_id, ign, rank, owner, retired) "
                "VALUES (%s, %s, %s, 'Hydra', %s, %s)",
                (slug, 1000 + n, f"m{n}", holder, retired))
    give(cur, holder, slug, 1)
    if not retired:
        eligible(cur, 1000 + n, f"m{n}")
    return slug


def seed_pool(cur, n):
    for i in range(n):
        eligible(cur, 2000 + i, f"p{i}")


class Always:
    def __init__(self, kind):
        self.kind = kind

    def choice(self, tickets):
        return next(t for t in tickets if t[0] == self.kind)


def test_limited_merge_can_return_one_input_and_loses_the_other(card_db):
    a, b = seed_member(card_db, 1), seed_member(card_db, 2)
    seed_pool(card_db, 3)
    result = cardlib.db_merge_limited(USER, [a, b], Always("kept"))
    assert result["kept"] is True and result["card"]["slug"] == a
    assert result["lost"] == [b] and result["pool"] == 3
    assert held(card_db, USER, a) == {0: 1} and held(card_db, USER, b) == {}
    card_db.execute("SELECT slug FROM card_members")
    assert [r[0] for r in card_db.fetchall()] == [a]


def test_a_lost_limited_goes_back_in_the_pool(card_db):
    a, b = seed_member(card_db, 1), seed_member(card_db, 2)
    seed_pool(card_db, 2)
    cardlib.db_merge_limited(USER, [a, b], Always("kept"))
    assert len(cardlib._unminted_members(cardlib.DB())) == 2 + 1


def test_limited_merge_can_mint_a_new_member(card_db):
    a, b = seed_member(card_db, 1), seed_member(card_db, 2)
    seed_pool(card_db, 3)
    result = cardlib.db_merge_limited(USER, [a, b], Always("new"))
    assert result["kept"] is False and set(result["lost"]) == {a, b}
    assert held(card_db, USER, result["card"]["slug"]) == {0: 1}
    assert held(card_db, USER, a) == {} and held(card_db, USER, b) == {}
    card_db.execute("SELECT owner FROM card_members")
    assert [r[0] for r in card_db.fetchall()] == [USER]


def test_limited_merge_needs_somebody_left_to_find(card_db):
    a, b = seed_member(card_db, 1), seed_member(card_db, 2)
    assert cardlib.db_merge_limited(USER, [a, b]) == {"reason": "empty"}
    assert held(card_db, USER, a) == {0: 1}


def test_limited_merge_needs_both_cards_in_hand(card_db):
    a = seed_member(card_db, 1)
    b = seed_member(card_db, 2, holder=OTHER)
    seed_pool(card_db, 3)
    assert cardlib.db_merge_limited(USER, [a, b]) == {"reason": "changed"}
    card_db.execute("SELECT COUNT(*) FROM card_members")
    assert card_db.fetchone()[0] == 2


def test_a_retired_limited_can_be_merged_and_lost_for_good(card_db):
    a = seed_member(card_db, 1, retired=True)
    b = seed_member(card_db, 2)
    seed_pool(card_db, 3)
    result = cardlib.db_merge_limited(USER, [a, b], Always("kept"))
    assert result["card"]["slug"] == a
    card_db.execute("SELECT retired FROM card_members WHERE slug = %s", (a,))
    assert card_db.fetchone()[0] is True


def test_a_trade_hands_a_limited_card_to_its_new_holder(card_db):
    a = seed_member(card_db, 1)
    give(card_db, OTHER, "bob", 1)
    assert trade([(a, 0, 1)], [("bob", 0, 1)])["status"] == "completed"
    card_db.execute("SELECT owner FROM card_members WHERE slug = %s", (a,))
    assert card_db.fetchone()[0] == OTHER


def test_one_card_can_trade_for_three(card_db):
    give(card_db, USER, "a", 2)
    give(card_db, OTHER, "b", 5)
    assert trade([("a", 0, 1)], [("b", 0, 3)])["status"] == "completed"
    assert held(card_db, USER, "a") == {0: 1}
    assert held(card_db, USER, "b") == {0: 3}
    assert held(card_db, OTHER, "a") == {0: 1}
    assert held(card_db, OTHER, "b") == {0: 2}


def test_four_cards_can_trade_for_two_and_empty_stacks_vanish(card_db):
    give(card_db, USER, "a", 4)
    give(card_db, OTHER, "b", 2, stars=1)
    assert trade([("a", 0, 4)], [("b", 1, 2)])["status"] == "completed"
    assert held(card_db, USER, "a") == {}
    assert held(card_db, USER, "b") == {1: 2}
    assert held(card_db, OTHER, "a") == {0: 4}
    assert held(card_db, OTHER, "b") == {}


def test_a_trade_short_on_either_side_moves_nothing(card_db):
    give(card_db, USER, "a", 3)
    give(card_db, OTHER, "b", 1)
    assert trade([("a", 0, 2)], [("b", 0, 2)])["status"] == "changed"
    assert trade([("a", 0, 4)], [("b", 0, 1)])["status"] == "changed"
    assert held(card_db, USER, "a") == {0: 3}
    assert held(card_db, OTHER, "b") == {0: 1}
    assert held(card_db, USER, "b") == {}
    assert held(card_db, OTHER, "a") == {}


def test_two_cards_can_trade_for_three_different_ones(card_db):
    give(card_db, USER, "a", 2)
    give(card_db, USER, "c", 1, stars=2)
    give(card_db, OTHER, "b", 1)
    give(card_db, OTHER, "d", 4)
    give(card_db, OTHER, "e", 1)
    assert trade(
        [("a", 0, 2), ("c", 2, 1)],
        [("b", 0, 1), ("d", 0, 2), ("e", 0, 1)])["status"] == "completed"
    assert held(card_db, USER, "a") == {}
    assert held(card_db, USER, "c") == {}
    assert held(card_db, USER, "b") == {0: 1}
    assert held(card_db, USER, "d") == {0: 2}
    assert held(card_db, USER, "e") == {0: 1}
    assert held(card_db, OTHER, "a") == {0: 2}
    assert held(card_db, OTHER, "c") == {2: 1}
    assert held(card_db, OTHER, "d") == {0: 2}


def test_a_bundle_with_one_missing_card_moves_nothing(card_db):
    give(card_db, USER, "a", 1)
    give(card_db, OTHER, "b", 1)
    assert trade(
        [("a", 0, 1)], [("b", 0, 1), ("gone", 0, 1)])["status"] == "changed"
    assert held(card_db, USER, "a") == {0: 1}
    assert held(card_db, OTHER, "b") == {0: 1}
    assert held(card_db, USER, "b") == {}


def test_replaying_a_completed_trade_moves_nothing(card_db):
    give(card_db, USER, "a", 2)
    give(card_db, OTHER, "b", 2)
    trade_id = str(uuid.uuid4())
    assert trade([("a", 0, 1)], [("b", 0, 1)], trade_id)["status"] == "completed"
    assert trade([("a", 0, 1)], [("b", 0, 1)], trade_id)["status"] == \
        "already_completed"
    assert held(card_db, USER, "a") == {0: 1}
    assert held(card_db, USER, "b") == {0: 1}
    assert held(card_db, OTHER, "a") == {0: 1}
    assert held(card_db, OTHER, "b") == {0: 1}
    assert trade([("a", 0, 1)], [("b", 0, 1)])["status"] == "completed"
    card_db.execute('SELECT COUNT(*) FROM card_trades')
    assert card_db.fetchone()[0] == 2


def test_two_daily_trades_allow_any_card_quantity(card_db):
    assert cardlib.TRADE_RATE_LIMIT == cardlib.TradeRateLimit(trades=2, period="day")
    give(card_db, USER, "a", 41)
    give(card_db, OTHER, "b", 3)
    for _ in range(2):
        assert trade([("a", 0, 20)], [("b", 0, 1)])["status"] == "completed"
    result = trade([("a", 0, 1)], [("b", 0, 1)])
    assert result == {"status": "limited", "owner": USER, "used": 2,
                      "limit": 2, "period": "day"}
    assert held(card_db, USER, "a") == {0: 1}
    assert held(card_db, OTHER, "b") == {0: 1}
    card_db.execute('SELECT from_cards, to_cards FROM card_trades')
    assert card_db.fetchall() == [(20, 1), (20, 1)]


@pytest.mark.parametrize("owner", [USER, OTHER])
def test_either_players_prior_trades_in_both_roles_count(card_db, owner):
    third = 333333333333333333
    card_db.executemany(
        'INSERT INTO card_trades (trade_id, from_user, to_user) VALUES (%s, %s, %s)',
        [(str(uuid.uuid4()), owner, third),
         (str(uuid.uuid4()), third, owner)])
    give(card_db, USER, "a", 1)
    give(card_db, OTHER, "b", 1)
    assert trade([("a", 0, 1)], [("b", 0, 1)]) == {
        "status": "limited", "owner": owner, "used": 2,
        "limit": 2, "period": "day"}
    assert held(card_db, USER, "a") == {0: 1}
    assert held(card_db, OTHER, "b") == {0: 1}
    card_db.execute('SELECT COUNT(*) FROM card_trades')
    assert card_db.fetchone()[0] == 2


def test_daily_trades_reset_at_midnight_utc(card_db):
    card_db.execute("SET TIME ZONE 'Pacific/Honolulu'")
    for offset in ("-1 microsecond", "0 seconds"):
        card_db.execute(
            "INSERT INTO card_trades (trade_id, from_user, to_user, completed_at) "
            "VALUES (%s, %s, %s, "
            "(date_trunc('day', CURRENT_TIMESTAMP AT TIME ZONE 'UTC') "
            "AT TIME ZONE 'UTC') + %s::interval)",
            (str(uuid.uuid4()), USER, OTHER, offset))
    give(card_db, USER, "a", 2)
    give(card_db, OTHER, "b", 2)
    assert trade([("a", 0, 1)], [("b", 0, 1)])["status"] == "completed"
    assert trade([("a", 0, 1)], [("b", 0, 1)])["status"] == "limited"


def test_a_failed_trade_does_not_use_the_daily_allowance(card_db):
    give(card_db, USER, "a", 2)
    give(card_db, OTHER, "b", 2)
    assert trade([("a", 0, 3)], [("b", 0, 1)])["status"] == "changed"
    for _ in range(2):
        assert trade([("a", 0, 1)], [("b", 0, 1)])["status"] == "completed"
    card_db.execute('SELECT COUNT(*) FROM card_trades')
    assert card_db.fetchone()[0] == 2


def test_trade_period_can_be_changed_to_week(card_db, monkeypatch):
    monkeypatch.setattr(
        cardlib, "TRADE_RATE_LIMIT",
        cardlib.TradeRateLimit(trades=1, period="week"))
    give(card_db, USER, "a", 2)
    give(card_db, OTHER, "b", 2)
    assert trade([("a", 0, 1)], [("b", 0, 1)])["status"] == "completed"
    result = trade([("a", 0, 1)], [("b", 0, 1)])
    assert result["status"] == "limited"
    assert result["period"] == "week"


def test_standings_read_the_live_collection(card_db, monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "normal"))
    give(card_db, USER, "a", 1, stars=2)
    give(card_db, OTHER, "a", 3)
    give(card_db, OTHER, "b", 1)
    ranked = cardlib.db_standings()
    assert [(r["user"], r["rating"], r["rank"]) for r in ranked] == [
        (USER, 3, 1), (OTHER, 2, 2)]


def test_profile_rank_uses_the_live_collection_and_shares_ties(monkeypatch):
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "normal"))
    standings = [{"user": OTHER, "rating": 5, "uniques": 3, "copies": 4},
                 {"user": USER, "rating": 9, "uniques": 9, "copies": 9},  # stale self
                 {"user": 3, "rating": 1, "uniques": 1, "copies": 1}]
    entry = {"total": 1, "levels": {0: 1}}
    mine = {"a": dict(entry)}
    assert cardlib.standing_rank(USER, mine, standings) == 2
    assert cardlib.standing_rank(USER, {}, standings) is None
    tied = [{"user": OTHER, **dict(zip(("rating", "uniques", "copies"),
                                         (cardlib.collection_rating(mine), 1, 1)))}]
    assert cardlib.standing_rank(USER, mine, tied) == 1


def test_the_refund_sweep_keeps_the_stars_and_pays_once(card_db, monkeypatch):
    monkeypatch.setattr(refund_old_fusions, "tier_of", lambda slug: "normal")
    give(card_db, USER, "a", 1, stars=1)
    give(card_db, USER, "a", 1, stars=0)
    give(card_db, USER, "b", 1, stars=2)
    fund(card_db, USER, 50)
    db = cardlib.DB()
    assert refund_old_fusions.refund_user(db, USER) == 75 + (600 - 50)
    assert held(card_db, USER, "a") == {0: 1, 1: 1}
    assert held(card_db, USER, "b") == {2: 1}
    assert pearls(card_db, USER) == 675
    assert refund_old_fusions.refund_user(db, USER) is None
    assert pearls(card_db, USER) == 675


def test_the_sweep_gives_a_user_without_a_wallet_one(card_db, monkeypatch):
    monkeypatch.setattr(refund_old_fusions, "tier_of", lambda slug: "normal")
    give(card_db, USER, "a", 1, stars=1)
    refund_old_fusions.refund_user(cardlib.DB(), USER)
    assert pearls(card_db, USER) == 75


class Click:
    def __init__(self, events):
        self.events = events
        self.user = types.SimpleNamespace(id=USER)
        self.channel = None
        self.edits = []
        self.response = types.SimpleNamespace(defer=self.defer)

    async def defer(self):
        self.events.append("defer")

    async def edit_original_response(self, **kwargs):
        self.events.append("edit")
        self.edits.append(kwargs)


async def noop(*args, **kwargs):
    return None


@pytest.mark.asyncio
@pytest.mark.parametrize("name, returns, build", [
    ("_do_fuse", (None, None),
     lambda: cmd.FuseView(USER, card("bob", "normal"), 0, {0: 3})),
    ("_do_discard", (None, None, None),
     lambda: cmd.DiscardView(USER, card("big", "mythic"), 1)),
    ("_do_merge_limited", (object(), None, None),
     lambda: cmd.LimitedMergeView(USER, [card("a", "Hydra"), card("b", "Hydra")])),
])
async def test_confirm_buttons_acknowledge_before_they_work(
        monkeypatch, name, returns, build):
    events = []

    async def work(*args, **kwargs):
        events.append("work")
        return returns

    monkeypatch.setattr(cmd, name, work)
    monkeypatch.setattr(cmd, "_announce_and_reward", noop)
    await build().confirm.callback(Click(events))
    assert events[:2] == ["defer", "work"]


@pytest.mark.asyncio
async def test_a_stale_fusion_confirm_is_told_so(monkeypatch):
    seen = {}

    async def stale(user_id, card_, from_star, expect=None):
        seen["expect"] = expect
        return None, None

    monkeypatch.setattr(cmd, "_do_fuse", stale)
    click = Click([])
    await cmd.FuseView(USER, card("bob", "normal"), 0, {0: 2, 1: 1}) \
        .confirm.callback(click)
    assert seen["expect"] == {0: 2, 1: 1}
    assert "Copies changed" in click.edits[0]["embed"].description


@pytest.mark.asyncio
async def test_fuse_command_upgrades_the_highest_eligible_stack_once(monkeypatch):
    selected = {}
    receipt = discord.ui.DesignerView(discord.ui.TextDisplay("Fusion receipt"))
    monkeypatch.setattr(cardlib, "get_card",
                        lambda slug: card(slug, "normal"))
    monkeypatch.setattr(cardlib, "db_get_entry", lambda user_id, slug: {
        "levels": {0: 4, 3: 1}, "total": 5, "best": 3,
    })
    monkeypatch.setattr(cardlib, "db_get_wallet",
                        lambda user_id: {"pearls": 100})

    async def fuse(user_id, card_, from_star, expect=None):
        selected.update(from_star=from_star, expect=expect)
        return receipt, "FILE"

    sent = []

    async def send(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(cmd, "_do_fuse", fuse)
    ctx = types.SimpleNamespace(
        defer=noop,
        author=types.SimpleNamespace(id=USER),
        followup=types.SimpleNamespace(send=send),
    )

    await cmd.Cards.card_fuse.callback(
        cmd.Cards.__new__(cmd.Cards), ctx, "bob")

    assert selected == {"from_star": 3, "expect": {0: 4}}
    assert sent == [{"view": receipt, "file": "FILE"}]


@pytest.mark.asyncio
async def test_do_fuse_always_writes_one_upgrade_step(monkeypatch):
    written = {}

    def fuse(user_id, slug, from_star, steps, copies, pearls, expect):
        written.update(from_star=from_star, steps=steps, expect=expect)
        return {"stars": 4, "spent": expect, "pearls": 75}

    monkeypatch.setattr(cardlib, "db_fuse", fuse)
    monkeypatch.setattr(cmd, "card_file",
                        lambda *args: types.SimpleNamespace(filename="card.png"))

    receipt, file = await cmd._do_fuse(
        USER, {**card("bob", "normal"), "wiki_url": "https://example.com/bob"},
        3, {0: 4})

    container, = receipt.to_components()
    summary, gallery, footer = container["components"]
    assert container["type"] == 17
    assert container["accent_color"] == cardlib.TIER_COLORS["normal"]
    assert summary["content"] == (
        "**bob Max**\n**Max**\n-4 Plain\n-25 Pearls\n75 Pearls left\n"
        "[Wiki](https://example.com/bob)")
    assert gallery["type"] == 12
    assert gallery["items"][0]["media"]["url"] == f"attachment://{file.filename}"
    assert gallery["items"][0]["description"] == "bob Max"
    assert footer["content"] == f"-# {cardlib.copies_for('normal', 4)} copies behind"
    assert written == {"from_star": 3, "steps": 1, "expect": {0: 4}}


@pytest.mark.asyncio
async def test_fuse_confirmation_replaces_the_legacy_embed_and_buttons(monkeypatch):
    monkeypatch.setattr(cardlib, "db_fuse", lambda *args: {
        "stars": 2, "spent": {0: 3, 1: 1}, "pearls": 75,
    })
    file = discord.File(BytesIO(b"card"), filename="card.png")
    monkeypatch.setattr(cmd, "card_file", lambda *args: file)
    view = cmd.FuseView(USER, card("bob", "normal"), 1, {0: 3, 1: 1})
    click = Click([])

    await view.confirm.callback(click)

    edit, = click.edits
    params = handle_message_parameters(**edit)
    payload = json.loads(params.multipart[0]["value"])
    assert payload["content"] is None and payload["embeds"] == []
    assert payload["flags"] & (1 << 15)
    assert [component["type"] for component in payload["components"]] == [17]
    assert [attachment["filename"] for attachment in payload["attachments"]] == ["card.png"]

    repeated = Click([])
    assert not await view.interaction_check(repeated)
    assert repeated.events == ["defer"]


@pytest.mark.asyncio
async def test_the_leaderboard_shows_shared_ranks_from_one_scan(monkeypatch):
    scans = []
    standings = [{"user": u, "rank": rank, "rating": 5, "uniques": 1, "copies": 1}
                 for u, rank in ((1, 1), (2, 2), (3, 2), (4, 4))]
    monkeypatch.setattr(cardlib, "db_standings",
                        lambda: scans.append(1) or standings)
    sent = []

    async def send(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(cardlib, "db_get_ranks", lambda ids: {})
    monkeypatch.setattr(cardlib, "db_get_igns", lambda ids: {4: "Fishy"})
    drawn = []
    heads = []
    monkeypatch.setattr(cmd.panels, "table_file",
                        lambda stem, title, stats, cols, rows, *a, **k:
                        drawn.append(rows) or heads.append(stats) or "image")

    ctx = types.SimpleNamespace(
        defer=noop, guild=None, author=types.SimpleNamespace(id=4),
        bot=types.SimpleNamespace(get_user=lambda user_id: (
            types.SimpleNamespace(display_name="Discordy") if user_id == 2
            else None)),
        followup=types.SimpleNamespace(send=send))
    await cmd.Cards.tank_leaderboard.callback(cmd.Cards.__new__(cmd.Cards), ctx)
    assert [row[0][0] for row in drawn[0]] == ["1", "2", "2", "4"]
    # Linked players show their IGN; unlinked ones their Discord name, or
    # the bare id when the bot cannot see them.
    assert drawn[0][3][1][0] == "Fishy"
    assert drawn[0][0][1][0] == "User 1"
    assert drawn[0][1][1][0] == "Discordy"
    # Medals follow the place, so both players sharing second get silver.
    assert [row[0][1] for row in drawn[0]][:3] == [
        cmd.panels.MEDALS[1], cmd.panels.MEDALS[2], cmd.panels.MEDALS[2]]
    assert sent[0].get("content") is None
    assert heads[0] == [("#4", "Your rank"), ("5", "Your rating")]
    assert len(scans) == 1


@pytest.mark.asyncio
async def test_a_limited_merge_shows_the_odds_and_waits_for_a_click(monkeypatch):
    members = {s: {"slug": s, "name": s.upper(), "tier": "Hydra", "member": True}
               for s in ("member-a", "member-b")}
    monkeypatch.setattr(cardlib, "db_get_member_card", members.get)
    monkeypatch.setattr(cardlib, "db_get_collection", lambda uid: {
        s: {"levels": {0: 1}, "total": 1} for s in members})
    monkeypatch.setattr(cardlib, "db_count_unminted", lambda: 8)

    def forbidden(*args, **kwargs):
        raise AssertionError("the merge must wait for the button")

    monkeypatch.setattr(cardlib, "db_merge_limited", forbidden)
    sent = []

    async def send(**kwargs):
        sent.append(kwargs)
        return object()

    ctx = types.SimpleNamespace(
        defer=noop, author=types.SimpleNamespace(id=USER), channel=None,
        followup=types.SimpleNamespace(send=send))
    await cmd.Cards.card_merge.callback(
        cmd.Cards.__new__(cmd.Cards), ctx, "member-a:0", "member-b:0")
    [shown] = sent
    assert "80%" in shown["embed"].description
    assert isinstance(shown["view"], cmd.LimitedMergeView)


@pytest.mark.asyncio
async def test_a_limited_merge_with_nobody_left_to_find_says_so(monkeypatch):
    async def refused(user_id, cards):
        return cmd._notice("No unminted Limited cards left"), None, None

    monkeypatch.setattr(cmd, "_do_merge_limited", refused)
    monkeypatch.setattr(cmd, "_announce_and_reward", noop)
    click = Click([])
    await cmd.LimitedMergeView(USER, [card("a", "Hydra"), card("b", "Hydra")]) \
        .confirm.callback(click)
    assert "No unminted" in click.edits[0]["embed"].description

def stacks(*entries):
    return [(card(slug, "normal"), star, count) for slug, star, count in entries]


class Reply:
    def __init__(self, values=(), events=None):
        self.data = {"values": list(values)}
        self.user = types.SimpleNamespace(id=USER)
        self.channel = None
        self.sent = []
        self.edits = []
        self.modals = []
        self.events = events if events is not None else []
        self.response = types.SimpleNamespace(
            edit_message=self.edit_message, send_message=self.send_message,
            send_modal=self.send_modal, defer=self.defer)
        self.followup = types.SimpleNamespace(send=self.send_message)

    async def defer(self):
        self.events.append("defer")

    async def edit_message(self, **kwargs):
        self.edits.append(kwargs)

    async def edit_original_response(self, **kwargs):
        self.edits.append(kwargs)

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)

    async def send_modal(self, modal):
        self.modals.append(modal)


def builder(mine=None, theirs=None):
    target = types.SimpleNamespace(id=OTHER, display_name="Bob", mention="<@2>")
    proposer = types.SimpleNamespace(id=USER, display_name="Ann", mention="<@1>")
    return cmd.TradeBuilderView(
        proposer, target,
        mine if mine is not None else stacks(("a", 0, 3), ("c", 1, 1)),
        theirs if theirs is not None else stacks(("b", 0, 5)),
        interaction=None)


def buttons(view):
    return {c.label: c for c in view.children if isinstance(c, cmd.discord.ui.Button)}


@pytest.mark.asyncio
async def test_the_builder_keeps_the_librarys_own_view_refresh():
    assert cmd.TradeBuilderView._refresh is cmd.discord.ui.View._refresh


@pytest.mark.asyncio
async def test_a_single_copy_goes_straight_into_the_offer():
    view = builder()
    reply = Reply(["c:1"])
    await view._picked(reply)
    assert [line.entry() for line in view.lines["give"].values()] == [("c", 1, 1)]
    assert reply.modals == []


@pytest.mark.asyncio
async def test_several_stacks_can_be_added_at_once():
    view = builder()
    reply = Reply(["a:0", "c:1"])
    await view._picked(reply)
    assert [line.entry() for line in view.lines["give"].values()] == [
        ("a", 0, 1), ("c", 1, 1)]


@pytest.mark.asyncio
async def test_the_amount_modal_sets_the_line_and_refuses_too_many():
    view = builder()
    modal = cmd.TradeAmountModal(view, "give", card("a", "normal"), 0, 3, 1)
    modal.amount.value = "9"
    reply = Reply()
    await modal.callback(reply)
    assert view.lines["give"] == {}
    assert "0 to 3" in reply.sent[0]["embed"].description
    modal.amount.value = "2"
    await modal.callback(reply)
    assert [line.entry() for line in view.lines["give"].values()] == [("a", 0, 2)]
    modal.amount.value = "0"
    await modal.callback(reply)
    assert view.lines["give"] == {}


@pytest.mark.asyncio
async def test_send_waits_for_cards_on_both_sides():
    view = builder(theirs=stacks(("b", 0, 1)))
    assert buttons(view)["Review"].disabled is True
    await view._picked(Reply(["c:1"]))
    assert buttons(view)["Review"].disabled is True
    view.side = "want"
    view._layout()
    await view._picked(Reply(["b:0"]))
    assert buttons(view)["Review"].disabled is False


@pytest.mark.asyncio
async def test_a_card_can_be_taken_back_out():
    view = builder()
    await view._picked(Reply(["c:1"]))
    reply = Reply(["c:1"])
    remover = next(c for c in view.children
                   if isinstance(c, cmd.discord.ui.Select)
                   and c.placeholder.startswith("Remove"))
    await remover.callback(reply)
    assert view.lines["give"] == {}
    assert reply.edits[-1]["embed"].fields[0].value == "Nothing yet"


@pytest.mark.asyncio
async def test_picking_an_offered_card_edits_its_amount():
    view = builder()
    await view._picked(Reply(["a:0"]))
    reply = Reply(["a:0"])
    await view._picked(reply)
    [modal] = reply.modals
    assert modal.amount.value == "1"


@pytest.mark.asyncio
async def test_default_spares_keep_one_best_copy_out_of_the_amount_picker():
    view = builder(mine=stacks(("a", 0, 3)))
    await view._picked(Reply(["a:0"]))
    reply = Reply(["a:0"])
    await view._picked(reply)
    [modal] = reply.modals
    assert modal.held == 2


@pytest.mark.asyncio
async def test_each_side_holds_a_limited_number_of_cards():
    many = stacks(*[(f"card{i}", 0, 1) for i in range(cmd.TradeBuilderView.LINES_PER_SIDE + 1)])
    view = builder(mine=many)
    view.filters["give"].scope = "all"
    view._layout()
    for i in range(cmd.TradeBuilderView.LINES_PER_SIDE):
        await view._picked(Reply([f"card{i}:0"]))
    reply = Reply([f"card{cmd.TradeBuilderView.LINES_PER_SIDE}:0"])
    await view._picked(reply)
    assert len(view.lines["give"]) == cmd.TradeBuilderView.LINES_PER_SIDE
    remover = next(c for c in view.children
                   if isinstance(c, cmd.discord.ui.Select)
                   and c.placeholder.startswith("Remove"))
    assert len(remover.options) == 25
    assert view.children[0].disabled is False


@pytest.mark.asyncio
async def test_a_long_collection_pages_through_the_picker():
    many = stacks(*[(f"card{i:02d}", 0, 1) for i in range(30)])
    view = builder(mine=many)
    view.filters["give"].scope = "all"
    view._layout()
    picker = view.children[0]
    assert len(picker.options) == cmd.TradeBuilderView.PICKER_SIZE
    assert buttons(view)["Previous"].disabled is True
    await view._next(Reply())
    assert len(view.children[0].options) == 5
    assert buttons(view)["Next"].disabled is True


@pytest.mark.asyncio
async def test_browsing_the_other_side_switches_the_collection():
    view = builder()
    await view._flip(Reply())
    assert [o.value for o in view.children[0].options] == ["b:0"]
    assert "Bob's cards" in view.embed().footer.text


def test_spares_keep_the_best_copy():
    high = card("same", "rare")
    spares = cmd._spare_stacks([(high, 0, 2), (high, 3, 1)])
    assert [(star, count) for _, star, count in spares] == [(0, 2)]


@pytest.mark.asyncio
async def test_default_scope_shows_spares_even_when_the_other_player_has_one():
    view = builder(
        mine=stacks(("shared", 0, 3), ("missing", 0, 2), ("single", 0, 1)),
        theirs=stacks(("shared", 0, 1), ("theirs", 0, 2)))
    assert view.filters["give"].scope == "spares"
    assert cmd.TradeBuilderView.SCOPES == ("spares", "all")
    assert [(c["slug"], count) for c, _, count in
            view._filtered_stacks("give")] == [("shared", 2), ("missing", 1)]
    assert [(c["slug"], count) for c, _, count in
            view._filtered_stacks("want")] == [("theirs", 1)]


@pytest.mark.asyncio
async def test_filters_are_kept_separately_for_each_side():
    view = builder()
    view.filters["give"].scope = "all"
    view.filters["give"].search = "a"
    await view._flip(Reply())
    assert view.filters["want"].scope == "spares"
    assert view.filters["want"].search == ""
    await view._flip(Reply())
    assert view.filters["give"].scope == "all"
    assert view.filters["give"].search == "a"


@pytest.mark.asyncio
async def test_review_requires_both_sides_and_has_a_back_step():
    view = builder()
    await view._picked(Reply(["a:0"]))
    view.side = "want"
    view._layout()
    await view._picked(Reply(["b:0"]))
    await view._review(Reply())
    assert set(buttons(view)) == {"Back", "Post trade", "Cancel"}
    assert "Review trade" in view.embed().title
    await view._back(Reply())
    assert "Review" in buttons(view)


@pytest.mark.asyncio
async def test_trade_overview_groups_rarities_and_marks_recipient_ownership():
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("plain", "normal"), 0, 1),
         cmd.TradeLine(card("boss", "mythic"), 0, 1),
         cmd.TradeLine(card("scarce", "rare"), 0, 2)],
        [cmd.TradeLine(card("bright", "unique"), 0, 1)],
        proposer_owned={"bright"}, target_owned={"plain"})

    embed = view.embed()
    assert embed.fields[0].value == (
        "**Mythic**\n"
        "boss (Not owned)\n"
        "**Rare**\n"
        "scarce ×2 (Not owned)\n"
        "**Normal**\n"
        "plain (Owned)")
    assert embed.fields[1].value == "**Unique**\nbright (Owned)"
    assert embed.footer.text == "Recipient only, 5 min"


def test_trade_overview_stays_within_discords_field_limit():
    lines = [cmd.TradeLine(
        card(f"card-{i}-" + "x" * 50, "normal"), 0, 1)
        for i in range(25)]
    text = cmd._trade_overview_text(lines, set())
    assert len(text) <= 1024
    assert "+" in text and " more" in text


@pytest.mark.asyncio
async def test_accepting_hands_the_whole_bundle_to_the_database(monkeypatch):
    seen = {}
    events = []

    def fake_trade(trade_id, from_user, to_user, give, want):
        events.append("db")
        seen.update(trade_id=trade_id, from_user=from_user,
                    to_user=to_user, give=give, want=want)
        return {"status": "completed"}

    monkeypatch.setattr(cardlib, "db_trade", fake_trade)
    monkeypatch.setattr(cmd, "_announce_and_reward", noop)
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("a", "normal"), 0, 2), cmd.TradeLine(card("c", "normal"), 1, 1)],
        [cmd.TradeLine(card("b", "normal"), 0, 3)])
    reply = Reply(events=events)
    await view.accept.callback(reply)
    assert events[:2] == ["defer", "db"]
    assert seen == {"trade_id": view.trade_id,
                    "from_user": USER, "to_user": OTHER,
                    "give": [("a", 0, 2), ("c", 1, 1)], "want": [("b", 0, 3)]}
    assert "b ×3" in reply.edits[-1]["embed"].description


@pytest.mark.asyncio
async def test_concurrent_accepts_execute_the_trade_once(monkeypatch):
    calls = []

    def fake_trade(*args):
        calls.append(args)
        return {"status": "completed"}

    monkeypatch.setattr(cardlib, "db_trade", fake_trade)
    monkeypatch.setattr(cmd, "_announce_and_reward", noop)
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("a", "normal"), 0, 1)],
        [cmd.TradeLine(card("b", "normal"), 0, 1)])
    await asyncio.gather(view.accept.callback(Reply()),
                         view.accept.callback(Reply()))
    assert len(calls) == 1
    assert view.state == "completed"


@pytest.mark.asyncio
async def test_a_rate_limited_trade_closes_with_the_usage(monkeypatch):
    monkeypatch.setattr(
        cardlib, "db_trade",
        lambda *args: {"status": "limited", "owner": USER, "used": 2,
                       "limit": 2, "period": "day"})
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("a", "normal"), 0, 2)],
        [cmd.TradeLine(card("b", "normal"), 0, 1)])
    reply = Reply()
    await view.accept.callback(reply)
    assert view.state == "limited"
    assert "Ann already completed **2/2 trades** today" in \
        reply.edits[-1]["embed"].description
    assert all(child.disabled for child in view.children)


@pytest.mark.asyncio
async def test_a_failed_done_edit_can_be_repaired_without_retrading(monkeypatch):
    calls = []

    def fake_trade(*args):
        calls.append(args)
        return {"status": "completed"}

    class FailedDoneReply(Reply):
        async def edit_original_response(self, **kwargs):
            self.edits.append(kwargs)
            if len(self.edits) == 2:
                raise cmd.discord.HTTPException(
                    types.SimpleNamespace(status=500, reason="test"),
                    {"code": 0, "message": "test"})

    monkeypatch.setattr(cardlib, "db_trade", fake_trade)
    monkeypatch.setattr(cmd, "_announce_and_reward", noop)
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("a", "normal"), 0, 1)],
        [cmd.TradeLine(card("b", "normal"), 0, 1)])
    await view.accept.callback(FailedDoneReply())
    retry = Reply()
    await view.accept.callback(retry)
    assert len(calls) == 1
    assert "Trade done" in retry.edits[-1]["embed"].description


def test_the_streak_save_counts_down_to_the_day_the_claim_sql_allows_it():
    """The claim spends a save when last_streak_save <= today - STREAK_SAVE_DAYS,
    so the counter reads 1/1 from exactly that age and 0/1 before it."""
    days = cardlib.STREAK_SAVE_DAYS
    assert cardlib.streak_save_days_left(None) == 0
    assert cardlib.streak_save_days_left(0) == days
    assert cardlib.streak_save_days_left(days - 1) == 1
    assert cardlib.streak_save_days_left(days) == 0
    assert cardlib.streak_save_days_left(days + 30) == 0


def test_a_list_over_a_shrunk_limit_keeps_its_wishes_until_trimmed(card_db):
    """Coastal Waters went from 4 slots to 3. A player with 4 keeps all 4,
    and can add again only once they are back under the new limit."""
    card_db.execute("""CREATE TEMP TABLE card_wishlist (
        "user" BIGINT NOT NULL, card VARCHAR(64) NOT NULL,
        added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY ("user", card))""")
    card_db.connection.commit()
    for slug in "abcd":
        card_db.execute('INSERT INTO card_wishlist ("user", card) VALUES (%s, %s)',
                        (USER, slug))
    card_db.connection.commit()
    limit = cardlib.TANK_TIERS[2]["wishes"]
    assert limit == 3
    assert len(cardlib.db_get_wishes(USER)) == 4          # nothing trimmed: 4/3
    assert cardlib.db_add_wish(USER, "e", limit) == "full"
    assert cardlib.db_remove_wish(USER, "a")               # 3/3
    assert cardlib.db_add_wish(USER, "e", limit) == "full"
    assert cardlib.db_remove_wish(USER, "b")               # 2/3
    assert cardlib.db_add_wish(USER, "e", limit) == "added"
    assert cardlib.db_add_wish(USER, "f", limit) == "full"


def test_card_lock_persists_for_every_star_and_can_be_removed(card_db):
    give(card_db, USER, "bob", 4)
    give(card_db, USER, "bob", 2, stars=3)
    give(card_db, OTHER, "bob", 1)
    assert cardlib.db_set_card_lock(USER, "bob", True)
    assert cardlib.db_set_card_lock(USER, "bob", True)
    assert cardlib.db_get_collection(USER)["bob"] == {
        "total": 6, "levels": {0: 4, 3: 2}, "locked": True}
    assert not cardlib.db_get_collection(OTHER)["bob"]["locked"]
    assert cardlib.db_set_card_lock(USER, "bob", False)
    assert not cardlib.db_get_collection(USER)["bob"]["locked"]
    assert not cardlib.db_set_card_lock(USER, "missing", True)


@pytest.mark.parametrize("operation", ["fuse", "discard", "merge"])
def test_locked_cards_cannot_be_consumed(card_db, operation):
    give(card_db, USER, "a", 6)
    give(card_db, USER, "b", 1)
    fund(card_db, USER, 100)
    cardlib.db_set_card_lock(USER, "a", True)
    with pytest.raises(cardlib.CardLocked):
        if operation == "fuse":
            cardlib.db_fuse(USER, "a", 0, 1, 3, 15)
        elif operation == "discard":
            cardlib.db_discard(USER, "a", 1, ["c"])
        else:
            cardlib.db_merge(USER, ["b", "a"], "c")
    assert held(card_db, USER, "a") == {0: 6}
    assert held(card_db, USER, "b") == {0: 1}
    assert held(card_db, USER, "c") == {}
    assert pearls(card_db, USER) == 100
    cardlib.db_set_card_lock(USER, "a", False)
    assert cardlib.db_merge(USER, ["b", "a"], "c") is not None


def test_locked_limited_card_cannot_be_merged(card_db):
    a = seed_member(card_db, 1)
    b = seed_member(card_db, 2)
    cardlib.db_set_card_lock(USER, b, True)
    with pytest.raises(cardlib.CardLocked):
        cardlib.db_merge_limited(USER, [a, b])
    assert held(card_db, USER, a) == {0: 1}
    assert held(card_db, USER, b) == {0: 1}


@pytest.mark.parametrize("owner, slug", [(USER, "a"), (OTHER, "b")])
def test_either_players_lock_stops_a_posted_trade(card_db, owner, slug):
    give(card_db, USER, "a", 2, stars=2)
    give(card_db, OTHER, "b", 3)
    cardlib.db_set_card_lock(owner, slug, True)
    with pytest.raises(cardlib.CardLocked):
        trade([("a", 2, 1)], [("b", 0, 1)])
    assert held(card_db, USER, "a") == {2: 2}
    assert held(card_db, OTHER, "b") == {0: 3}
    card_db.execute('SELECT COUNT(*) FROM card_trades')
    assert card_db.fetchone()[0] == 0


@pytest.mark.asyncio
async def test_locked_cards_stay_visible_but_leave_consumption_pickers(monkeypatch):
    owned = collection(locked={0: 6, 2: 3}, free={0: 6})
    owned["locked"]["locked"] = True
    monkeypatch.setattr(cardlib, "db_get_collection", lambda uid: owned)
    monkeypatch.setattr(cardlib, "get_card", lambda slug: card(slug, "unique"))
    monkeypatch.setattr(cardlib, "db_get_member_cards", lambda slugs: {})
    ctx = types.SimpleNamespace(
        interaction=types.SimpleNamespace(user=types.SimpleNamespace(id=USER)),
        value="", options={})
    for picker in (cmd._autocomplete_fusable, cmd._autocomplete_mergeable,
                   cmd._autocomplete_discardable):
        choices = await picker(ctx)
        assert choices and all(c.value.split(":")[0] == "free" for c in choices)
    assert await cmd._autocomplete_locked(ctx) == ["locked"]
    assert await cmd._autocomplete_lockable(ctx) == ["free"]
    assert len(await cmd._held_stacks(USER)) == 3
    assert len(await cmd._held_stacks(USER, unlocked_only=True)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["fuse", "discard", "merge", "merge_limited"])
async def test_stale_consumption_returns_the_unlock_hint(monkeypatch, operation):
    def locked(*args):
        raise cardlib.CardLocked

    monkeypatch.setattr(cardlib, "db_" + operation, locked)
    monkeypatch.setattr(cardlib, "db_get_wishes", lambda uid: [])
    a, b = card("a", "unique"), card("b", "unique")
    if operation == "fuse":
        result = await cmd._do_fuse(USER, a, 0)
    elif operation == "discard":
        result = await cmd._do_discard(USER, a, 1)
    else:
        result = await getattr(cmd, "_do_" + operation)(USER, [a, b])
    assert "Card locked" in result[0].description
    assert "/card unlock" in result[0].description
    assert result[1] is None


def test_consumption_holds_the_players_lock_until_transaction_end(card_db):
    from tests.conftest import _dev_connection

    other = _dev_connection()
    try:
        cardlib._check_card_locks(TxDB(card_db.connection), USER, ["a"])
        with other.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (USER,))
            assert cur.fetchone()[0] is False
            card_db.connection.rollback()
            cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (USER,))
            assert cur.fetchone()[0] is True
    finally:
        other.close()


@pytest.mark.asyncio
async def test_accepting_a_trade_after_a_card_is_locked_closes_the_offer(monkeypatch):
    def locked(*args):
        raise cardlib.CardLocked

    monkeypatch.setattr(cardlib, "db_trade", locked)
    view = cmd.TradeView(
        types.SimpleNamespace(id=USER, mention="<@1>", display_name="Ann"),
        types.SimpleNamespace(id=OTHER, mention="<@2>", display_name="Bob"),
        [cmd.TradeLine(card("a", "normal"), 0, 1)],
        [cmd.TradeLine(card("b", "normal"), 0, 1)])
    reply = Reply()
    await view.accept.callback(reply)
    assert view.state == "locked"
    assert "Card locked" in reply.edits[-1]["embed"].description
    assert all(child.disabled for child in view.children)
