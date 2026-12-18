"""Tests for the territory tracker's snapshot persistence.

The snapshot write is the bot's dominant egress cost, so the loop must send
only the territories that differ from what the DB already holds — while still
rewriting when the row is missing (self-heal after external deletion).
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from Tasks import territory_tracker as tt
from Tasks.territory_tracker import TerritoryTracker


def _terr(guild_name, prefix, acquired="2026-01-01T00:00:00Z", hq=False):
    return {
        "guild": {"uuid": "u", "name": guild_name, "prefix": prefix},
        "acquired": acquired,
        "location": {"start": [0, 0], "end": [1, 1]},
        "hq": hq,
    }


OUTER = [f"Outer {n}" for n in range(tt.MIN_DEFENDER_EXTERNALS)]


def _snapshot():
    return {
        "Alpha Plains": _terr("Guild A", "AAA"),
        "Beta Woods": _terr("Guild B", "BBB"),
    }


def _make_cog():
    cog = TerritoryTracker.__new__(TerritoryTracker)
    client = MagicMock()
    client.is_ready.return_value = True
    # Home tracker channel exists (loop returns early without it);
    # global/military channels absent so no embeds are attempted.
    client.get_channel.side_effect = (
        lambda cid: MagicMock() if cid == tt.TERRITORY_TRACKER_CHANNEL_ID else None
    )
    cog.client = client
    return cog


async def _run_tick(monkeypatch, old_data, new_data, checks=None):
    checks = [] if checks is None else checks
    saves = []
    patches = []
    exchanges = []
    monkeypatch.setattr(tt, "_read_territories_sync", lambda: old_data)
    monkeypatch.setattr(tt, "saveTerritoryData", lambda data: saves.append(data))
    monkeypatch.setattr(tt, "patchTerritoryData", lambda old, new: patches.append((old, new)))
    monkeypatch.setattr(tt, "recordTerritoryCheck", lambda: checks.append(True))
    monkeypatch.setattr(
        tt, "save_territory_exchanges", lambda changes, snipes: exchanges.append((changes, snipes))
    )
    monkeypatch.setattr(tt, "confirm_captures", lambda *_: {})
    monkeypatch.setattr(tt, "sweep_pending", lambda *_: None)

    async def fake_fetch():
        return new_data

    monkeypatch.setattr(tt, "getTerritoryData", fake_fetch)

    cog = _make_cog()
    cog.last_war_sweep = 0
    await TerritoryTracker.territory_tracker.coro(cog)
    return saves, patches, exchanges


@pytest.mark.asyncio
async def test_identical_snapshot_skips_write(monkeypatch):
    saves, patches, exchanges = await _run_tick(monkeypatch, _snapshot(), _snapshot())
    assert saves == []
    assert patches == []
    assert exchanges == []


@pytest.mark.asyncio
async def test_unchanged_snapshot_still_records_that_wynncraft_was_checked(monkeypatch):
    checks = []
    await _run_tick(monkeypatch, _snapshot(), _snapshot(), checks)
    assert checks == [True]


@pytest.mark.asyncio
async def test_a_failed_fetch_does_not_record_a_check(monkeypatch):
    checks = []
    await _run_tick(monkeypatch, _snapshot(), False, checks)
    assert checks == []


@pytest.mark.asyncio
async def test_written_snapshots_record_the_check_in_their_own_transaction(monkeypatch):
    checks = []
    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC")
    await _run_tick(monkeypatch, _snapshot(), new, checks)
    await _run_tick(monkeypatch, {}, _snapshot(), checks)
    assert checks == []


@pytest.mark.asyncio
async def test_ownership_change_patches_and_records_exchange(monkeypatch):
    old = _snapshot()
    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC", acquired="2026-01-02T00:00:00Z")

    saves, patches, exchanges = await _run_tick(monkeypatch, old, new)

    assert saves == []
    assert patches == [(old, new)]
    assert len(exchanges) == 1
    assert exchanges[0][0]["Alpha Plains"]["new"]["owner"] == "Guild C"
    assert exchanges[0][1] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("link_offset, held", [(-1, 1), (0, 2), (1, 2)])
async def test_global_snipe_counts_links_at_takeover(monkeypatch, link_offset, held):
    capture = datetime.now(timezone.utc) - timedelta(minutes=1)
    earlier = (capture - timedelta(days=1)).isoformat()
    monkeypatch.setattr(tt, "claims", {"Example": {"hq": "Test HQ", "connections": ["Gate", "Farm"]}})
    monkeypatch.setattr(tt, "get_connections", lambda name: ["Gate", "Farm"])
    monkeypatch.setattr(tt, "_TERRITORY_EXTERNALS_CACHE", {"Test HQ": ["Gate", "Farm", *OUTER]})
    old = {name: _terr("Guild A", "AAA", earlier) for name in ("Test HQ", "Gate", "Farm", *OUTER)}
    old["Test HQ"] = _terr("Guild A", "AAA", earlier, hq=True)
    new = {
        **old,
        "Test HQ": _terr("Guild B", "BBB", capture.isoformat()),
        "Gate": _terr("Guild B", "BBB", (capture + timedelta(seconds=link_offset)).isoformat()),
    }

    _, _, exchanges = await _run_tick(monkeypatch, old, new)

    assert exchanges[0][1] == [{
        "territory": "Test HQ",
        "attacker": "Guild B",
        "defender": "Guild A",
        "capturedAt": capture.isoformat(),
        "connectionsHeld": held,
        "connectionsTotal": 2,
    }]


@pytest.mark.asyncio
async def test_missing_row_rewrites(monkeypatch):
    saves, patches, _ = await _run_tick(monkeypatch, {}, _snapshot())
    assert saves == [_snapshot()]
    assert patches == []


@pytest.mark.asyncio
async def test_failed_fetch_writes_nothing(monkeypatch):
    saves, patches, _ = await _run_tick(monkeypatch, _snapshot(), False)
    assert saves == []
    assert patches == []


def test_strip_stored_keeps_the_rest_of_each_resource():
    data = {
        "Alpha Plains": {"resources": [{"type": "ORE", "stored": 5, "generation": 3600}]},
        "Beta Woods": {"resources": None},
        "Gamma Hills": {},
    }

    assert tt._strip_stored(data) == {
        "Alpha Plains": {"resources": [{"type": "ORE", "generation": 3600}]},
        "Beta Woods": {"resources": None},
        "Gamma Hills": {},
    }


@pytest.fixture
def territory_row(temp_db, monkeypatch):
    temp_db.cursor.execute(
        "CREATE TEMP TABLE IF NOT EXISTS cache_entries (LIKE public.cache_entries INCLUDING ALL)"
    )
    temp_db.cursor.execute("TRUNCATE cache_entries")
    monkeypatch.setattr(tt, "DB", lambda: temp_db)
    tt.saveTerritoryData(_snapshot())
    return temp_db


def _row(db):
    db.cursor.execute(
        "SELECT data, created_at, fetch_count FROM cache_entries WHERE cache_key = 'territories'"
    )
    return db.cursor.fetchone()


def test_patch_applies_changes_additions_and_removals(territory_row):
    old = _snapshot()
    old["Gone Keep"] = _terr("Guild D", "DDD")
    tt.saveTerritoryData(old)
    _, _, count_before = _row(territory_row)

    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC", acquired="2026-01-02T00:00:00Z")
    new["New Harbor"] = _terr("Guild E", "EEE")

    tt.patchTerritoryData(old, new)

    data, _, count_after = _row(territory_row)
    assert data == new
    assert count_after == count_before + 1


def test_patch_sends_only_changed_territories(territory_row, monkeypatch):
    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC")
    sent = []
    real_dumps = tt.json.dumps
    monkeypatch.setattr(tt.json, "dumps", lambda value: sent.append(value) or real_dumps(value))

    tt.patchTerritoryData(_snapshot(), new)

    assert sent == [{"Alpha Plains": new["Alpha Plains"]}]


def test_patch_advances_the_timestamp_the_website_etag_uses(territory_row):
    territory_row.cursor.execute(
        "UPDATE cache_entries SET created_at = NOW() - INTERVAL '1 hour' WHERE cache_key = 'territories'"
    )
    _, before, _ = _row(territory_row)
    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC")

    tt.patchTerritoryData(_snapshot(), new)

    _, after, _ = _row(territory_row)
    assert after > before


def _check_row(db):
    db.cursor.execute(
        "SELECT created_at FROM cache_entries WHERE cache_key = %s", (tt.TERRITORY_CHECK_KEY,)
    )
    return db.cursor.fetchone()


def _age_rows(db):
    db.cursor.execute("UPDATE cache_entries SET created_at = NOW() - INTERVAL '1 hour'")


def test_saving_the_snapshot_records_the_check(territory_row):
    assert _check_row(territory_row) is not None


def test_patching_the_snapshot_advances_the_check(territory_row):
    _age_rows(territory_row)
    (before,) = _check_row(territory_row)
    new = _snapshot()
    new["Alpha Plains"] = _terr("Guild C", "CCC")

    tt.patchTerritoryData(_snapshot(), new)

    (after,) = _check_row(territory_row)
    assert after > before


def test_recording_a_check_leaves_the_snapshot_timestamp_alone(territory_row):
    _age_rows(territory_row)
    _, snapshot_before, count_before = _row(territory_row)
    (check_before,) = _check_row(territory_row)

    tt.recordTerritoryCheck()

    _, snapshot_after, count_after = _row(territory_row)
    (check_after,) = _check_row(territory_row)
    assert snapshot_after == snapshot_before
    assert count_after == count_before
    assert check_after > check_before


def test_the_corrupted_warfront_claim_is_called_wynn():
    assert tt._get_claim_by_hq("Corrupted Warfront")[0] == "Wynn"


def test_either_fruma_hq_is_the_fruma_claim_and_can_be_sniped():
    import json
    from Helpers.variables import claims
    routes = json.load(open("data/territories_verbose.json", encoding="utf-8"))
    externals = json.load(open("data/territory_externals.json", encoding="utf-8"))
    for hq in ("Fort Tericen", "Forts in Fall"):
        assert hq in tt.get_all_hq_territories()
        label, cfg = tt._get_claim_by_hq(hq)
        assert label == "Fruma"
        assert sorted(cfg["connections"]) == sorted(routes[hq]["Trading Routes"])
        # more than one external, or the snipe difficulty check can never pass
        assert len(externals[hq]) > 1
        assert not set(externals[hq]) & set(cfg["connections"])
    assert tt.claim_label("Wynn", claims["Wynn"]) == "Wynn"


def test_a_fruma_snipe_counts_when_the_defender_held_its_surroundings():
    import json
    externals = json.load(open("data/territory_externals.json", encoding="utf-8"))
    data = {t: {"guild": {"name": "Defender"}} for t in externals["Fort Tericen"]}
    assert tt._evaluate_hq_difficulty("Fort Tericen", "Defender", data)[0]
    assert not tt._evaluate_hq_difficulty("Fort Tericen", "Someone Else", data)[0]


@pytest.mark.parametrize("hq_at, sniped", [("Fort Tericen", True), ("Forts in Fall", False)])
def test_taking_a_fruma_spot_is_a_snipe_only_where_the_hq_stood(hq_at, sniped):
    import json
    routes = json.load(open("data/territories_verbose.json", encoding="utf-8"))
    capture = datetime.now(timezone.utc) - timedelta(minutes=1)
    earlier = (capture - timedelta(days=1)).isoformat()
    old = {name: _terr("Defender", "DEF", earlier, hq=name == hq_at) for name in routes}
    new = {**old, "Fort Tericen": _terr("Attacker", "ATK", capture.isoformat())}
    change = {"old": {"owner": "Defender", "acquired": earlier},
              "new": {"owner": "Attacker", "acquired": capture.isoformat()}}

    snipes = tt.find_recent_snipes({"Fort Tericen": change}, old, new)

    assert [s["territory"] for s in snipes] == (["Fort Tericen"] if sniped else [])


@pytest.mark.parametrize("owned, sniped", [(tt.MIN_DEFENDER_EXTERNALS, True), (tt.MIN_DEFENDER_EXTERNALS - 1, False)])
def test_a_snipe_needs_the_defender_to_hold_enough_externals(monkeypatch, owned, sniped):
    capture = datetime.now(timezone.utc) - timedelta(minutes=1)
    earlier = (capture - timedelta(days=1)).isoformat()
    monkeypatch.setattr(tt, "claims", {})
    monkeypatch.setattr(tt, "get_connections", lambda name: ["Gate"])
    monkeypatch.setattr(tt, "_TERRITORY_EXTERNALS_CACHE", {"Test HQ": ["Gate", *OUTER]})
    old = {name: _terr("Defender", "DEF", earlier) for name in ("Gate", *OUTER[:owned])}
    old["Test HQ"] = _terr("Defender", "DEF", earlier, hq=True)
    new = {**old, "Test HQ": _terr("Attacker", "ATK", capture.isoformat())}
    change = {"old": {"owner": "Defender", "acquired": earlier},
              "new": {"owner": "Attacker", "acquired": capture.isoformat()}}

    snipes = tt.find_recent_snipes({"Test HQ": change}, old, new)

    assert [s["territory"] for s in snipes] == (["Test HQ"] if sniped else [])
