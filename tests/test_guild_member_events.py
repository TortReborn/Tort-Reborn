from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from Helpers.guild_member_events import (
    event_embed_text, expired_overrides, queue_snapshot_changes, reconcile_members, snapshot_members,
)

UUID = '00000000-0000-0000-0000-000000000001'
NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
JOINED = NOW - timedelta(days=30)


def member(rank='captain'):
    return {'uuid': UUID, 'name': 'Member', 'rank': rank, 'joined': JOINED.isoformat(), 'contributed': 5}


def override(present=True, rank='strategist'):
    return {'uuid': UUID, 'ign': 'Member', 'present': present, 'in_game_rank': rank,
            'joined_at': JOINED, 'received_at': NOW}


def test_stale_poll_cannot_reverse_a_promotion():
    effective, matches = reconcile_members([member()], [override()], NOW + timedelta(seconds=5))
    assert effective[0]['rank'] == 'strategist'
    assert effective[0]['contributed'] == 5
    assert not matches[UUID.replace('-', '')]


def test_stale_poll_cannot_restore_a_kicked_member():
    effective, matches = reconcile_members([member()], [override(False, None)], NOW + timedelta(minutes=5))
    assert effective == []
    assert not matches[UUID.replace('-', '')]


def test_a_response_started_before_the_observation_cannot_confirm_it():
    _, matches = reconcile_members([member('strategist')], [override()], NOW - timedelta(seconds=1))
    assert UUID.replace('-', '') not in matches


def test_a_poll_already_counted_by_the_api_is_not_counted_again():
    event = override()
    event['checked_at'] = NOW + timedelta(seconds=5)
    _, matches = reconcile_members([member('strategist')], [event], event['checked_at'])
    assert UUID.replace('-', '') not in matches


def test_an_older_mismatching_poll_does_not_reset_a_confirmation():
    event = override()
    event['checked_at'] = NOW + timedelta(seconds=5)
    _, matches = reconcile_members([member()], [event], NOW + timedelta(seconds=1))
    assert UUID.replace('-', '') not in matches


def test_a_newer_matching_poll_can_confirm_after_an_api_read():
    event = override()
    event['checked_at'] = NOW + timedelta(seconds=5)
    _, matches = reconcile_members([member('strategist')], [event], NOW + timedelta(seconds=10))
    assert matches[UUID.replace('-', '')]


def test_a_later_matching_response_can_confirm_the_override():
    _, matches = reconcile_members([member('strategist')], [override()], NOW + timedelta(seconds=1))
    assert matches[UUID.replace('-', '')]


def test_join_notice_latency_does_not_prevent_confirmation():
    event = override(True, 'recruit')
    event['joined_at'] = NOW
    raw = member('recruit')
    raw['joined'] = (NOW - timedelta(seconds=1)).isoformat()
    _, matches = reconcile_members([raw], [event], NOW + timedelta(seconds=10))
    assert matches[UUID.replace('-', '')]


def test_new_join_survives_an_absent_api_member_and_is_json_serializable():
    import json
    event = override(True, 'recruit')
    event['joined_at'] = NOW
    effective, _ = reconcile_members([], [event], NOW + timedelta(seconds=5))
    assert effective[0]['name'] == 'Member' and effective[0]['rank'] == 'recruit'
    assert json.loads(json.dumps(effective))[0]['joined'] == NOW.isoformat()


def test_old_membership_cannot_confirm_a_rejoin_notice():
    event = override(True, 'recruit')
    event['joined_at'] = NOW
    effective, matches = reconcile_members([member('recruit')], [event], NOW + timedelta(seconds=5))
    assert not matches[UUID.replace('-', '')]
    assert effective[0]['joined'] == NOW.isoformat()


def test_a_genuine_newer_join_can_retire_a_kick_tombstone():
    raw = member('recruit')
    raw['joined'] = (NOW + timedelta(minutes=1)).isoformat()
    _, matches = reconcile_members([raw], [override(False, None)], NOW + timedelta(minutes=2))
    assert matches[UUID.replace('-', '')]


def test_departure_is_not_presented_as_a_voluntary_leave():
    title, detail, actor = event_embed_text({'kind': 'departure'})
    assert title == 'Guild Member Departed'
    assert 'unknown' in detail and actor is None


def test_kick_preserves_the_actor():
    assert event_embed_text({'kind': 'kick', 'actor': 'Chief'}) == ('Guild Member Kicked', '', 'Chief')


def test_same_rank_notice_is_a_rank_assignment():
    title, detail, _ = event_embed_text({'kind': 'rank', 'old_rank': 'CAPTAIN', 'new_rank': 'CAPTAIN'})
    assert title == 'Guild Rank Changed' and detail == 'Captain → Captain'


def test_a_client_override_is_not_announced_again_as_a_poll_event():
    cursor = Mock()
    cursor.fetchall.return_value = [(UUID,)]
    previous = {UUID.replace('-', ''): member()}
    queue_snapshot_changes(cursor, previous, [member('strategist')], NOW)
    assert not any('INSERT INTO guild_member_events' in call.args[0] for call in cursor.execute.call_args_list)


def test_a_rank_change_without_an_override_still_creates_a_poll_event():
    cursor = Mock()
    cursor.fetchall.return_value = []
    previous = {UUID.replace('-', ''): member()}
    queue_snapshot_changes(cursor, previous, [member('strategist')], NOW)
    inserted = [call.args[1] for call in cursor.execute.call_args_list if 'INSERT INTO guild_member_events' in call.args[0]]
    assert inserted == [('rank', UUID, 'Member', 'CAPTAIN', 'STRATEGIST', NOW)]


def test_a_report_the_api_never_confirms_is_dropped():
    event = {**override(), 'ign': 'Stranger', 'joined_at': None}
    for age, dropped in ((timedelta(minutes=30), []), (timedelta(hours=2), [event])):
        _, matches = reconcile_members([], [event], NOW + age)
        assert expired_overrides([event], matches, NOW + age) == dropped


def test_dropping_an_unconfirmed_report_takes_the_stranger_off_the_roster():
    cursor = Mock()
    cursor.fetchone.return_value = (True,)
    cursor.fetchall.side_effect = [[(UUID, 'Stranger', True, 'strategist', None, NOW, NOW, None)], []]
    assert snapshot_members(cursor, [], NOW + timedelta(hours=3)) == []
    assert any('WHERE uuid=ANY' in call.args[0] and call.args[1] == ([UUID],) for call in cursor.execute.call_args_list)
