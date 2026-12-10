"""Tome requests (TAQ-116, Helpers/tomes.py).

What matters here:

1. The rules match the old pinned post: war milestones 10/25/50/100 then
   every 50 more TAq wars; raid tomes 10 shells for the first four, 20
   after, counting raid tomes only.
2. A request can't take more than the member has earned or can afford, and
   counts what they have received, what is queued and any debt.
3. A raid request takes the shells in the same transaction, recorded as a
   shell transaction; however many are asked for, they all join the queue.
"""

import pytest

from Helpers import tomes

UUID = "11111111-2222-3333-4444-555555555555"
DISCORD = 170719819715313665


@pytest.mark.parametrize("wars, earned", [
    (0, 0), (9, 0), (10, 1), (24, 1), (25, 2), (50, 3), (99, 3), (100, 4),
    (149, 4), (150, 5), (3300, 68), (1050, 23), (17800, 358),
])
def test_war_milestones(wars, earned):
    assert tomes.war_tomes_earned(wars) == earned


def test_wars_needed_is_the_inverse_of_earned():
    for k in range(1, 400):
        need = tomes.wars_needed(k)
        assert tomes.war_tomes_earned(need) == k and tomes.war_tomes_earned(need - 1) == k - 1


def test_log_posts_keep_a_give_and_its_screenshots_together():
    from Commands.tomes import LINES_PER_POST, log_posts as grant_posts
    row = lambda i, keys: (i, "given", 1, "war", "Exec", f"M{i}", None, keys, "low", None, 0)
    big = [row(i, ["a.png"]) for i in range(LINES_PER_POST + 1)]
    plain = [row(100, []), row(101, [])]
    other = [row(200, ["b.png", "c.png"])]
    posts = grant_posts(big + plain + other)
    assert [(len(ids), keys) for ids, _, keys in posts] == [
        (LINES_PER_POST, ["a.png"]), (1, []), (2, []), (1, ["b.png", "c.png"])]
    assert sorted(i for ids, _, _ in posts for i in ids) == [r[0] for r in big + plain + other]


def test_log_lines_ping_the_member():
    from Commands.tomes import log_line
    row = lambda action, n, kind, shells, note: (1, action, n, kind, "Exec", "Mem", DISCORD, [], "medium", note, shells)
    assert log_line(row("requested", 3, "raid", 30, None)) == \
        f"\U0001F4DD <@{DISCORD}> (Mem) requested **3 shell tomes** at Medium priority (30 shells)."
    assert log_line(row("requested", 1, "war", 0, None)) == \
        f"\U0001F4DD <@{DISCORD}> (Mem) requested **1 war tome** at Medium priority."
    assert log_line(row("given", 1, "raid", 0, None)) == f"\U0001F4D8 <@{DISCORD}> (Mem) was given **1 shell tome** by Exec."
    assert log_line(row("cancelled", 2, "raid", 20, "by mistake")) == \
        f"\u274C <@{DISCORD}> (Mem): request for **2 shell tomes** was cancelled by Exec, 20 shells refunded. Reason: by mistake"
    assert log_line(row("cancelled", 2, "war", 0, None)) == \
        f"\u274C <@{DISCORD}> (Mem): request for **2 war tomes** was cancelled by Exec."


# The same table as queueText in TAq-Website/lib/tomes.test.ts: the two must agree,
# but for the preview writing a mention as @IGN.
QUEUE_ROWS = [
    ("Ann_1", 3, "very_high", "give_when_available", 101),
    ("Bob", 2, "very_high", "give_when_available", 102),
    ("Bob", 1, "high", "give_when_available", 102),
    ("Cy", 5, "high", "give_when_available", None),
    ("Dee", 4, "low", "give_when_full", 104),
    ("Eve", 20, "high", "last_resort", 105),
]
QUEUE_TEXT = """__**Give when available**__
\u2764\ufe0f <@101>: 3
\u2764\ufe0f <@102>: 2
\U0001F9E1 <@102>: 1
\U0001F9E1 `Cy`: 5

__**Give when full**__
\U0001F49A <@104>: 4

__**Give if no other option**__
\U0001F9E1 <@105>: 20"""


def test_queue_text_reads_in_serving_order_with_one_line_per_member_and_priority():
    assert tomes.queue_text(QUEUE_ROWS) == QUEUE_TEXT
    assert tomes.queue_text([]) == "Nothing is waiting."


def test_queue_text_counts_what_would_not_fit():
    rows = [(f"Member{i:04}", 2, "low", "give_when_available", None) for i in range(400)]
    text = tomes.queue_text(rows)
    assert len(text) <= tomes.QUEUE_TEXT_LIMIT
    shown = text.count("`") // 2
    assert text.endswith(f"\u2026and {400 - shown} more members ({(400 - shown) * 2} tomes)")
    assert text.startswith("__**Give when available**__")


def test_open_queue_serves_the_order_a_give_does_and_skips_who_a_give_skips(temp_db):
    c = temp_db.cursor
    other = "11111111-2222-3333-4444-666666666666"
    c.execute("INSERT INTO guild_roster (uuid, ign, in_game_rank) VALUES (%s, 'x', 'recruit')", (UUID,))
    for ign, uuid, priority, bucket, status, count, given, age in (
        ("late", UUID, "low", "give_when_full", "open", 1, 0, 1),
        ("low", UUID, "low", "give_when_available", "open", 1, 0, 2),
        ("newer", UUID, "high", "give_when_available", "open", 3, 1, 3),
        ("older", UUID, "high", "give_when_available", "open", 1, 0, 4),
        ("sleeping", UUID, "high", "dormant", "open", 1, 0, 5),
        ("left", other, "high", "give_when_available", "open", 1, 0, 6),
        ("done", UUID, "high", "give_when_available", "done", 1, 1, 7),
    ):
        c.execute(
            """INSERT INTO tome_requests (uuid, ign, kind, count, given, priority, bucket, status, created_at)
               VALUES (%s, %s, 'war', %s, %s, %s, %s, %s, NOW() - %s * INTERVAL '1 hour')""",
            (uuid, ign, count, given, priority, bucket, status, age))
    assert [(r[0], r[1]) for r in tomes.open_queue(c)] == [("older", 1), ("newer", 2), ("low", 1), ("late", 1)]


def _live_job(rev=1, ids=(5,)):
    from Tasks.publish_bot_panels import PanelJob
    return PanelJob(rev_id=9, rev_number=rev, panel_id=1, slug="tomes", content={"messages": []},
                    channel_id=7, adopt_message_ids=[], panel_channel_id=7, panel_message_ids=list(ids))


def test_a_live_panel_is_redrawn_only_when_its_value_changes(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from Tasks import publish_bot_panels as pub

    shown = {"tome_queue": "a"}
    monkeypatch.setattr(pub, "_live_panels", lambda: [_live_job()])
    monkeypatch.setattr(pub, "load_panel_values", lambda: dict(shown))
    saved = []
    monkeypatch.setattr(pub, "_save_live_messages", lambda *a: saved.append(a))
    cog = pub.PublishBotPanels(None)
    cog._publish = AsyncMock(return_value=(7, [5], []))

    asyncio.run(cog._refresh_live())
    asyncio.run(cog._refresh_live())
    assert cog._publish.await_count == 1 and saved == []

    shown["tome_queue"] = "b"
    cog._publish = AsyncMock(return_value=(7, [6], []))  # a message was deleted, so it posted afresh
    asyncio.run(cog._refresh_live())
    assert cog._publish.await_count == 1 and saved == [(1, 7, [6])]


def test_a_failed_redraw_is_tried_again_and_logged_once(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from Tasks import publish_bot_panels as pub

    monkeypatch.setattr(pub, "_live_panels", lambda: [_live_job()])
    monkeypatch.setattr(pub, "load_panel_values", lambda: {"tome_queue": "a"})
    logged = []
    monkeypatch.setattr(pub, "log", lambda *a, **k: logged.append(a))
    cog = pub.PublishBotPanels(None)
    cog._publish = AsyncMock(side_effect=pub.PanelError("nope"))
    asyncio.run(cog._refresh_live())
    asyncio.run(cog._refresh_live())
    assert cog._publish.await_count == 2 and len(logged) == 1

    cog._publish = AsyncMock(return_value=(7, [5], []))
    asyncio.run(cog._refresh_live())
    asyncio.run(cog._refresh_live())
    assert cog._publish.await_count == 1 and cog._live_errors == {}


def test_picked_priority_stays_showing_in_the_dropdown():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from Commands.tomes import ConfirmView, _Request

    async def pick():
        req = _Request(UUID, 1, "x", 500, None)
        req.kind, req.count = "war", 1
        view = ConfirmView(req)
        interaction = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock()))
        select = SimpleNamespace(values=["medium"], options=view.priority.options)
        await ConfirmView.priority(view, select, interaction)
        await ConfirmView.priority(view, SimpleNamespace(values=["high"], options=view.priority.options), interaction)
        return [o.value for o in view.priority.options if o.default], view.confirm.disabled

    assert asyncio.run(pick()) == (["high"], False)


def test_shell_tomes_are_called_that_where_members_see_them():
    from Commands.tomes import _Request, grant_line
    assert "2 shell tomes" in grant_line(2, "raid", "x", None, None)
    req = _Request(UUID, 1, "x", 500, tomes.Standing(500, 0, 0, 0, 0, 100))
    req.kind, req.count = "raid", 1
    assert req.cost_line() == "**1 shell tome** for **10 shells**"
    assert req.queued_line().startswith("\u2705 Queued **1 shell tome** for **10 shells**. When you are given")
    req.kind, req.count = "war", 3
    assert req.queued_line() == ("\u2705 Queued **3 war tomes**. When you are given the tomes in-game, you will be pinged "
                                 "in the tome log channel. Claim them from the guild rewards menu.")


def test_raid_prices_count_raid_tomes_only():
    assert [tomes.raid_tome_price(k) for k in range(1, 7)] == [10, 10, 10, 10, 20, 20]
    assert tomes.raid_tomes_cost(0, 4) == 40
    assert tomes.raid_tomes_cost(3, 2) == 30  # the 4th at 10, the 5th at 20
    assert tomes.raid_tomes_cost(10, 1) == 20


def test_standing_maths():
    s = tomes.Standing(wars=160, war_received=3, war_queued=1, raid_received=3, raid_queued=0, shells=45)
    assert s.war_earned == 5 and s.war_available == 1
    assert s.next_war_tome_at == 200
    assert s.next_raid_price == 10
    assert s.raid_affordable == 2  # the 4th at 10 and the 5th at 20; a 6th would make 50
    debt = tomes.Standing(wars=60, war_received=5, war_queued=0, raid_received=0, raid_queued=0, shells=0)
    assert debt.war_available == 0 and debt.next_war_tome_at == 200  # 5 received, so the 6th milestone


def _shells(db, balance):
    db.cursor.execute('INSERT INTO shells ("user", shells, balance, ign) VALUES (%s, %s, %s, %s)',
                      (str(DISCORD), balance, balance, "Thundderr"))


def _in_guild(db, uuid=UUID):
    db.cursor.execute("INSERT INTO guild_roster (uuid, ign, in_game_rank) VALUES (%s, 'x', 'recruit') ON CONFLICT DO NOTHING", (uuid,))


def _ask(db, kind, count, wars=None, priority="medium"):
    _in_guild(db)
    return tomes.request_tomes(db, uuid=UUID, discord_id=DISCORD, ign="Thundderr",
                               kind=kind, count=count, priority=priority, wars=wars)


def test_war_request_respects_what_is_earned_received_and_queued(temp_db):
    temp_db.cursor.execute(
        "INSERT INTO tome_events (uuid, action, kind, count) VALUES (%s, 'given', 'war', 2), (%s, 'debt', 'war', 1)",
        (UUID, UUID))
    _shells(temp_db, 0)
    with pytest.raises(tomes.TomeError, match="You can request 1 war tome"):
        _ask(temp_db, "war", 2, wars=100)  # 4 earned - 3 received
    made = _ask(temp_db, "war", 1, wars=100)
    assert made["shells"] == 0
    with pytest.raises(tomes.TomeError, match="You can request 0"):
        _ask(temp_db, "war", 1, wars=100)
    with pytest.raises(tomes.TomeError, match="hidden"):
        _ask(temp_db, "war", 1, wars=None)


def test_raid_request_takes_the_shells_and_records_them(temp_db):
    _shells(temp_db, 60)
    temp_db.cursor.execute("INSERT INTO tome_events (uuid, action, kind, count) VALUES (%s, 'given', 'raid', 3)", (UUID,))
    with pytest.raises(tomes.TomeError, match="cost 70 shells and you have 60"):
        _ask(temp_db, "raid", 4)  # 10 + 20 + 20 + 20
    made = _ask(temp_db, "raid", 3)  # 10 + 20 + 20
    assert made["shells"] == 50
    temp_db.cursor.execute('SELECT balance FROM shells WHERE "user" = %s', (str(DISCORD),))
    assert temp_db.cursor.fetchone()[0] == 10
    temp_db.cursor.execute("SELECT delta_balance, source FROM shell_transactions")
    assert temp_db.cursor.fetchall() == [(-50, "tome_request")]
    temp_db.cursor.execute("SELECT action, kind, count FROM tome_events WHERE action = 'requested'")
    assert temp_db.cursor.fetchall() == [("requested", "raid", 3)]
    temp_db.cursor.execute("SELECT log_type FROM audit_log")
    assert temp_db.cursor.fetchall() == [("tome",)]


def test_a_request_of_any_size_joins_the_queue_whole(temp_db):
    _shells(temp_db, 0)
    made = _ask(temp_db, "war", 120, wars=tomes.wars_needed(125))
    assert made["count"] == 120
    temp_db.cursor.execute("SELECT bucket, count FROM tome_requests WHERE id = %s", (made["id"],))
    assert temp_db.cursor.fetchone() == ("give_when_available", 120)


def test_war_tomes_count_taq_wars_only(temp_db):
    c = temp_db.cursor
    # 1000 wars elsewhere first, 40 in a first stint, 500 elsewhere, then the current stint from 1540.
    c.execute(
        "INSERT INTO membership_stints (uuid, joined_at, left_at, wars_on_join, wars_on_leave, source) VALUES"
        " (%s::uuid, '2025-08-01T00:00:00Z', '2025-09-01T00:00:00Z', 1000, 1040, 'backfill'),"
        " (%s::uuid, '2026-01-01T00:00:00Z', NULL, 1540, NULL, 'live')",
        (UUID, UUID),
    )
    c.execute("INSERT INTO player_activity (uuid, playtime, wars, snapshot_date) VALUES (%s::uuid, 0, 1590, '2026-03-01')", (UUID,))
    assert tomes.taq_wars_for(c, UUID, 1600) == 100
    # Hidden now: the open stint runs to the bot's last reading.
    assert tomes.taq_wars_for(c, UUID, None) == 90
    assert tomes.war_tomes_earned(tomes.taq_wars_for(c, UUID, 1600)) == 4
    assert tomes.taq_wars_for(c, "11111111-2222-3333-4444-666666666666", 1600) is None


def test_a_member_who_is_not_in_the_guild_cant_request(temp_db):
    _shells(temp_db, 100)
    with pytest.raises(tomes.TomeError, match="in the guild"):
        tomes.request_tomes(temp_db, uuid=UUID, discord_id=DISCORD, ign="x", kind="raid", count=1, priority="low", wars=None)
    temp_db.cursor.execute('SELECT balance FROM shells WHERE "user" = %s', (str(DISCORD),))
    assert temp_db.cursor.fetchone()[0] == 100


def _buckets(db):
    db.cursor.execute("SELECT ign, bucket, left_from FROM tome_requests ORDER BY id")
    return db.cursor.fetchall()


def test_leaving_makes_requests_dormant_and_returning_puts_them_back(temp_db):
    c, other = temp_db.cursor, "11111111-2222-3333-4444-666666666666"
    _in_guild(temp_db, other)
    for ign, uuid, bucket in (("a", UUID, "give_when_available"), ("b", UUID, "give_when_full"), ("stays", other, "give_when_available"), ("by_hand", other, "dormant")):
        c.execute("INSERT INTO tome_requests (uuid, ign, kind, count, priority, bucket) VALUES (%s, %s, 'war', 1, 'low', %s)", (uuid, ign, bucket))
    c.execute("INSERT INTO tome_requests (uuid, ign, kind, count, priority, bucket, status) VALUES (%s, 'done', 'war', 1, 'low', 'give_when_available', 'done')", (UUID,))

    assert tomes.sync_membership(temp_db) == (2, 0)  # UUID was never in the roster
    assert _buckets(temp_db)[:2] == [("a", "dormant", "give_when_available"), ("b", "dormant", "give_when_full")]
    assert tomes.sync_membership(temp_db) == (0, 0)
    c.execute("SELECT note FROM tome_events WHERE action = 'moved'")
    assert {r[0] for r in c.fetchall()} == {"give_when_available -> dormant (left the guild)", "give_when_full -> dormant (left the guild)"}

    _in_guild(temp_db)
    assert tomes.sync_membership(temp_db) == (0, 2)
    assert _buckets(temp_db) == [("a", "give_when_available", None), ("b", "give_when_full", None), ("stays", "give_when_available", None),
                                 ("by_hand", "dormant", None), ("done", "give_when_available", None)]


def test_an_empty_roster_moves_nobody(temp_db):
    temp_db.cursor.execute("INSERT INTO tome_requests (uuid, ign, kind, count, priority) VALUES (%s, 'a', 'war', 1, 'low')", (UUID,))
    assert tomes.sync_membership(temp_db) == (0, 0)
    assert _buckets(temp_db) == [("a", "give_when_available", None)]


def test_bad_input_is_refused(temp_db):
    _shells(temp_db, 100)
    for kind, count, priority, msg in (("aspect", 1, "low", "war tomes or shell"), ("war", 0, "low", "at least one"),
                                       ("raid", 1, "urgent", "priority")):
        with pytest.raises(tomes.TomeError, match=msg):
            _ask(temp_db, kind, count, wars=500, priority=priority)


def test_request_button_is_a_panel_action_and_the_grant_log_reads_well():
    from Commands.generate import PANEL_ACTIONS
    from Commands.tomes import TOME_REQUEST_BUTTON_ID, TomeRequestView, grant_line
    assert PANEL_ACTIONS[TOME_REQUEST_BUTTON_ID].label == "Request tomes"
    assert TomeRequestView.__view_children_items__  # the persistent button exists
    assert grant_line(3, "war", "Thundderr", 170719819715313665, "Kenji121") == \
        "\U0001F4D8 <@170719819715313665> (Thundderr) was given **3 war tomes** by Kenji121."
    assert grant_line(1, None, "OldMember", None, None) == "\U0001F4D8 OldMember was given **1 tome**."


def test_very_low_is_served_and_listed_after_low(temp_db):
    assert tomes.PRIORITIES['very_low'][:2] == ('Very Low', '\U0001FA76')
    c = temp_db.cursor
    _in_guild(temp_db)
    for ign, priority, age in (('vl', 'very_low', 3), ('lo', 'low', 1), ('hi', 'high', 2)):
        c.execute("""INSERT INTO tome_requests (uuid, ign, kind, count, priority, created_at)
                     VALUES (%s, %s, 'war', 1, %s, NOW() - %s * INTERVAL '1 hour')""", (UUID, ign, priority, age))
    assert [r[0] for r in tomes.open_queue(c)] == ['hi', 'lo', 'vl']
    text = tomes.queue_text(tomes.open_queue(c))
    assert text.index('`lo`') < text.index('`vl`') and '\U0001FA76 `vl`' in text
    made = _ask(temp_db, 'war', 1, wars=tomes.wars_needed(10), priority='very_low')
    c.execute('SELECT priority FROM tome_requests WHERE id = %s', (made['id'],))
    assert c.fetchone()[0] == 'very_low'


def test_every_other_priority_is_offered():
    assert tomes.other_priorities("medium") == ["very_low", "low", "high", "very_high"]
    assert tomes.other_priorities("very_low") == ["low", "medium", "high", "very_high"]


def _requests(db):
    db.cursor.execute("SELECT id, kind, count, given, priority, shells_spent, created_at FROM tome_requests ORDER BY id")
    return db.cursor.fetchall()


def _move(db, from_priority, count, to_priority):
    return tomes.move_tomes(db, uuid=UUID, discord_id=DISCORD, ign="Thundderr",
                            from_priority=from_priority, count=count, to_priority=to_priority)


def test_totals_add_up_a_members_requests_by_priority(temp_db):
    _shells(temp_db, 100)
    _ask(temp_db, "raid", 3, priority="medium")
    _ask(temp_db, "raid", 1, priority="medium")
    _ask(temp_db, "war", 2, wars=100, priority="high")
    assert tomes.priority_totals(temp_db.cursor, UUID) == [("high", 2), ("medium", 4)]


def test_moving_a_whole_priority_just_changes_it(temp_db):
    _shells(temp_db, 100)
    a = _ask(temp_db, "raid", 3, priority="medium")["id"]
    b = _ask(temp_db, "raid", 1, priority="medium")["id"]
    assert _move(temp_db, "medium", 4, "very_high") == 4
    assert [(r[0], r[2], r[4]) for r in _requests(temp_db)] == [(a, 3, "very_high"), (b, 1, "very_high")]
    c = temp_db.cursor
    c.execute("SELECT request_id, note FROM tome_events WHERE action = 'moved' ORDER BY request_id")
    assert c.fetchall() == [(a, "Medium to Very High priority"), (b, "Medium to Very High priority")]
    c.execute("SELECT action FROM audit_log ORDER BY id DESC LIMIT 1")
    assert c.fetchone()[0] == "Moved 4 of Thundderr's tomes from Medium to Very High priority"


def test_moving_part_takes_the_newest_first_and_splits_keeping_age_and_shells(temp_db):
    _shells(temp_db, 100)
    old = _ask(temp_db, "raid", 3, priority="medium")   # tomes 1-3: 10 + 10 + 10
    new = _ask(temp_db, "raid", 2, priority="medium")   # tomes 4-5: 10 + 20
    c = temp_db.cursor
    c.execute("UPDATE tome_requests SET created_at = NOW() - INTERVAL '2 days' WHERE id = %s", (old["id"],))
    assert _move(temp_db, "medium", 3, "high") == 3     # all of the newer request, then 1 of the older
    rows = {r[0]: r for r in _requests(temp_db)}
    assert rows[new["id"]][2:6] == (2, 0, "high", 30)
    assert rows[old["id"]][2:6] == (2, 0, "medium", 20)
    split = [r for rid, r in rows.items() if rid not in (old["id"], new["id"])]
    assert len(split) == 1 and split[0][1:6] == ("raid", 1, 0, "high", 10)
    assert split[0][6] == rows[old["id"]][6]            # keeps its place in the queue
    # every part still refunds what was paid for it
    assert sum(tomes.raid_refund(r[2], r[3], r[5]) for r in rows.values()) == 60
    c.execute("SELECT note FROM tome_events WHERE action = 'moved' AND request_id = %s", (old["id"],))
    assert c.fetchone()[0] == f"1 of 3 tomes split off to request #{split[0][0]}, Medium to High priority"
    assert tomes.priority_totals(c, UUID) == [("high", 3), ("medium", 2)]


def test_a_partly_given_request_splits_only_what_is_left(temp_db):
    _shells(temp_db, 100)
    made = _ask(temp_db, "raid", 3, priority="low")     # 30 shells
    temp_db.cursor.execute("UPDATE tome_requests SET given = 1 WHERE id = %s", (made["id"],))
    _move(temp_db, "low", 1, "very_low")
    rows = _requests(temp_db)
    assert [r[2:6] for r in rows] == [(2, 1, "low", 20), (1, 0, "very_low", 10)]
    assert sum(tomes.raid_refund(r[2], r[3], r[5]) for r in rows) == 20


def test_moves_that_cant_happen_are_refused(temp_db):
    _ask(temp_db, "war", 2, wars=100, priority="low")
    with pytest.raises(tomes.TomeError, match="different priority"):
        _move(temp_db, "low", 1, "low")
    with pytest.raises(tomes.TomeError, match="Pick a priority"):
        _move(temp_db, "urgent", 1, "low")
    with pytest.raises(tomes.TomeError, match="You have 2 tomes at Low"):
        _move(temp_db, "low", 3, "high")
    with pytest.raises(tomes.TomeError, match="You have 0 tomes at High"):
        _move(temp_db, "high", 1, "low")
    with pytest.raises(tomes.TomeError, match="at least one"):
        _move(temp_db, "low", 0, "high")
    assert [r[4] for r in _requests(temp_db)] == ["low"]


def test_priority_button_asks_the_priority_then_one_form_of_dropdowns():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from Commands.generate import PANEL_ACTIONS
    from Commands.tomes import TOME_PRIORITY_BUTTON_ID, FromPriorityView, MoveModal, TomePriorityView, _Move

    assert PANEL_ACTIONS[TOME_PRIORITY_BUTTON_ID].label == "Change priority"
    assert TomePriorityView.__view_children_items__

    def picked(item, value):  # what a submitted form hands back
        if isinstance(item, discord.ui.Select):
            item._interaction, item._selected_values = SimpleNamespace(data={}), [value]
        else:
            item.value = value

    async def walk():
        move = _Move(UUID, DISCORD, "x", [("very_high", 30), ("high", 1), ("medium", 4)])
        view = FromPriorityView(move)
        labels = [o.label for o in view.source.options]
        response = SimpleNamespace(send_modal=AsyncMock())
        await FromPriorityView.source(view, SimpleNamespace(values=["medium"]), SimpleNamespace(response=response))
        form = response.send_modal.await_args.args[0]
        counts = [o.value for o in form.count_input.options]
        targets = [o.value for o in form.target_input.options]
        picked(form.count_input, "3")
        three = form.picked_count()

        move.source = "high"
        single = MoveModal(move)
        move.source = "very_high"
        typed = MoveModal(move)
        checks = []
        for raw in ("12", "31", "0", "x"):
            picked(typed.count_input, raw)
            checks.append(typed.picked_count())
        return (labels, isinstance(form, MoveModal), counts, targets, three,
                single.count_input, single.picked_count(), isinstance(typed.count_input, discord.ui.InputText), checks)

    assert asyncio.run(walk()) == (
        ["Very High: 30 tomes", "High: 1 tome", "Medium: 4 tomes"], True,
        ["1", "2", "3", "4"], ["very_low", "low", "high", "very_high"], 3,
        None, 1, True, [12, None, None, None],
    )


def test_a_move_is_posted_once_however_many_requests_it_touches(temp_db):
    _shells(temp_db, 100)
    _ask(temp_db, "raid", 3, priority="medium")
    _ask(temp_db, "raid", 2, priority="medium")
    _move(temp_db, "medium", 3, "high")  # all of one request, part of the other: three events
    c = temp_db.cursor
    c.execute("SELECT count, announced_at FROM tome_events WHERE action = 'moved' ORDER BY id")
    events = c.fetchall()
    assert len(events) == 3 and sorted(n for n, _ in events) == [0, 0, 3]
    assert all(at is None for _, at in events)


def test_the_tome_log_reads_a_move_well():
    from Commands.tomes import log_line, move_line
    assert move_line(3, "Thundderr", 170719819715313665, "Medium to High priority") == \
        "↕️ <@170719819715313665> (Thundderr) moved **3 tomes** from Medium to High priority."
    assert move_line(1, "Old_Member", None, "1 of 3 tomes split off to request #9, Low to Very Low priority") == \
        "↕️ Old\_Member moved **1 tome** from Low to Very Low priority."
    row = (1, "moved", 2, None, "Thundderr", "Thundderr", 170719819715313665, [], None, "High to Low priority", 0)
    assert log_line(row).endswith("moved **2 tomes** from High to Low priority.")


def test_an_action_and_the_loop_posting_together_post_each_event_once(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import Commands.tomes as cmd

    stamped, sent = set(), []
    row = (1, "moved", 2, None, "x", "x", None, [], None, "High to Low priority", 0)

    def unannounced():
        return 5, [] if 1 in stamped else [row]

    async def send(text, **_):
        await asyncio.sleep(0.01)  # the other poster runs meanwhile
        sent.append(text)

    monkeypatch.setattr(cmd, "_unannounced", unannounced)
    monkeypatch.setattr(cmd, "_stamp", lambda ids: stamped.update(ids))
    monkeypatch.setattr(cmd, "_screenshot_files", lambda keys: [])
    channel = SimpleNamespace(send=send)

    async def both():
        cog = cmd.Tomes(SimpleNamespace(get_channel=lambda _: channel))
        panels = SimpleNamespace(refresh_live_now=AsyncMock())
        client = SimpleNamespace(get_cog=lambda name: {"Tomes": cog, "PublishBotPanels": panels}.get(name))
        await asyncio.gather(cog.post_log(), cmd.post_log_now(client))
        return panels.refresh_live_now.await_count

    assert asyncio.run(both()) == 1  # the member's action redraws the queue panel too
    assert sent == ["↕️ x moved **2 tomes** from High to Low priority."]
