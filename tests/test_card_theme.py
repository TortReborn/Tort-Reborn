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
                   (panels.DIM, base.ACCENT, base.WHITE)),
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
    assert card_theme.BADGE_TOP + badge.height <= 62   # stat values start at 66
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
    assert panels.LABEL_X + widest <= panels.METER_W - 8
    # The pointer left of the vial stays inside the meter's border.
    assert panels.VIAL_X - 11 >= card_theme.EDGE_WIDTH
    assert set(panels.DEPTHS) == set(card_theme.THEMES)


@pytest.mark.parametrize("tier", TIERS)
def test_a_themed_profile_draws_the_meter_beside_narrower_tiles(tier):
    look = card_theme.look(tier)
    assert panels.tile_width(look) < panels.tile_width(card_theme.PLAIN)
    tiles = [(f"T{i}", "1") for i in range(10)]
    img = panels.render_profile("Tank", "Rank: 1", tiles, "Wishes", [],
                                "Next", look)
    assert img.width == base.WIDTH


def test_the_profile_draws_only_the_wishes_made():
    tiles = [(f"T{i}", "1") for i in range(10)]
    wish = ["mythic", ("Orphion", base.tier_text_color("mythic"))]
    look = card_theme.look(3)
    none = panels.render_profile("Tank", "Rank: 1", tiles, "Wishes", [], None, look)
    one = panels.render_profile("Tank", "Rank: 1", tiles, "Wishes", [wish], None, look)
    two = panels.render_profile("Tank", "Rank: 1", tiles, "Wishes", [wish] * 2,
                                None, look)
    # No section without wishes; one row of cells holds one wish or two.
    assert none.height < one.height == two.height


@pytest.mark.parametrize("tier", [t for t in TIERS if card_theme.THEMES[t]["bubbles"]])
def test_bubbles_spread_evenly_clear_of_text_and_never_move(tier):
    w, h, bands = 960, 860, [(0, 80), (480, 514), (796, 860)]
    count = card_theme.THEMES[tier]["bubbles"]
    spots = card_theme.bubble_spots(w, h, count, bands, start=tier * 5)
    assert len(spots) == count
    assert spots == card_theme.bubble_spots(w, h, count, bands, start=tier * 5)
    for x, y, r in spots:
        assert all(not (top - r < y < bottom + r) for top, bottom in bands)
    # Even, not clumped: no two bubbles closer than a fraction of the spacing
    # a perfect grid would give.
    spacing = (w * h / count) ** .5
    for i, (x, y, _) in enumerate(spots):
        for x2, y2, _ in spots[i + 1:]:
            assert ((x - x2) ** 2 + (y - y2) ** 2) ** .5 > spacing / 4


def test_the_upgrade_note_names_the_tier_in_yellow_and_caps_the_pearls():
    runs = panels.upgrade_note("Deep Sea", 30000, 22000)
    assert "".join(t for t, _ in runs) == \
        "Upgrade to Deep Sea: 22,000/22,000 Pearls gathered"
    assert ("Deep Sea", base.ACCENT) in runs
    assert ("22,000/22,000", base.ACCENT) in runs          # ready: yellow
    short = panels.upgrade_note("Deep Sea", 21999, 22000)
    assert ("21,999/22,000", base.WHITE) in short


def test_a_set_page_draws_every_card_and_says_what_is_missing():
    cs = cardlib.load_card_set()
    s = next(x for x in cs["sets"] if len(x["slugs"]) == 7)
    cards = [cardlib.get_card(x) for x in s["slugs"]]
    owned = set(s["slugs"][1:])
    img = panels.render_set(s["name"], s["description"],
                            [("Owned", "6/7"), ("Reward", "+1 Rating")], cards,
                            owned)
    w = int(card_render.W * card_render.SPREAD_SCALE)
    h = int(card_render.H * card_render.SPREAD_SCALE)
    assert img.width == base.WIDTH
    # Two rows of cards (five, then two) and a side-margin bottom.
    assert img.height == panels.SET_CARDS_TOP + 2 * h + panels.SET_CARD_GAP + panels.LEFT
