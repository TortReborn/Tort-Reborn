"""Readability of the card screens, measured rather than judged by eye.

Every text colour must reach WCAG AA (4.5:1) against the brightest pixel it
can sit on, in the plain look and at every tank depth; the depth gauge, which
is not text, needs 3:1.
"""

import pytest
from PIL import Image

from Helpers import card_list_render as base
from Helpers import card_panels as panels
from Helpers import card_render
from Helpers import card_theme
from Helpers import cards as cardlib
from Helpers.variables import discord_ranks

AA = base.AA
TIERS = sorted(card_theme.THEMES)


def _max_luminance(img: Image.Image, box) -> float:
    crop = img.convert("RGB").crop(box)
    colors = crop.getcolors(maxcolors=crop.width * crop.height)
    return max(base.luminance(c) for _, c in colors)


def _ratio(color, lum: float) -> float:
    hi, lo = sorted((base.luminance(color), lum), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _over(fill: tuple, under) -> tuple:
    a = fill[3] / 255
    return tuple(round(f * a + u * (1 - a)) for f, u in zip(fill[:3], under))


def _brightest(img: Image.Image, box) -> tuple:
    crop = img.convert("RGB").crop(box)
    colors = crop.getcolors(maxcolors=crop.width * crop.height)
    return max((c for _, c in colors), key=base.luminance)


TEXT_COLORS = {
    "white": base.WHITE, "label": base.ACCENT, "dim": panels.DIM,
    **{f"tier {t}": base.tier_text_color(t) for t in card_render.TIERS},
    **{f"medal {n}": c for n, c in panels.MEDALS.items()},
    **{f"rank {r}": panels.rank_text_color(r) for r in discord_ranks},
    "non-member": panels.rank_text_color(None),
}


@pytest.mark.parametrize("name", sorted(TEXT_COLORS))
def test_every_text_colour_passes_on_the_brightest_text_surface(name):
    assert base.contrast(TEXT_COLORS[name], base.TEXT_SURFACE) >= AA


def test_readable_only_lightens_as_far_as_it_has_to():
    assert base.readable("#ffffff") == "#ffffff"
    mythic = base.tier_text_color("mythic")
    assert mythic != card_render.TIERS["mythic"]["badge"]
    assert base.contrast(mythic, base.TEXT_SURFACE) < AA + 0.3


def test_the_plain_look_keeps_text_surfaces_dark_enough():
    sheet, _ = base._panel(400)
    water = _brightest(sheet, (20, 20, base.WIDTH - 20, 380))
    for fill in (card_theme.PLAIN_TILE, base.ROW_FILL):
        assert base.luminance(_over(fill, water)) <= base.luminance(base.TEXT_SURFACE)


@pytest.mark.parametrize("tier", TIERS)
def test_a_depth_keeps_every_text_surface_dark_enough(tier):
    look = card_theme.look(tier)
    sheet, _ = look.panel(900, keep_out=[(0, 100)])
    water = _brightest(sheet, (20, 20, base.WIDTH - 20, 880))
    surface = _over(look.tile, water)
    striped = _over(look.stripe, surface)
    limit = base.luminance(base.TEXT_SURFACE)
    assert base.luminance(surface) <= limit
    assert base.luminance(striped) <= limit


def _bands(height: int, tier: int):
    return {
        # The title stops short of the tier badge; the stat line runs full width.
        "title": ((20, 20, base.WIDTH - card_theme.badge_room(tier), 56),
                  (base.ACCENT,)),
        "stats": ((20, 56, base.WIDTH - 20, 96), (base.ACCENT, base.WHITE)),
        "footer": ((20, height - 60, base.WIDTH - 20, height - 20),
                   (panels.DIM, base.ACCENT)),
    }


@pytest.mark.parametrize("tier", TIERS)
def test_text_on_open_water_stays_readable_at_every_depth(tier):
    look = card_theme.look(tier)
    # A profile (header, the Wishes label, footer) and a tank list page.
    for height, keep_out in ((900, [(0, 100), (500, 534)]),
                             (520, [(0, base.HEAD_H)])):
        sheet, _ = look.panel(height, keep_out=keep_out)
        for name, (box, colors) in _bands(height, tier).items():
            lum = _max_luminance(sheet, box)
            for color in colors:
                assert _ratio(color, lum) >= AA, (tier, height, name, color)
    sheet, _ = look.panel(900, keep_out=[(0, 100), (500, 534)])
    label_lum = _max_luminance(sheet, (20, 504, 600, 530))
    assert _ratio(base.ACCENT, label_lum) >= AA, (tier, "wishes label")


@pytest.mark.parametrize("tier", TIERS)
def test_the_tier_badge_has_readable_white_text_and_clears_the_stat_line(tier):
    assert base.contrast("#ffffff", card_theme.badge_color(tier)) >= AA
    badge = card_theme.tier_badge(tier)
    assert card_theme.BADGE_TOP + badge.height <= 60   # the stat line starts at 62
    assert card_theme.badge_room(tier) < base.WIDTH // 2


@pytest.mark.parametrize("tier", TIERS)
def test_the_depth_gauge_stands_out_from_the_water(tier):
    sheet, _ = card_theme.look(tier).panel(400, keep_out=[(0, 100)])
    lum = _max_luminance(sheet, (base.WIDTH - card_theme.GAUGE_ROOM, 20,
                                 base.WIDTH - 20, 100))
    assert _ratio(card_theme.GAUGE_ON, lum) >= 3
    assert _ratio(card_theme.GAUGE_OFF, lum) >= 3


def test_only_real_tiers_get_a_depth():
    assert card_theme.look(None) is card_theme.PLAIN
    assert card_theme.look(99) is card_theme.PLAIN
    assert set(card_theme.THEMES) == set(cardlib.TANK_TIERS)


def test_wish_grid_shows_open_slots_and_says_so_in_alt_text():
    rows = [["mythic", ("Orphion", base.tier_text_color("mythic"))]]
    image = panels.render_wishes("Your wishes", [("1/4", "Wishes")], rows, 4,
                                 None, card_theme.look(1))
    assert image.width == base.WIDTH
    alt = panels.wish_alt("Your wishes", [("1/4", "Wishes")], rows, 4)
    assert "Mythic Orphion" in alt and "3 open slots" in alt


@pytest.mark.parametrize("tier", TIERS)
def test_tile_edges_are_equally_quiet_at_every_depth(tier):
    """A bright frame (Reef) must not make a louder edge than a dark one."""
    th = card_theme.THEMES[tier]
    tile = _over(card_theme.surface_fill(tier), base._rgb(th["top"]))
    edge = _over(card_theme.edge_fill(tier), tile)
    assert card_theme.EDGE_CONTRAST <= base.contrast(edge, tile) < card_theme.EDGE_CONTRAST + 0.3


def test_the_depth_meter_fits_its_widest_label():
    from Helpers.player_canvas import PlayerCanvas
    font = PlayerCanvas._font(base.FONT_NAME, panels.METER_FONT)
    widest = max(font.getlength(d) for d in panels.DEPTHS.values())
    label_x = 16 + panels.METER_BAR_W + 12
    assert label_x + widest <= panels.METER_W - 8
    assert set(panels.DEPTHS) == set(card_theme.THEMES)


@pytest.mark.parametrize("tier", TIERS)
def test_a_themed_profile_draws_the_meter_beside_narrower_tiles(tier):
    look = card_theme.look(tier)
    assert panels.tile_width(look) < panels.tile_width(card_theme.PLAIN)
    tiles = [(f"T{i}", "1") for i in range(10)]
    img = panels.render_profile("Tank", "Rank: 1", tiles, "Wishes", [], 3,
                                "Next", look)
    assert img.width == base.WIDTH
