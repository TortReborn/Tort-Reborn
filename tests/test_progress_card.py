"""The /progress card: character picking, the picker's choices, and a render
whose right column ends level with the player column."""

import asyncio
import types

from PIL import Image, ImageDraw

from Commands import progress as cmd
from Helpers import player_canvas, progress_card as pc


def _char(**kw):
    base = {"type": "ARCHER", "reskin": None, "nickname": None, "level": 106,
            "contentCompletion": 400, "quests": [], "discoveries": 0, "caves": 0,
            "worldEvents": 0, "professions": {}, "raids": {"list": {}},
            "dungeons": {"list": {}}}
    base.update(kw)
    return base


CHARS = {
    "a": _char(contentCompletion=200),
    "b": _char(type="MAGE", reskin="DARKWIZARD", nickname="UFO", contentCompletion=900, level=121),
    "c": _char(type="WARRIOR", contentCompletion=600),
}


def test_default_is_the_most_complete_character():
    assert pc.pick_character(CHARS, None)[0] == "b"


def test_pick_by_id_nickname_or_class():
    assert pc.pick_character(CHARS, "c")[0] == "c"
    assert pc.pick_character(CHARS, "ufo")[0] == "b"
    assert pc.pick_character(CHARS, "Dark Wizard")[0] == "b"
    assert pc.pick_character(CHARS, "warrior")[0] == "c"
    assert pc.pick_character(CHARS, "shaman") is None
    assert pc.pick_character({}, None) is None


def test_reskins_show_only_their_own_name():
    assert pc.class_name(CHARS["b"]) == "Dark Wizard"
    assert pc.class_name(CHARS["a"]) == "Archer"
    assert pc.character_label(CHARS["b"]) == "UFO (Dark Wizard) · Lv 121 · 69%"


def test_longest_header_fits_one_line():
    draw = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    title = draw.textlength("8" * pc.NICK_MAX, font=pc._font(pc.TITLE_PX))
    sub = draw.textlength("Dark Wizard", font=pc._font(pc.SUB_PX))
    lv = draw.textlength("Lv 121", font=pc._font(pc.LV_PX))
    assert title + pc.HEADER_GAP + sub + pc.HEADER_GAP + lv <= pc.W


def test_dungeon_rows_share_columns():
    # Every corrupted dungeon sits under its normal one, Lost Sanctuary under
    # Timelost Sanctum, which replaced it.
    for i, d in enumerate(pc.CORRUPTED):
        assert pc.DUNGEONS[i] == ("Timelost Sanctum" if d == "Lost Sanctuary" else d)


def test_right_column_ends_at_the_guild_badges():
    card = Image.new("RGBA", (pc.CARD_W, pc.CARD_H))
    draw = ImageDraw.Draw(card)
    # TAq member: the rank badge ends at 695 and the Corrupted row with it.
    assert abs(pc._right_column(card, draw, CHARS["b"], 695) - 695) <= 1
    # Guildless: the frame ends at 645, too high to meet; the gaps stop at
    # their 18px floor and the professions band still clears the column.
    bottom = pc._right_column(card, draw, CHARS["b"], 645)
    assert 645 < bottom < 712 - 24


def test_render_without_guild(monkeypatch):
    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(player_canvas, "timed_get", offline)
    monkeypatch.setattr(player_canvas, "get_background",
                        lambda i: Image.new("RGBA", (418, 525), (40, 60, 120, 255)))
    player = types.SimpleNamespace(
        player_data={"username": "Someone", "uuid": "", "guild": None},
        tag_color="#ffd700", tag_display="CHAMPION", gradient=["#293786", "#1d275e"], background=1)
    card = pc.render_progress_card(player, CHARS["b"])
    assert card.size == (pc.CARD_W, pc.CARD_H)


def test_choices_follow_the_typed_name(monkeypatch):
    monkeypatch.setattr(cmd, "_fetch_characters", lambda name: CHARS if name == "Someone" else {})
    ctx = types.SimpleNamespace(options={"name": "Someone"}, value="")
    choices = asyncio.run(cmd.character_choices(ctx))
    assert [c.value for c in choices] == ["b", "c", "a"]

    ctx.value = "warrior"
    assert [c.value for c in asyncio.run(cmd.character_choices(ctx))] == ["c"]

    ctx = types.SimpleNamespace(options={}, value="")
    assert asyncio.run(cmd.character_choices(ctx)) == []
