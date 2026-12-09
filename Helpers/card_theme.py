"""How a tank's own screens look at its depth.

The seven tank tiers run from shallow water (Reef) to the deep (Abyss Waters),
and /tank profile, /tank list and /wish list take on the depth of the tank
they show. Screens about everyone (leaderboard, pool, owners, sets) keep the
plain look.

Readability comes first, and tests/test_card_theme.py checks it:
  1. Every tile, row and wish cell sits on a tinted surface no brighter than
     card_list_render.TEXT_SURFACE, which every text colour passes AA on.
  2. Bubbles and specks never touch a text band (header, labels, footer), and
     the smooth sand glow fades out well before one, so no edge shows.
     Bubbles are spread evenly over the water, not scattered at random.
  3. The water inside a text band stays dark enough for the text drawn there.
"""

import random
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFilter

from Helpers import card_list_render as base
from Helpers.functions import round_corners, vertical_gradient

# frame, water top/bottom, text surface tint, bubbles, glowing specks, sand
THEMES = {
    1: dict(frame="#2fd3c6", top="#0f5560", bottom="#0a3641", surface="#08292f",
            bubbles=16, specks=0, sand=True),
    2: dict(frame="#1fb594", top="#0d4a5a", bottom="#072f40", surface="#092a37",
            bubbles=12, specks=0, sand=False),
    3: dict(frame="#2a9df4", top="#0d3a66", bottom="#062440", surface="#0a2440",
            bubbles=8, specks=0, sand=False),
    4: dict(frame="#3474eb", top="#0e1e3f", bottom="#05101f", surface="#122952",
            bubbles=5, specks=0, sand=False),
    5: dict(frame="#2848b8", top="#0a1633", bottom="#040a18", surface="#101e4b",
            bubbles=3, specks=10, sand=False),
    6: dict(frame="#3d2fa3", top="#0b0d24", bottom="#030411", surface="#1f1853",
            bubbles=0, specks=22, sand=False),
    7: dict(frame="#6a2c9c", top="#0d0718", bottom="#020104", surface="#241036",
            bubbles=0, specks=38, sand=False),
}
SURFACE_ALPHA = 235
# Deep water is nearly as dark as a tile, so a tile needs more than its fill
# to stand apart: every themed tile, cell and table gets an edge in its tier's
# colour. The deep tiers' fills are also lifted toward the readability limit.
# Bright frames (Reef) would make a loud edge at a fixed opacity, so each
# tier's edge opacity is solved for the same quiet strength against its tile.
EDGE_CONTRAST = 1.4
EDGE_WIDTH = 2
SPECK_COLORS = [(120, 255, 240), (150, 190, 255), (210, 140, 255)]
GAUGE_ON = base.ACCENT
GAUGE_OFF = "#a9b6cf"    # outlined, and 3:1 on every tier's water (tested)
FOOTER_BAND = 64         # the footer's text band, kept clear of decoration

PLAIN_TILE = (0, 0, 0, 55)
PLAIN_OPEN = (255, 255, 255, 8)

_CACHE: dict = {}
_CACHE_MAX = 64


@dataclass(frozen=True)
class Look:
    """What a renderer needs to draw one screen. tier None is the plain look."""
    tier: int | None = None
    tile: tuple = PLAIN_TILE          # behind stat tiles and wish cells
    open: tuple = PLAIN_OPEN          # behind an open wish slot
    stripe: tuple = base.ROW_FILL     # alternate table rows
    edge: tuple | None = None         # outline round tiles, cells and tables
    gauge_room: int = field(default=0)  # px the header must leave on the right

    @property
    def themed(self) -> bool:
        return self.tier is not None

    def panel(self, height: int, keep_out=(), table_from: int | None = None,
              table_to: int | None = None):
        """The background. keep_out lists the (top, bottom) text bands to keep
        decoration off; table_from lays one surface under a whole table so an
        unstriped row is never on open water, down to table_to (by default,
        the top of a full footer)."""
        if not self.themed:
            return base._panel(height)
        if table_to is None:
            table_to = height - base.FOOT_H + 2
        key = (self.tier, height, tuple(keep_out), table_from, table_to)
        if key not in _CACHE:
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = _draw_panel(self.tier, height, tuple(keep_out),
                                      table_from, table_to)
        card = _CACHE[key].copy()
        return card, ImageDraw.Draw(card)

    def finish(self, sheet: Image.Image):
        """Overlays drawn after the content: the tier badge, top right."""
        if self.themed:
            draw_tier_badge(sheet, self.tier)


PLAIN = Look()


def surface_fill(tier: int) -> tuple:
    return base._rgb(THEMES[tier]["surface"]) + (SURFACE_ALPHA,)


_EDGES: dict[int, tuple] = {}


def edge_fill(tier: int) -> tuple:
    """The tier's frame colour at the opacity that sets it EDGE_CONTRAST
    apart from the tile it outlines."""
    if tier not in _EDGES:
        frame = base._rgb(THEMES[tier]["frame"])
        a = SURFACE_ALPHA / 255
        tile = tuple(round(s * a + w * (1 - a)) for s, w in zip(
            base._rgb(THEMES[tier]["surface"]), base._rgb(THEMES[tier]["top"])))
        alpha = 255
        for alpha in range(20, 256, 5):
            k = alpha / 255
            edge = tuple(round(f * k + t * (1 - k)) for f, t in zip(frame, tile))
            if base.contrast(edge, tile) >= EDGE_CONTRAST:
                break
        _EDGES[tier] = frame + (alpha,)
    return _EDGES[tier]


def look(tier: int | None) -> Look:
    if tier not in THEMES:
        return PLAIN
    fill = surface_fill(tier)
    # Stripes go on top of the table surface: a touch lighter, still dark
    # enough for text (tested).
    return Look(tier=tier, tile=fill, open=fill, stripe=(255, 255, 255, 10),
                edge=edge_fill(tier), gauge_room=badge_room(tier))


# ── drawing ───────────────────────────────────────────────────────────────────

# The tier badge sits level with the title, clear of the stat line under it.
BADGE_TOP = 28
BADGE_RIGHT = base.WIDTH - 46
BADGE_MAX_W = 360
_BADGES: dict[int, Image.Image] = {}


def badge_color(tier: int) -> str:
    """The tier's frame colour, darkened only as far as white text needs
    for AA, so the badge text is readable on every tier."""
    rgb = base._rgb(THEMES[tier]["frame"])
    for step in range(0, 101, 2):
        mixed = tuple(round(c * (1 - step / 100)) for c in rgb)
        if base.contrast("#ffffff", mixed) >= base.AA:
            return "#%02x%02x%02x" % mixed
    return "#000000"


def tier_badge(tier: int) -> Image.Image:
    if tier not in _BADGES:
        from Helpers import card_render
        from Helpers import cards as cardlib
        _BADGES[tier] = card_render._badge(cardlib.TANK_TIERS[tier]["name"],
                                           badge_color(tier), BADGE_MAX_W, scale=2)
    return _BADGES[tier]


def badge_room(tier: int) -> int:
    """How much of the title line the badge takes, from the right edge."""
    return base.WIDTH - (BADGE_RIGHT - tier_badge(tier).width) + 14


def draw_tier_badge(sheet: Image.Image, tier: int):
    img = tier_badge(tier)
    sheet.alpha_composite(img, (BADGE_RIGHT - img.width, BADGE_TOP))


GAUGE_TOP = 30
GAUGE_W = 22
GAUGE_RIGHT = base.WIDTH - 46
GAUGE_ROOM = base.WIDTH - (GAUGE_RIGHT - GAUGE_W) + 14


def draw_gauge(sheet: Image.Image, tier: int):
    """Seven notches down the header's right edge, lit to the tank's depth.
    Unlit notches are outlined, so an empty one reads as empty, not absent.
    The tier is also written in words on every screen that draws this."""
    from Helpers import cards as cardlib
    layer = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0 = GAUGE_RIGHT - GAUGE_W
    for i in range(cardlib.MAX_TANK):
        y = GAUGE_TOP + i * 9
        if i < tier:
            d.rounded_rectangle([x0, y, GAUGE_RIGHT, y + 6], 2, fill=GAUGE_ON)
        else:
            d.rounded_rectangle([x0, y, GAUGE_RIGHT, y + 6], 2,
                                outline=GAUGE_OFF, width=1)
    sheet.alpha_composite(layer)


def _band_mask(w: int, h: int, offset: int, bands, pad: int, blur: int):
    """255 where decoration may go, 0 inside text bands. Small marks take a
    tight edge; smooth layers need a wide one, or the cut shows as a line."""
    mask = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(mask)
    for top, bottom in bands:
        d.rectangle([0, top - offset - pad, w, bottom - offset + pad], fill=0)
    return mask.filter(ImageFilter.GaussianBlur(blur))


def _masked(layer: Image.Image, mask: Image.Image) -> Image.Image:
    r, g, b, a = layer.split()
    a = Image.composite(a, Image.new("L", layer.size, 0), mask)
    return Image.merge("RGBA", (r, g, b, a))


def _water(tier: int, w: int, h: int, offset: int, keep_out) -> Image.Image:
    t = THEMES[tier]
    # Specks are seeded by tier and size, so a screen looks the same every time.
    rnd = random.Random(tier * 7919 + h)
    water = vertical_gradient(w, h, t["top"], t["bottom"]).convert("RGBA")
    bands = list(keep_out) + [(h + 2 * offset - FOOTER_BAND, h + 2 * offset)]
    tight = _band_mask(w, h, offset, bands, pad=8, blur=4)
    smooth = _band_mask(w, h, offset, bands, pad=30, blur=26)

    if t["sand"]:
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse([-w * .2, h - 200, w * 1.2, h + 60],
                                     fill=(232, 201, 138, 45))
        water = Image.alpha_composite(
            water, _masked(glow.filter(ImageFilter.GaussianBlur(40)), smooth))

    deco = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(deco)
    water_bands = [(top - offset, bottom - offset) for top, bottom in bands]
    for x, y, r in bubble_spots(w, h, t["bubbles"], water_bands, start=tier * 5):
        d.ellipse([x - r, y - r, x + r, y + r], outline=BUBBLE_OUTLINE, width=2)
    if t["specks"]:
        specks = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ds = ImageDraw.Draw(specks)
        colors = SPECK_COLORS if tier >= 6 else SPECK_COLORS[:2]
        for _ in range(t["specks"]):
            c, r = rnd.choice(colors), rnd.choice([1, 1, 2, 2, 3])
            x, y = rnd.randint(10, w - 10), rnd.randint(10, h - 10)
            ds.ellipse([x - r, y - r, x + r, y + r], fill=c + (220,))
        glow = specks.filter(ImageFilter.GaussianBlur(5))
        deco = Image.alpha_composite(Image.alpha_composite(deco, glow), specks)
    return Image.alpha_composite(water, _masked(deco, tight))


BUBBLE_OUTLINE = (220, 255, 255, 70)
BUBBLE_SIZES = (8, 5, 9, 4, 7, 3, 6)  # cycled, so neighbours differ in size
BUBBLE_CLEAR = 8     # px kept between a bubble and a text band
# The R2 sequence: each point lands in the largest gap the earlier ones left,
# so bubbles spread evenly over the water without clumping or forming a grid.
_R2 = 1.32471795724474602596


def bubble_spots(w: int, h: int, count: int, bands, start: int = 0):
    """(x, y, r) for count bubbles spread evenly over a w x h water area,
    skipping any that would touch a (top, bottom) text band. The same size
    and bands always give the same bubbles."""
    a1, a2 = 1 / _R2, 1 / _R2 ** 2
    spots, n = [], start
    while len(spots) < count and n < start + count * 20:
        r = BUBBLE_SIZES[len(spots) % len(BUBBLE_SIZES)]
        x = 10 + r + ((.5 + a1 * n) % 1) * (w - 20 - 2 * r)
        y = 20 + r + ((.5 + a2 * n) % 1) * (h - 40 - 2 * r)
        n += 1
        if any(top - r - BUBBLE_CLEAR < y < bottom + r + BUBBLE_CLEAR
               for top, bottom in bands):
            continue
        spots.append((round(x), round(y), r))
    return spots


def _draw_panel(tier: int, height: int, keep_out, table_from,
                table_to) -> Image.Image:
    card = vertical_gradient(base.WIDTH, height, THEMES[tier]["frame"])
    card = round_corners(card, radius=20)
    water = _water(tier, base.WIDTH - 40, height - 40, 20, keep_out)
    card.paste(water, (20, 20), water)
    if table_from is not None:
        sheet = Image.new("RGBA", card.size, (0, 0, 0, 0))
        ImageDraw.Draw(sheet).rounded_rectangle(
            [26, table_from - 4, base.WIDTH - 26, table_to], 8,
            fill=surface_fill(tier), outline=edge_fill(tier), width=EDGE_WIDTH)
        card = Image.alpha_composite(card, sheet)
    return card
