"""The card game's read-only screens, drawn in the /tank list style.

Tables (leaderboard, owners, pool, sets, wishes) and the profile's tile grid
share the list's panel, header and row stripes, so every screen reads as one
family. Blocking; call through asyncio.to_thread.
"""

import time
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageDraw

from Helpers import card_list_render as base
from Helpers import card_render
from Helpers import card_theme
from Helpers.player_canvas import PlayerCanvas

WIDTH = base.WIDTH
ROW_H = base.ROW_H
ROWS_PER_PAGE = base.ROWS_PER_PAGE
LEFT, RIGHT = 38, WIDTH - 38
ACCENT, WHITE = base.ACCENT, base.WHITE
# Secondary text, lightened until it passes AA on the brightest text surface.
DIM = base.readable("#8ea3cc")
DONE = "#55ff55"
TRACK = (255, 255, 255, 30)

NAME_SIZE = base.NAME_SIZE
STAR_SCALE = base.STAR_SCALE


@dataclass(frozen=True)
class Col:
    """One table column. `kind` decides how a cell's value is drawn:

    text   str, (str, colour), or [(str, colour), ...] runs (left anchors)
    badge  a display tier, drawn as the rarity badge
    bar    (owned, total), drawn as a progress bar `width` wide
    check  truthy draws a tick
    stars  (star, max_stars), drawn as the list's star icons
    """
    header: str
    x: int
    anchor: str = "la"
    kind: str = "text"
    width: int = 0


def page_count(rows: list, per_page: int = ROWS_PER_PAGE) -> int:
    return max(1, (len(rows) + per_page - 1) // per_page)


def tier_color(tier: str) -> str:
    """A tier's colour for text, lightened where needed to pass AA."""
    return base.tier_text_color(tier)


# Leaderboard places one to three. Lightened where needed, like every text
# colour; the rank number beside them still says the place in words.
MEDALS = {1: base.readable("#ffd700"), 2: base.readable("#c0c0c0"),
          3: base.readable("#cd7f32")}

# Anyone outside the guild (unlinked, no rank, or an ally rank) takes the
# colour of the "Tortoise - Community" Discord role, the community's own.
TORTOISE_GREEN = "#1f8b4c"

_RANK_COLORS: dict[str | None, str] = {}


def rank_text_color(rank: str | None) -> str:
    """A TAq rank's colour for a name, lightened to pass AA. Non-members get
    the Tortoise role's green, lightened the same way."""
    if rank not in _RANK_COLORS:
        from Helpers.variables import discord_ranks
        color = discord_ranks.get(rank, {}).get("color") if rank else None
        _RANK_COLORS[rank] = base.readable(color or TORTOISE_GREEN)
    return _RANK_COLORS[rank]


def _font(size: int, label: bool = False):
    return PlayerCanvas._font(base.FONT_LABEL if label else base.FONT_NAME,
                              size)


def _text(draw, x, y, value, col: Col):
    """value is text, (text, colour), or a list of (text, colour) runs read
    left to right, which shrink together to fit the column."""
    if isinstance(value, list):
        whole = "".join(t for t, _ in value)
        font = (PlayerCanvas._fit_font(whole, draw, base.FONT_NAME, NAME_SIZE,
                                       col.width, min_size=14)
                if col.width else _font(NAME_SIZE))
        for text, color in value:
            draw.text((x, y + base.TEXT_DY), text, font=font, fill=color,
                      anchor=col.anchor)
            x += draw.textlength(text, font=font)
        return
    text, color = value if isinstance(value, tuple) else (value, WHITE)
    text = str(text)
    font = (PlayerCanvas._fit_font(text, draw, base.FONT_NAME, NAME_SIZE,
                                   col.width, min_size=14)
            if col.width else _font(NAME_SIZE))
    draw.text((x, y + base.TEXT_DY), text, font=font, fill=color,
              anchor=col.anchor)


BAR_GAP = 3          # between a progress bar's segments
BAR_MIN_SEGMENT = 6  # narrower than this and the bar is drawn whole


def _bar(sheet, x, y, owned: int, total: int, width: int):
    """One segment per card, filled up to what is owned, so 5/7 reads as
    five of seven at a glance. A set too big to divide legibly gets a
    continuous bar."""
    h = 14
    top = y + (ROW_H - 2 - h) // 2 - 2
    layer = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    fill = DONE if total and owned >= total else ACCENT
    segment = (width - BAR_GAP * (total - 1)) / total if total else 0
    if total and segment >= BAR_MIN_SEGMENT:
        for i in range(total):
            x0 = round(i * (segment + BAR_GAP))
            x1 = round(x0 + segment) - 1
            draw.rounded_rectangle([x0, 0, x1, h - 1], 3,
                                   fill=fill if i < owned else TRACK)
    else:
        draw.rounded_rectangle([0, 0, width - 1, h - 1], 5, fill=TRACK)
        filled = round(width * owned / total) if total else 0
        if filled:
            draw.rounded_rectangle([0, 0, max(filled, 10) - 1, h - 1], 5,
                                   fill=fill)
    sheet.paste(layer, (x, top), layer)


# The TAq server's :checkmark: emoji (128px). Its pixels are not on a clean
# grid, so it is trimmed and smoothly scaled to fit inside a row.
CHECK_PATH = "images/emoji/checkmark.png"
CHECK_H = 30
_CHECK: list = []


def check_icon() -> Image.Image:
    if not _CHECK:
        icon = Image.open(CHECK_PATH).convert("RGBA")
        icon = icon.crop(icon.getbbox())
        width = round(icon.width * CHECK_H / icon.height)
        _CHECK.append(icon.resize((width, CHECK_H), Image.LANCZOS))
    return _CHECK[0]


def _check(sheet, x, y):
    icon = check_icon()
    mid = y + (ROW_H - 2) // 2 - 2
    sheet.alpha_composite(icon, (x - icon.width // 2, mid - icon.height // 2))


def _stars(sheet, draw, x, y, star: int, max_stars: int):
    """The list's star slots. A plain card shows them all unlit, so the
    column always reads as a scale rather than a blank."""
    if not max_stars:
        return
    level = card_render._tier_level(star, max_stars) if star > 0 else 0
    icons = ([card_render._tier_star(0, STAR_SCALE)] * (base.STAR_SLOTS - level)
             + [card_render._tier_star(level, STAR_SCALE)] * level)
    span = sum(i.width for i in icons) + base.STAR_GAP * (len(icons) - 1)
    cx = x - span // 2
    for icon in icons:
        sheet.paste(icon, (cx, y + base._star_dy(draw)), icon)
        cx += icon.width + base.STAR_GAP


def _draw_cells(sheet, draw, cols: list[Col], cells: list, y: int):
    for col, value in zip(cols, cells):
        if value is None or value == "" or (col.kind == "check" and not value):
            continue
        if col.kind == "badge":
            badge = base._badge(value)
            if badge:
                sheet.paste(badge, (col.x, y + (ROW_H - 2 - badge.height) // 2 - 2),
                            badge)
        elif col.kind == "bar":
            _bar(sheet, col.x, y, *value, col.width)
        elif col.kind == "check":
            _check(sheet, col.x, y)
        elif col.kind == "stars":
            _stars(sheet, draw, col.x, y, *value)
        else:
            _text(draw, col.x, y, value, col)


NOTE_SIZE = 22


def _footer(draw, height: int, top: int, left: str | None, right: str | None,
            sentence: bool = False):
    """top is where the content above the footer ends. sentence draws the left
    text in white in the game face, for a line read as a sentence rather than
    a label."""
    if left:
        font = _font(NOTE_SIZE) if sentence else None
        base.footer_text(draw, left, LEFT, top, height,
                         WHITE if sentence else DIM, font=font)


def upgrade_note(tier_name: str, pearls: int, cost: int) -> list:
    """'Upgrade to <tier>: x/y Pearls gathered', the tier name in yellow.
    Pearls past the cost are not counted, so a ready tank reads y/y, and
    then the count turns yellow too: the upgrade can be bought."""
    ready = pearls >= cost
    return [("Upgrade to ", WHITE), (tier_name, ACCENT), (": ", WHITE),
            (f"{min(pearls, cost):,}/{cost:,}", ACCENT if ready else WHITE),
            (" Pearls gathered", WHITE)]
    if right:
        base.footer_text(draw, right, RIGHT, top, height, ACCENT, right=True)


def render_table(title: str, stats: list[tuple[str, str]], cols: list[Col],
                 rows: list[list], index: int = 0, note: str | None = None,
                 per_page: int = ROWS_PER_PAGE,
                 name_title: bool = False) -> Image.Image:
    chunk = rows[index * per_page:(index + 1) * per_page]
    total = page_count(rows, per_page)
    shown = per_page if total > 1 else max(1, len(chunk))
    bare = total == 1 and not note
    height = base.HEAD_H + shown * ROW_H + (base.BARE_FOOT_H if bare
                                             else base.FOOT_H)
    sheet, draw = base._panel(height)
    base._draw_head(sheet, draw, title, stats, columns=[],
                    name_title=name_title)

    label = _font(20, label=True)
    for col in cols:
        anchor = col.anchor if col.kind == "text" else (
            "ma" if col.kind in ("check", "stars") else "la")
        draw.text((col.x, 100), col.header, font=label, fill=ACCENT,
                  anchor=anchor)

    for i, cells in enumerate(chunk):
        y = base.HEAD_H + i * ROW_H
        if i % 2 == 0:
            base._row_stripe(sheet, y)
        _draw_cells(sheet, draw, cols, cells, y)

    page = f"Page {index + 1} of {total}" if total > 1 else None
    _footer(draw, height, base.HEAD_H + shown * ROW_H, note, page,
            sentence=True)
    return sheet


# ── profile ───────────────────────────────────────────────────────────────────

TILE_COLS = 3
TILE_H = 84
TILE_GAP = 16
TILE_W = (RIGHT - LEFT - TILE_GAP * (TILE_COLS - 1)) // TILE_COLS
TILE_FILL = (0, 0, 0, 55)
LABEL_SIZE = 20      # small caps labels; the pixel face blurs below this


def _tile(sheet, draw, x, y, label: str, value: str, fill=TILE_FILL,
          edge=None, width: int = TILE_W):
    box = Image.new("RGBA", (width, TILE_H), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle(
        [0, 0, width - 1, TILE_H - 1], 10, fill=fill, outline=edge,
        width=card_theme.EDGE_WIDTH if edge else 0)
    sheet.paste(box, (x, y), box)
    draw.text((x + 16, y + 13), label.upper(), font=_font(LABEL_SIZE, label=True),
              fill=ACCENT)
    font = PlayerCanvas._fit_font(value, draw, base.FONT_NAME, 28,
                                  width - 32, min_size=14)
    draw.text((x + 16, y + 42), value, font=font, fill=WHITE)


# ── depth meter ───────────────────────────────────────────────────────────────
# A column beside the profile's stat tiles: a bar blending through every
# tier's colour, each depth labelled, the tank's own marked in yellow with a
# line and a pointer, so it reads by shape as well as colour.
METER_W = 126             # fits the vial and the widest label, "6,000 M"
METER_GAP = 14
METER_FONT = 17
# The scale is a sealed glass vial holding every depth's colour, with
# bubbles inside and a shine down the glass.
VIAL_X = 14               # from the meter's left edge
VIAL_W = 24               # glass included
VIAL_WALL = 2
VIAL_GLASS = (205, 240, 255, 165)
VIAL_SHINE = (255, 255, 255, 120)
VIAL_BUBBLE = (235, 255, 255, 215)
VIAL_BUBBLE_FILL = (255, 255, 255, 45)
# (across, down, radius): shares of the liquid, set by hand to zigzag.
VIAL_BUBBLES = ((.68, .06, 2), (.45, .15, 3), (.72, .27, 2), (.5, .4, 4),
                (.7, .55, 2), (.48, .68, 3), (.7, .8, 2), (.52, .92, 3))
LABEL_X = VIAL_X + VIAL_W + 12
DEPTHS = {1: "10 M", 2: "50 M", 3: "200 M", 4: "1,000 M", 5: "2,000 M",
          6: "4,000 M", 7: "6,000 M"}


def tile_width(look) -> int:
    """Tiles share what the meter leaves; the plain look has no meter."""
    right = RIGHT - (METER_W + METER_GAP if look.themed else 0)
    return (right - LEFT - TILE_GAP * (TILE_COLS - 1)) // TILE_COLS


def _blend(stops: list[tuple], t: float) -> tuple:
    t = min(max(t, 0.0), 1.0) * (len(stops) - 1)
    i = min(int(t), len(stops) - 2)
    f = t - i
    a, b = stops[i], stops[i + 1]
    return tuple(round(a[k] + (b[k] - a[k]) * f) for k in range(3))


def _draw_meter(sheet, top: int, bottom: int, look):
    left, right = RIGHT - METER_W, RIGHT
    layer = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        [left, top, right, bottom], 10, fill=look.tile, outline=look.edge,
        width=card_theme.EDGE_WIDTH)
    sheet.alpha_composite(layer)

    tiers = sorted(card_theme.THEMES)
    x0, x1 = left + VIAL_X, left + VIAL_X + VIAL_W
    y0, y1 = top + 14, bottom - 12
    radius = VIAL_W // 2 - 1
    glass = [x0, y0, x1, y1]

    # The liquid fills the glass's whole outline and the wall is drawn over
    # it, so no background shows between them at the rounded ends.
    colors = [base._rgb(card_theme.THEMES[t]["frame"]) for t in tiers]
    liquid = Image.new("RGBA", (x1 - x0 + 1, y1 - y0 + 1), (0, 0, 0, 0))
    ld = ImageDraw.Draw(liquid)
    for y in range(liquid.height):
        ld.line([(0, y), (liquid.width, y)],
                fill=_blend(colors, y / (liquid.height - 1)) + (255,))
    mask = Image.new("L", liquid.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, liquid.width - 1, liquid.height - 1], radius, fill=255)
    sheet.paste(liquid, (x0, y0), mask)

    # Bubbles in the liquid, then the shine and the wall in front of them.
    over = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    inner_x0, inner_x1 = x0 + VIAL_WALL, x1 - VIAL_WALL
    inner_y0, inner_y1 = y0 + radius, y1 - radius
    for across, down, r in VIAL_BUBBLES:
        bx = inner_x0 + across * (inner_x1 - inner_x0)
        by = inner_y0 + down * (inner_y1 - inner_y0)
        od.ellipse([bx - r, by - r, bx + r, by + r], fill=VIAL_BUBBLE_FILL,
                   outline=VIAL_BUBBLE, width=1)
    sheet.alpha_composite(over)
    over = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    shine_x = x0 + VIAL_WALL + 2
    od.line([(shine_x, y0 + radius), (shine_x, y1 - radius)], fill=VIAL_SHINE,
            width=2)
    od.rounded_rectangle(glass, radius, outline=VIAL_GLASS, width=VIAL_WALL)
    sheet.alpha_composite(over)

    draw = ImageDraw.Draw(sheet)
    first, last = y0 + radius + 4, y1 - radius - 4
    font = _font(METER_FONT)
    for i, t in enumerate(tiers):
        y = round(first + i * (last - first) / (len(tiers) - 1))
        here = t == look.tier
        draw.line([(x1 + 2, y), (x1 + 7, y)], fill=WHITE, width=2)
        draw.text((left + LABEL_X, y), DEPTHS[t], font=font,
                  fill=ACCENT if here else WHITE, anchor="lm")
        if here:
            # Crisp square ends: a 3px line across the vial and its tick, and
            # a small pointer set off to the left.
            draw.rectangle([x0 - 3, y - 1, x1 + 7, y + 1], fill=ACCENT)
            draw.polygon([(x0 - 11, y - 5), (x0 - 11, y + 5), (x0 - 6, y)],
                         fill=ACCENT)


WISH_COLS = [Col("RARITY", base.BADGE_X, kind="badge"),
             Col("CARD", base.NAME_X, width=RIGHT - base.NAME_X)]

# The profile's wishes sit in a grid of slots, open ones included, so a top
# tank's fourteen stay compact and a new tank shows what it has left. Three
# across leaves too little room beside the widest badge, so each cell stacks
# the badge above the name and the name gets the cell's full width.
WISH_GRID_COLS = 3
WISH_CELL_GAP = 12
WISH_CELL_H = 64
WISH_CELL_W = (RIGHT - LEFT - WISH_CELL_GAP * (WISH_GRID_COLS - 1)) // WISH_GRID_COLS
WISH_NAME_SIZE = 20
WISH_NAME_MIN = 16   # readability floor: a long name never shrinks below this
WISH_PAD = 12
WISH_STACK_GAP = 8   # between the rarity badge and the name
OPEN_FILL = (255, 255, 255, 8)


def _wish_cell(sheet, draw, x, y, wish: list | None, look=card_theme.PLAIN):
    box = Image.new("RGBA", (WISH_CELL_W, WISH_CELL_H), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle(
        [0, 0, WISH_CELL_W - 1, WISH_CELL_H - 1], 8,
        fill=look.tile if wish else look.open, outline=look.edge,
        width=card_theme.EDGE_WIDTH if look.edge else 0)
    sheet.paste(box, (x, y), box)
    if not wish:
        draw.text((x + WISH_PAD, y + WISH_CELL_H // 2), "Open slot",
                  font=_font(WISH_NAME_SIZE), fill=DIM, anchor="lm")
        return
    tier, (name, color) = wish
    badge = base._badge(tier)
    font = PlayerCanvas._fit_font(name, draw, base.FONT_NAME, WISH_NAME_SIZE,
                                  WISH_CELL_W - 2 * WISH_PAD,
                                  min_size=WISH_NAME_MIN)
    # Badge and name are one block, centred top to bottom, so the space above
    # the badge matches the space below the name. Centred on capital height,
    # so a name with a descender sits level with its neighbours.
    ink = draw.textbbox((0, 0), "X", font=font)
    badge_h = badge.height if badge else 0
    block = badge_h + WISH_STACK_GAP + (ink[3] - ink[1])
    top = y + round((WISH_CELL_H - block) / 2)
    if badge:
        sheet.paste(badge, (x + WISH_PAD, top), badge)
    draw.text((x + WISH_PAD, top + badge_h + WISH_STACK_GAP - ink[1]), name,
              font=font, fill=color)


def _grid_height(cells: int) -> int:
    rows = (cells + WISH_GRID_COLS - 1) // WISH_GRID_COLS
    return rows * WISH_CELL_H + (rows - 1) * WISH_CELL_GAP


def _draw_wish_grid(sheet, draw, top: int, wishes: list[list], cells: int,
                    look):
    for i in range(cells):
        r, c = divmod(i, WISH_GRID_COLS)
        _wish_cell(sheet, draw, LEFT + c * (WISH_CELL_W + WISH_CELL_GAP),
                   top + r * (WISH_CELL_H + WISH_CELL_GAP),
                   wishes[i] if i < len(wishes) else None, look)


def render_profile(title: str, subtitle: str, tiles: list[tuple[str, str]],
                   wish_title: str, wishes: list[list],
                   note: str | list | None, look=card_theme.PLAIN) -> Image.Image:
    """The profile shows only the wishes made; /wish list shows open slots.
    With no wishes the section is left out."""
    tile_rows = (len(tiles) + TILE_COLS - 1) // TILE_COLS
    tiles_top = 104   # level with the wish grid's top on /wish list
    tiles_bottom = tiles_top + tile_rows * (TILE_H + TILE_GAP) - TILE_GAP
    wish_top = tiles_bottom + 10 + TILE_GAP
    cells = len(wishes)
    body_bottom = (wish_top + 36 + _grid_height(cells)) if cells else tiles_bottom
    # With no footer line (a maxed tank), the bottom margin matches the sides:
    # LEFT from the outer edge, border included.
    height = body_bottom + (base.FOOT_H + 10 if note else LEFT)
    keep_out = [(0, 100)] + ([(wish_top - 4, wish_top + 30)] if cells else [])
    sheet, draw = look.panel(height, keep_out=keep_out)

    # A long name shrinks rather than running into the tier badge.
    base.draw_title(draw, title, LEFT, base.WIDTH - LEFT - look.gauge_room,
                    name=True)
    # "Label: value" reads like the stat line on the other screens: one font
    # and size, the label in yellow and the value in white.
    label, sep, value = subtitle.partition(": ")
    base.label_line(draw, [(label, value)] if sep else [("", subtitle)], LEFT,
                    base.STAT_BASELINE, base.WIDTH - LEFT)

    width = tile_width(look)
    for i, (label, value) in enumerate(tiles):
        r, c = divmod(i, TILE_COLS)
        _tile(sheet, draw, LEFT + c * (width + TILE_GAP),
              tiles_top + r * (TILE_H + TILE_GAP), label, value, look.tile,
              look.edge, width)
    if look.themed:
        _draw_meter(sheet, tiles_top, tiles_bottom, look)

    if cells:
        draw.text((LEFT, wish_top), wish_title.upper(),
                  font=_font(20, label=True), fill=ACCENT)
        _draw_wish_grid(sheet, draw, wish_top + 36, wishes, cells, look)
    _footer(draw, height, body_bottom, note, None, sentence=True)
    look.finish(sheet)
    return sheet


def render_wishes(title: str, stats: list[tuple[str, str]], wishes: list[list],
                  slots: int, note: str | None,
                  look=card_theme.PLAIN) -> Image.Image:
    """/wish list: the profile's slot grid on its own, at the tank's depth."""
    grid_top = 104
    cells = max(slots, len(wishes), 1)
    height = grid_top + _grid_height(cells) + base.FOOT_H + 10
    sheet, draw = look.panel(height, keep_out=[(0, grid_top - 8)])
    base._draw_head(sheet, draw, title, stats, columns=[],
                    reserve=look.gauge_room)
    _draw_wish_grid(sheet, draw, grid_top, wishes, cells, look)
    _footer(draw, height, grid_top + _grid_height(cells), note, None,
            sentence=True)
    look.finish(sheet)
    return sheet


# ── set page ──────────────────────────────────────────────────────────────────

SET_CARD_GAP = 10
SET_DESC_BASELINE = 124
SET_CARDS_TOP = 146


def _set_card(card: dict, owned: set) -> Image.Image:
    badge = card.get("rank") if card.get("member") else None
    img = card_render.render_card(card["name"], card["tier"], card.get("slug", ""),
                                  card.get("image_url", ""), badge=badge)
    w = int(card_render.W * card_render.SPREAD_SCALE)
    h = int(card_render.H * card_render.SPREAD_SCALE)
    img = img.resize((w, h), Image.LANCZOS)
    return img if card.get("slug") in owned else card_render.dim_card(img)


def render_set(name: str, description: str, stats: list[tuple[str, str]],
               cards: list[dict], owned: set) -> Image.Image:
    """One card set: its name, progress and reward, a line saying what it
    is, then every card in it, five to a row, the missing ones dimmed."""
    w = int(card_render.W * card_render.SPREAD_SCALE)
    h = int(card_render.H * card_render.SPREAD_SCALE)
    cols = min(card_render.SPREAD_COLS, max(1, len(cards)))
    rows = (len(cards) + cols - 1) // cols
    height = SET_CARDS_TOP + rows * h + (rows - 1) * SET_CARD_GAP + LEFT
    sheet, draw = base._panel(height)
    base.draw_title(draw, name, LEFT, RIGHT, name=True)
    base.label_line(draw, stats, LEFT, base.STAT_BASELINE, RIGHT)
    if description:
        font = PlayerCanvas._fit_font(description, draw, base.FONT_NAME,
                                      NOTE_SIZE, RIGHT - LEFT, min_size=16)
        draw.text((LEFT - base.ink_left(description, font), SET_DESC_BASELINE),
                  description, font=font, fill=DIM, anchor="ls")
    # Each row is centred, so a short last row sits under the middle.
    for r in range(rows):
        row = cards[r * cols:(r + 1) * cols]
        span = len(row) * w + (len(row) - 1) * SET_CARD_GAP
        x = (base.WIDTH - span) // 2
        y = SET_CARDS_TOP + r * (h + SET_CARD_GAP)
        for card in row:
            img = _set_card(card, owned)
            sheet.paste(img, (x, y), img)
            x += w + SET_CARD_GAP
    return sheet


# ── alt text ──────────────────────────────────────────────────────────────────
# Discord reads an attachment's description to screen readers, so every image
# says in words what it shows. Discord caps a description at 1024 characters.

ALT_MAX = 1024


def _cell_text(value) -> str:
    if isinstance(value, list):
        return "".join(t for t, _ in value)
    if isinstance(value, tuple):
        value = value[0]
    return "" if value is None or isinstance(value, bool) else str(value)


def alt_text(title: str, stats: list[tuple[str, str]], lines: list[str]) -> str:
    head = ". ".join([title] + [f"{label}: {value}" for value, label in stats])
    body = "; ".join(line for line in lines if line)
    text = f"{head}. {body}" if body else head
    return text if len(text) <= ALT_MAX else text[:ALT_MAX - 3] + "..."


def table_alt(title: str, stats, cols: list[Col], rows: list[list],
              index: int = 0, per_page: int = ROWS_PER_PAGE) -> str:
    chunk = rows[index * per_page:(index + 1) * per_page]
    lines = []
    for cells in chunk:
        bits = []
        for col, value in zip(cols, cells):
            if col.kind == "check":
                bits.append(col.header.lower() if value else "")
            elif col.kind == "bar":
                continue
            elif col.kind == "stars":
                star, top = value
                if top:
                    bits.append(f"{star} of {top} stars" if star else "no stars")
            else:
                bits.append(_cell_text(value))
        lines.append(" ".join(b for b in bits if b))
    return alt_text(title, stats, lines)


def wish_alt(title: str, stats, wishes: list[list], slots: int) -> str:
    lines = [f"{tier.capitalize()} {name}" for tier, (name, _) in wishes]
    open_slots = max(0, slots - len(wishes))
    if open_slots:
        lines.append(f"{open_slots} open slot{'' if open_slots == 1 else 's'}")
    return alt_text(title, stats, lines)


def to_png(image: Image.Image) -> bytes:
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def as_file(png: bytes, stem: str, description: str | None = None):
    """A fresh discord.File each call: a File is spent once it is sent, and a
    view that shows the same image again needs a new one. The description is
    the image's alt text."""
    import discord
    return discord.File(BytesIO(png), filename=f"{stem}_{int(time.time())}.png",
                        description=description)


def table_file(stem: str, title: str, stats, cols, rows, index: int = 0,
               note: str | None = None, per_page: int = ROWS_PER_PAGE,
               name_title: bool = False):
    image = render_table(title, stats, cols, rows, index, note,
                         per_page=per_page, name_title=name_title)
    return as_file(to_png(image), stem,
                   table_alt(title, stats, cols, rows, index, per_page))
