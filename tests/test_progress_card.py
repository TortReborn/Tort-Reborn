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
            "dungeons": {"list": {}}, "timeTrials": {"total": 0, "list": {}}}
    base.update(kw)
    return base


CHARS = {
    "a": _char(contentCompletion=200),
    "b": _char(type="MAGE", reskin="DARKWIZARD", nickname="UFO", contentCompletion=900, level=121),
    "c": _char(type="WARRIOR", contentCompletion=600),
}


def test_characters_sort_most_complete_first():
    assert [cid for cid, _ in pc.sorted_characters(CHARS)] == ["b", "c", "a"]


def test_time_trials_count_distinct_trials():
    tt = {"total": 40, "list": {"Citadel Sweep": {"medals": 1}, "Hyloch Hustle": {"medals": 3}}}
    assert pc.time_trials(tt) == 2
    assert pc.time_trials({"total": 0, "list": None}) == 0


def test_reskins_show_only_their_own_name():
    assert pc.class_name(CHARS["b"]) == "Dark Wizard"
    assert pc.class_name(CHARS["a"]) == "Archer"
    assert pc.character_label(CHARS["b"]) == "UFO (Dark Wizard) · Lv 121 · 68%"


def test_longest_header_fits_one_line():
    draw = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    title = draw.textlength("8" * pc.NICK_MAX, font=pc._font(pc.TITLE_PX))
    sub = draw.textlength("Dark Wizard", font=pc._font(pc.SUB_PX))
    lv = pc.LV_PILL_W   # the level sits in a fixed-width tile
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
    _offline(monkeypatch)
    card = pc.render_progress_card(_player(CHARS), CHARS["b"])
    assert card.size == (pc.CARD_W, pc.CARD_H)


def _offline(monkeypatch):
    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(player_canvas, "timed_get", offline)
    monkeypatch.setattr(player_canvas, "get_background",
                        lambda i: Image.new("RGBA", (418, 525), (40, 60, 120, 255)))


def _player(chars):
    return types.SimpleNamespace(
        player_data={"username": "Someone", "uuid": "", "guild": None}, characters=chars,
        tag_color="#ffd700", tag_display="CHAMPION", gradient=["#293786", "#1d275e"], background=1)


def test_overview_grows_for_long_lists(monkeypatch):
    _offline(monkeypatch)
    assert pc.render_overview_card(_player(CHARS)).size == (pc.CARD_W, pc.OVERVIEW_H)
    many = {str(i): _char(contentCompletion=i) for i in range(18)}
    assert pc.render_overview_card(_player(many)).height > pc.OVERVIEW_H


def test_class_and_level_share_a_tile_row():
    tw = (pc.W - (pc.CHAR_COLS - 1) * pc.CHAR_GAP) // pc.CHAR_COLS
    f = pc._font(pc.INFO_PX)
    longest = max(f.getlength(n) for n in list(pc.RESKIN.values()) + pc.CLASSES)
    assert 14 + longest + 8 + f.getlength("Lv 121") + 14 <= tw


PRIVATE_CHAR = {"type": "MAGE", "reskin": None, "nickname": None, "level": 120,
                "contentCompletion": None, "quests": None, "discoveries": None, "caves": None,
                "worldEvents": None, "professions": None, "dungeons": None,
                "raids": {"list": {"The Canyon Colossus": 3}}}


def test_private_fields_read_private_not_zero():
    assert pc.hidden(PRIVATE_CHAR, "quests") and not pc.hidden(PRIVATE_CHAR, "raids")
    assert pc.character_label(PRIVATE_CHAR) == "Mage · Lv 120 · Private"
    # Level breaks ties, so a private 120 sorts above a private 1.
    low = dict(PRIVATE_CHAR, level=1)
    assert [c for c, _ in pc.sorted_characters({"low": low, "high": PRIVATE_CHAR})] == ["high", "low"]


def test_private_character_renders(monkeypatch):
    _offline(monkeypatch)
    chars = {"p": PRIVATE_CHAR}
    assert pc.render_progress_card(_player(chars), PRIVATE_CHAR).size == (pc.CARD_W, pc.CARD_H)
    assert pc.render_overview_card(_player(chars)).size == (pc.CARD_W, pc.OVERVIEW_H)


def test_menu_lists_overview_then_characters():
    select = cmd.CharacterSelect(_player(CHARS), "c")
    assert [o.value for o in select.options] == [cmd.OVERVIEW, "b", "c", "a"]
    assert [o.default for o in select.options] == [False, False, True, False]
    many = {str(i): _char(contentCompletion=i) for i in range(30)}
    assert len(cmd.CharacterSelect(_player(many)).options) == cmd.MAX_OPTIONS


def test_only_the_author_can_switch():
    async def run():
        view = cmd.ProgressView(_player(CHARS), author_id=1)
        sent = []
        async def send_message(*a, **k):
            sent.append(k)
        other = types.SimpleNamespace(user=types.SimpleNamespace(id=2),
                                      response=types.SimpleNamespace(send_message=send_message))
        assert await view.interaction_check(other) is False
        assert sent and sent[0]["ephemeral"] is True
        me = types.SimpleNamespace(user=types.SimpleNamespace(id=1))
        assert await view.interaction_check(me) is True
    asyncio.run(run())
