"""The /progress card: the shared player column on the left, one character's
progress on the right, and every profession in a band along the bottom.

Everything here is blocking Pillow work; call `render_progress_card` through
asyncio.to_thread.
"""

import math
import string
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from Helpers.card_list_render import readable
from Helpers.player_canvas import PlayerCanvas

GAME = "images/profile/game.ttf"
CHECKMARK = "images/progress/checkmark.png"   # the guild's :checkmark: emoji

ACCENT, WHITE = "#fad51e", "#ffffff"
# The checkmark's own green, averaged over its pixels, so bars and finished
# values match the ticks beside them.
DONE = "#3fac3d"
DIM = readable("#8ea3cc")
TRACK = (255, 255, 255, 34)
TILE = (0, 0, 0, 60)

# Ceilings, read 2026-12-20 off a 100% character (contentCompletion 1315, tied
# at the top of the playerContent leaderboard). Raise them when Wynncraft adds
# content.
MAX = dict(content=1315, combat=121, prof=132, quests=305, discoveries=674,
           caves=201, world_events=70, time_trials=19)
RAIDS = [("Nest of the Grootslangs", "NOTG"), ("Orphion's Nexus of Light", "NOL"),
         ("The Canyon Colossus", "TCC"), ("The Nameless Anomaly", "TNA"),
         ("The Wartorn Palace", "WTP")]
# One column order for both rows, so each corrupted pill sits under its normal
# dungeon. Timelost Sanctum takes the column of Lost Sanctuary, which it
# replaced; only the corrupted Lost Sanctuary is still played.
DUNGEONS = ["Decrepit Sewers", "Infested Pit", "Timelost Sanctum", "Underworld Crypt",
            "Sand-Swept Tomb", "Ice Barrows", "Undergrowth Ruins", "Galleon's Graveyard",
            "Fallen Factory", "Eldritch Outlook"]
CORRUPTED = ["Decrepit Sewers", "Infested Pit", "Lost Sanctuary", "Underworld Crypt",
             "Sand-Swept Tomb", "Ice Barrows", "Undergrowth Ruins", "Galleon's Graveyard"]
DUNGEON_SHORT = {"Decrepit Sewers": "DS", "Infested Pit": "IP", "Underworld Crypt": "UC",
                 "Timelost Sanctum": "TS", "Sand-Swept Tomb": "SST", "Ice Barrows": "IB",
                 "Undergrowth Ruins": "UR", "Galleon's Graveyard": "GG",
                 "Fallen Factory": "FF", "Eldritch Outlook": "EO", "Lost Sanctuary": "LS"}
PROFS = ["mining", "woodcutting", "farming", "fishing", "alchemism", "armouring",
         "cooking", "jeweling", "scribing", "tailoring", "weaponsmithing", "woodworking"]
PROF_NAMES = {k: ("Weaponsmith" if k == "weaponsmithing" else k.title()) for k in PROFS}
CLASSES = ["Archer", "Assassin", "Mage", "Shaman", "Warrior"]
RESKIN = {"KNIGHT": "Knight", "DARKWIZARD": "Dark Wizard", "NINJA": "Ninja",
          "SKYSEER": "Skyseer", "HUNTER": "Hunter"}

CARD_W, CARD_H = 1300, 915
# The same gutter outline -> portrait frame -> right column -> outline.
INNER, FRAME_W, FRAME_X = 25, 439, 41
X0 = 520
GUTTER = (X0 - INNER - FRAME_W) // 2          # 28
COLUMN_DX = INNER + GUTTER - FRAME_X          # moves the shared column right by 12
X1 = CARD_W - INNER - GUTTER                  # 1247
W = X1 - X0
BASELINE = 84    # the player name's baseline in the shared column
PANEL_Y = 100    # top of the portrait frame
NO_GUILD_BOTTOM = 645                          # bottom of the portrait frame

# Header sizes are fixed for the longest case, so no card shrinks or wraps:
# a 20-character nickname (Wynncraft's cap), the longest class name and the
# highest level on one line.
NICK_MAX = 20
SUB_PX, LV_PX, HEADER_GAP = 24, 34, 16


class _Canvas(PlayerCanvas):
    CARD_H = CARD_H
    COLUMN_DX = COLUMN_DX
    NAME_DROP = 0


_canvas = _Canvas()


def _font(size: int):
    return _canvas._font(GAME, size)


# The level's tile: wide enough for the highest level, the same on every card.
LV_PAD, LV_PILL_TOP, LV_PILL_GAP = 16, 34, 10
LV_PILL_W = round(_font(LV_PX).getlength(f"Lv {MAX['combat']}")) + 2 * LV_PAD


def _title_px() -> int:
    probe = _font(100)
    widest = max(probe.getlength(c) for c in string.ascii_letters + string.digits + "_") / 100
    sub_w = max(_font(SUB_PX).getlength(n) for n in list(RESKIN.values()) + CLASSES)
    return int((W - LV_PILL_W - sub_w - 2 * HEADER_GAP) / (NICK_MAX * widest))


TITLE_PX = _title_px()


# ---------------------------------------------------------------------------
# Character data
# ---------------------------------------------------------------------------

def class_name(ch: Dict) -> str:
    """The class as players say it: the reskin's name when there is one."""
    reskin = ch.get("reskin")
    if reskin:
        return RESKIN.get(reskin, reskin.replace("_", " ").title())
    return (ch.get("type") or "Unknown").title()


PRIVATE = "Private"


def hidden(ch: Dict, key: str) -> bool:
    """A field the player has made private: the API sends it as null."""
    return ch.get(key) is None


def completion(ch: Dict) -> int:
    return ch.get("contentCompletion") or 0


def percent(n: int, total: int) -> int:
    return min(100, math.floor(100 * n / total)) if total else 0


def sorted_characters(characters: Dict[str, Dict]) -> List[Tuple[str, Dict]]:
    """Characters by content completion, most complete first; level breaks
    ties, so private characters still come in a sensible order."""
    return sorted(characters.items(), key=lambda kv: (completion(kv[1]), kv[1].get("level") or 0),
                  reverse=True)


def character_label(ch: Dict) -> str:
    """One line for the character picker, e.g. 'UFO (Mage) · Lv 106 · 41%'."""
    name = class_name(ch)
    if ch.get("nickname"):
        name = f"{ch['nickname']} ({name})"
    done = PRIVATE if hidden(ch, "contentCompletion") else f"{percent(completion(ch), MAX['content'])}%"
    return f"{name} · Lv {ch.get('level') or 1} · {done}"


def time_trials(tt: Dict) -> int:
    """Distinct time trials finished; the API's `total` may count runs."""
    return len(tt.get("list") or {})


def is_complete(ch: Dict) -> bool:
    return completion(ch) >= MAX["content"]


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _rect(card, box, fill, radius=10):
    layer = Image.new("RGBA", card.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=fill)
    card.alpha_composite(layer)


def _bar(card, x, y, w, h, n, total):
    fill = DONE if total and n >= total else ACCENT
    _rect(card, (x, y, x + w - 1, y + h - 1), TRACK, h // 2)
    filled = round(w * min(n, total) / total) if total else 0
    if filled:
        _rect(card, (x, y, x + max(filled, h) - 1, y + h - 1), fill, h // 2)


_TICKS: Dict[int, Image.Image] = {}


def _tick(height: int) -> Image.Image:
    """The checkmark at a pill's size, scaled with hard edges to stay pixel art."""
    if height not in _TICKS:
        src = Image.open(CHECKMARK).convert("RGBA")
        src = src.crop(src.getbbox())
        _TICKS[height] = src.resize((round(src.width * height / src.height), height),
                                    Image.Resampling.NEAREST)
    return _TICKS[height]


def _pill(card, draw, x, y, w, h, short, ok, size, tick_h, space):
    """A raid or dungeon: ticked with white text when done, dim when not."""
    _rect(card, (x, y, x + w - 1, y + h - 1), TILE)
    f = _font(size)
    if not ok:
        draw.text((x + w // 2, y + h // 2), short, font=f, fill=DIM, anchor="mm")
        return
    icon = _tick(tick_h)
    left = x + (w - (draw.textlength(short, font=f) + icon.width + space)) // 2
    card.paste(icon, (int(left), int(y + h // 2 - icon.height // 2)), icon)
    draw.text((left + icon.width + space, y + h // 2), short, font=f, fill=WHITE, anchor="lm")


def _header(card, draw, ch):
    """One line on the player name's baseline: the nickname or class, the
    class after a nickname, and the level."""
    title = ch.get("nickname") or class_name(ch)
    tf = _font(TITLE_PX)
    draw.text((X0, BASELINE), title, font=tf, fill=WHITE, anchor="ls")
    if ch.get("nickname"):
        draw.text((X0 + draw.textlength(title, font=tf) + HEADER_GAP, BASELINE), class_name(ch),
                  font=_font(SUB_PX), fill=DIM, anchor="ls")
    _level_pill(card, draw, ch.get("level") or 1)


def _level_pill(card, draw, level):
    """The level in a tile of fixed width, ending above the completion panel.
    Below the cap a bar under it shows the way to 121; at the cap the green
    level says it alone."""
    x0, y0, y1 = X1 - LV_PILL_W, LV_PILL_TOP, PANEL_Y - LV_PILL_GAP
    _rect(card, (x0, y0, X1, y1), TILE)
    done = level >= MAX["combat"]
    cx = (x0 + X1) // 2
    text_y = (y0 + y1) // 2 if done else y0 + 21
    draw.text((cx, text_y), f"Lv {level}", font=_font(LV_PX), fill=DONE if done else WHITE, anchor="mm")
    if not done:
        _bar(card, x0 + LV_PAD, y1 - 12, LV_PILL_W - 2 * LV_PAD, 6, level, MAX["combat"])


def _tile(card, draw, x, y, w, h, label, n, total):
    """A stat out of its maximum; `n` None means the player hid it."""
    _rect(card, (x, y, x + w - 1, y + h - 1), TILE)
    draw.text((x + 16, y + 8), label, font=_font(26), fill=ACCENT)
    if n is None:
        draw.text((x + 16, y + 36), PRIVATE, font=_font(28), fill=DIM)
        _bar(card, x + 16, y + h - 16, w - 32, 10, 0, total)
        return
    text = f"{n:,} / {total:,}"
    f = _canvas._fit_font(text, draw, GAME, 28, w - 32, min_size=22)
    draw.text((x + 16, y + 36), text, font=f, fill=DONE if n >= total else WHITE)
    _bar(card, x + 16, y + h - 16, w - 32, 10, n, total)


def _heading(draw, x, y, label, n, total):
    """A section label and its count; `n` None means the player hid it."""
    f = _font(26)
    draw.text((x, y), label, font=f, fill=ACCENT)
    draw.text((x + draw.textlength(label, font=f) + 12, y),
              PRIVATE if n is None else f"{n}/{total}", font=f, fill=DIM if n is None else WHITE)


def _right_column(card, draw, ch, target):
    """Completion, six stat tiles, then raids and dungeons, spaced so the
    last row ends level with the bottom of the left column (`target`)."""
    cc = completion(ch)
    panel_h = 80
    _rect(card, (X0, PANEL_Y, X1, PANEL_Y + panel_h), TILE)
    draw.text((X0 + 18, PANEL_Y + 10), "Content completion", font=_font(30), fill=ACCENT)
    if hidden(ch, "contentCompletion"):
        draw.text((X1 - 18, PANEL_Y + 8), PRIVATE, font=_font(38), fill=DIM, anchor="ra")
    else:
        draw.text((X1 - 18, PANEL_Y + 8), f"{percent(cc, MAX['content'])}%", font=_font(38),
                  fill=DONE if cc >= MAX["content"] else WHITE, anchor="ra")
        draw.text((X1 - 150, PANEL_Y + 14), f"{cc:,} / {MAX['content']:,}", font=_font(26),
                  fill=DIM, anchor="ra")
    _bar(card, X0 + 18, PANEL_Y + 50, W - 36, 16, cc, MAX["content"])

    def stat(key, count=lambda v: v):
        return None if hidden(ch, key) else count(ch[key])

    # Time trials count toward completion; the level is already in the header.
    tiles = [("Quests", stat("quests", len), MAX["quests"]),
             ("Professions", stat("professions", lambda p: sum(
                 (p.get(k) or {}).get("level", 1) for k in PROFS)), MAX["prof"] * len(PROFS)),
             ("Discoveries", stat("discoveries"), MAX["discoveries"]),
             ("Caves", stat("caves"), MAX["caves"]),
             ("World events", stat("worldEvents"), MAX["world_events"]),
             ("Time trials", stat("timeTrials", time_trials), MAX["time_trials"])]
    gap, th = 14, 90
    tiles_y = PANEL_Y + panel_h + 16
    tw = (W - 2 * gap) // 3
    for i, (label, n, total) in enumerate(tiles):
        _tile(card, draw, X0 + (i % 3) * (tw + gap), tiles_y + (i // 3) * (th + gap),
              tw, th, label, n, total)

    head, raid_h, pill_h, row_gap = 38, 48, 38, 14
    fixed = (head + raid_h) + (head + pill_h) + row_gap + (head + pill_h)
    tiles_end = tiles_y + 2 * th + gap
    # Two equal gaps (tiles to raids, raids to dungeons) take up the slack.
    section = max(18, (target - tiles_end - fixed) // 2)

    y = tiles_end + section
    done_raids = set((ch.get("raids") or {}).get("list") or {})
    _heading(draw, X0, y, "Raids", None if hidden(ch, "raids") else
             sum(name in done_raids for name, _ in RAIDS), len(RAIDS))
    cw = (W - 4 * 12) // 5
    for i, (name, short) in enumerate(RAIDS):
        _pill(card, draw, X0 + i * (cw + 12), y + head, cw, raid_h, short, name in done_raids,
              size=28, tick_h=28, space=8)

    y += head + raid_h + section
    done_d = set((ch.get("dungeons") or {}).get("list") or {})
    rows = [("Dungeons", [(DUNGEON_SHORT[d], d in done_d) for d in DUNGEONS]),
            ("Corrupted", [(DUNGEON_SHORT[d], f"Corrupted {d}" in done_d) for d in CORRUPTED])]
    pgap = 8
    pw = (W - 9 * pgap) // 10
    for label, items in rows:
        _heading(draw, X0, y, label, None if hidden(ch, "dungeons") else
                 sum(ok for _, ok in items), len(items))
        for i, (short, ok) in enumerate(items):
            _pill(card, draw, X0 + i * (pw + pgap), y + head, pw, pill_h, short, ok,
                  size=20, tick_h=18, space=4)
        y += head + pill_h + row_gap
    return y - row_gap


def _professions(card, draw, ch, top):
    """Every profession along the bottom, six to a row."""
    bx0, bx1 = INNER + GUTTER, X1
    draw.line((bx0, top, bx1, top), fill=(255, 255, 255, 40), width=2)
    y = top + 16
    draw.text((bx0, y), "Professions", font=_font(26), fill=ACCENT)
    private = hidden(ch, "professions")
    if private:
        draw.text((bx0 + _font(26).getlength("Professions") + 12, y), PRIVATE, font=_font(26), fill=DIM)
    gap, ch_h = 12, 46
    cw = (bx1 - bx0 - 5 * gap) // 6
    longest = max(PROF_NAMES.values(), key=lambda t: _font(22).getlength(t))
    name_font = _canvas._fit_font(longest, draw, GAME, 22, cw - 20 - 46, min_size=16)
    profs = ch.get("professions") or {}
    for i, k in enumerate(PROFS):
        x = bx0 + (i % 6) * (cw + gap)
        yy = y + 38 + (i // 6) * (ch_h + 8)
        lv = (profs.get(k) or {}).get("level", 1)
        _rect(card, (x, yy, x + cw - 1, yy + ch_h - 1), TILE, 8)
        draw.text((x + 10, yy + 5), PROF_NAMES[k], font=name_font, fill=WHITE if lv > 1 else DIM)
        if not private:
            draw.text((x + cw - 10, yy + 5), str(lv), font=_font(22),
                      fill=DONE if lv >= MAX["prof"] else (ACCENT if lv > 1 else DIM), anchor="ra")
        _bar(card, x + 10, yy + ch_h - 12, cw - 20, 6, 0 if private else lv, MAX["prof"])


def _player_column(player, height: int):
    """The shared player column on a card `height` tall. Returns the card,
    its draw handle and the bottom of the column. Blocking (avatar fetch)."""
    canvas = _Canvas()
    canvas.CARD_H = height
    pdata = player.player_data
    card = canvas._build_base_canvas(player.tag_color, player.gradient[0],
                                     player.gradient[1]).convert("RGBA")
    draw = ImageDraw.Draw(card)
    canvas._draw_background(card, player.tag_color, player.background)
    canvas._draw_player_header(card, draw, pdata, player.tag_color)
    canvas._draw_rank_badge(card, player, player.tag_color)
    bottom = canvas._draw_guild_elements(card, pdata, player) or NO_GUILD_BOTTOM
    return card, draw, bottom


def render_progress_card(player, ch: Dict) -> Image.Image:
    """Draw one character's progress. `player` is a PlayerStats; its
    player_data holds the profile the shared column draws from. Blocking."""
    card, draw, left_bottom = _player_column(player, CARD_H)
    _header(card, draw, ch)
    right_bottom = _right_column(card, draw, ch, left_bottom)
    _professions(card, draw, ch, max(712, right_bottom + 24))
    return card


OVERVIEW_H = 720
CHAR_COLS, CHAR_GAP, CHAR_TILE_H = 3, 12, 92
INFO_PX = 18   # "Dark Wizard" and "Lv 121" share a tile's middle row


def _character_tile(card, draw, x, y, w, h, ch):
    """One character in three rows: the nickname or class; the class (under
    a nickname) and level; content completion as a bar and a percentage."""
    _rect(card, (x, y, x + w - 1, y + h - 1), TILE)
    cc = completion(ch)
    done = cc >= MAX["content"]
    name = ch.get("nickname") or class_name(ch)
    draw.text((x + 14, y + 8), name, fill=WHITE,
              font=_canvas._fit_font(name, draw, GAME, 24, w - 28, min_size=16))
    if ch.get("nickname"):
        draw.text((x + 14, y + 39), class_name(ch), font=_font(INFO_PX), fill=DIM)
    draw.text((x + w - 14, y + 39), f"Lv {ch.get('level') or 1}", font=_font(INFO_PX),
              fill=WHITE, anchor="ra")
    private = hidden(ch, "contentCompletion")
    pct_w = _font(20).getlength(PRIVATE if private else "100%")
    bar_y = y + h - 20
    _bar(card, x + 14, bar_y, w - 28 - pct_w - 10, 8, cc, MAX["content"])
    draw.text((x + w - 14, bar_y + 4), PRIVATE if private else f"{percent(cc, MAX['content'])}%",
              font=_font(20), fill=DIM if private else (DONE if done else WHITE), anchor="rm")


def render_overview_card(player) -> Image.Image:
    """Every character on one card, most complete first, three to a row.
    Tiles keep their size; a long list makes the card taller. Blocking."""
    chars = [ch for _, ch in sorted_characters(player.characters)]
    rows = max(1, math.ceil(len(chars) / CHAR_COLS))
    th = CHAR_TILE_H
    list_bottom = PANEL_Y + rows * th + (rows - 1) * CHAR_GAP
    card, draw, _ = _player_column(player, max(OVERVIEW_H, list_bottom + INNER + GUTTER))

    draw.text((X0, BASELINE), "Characters", font=_font(TITLE_PX), fill=WHITE, anchor="ls")
    draw.text((X1, BASELINE), str(len(chars)), font=_font(LV_PX), fill=WHITE, anchor="rs")
    tw = (W - (CHAR_COLS - 1) * CHAR_GAP) // CHAR_COLS
    for i, ch in enumerate(chars):
        x = X0 + (i % CHAR_COLS) * (tw + CHAR_GAP)
        y = PANEL_Y + (i // CHAR_COLS) * (th + CHAR_GAP)
        _character_tile(card, draw, x, y, tw, th, ch)
    return card
