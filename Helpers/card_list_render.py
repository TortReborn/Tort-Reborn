"""Tank list pages, drawn rather than written. One row per stack.

Blocking; call through asyncio.to_thread like the other card renders.
"""

import time
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageDraw

from Helpers import card_render, cards as cardlib
from Helpers.card_copy import LIMITED
from Helpers.functions import round_corners, vertical_gradient
from Helpers.player_canvas import PlayerCanvas

FONT_NAME = "images/profile/game.ttf"
FONT_LABEL = "images/profile/5x5.ttf"

WIDTH = 1000
ROW_H = 40
ROWS_PER_PAGE = 20
HEAD_H = 128
FOOT_H = 50
# A footer with nothing in it (one page, no note) shrinks so the margin under
# the last row matches the sides.
BARE_FOOT_H = 28

BADGE_X = 38
NAME_X = 200
NAME_MAX_W = 500
NAME_END = NAME_X + NAME_MAX_W
ROW_END = WIDTH - 28
STARS_CENTER = NAME_END + (ROW_END - NAME_END) // 4
COPIES_CENTER = NAME_END + 3 * (ROW_END - NAME_END) // 4

ACCENT = "#fad51e"
FRAME = "#3474eb"
WHITE = "#ffffff"
ROW_FILL = (255, 255, 255, 15)

# Readability. Text must reach WCAG AA (4.5:1) against whatever it sits on.
# TEXT_SURFACE is the brightest surface any card screen puts text on; a
# themed surface must stay at or below its luminance (the audit checks).
AA = 4.5
TEXT_SURFACE = "#2a3654"


def _rgb(color) -> tuple:
    if isinstance(color, str):
        color = color.lstrip("#")
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))
    return tuple(color[:3])


def luminance(color) -> float:
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(color, background=TEXT_SURFACE, ratio: float = AA) -> str:
    """The colour, lightened toward white only as far as it takes to read."""
    rgb = _rgb(color)
    for step in range(0, 101, 2):
        t = step / 100
        mixed = tuple(round(c + (255 - c) * t) for c in rgb)
        if contrast(mixed, background) >= ratio:
            return "#%02x%02x%02x" % mixed
    return WHITE


_TEXT_COLORS: dict[str, str] = {}


def tier_text_color(tier: str) -> str:
    """A tier's colour for text. Badges keep the raw colour; names use this,
    since the darker tiers (Mythic most of all) fail AA as they are."""
    if tier not in _TEXT_COLORS:
        style = card_render.TIERS.get(tier, card_render.TIERS["normal"])
        _TEXT_COLORS[tier] = readable(style["badge"])
    return _TEXT_COLORS[tier]

NAME_SIZE = 24
TEXT_DY = 4

STAR_SCALE = 3
STAR_GAP = 3
STAR_SLOTS = 3
_STAR_DY = None
_STARS_X = None

_BADGE_CACHE: dict[str, Image.Image] = {}


@dataclass(frozen=True)
class Stack:
    card: dict
    star: int
    count: int


def display_tier(card: dict) -> str:
    return card_render.LIMITED if card.get("member") else card["tier"]


def _tier_index(card: dict) -> int:
    tier = "member" if card.get("member") else card.get("tier", "")
    return (cardlib.TIER_ORDER.index(tier) if tier in cardlib.TIER_ORDER
            else len(cardlib.TIER_ORDER))


def _sort_key(sort: str):
    if sort == "copies":
        return lambda s: (-s.count, _tier_index(s.card), -s.star,
                          s.card["name"].lower())
    if sort == "name":
        return lambda s: (s.card["name"].lower(), -s.star)
    if sort == "stars":
        return lambda s: (-s.star, _tier_index(s.card), s.card["name"].lower())
    return lambda s: (_tier_index(s.card), -s.star, s.card["name"].lower())


def build_stacks(entries: list, sort: str = "tier") -> list[Stack]:
    stacks = [Stack(card, star, count)
              for card, entry in entries
              for star, count in entry["levels"].items()]
    stacks.sort(key=_sort_key(sort))
    return stacks


def page_count(stacks: list[Stack]) -> int:
    return max(1, (len(stacks) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)


def _badge(tier: str) -> Image.Image | None:
    if tier not in _BADGE_CACHE:
        text = LIMITED if tier == card_render.LIMITED else tier
        style = card_render.TIERS.get(tier, card_render.TIERS["normal"])
        made = card_render._badge(text, style["badge"], WIDTH, scale=1)
        if made is None:
            return None
        _BADGE_CACHE[tier] = made
    return _BADGE_CACHE[tier]


def _panel(height: int):
    card = vertical_gradient(WIDTH, height, FRAME)
    card = round_corners(card, radius=20)
    inner = vertical_gradient(WIDTH - 40, height - 40, "#0e1e3f", "#05101f")
    card.paste(inner, (20, 20), inner)
    return card, ImageDraw.Draw(card)


def _row_stripe(sheet: Image.Image, y: int, fill=ROW_FILL):
    block = Image.new("RGBA", (WIDTH - 56, ROW_H - 2), (0, 0, 0, 0))
    ImageDraw.Draw(block).rounded_rectangle(
        [0, 0, block.width - 1, block.height - 1], 6, fill=fill)
    sheet.paste(block, (28, y - 2), block)


def _star_dy(draw: ImageDraw.ImageDraw) -> int:
    """Centred on the name's ink, which sits below the row box's middle."""
    global _STAR_DY
    if _STAR_DY is None:
        font = PlayerCanvas._font(FONT_NAME, NAME_SIZE)
        top, bottom = draw.textbbox((0, TEXT_DY), "Xa", font=font)[1::2]
        height = card_render._tier_star(0, STAR_SCALE).height
        _STAR_DY = round((top + bottom - height) / 2)
    return _STAR_DY


def _stars_x() -> int:
    global _STARS_X
    if _STARS_X is None:
        width = card_render._tier_star(0, STAR_SCALE).width
        _STARS_X = STARS_CENTER - (STAR_SLOTS * width
                                   + (STAR_SLOTS - 1) * STAR_GAP) // 2
    return _STARS_X


def _draw_stars(sheet: Image.Image, draw: ImageDraw.ImageDraw, level: int,
                y: int):
    icons = [card_render._tier_star(0, STAR_SCALE)] * (STAR_SLOTS - level) \
        + [card_render._tier_star(level, STAR_SCALE)] * level
    x = _stars_x()
    for icon in icons:
        sheet.paste(icon, (x, y + _star_dy(draw)), icon)
        x += icon.width + STAR_GAP


def _draw_row(sheet: Image.Image, draw: ImageDraw.ImageDraw, stack: Stack,
              y: int, striped: bool, stripe=ROW_FILL):
    card = stack.card
    tier = display_tier(card)
    if striped:
        _row_stripe(sheet, y, stripe)

    badge = _badge(tier)
    if badge:
        sheet.paste(badge, (BADGE_X, y + (ROW_H - 2 - badge.height) // 2 - 2),
                    badge)

    name = card["name"]
    font = PlayerCanvas._fit_font(name, draw, FONT_NAME, NAME_SIZE, NAME_MAX_W,
                                  min_size=14)
    text_y = y + TEXT_DY
    max_stars = cardlib.tier_max_stars(card)
    if max_stars and stack.star >= max_stars:
        card_render._draw_rainbow_text(sheet, name, font, NAME_X, text_y)
    else:
        draw.text((NAME_X, text_y), name, font=font,
                  fill=tier_text_color(tier))

    if max_stars and stack.star > 0:
        _draw_stars(sheet, draw, card_render._tier_level(stack.star, max_stars),
                    y)

    draw.text((COPIES_CENTER, text_y), str(stack.count),
              font=PlayerCanvas._font(FONT_NAME, NAME_SIZE),
              fill=WHITE, anchor="ma")


STAT_GAP = 18


# A "Label: value" line is one run of text, so it takes one face: the game
# font, the label in yellow and the value in white. 5x5 is kept for labels
# that stand alone (tile labels, column headers).
LABEL_VALUE_SIZES = (22, 20, 18)
STAT_BASELINE = 89   # centred between the title and what sits below (104)


def ink_left(text: str, font) -> int:
    """How far the first glyph's ink starts right of where it is drawn, so
    lines in different fonts and sizes can share one left edge."""
    box = font.getmask(text).getbbox()
    return box[0] if box else 0


def label_line(draw: ImageDraw.ImageDraw, pairs: list[tuple[str, str]], x: int,
               baseline: int, right: int, gap: int = STAT_GAP):
    """Draw (label, value) pairs; an empty label draws the value alone. A long
    line steps down a size rather than running past right."""
    for size in LABEL_VALUE_SIZES:
        font = PlayerCanvas._font(FONT_NAME, size)
        runs = []
        for label, value in pairs:
            if label:
                runs.append((f"{label}: ", ACCENT, 0))
            runs.append((value, WHITE, gap))
        width = sum(draw.textlength(t, font=font) + g for t, _, g in runs) - gap
        if x + width <= right:
            break
    if not runs:
        return
    x -= ink_left(runs[0][0], font)
    for text, color, g in runs:
        draw.text((x, baseline), text, font=font, fill=color, anchor="ls")
        x += draw.textlength(text, font=font) + g


def _runs(draw: ImageDraw.ImageDraw, runs: list[tuple[str, str, int]], x: int,
          y: int, font):
    for text, color, gap in runs:
        draw.text((x, y), text, font=font, fill=color)
        x += draw.textlength(text, font=font) + gap


COLUMNS = [(BADGE_X, "RARITY", "la"), (NAME_X, "CARD", "la"),
           (STARS_CENTER, "STARS", "ma"), (COPIES_CENTER, "COPIES", "ma")]


# Both kinds of title are centred on the tier badge (card_theme.BADGE_TOP,
# 32px tall), 12px below the panel's inner edge.
TITLE_BASELINE = 56
TITLE_NAME_SIZE = 30


def draw_title(draw: ImageDraw.ImageDraw, title: str, x: int, right: int,
               name: bool = False):
    """The screen's title, shrinking rather than running past right (the
    tier badge). A title that names something (a player's tank, a card) is
    a value, so it takes the game font as written; a generic one ("Top
    tanks") is a header, in 5x5 capitals."""
    if name:
        font = PlayerCanvas._fit_font(title, draw, FONT_NAME, TITLE_NAME_SIZE,
                                      right - x, min_size=22)
        draw.text((x - ink_left(title, font), TITLE_BASELINE), title,
                  font=font, fill=ACCENT, anchor="ls")
        return
    font = PlayerCanvas._fit_font(title.upper(), draw, FONT_LABEL, 28,
                                  right - x, min_size=20)
    # 5x5's capitals sit on the same centre line as the game font's.
    draw.text((x - ink_left(title.upper(), font), TITLE_BASELINE - 5),
              title.upper(), font=font, fill=ACCENT, anchor="ls")


def _draw_head(sheet: Image.Image, draw: ImageDraw.ImageDraw, title: str,
               stats: list[tuple[str, str]], columns=None, reserve: int = 0,
               name_title: bool = False):
    # A long name shrinks the title rather than running into the tier badge.
    # The badge stays level with the title, so the stat line has the full width.
    draw_title(draw, title, 38, WIDTH - 38 - reserve, name=name_title)

    label_line(draw, [(label, value) for value, label in stats], 38,
               STAT_BASELINE, WIDTH - 38)

    for x, label, anchor in (COLUMNS if columns is None else columns):
        draw.text((x, 100), label, font=PlayerCanvas._font(FONT_LABEL, 20),
                  fill=ACCENT, anchor=anchor)


FRAME_W = 20   # the panel's coloured border


def footer_text(draw: ImageDraw.ImageDraw, text, x: int, top: int,
                height: int, fill, right: bool = False, font=None):
    """Footer text centred on its ink between the content above (top) and the
    panel's border, so it sits in the middle of the strip, not on the edge.
    text is a string in fill, or a list of (text, colour) runs read left to
    right. font defaults to the label face."""
    font = font or PlayerCanvas._font(FONT_LABEL, 20)
    runs = [(text, fill)] if isinstance(text, str) else text
    whole = "".join(t for t, _ in runs)
    box = draw.textbbox((0, 0), whole, font=font)
    middle = (top + height - FRAME_W) / 2
    y = round(middle - (box[1] + box[3]) / 2)
    _runs(draw, [(t, c, 0) for t, c in runs], x - box[2] if right else x, y,
          font)


def render_page(stacks: list[Stack], index: int, title: str,
                stats: list[tuple[str, str]], look=None) -> Image.Image:
    """look is a card_theme.Look; None draws the plain look."""
    chunk = stacks[index * ROWS_PER_PAGE:(index + 1) * ROWS_PER_PAGE]
    total = page_count(stacks)
    rows = ROWS_PER_PAGE if total > 1 else max(1, len(chunk))
    height = HEAD_H + rows * ROW_H + (FOOT_H if total > 1 else BARE_FOOT_H)
    if look is None:
        sheet, draw = _panel(height)
        stripe, reserve = ROW_FILL, 0
    else:
        sheet, draw = look.panel(height, keep_out=[(0, HEAD_H)],
                                 table_from=HEAD_H if look.themed else None,
                                 table_to=HEAD_H + rows * ROW_H + 2)
        stripe, reserve = look.stripe, look.gauge_room
    # A tank list's title is always a player's tank.
    _draw_head(sheet, draw, title, stats, reserve=reserve, name_title=True)

    for i, stack in enumerate(chunk):
        _draw_row(sheet, draw, stack, HEAD_H + i * ROW_H, striped=i % 2 == 0,
                  stripe=stripe)

    # One page has nothing to page through, so it carries no page number.
    if total > 1:
        footer_text(draw, f"Page {index + 1} of {total}", WIDTH - 38,
                    HEAD_H + rows * ROW_H, height, ACCENT, right=True)
    if look is not None:
        look.finish(sheet)
    return sheet


def page_file(stacks: list[Stack], index: int, title: str,
              stats: list[tuple[str, str]], look=None, alt_title: str | None = None):
    """alt_title names what the image only shows, such as the tier badge."""
    import discord

    # RGBA, not RGB: the rounded corners are alpha and flattening squares them.
    buf = BytesIO()
    render_page(stacks, index, title, stats, look).save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename=f"tank_{index}_{int(time.time())}.png",
                        description=alt_text(stacks, index, alt_title or title))


def alt_text(stacks: list[Stack], index: int, title: str) -> str:
    chunk = stacks[index * ROWS_PER_PAGE:(index + 1) * ROWS_PER_PAGE]
    lines = []
    for s in chunk:
        tier = LIMITED if s.card.get("member") else s.card["tier"].capitalize()
        stars = f" {s.star}★" if s.star else ""
        lines.append(f"{tier} {s.card['name']}{stars} ×{s.count}")
    return f"{title}: " + ", ".join(lines)[:950]
