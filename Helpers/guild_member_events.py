from datetime import timedelta
import json

from Helpers.logger import log, WARN
from Helpers.roster import uuid_key, _parse_joined

# Reports run ahead of the guild API by minutes. One the API still contradicts
# after this long was wrong, such as a nickname read as another player's name.
UNCONFIRMED_REPORT_LIMIT = timedelta(hours=2)


def reconcile_members(members, overrides, snapshot_at) -> tuple[list[dict], dict[str, bool]]:
    effective = {uuid_key(m['uuid']): dict(m) for m in members}
    matches = {}
    for override in overrides:
        key = uuid_key(override['uuid'])
        raw = effective.get(key)
        joined = _parse_joined(raw.get('joined')) if raw else None
        expected_join = override.get('joined_at')
        observed_at = override.get('observed_at', override['received_at'])
        superseded = joined is not None and joined > observed_at
        match = (raw is not None) == override['present']
        if raw and override['present']:
            match = match and raw.get('rank', '').lower() == (override['in_game_rank'] or '').lower()
            if expected_join:
                match = match and joined is not None and joined >= expected_join - timedelta(seconds=5)
        checked_at = override.get('checked_at')
        if snapshot_at > override['received_at'] and (checked_at is None or snapshot_at > checked_at):
            matches[key] = bool(match or superseded)
        if override['present']:
            member = raw or {'uuid': override['uuid'], 'contributed': 0, 'online': None, 'server': None}
            member.update(name=override['ign'], rank=override['in_game_rank'],
                          joined=override['joined_at'].isoformat() if override['joined_at'] else None)
            effective[key] = member
        else:
            effective.pop(key, None)
    return list(effective.values()), matches


def expired_overrides(overrides, matches, snapshot_at) -> list[dict]:
    return [o for o in overrides
            if matches.get(uuid_key(o['uuid'])) is False
            and snapshot_at - o['received_at'] >= UNCONFIRMED_REPORT_LIMIT]


def snapshot_members(cursor, members, snapshot_at) -> list[dict]:
    cursor.execute("SELECT pg_advisory_xact_lock(hashtext('guild-roster'))")
    cursor.execute("SELECT to_regclass('guild_roster_overrides') IS NOT NULL")
    if not cursor.fetchone()[0]:
        raise RuntimeError('Guild member event migration is missing')
    cursor.execute("""SELECT o.uuid::text,o.ign,o.present,o.in_game_rank,o.joined_at,e.received_at,e.observed_at,o.checked_at
                      FROM guild_roster_overrides o JOIN guild_member_events e ON e.id=o.event_id""")
    fields = ['uuid', 'ign', 'present', 'in_game_rank', 'joined_at', 'received_at', 'observed_at', 'checked_at']
    overrides = [dict(zip(fields, row)) for row in cursor.fetchall()]
    effective, matches = reconcile_members(members, overrides, snapshot_at)
    expired = expired_overrides(overrides, matches, snapshot_at)
    if expired:
        log(WARN, "Dropped guild reports the API never confirmed: "
            + ", ".join(o['ign'] for o in expired), context="guild_member_events")
        cursor.execute("DELETE FROM guild_roster_overrides WHERE uuid=ANY(%s::uuid[])",
                       ([o['uuid'] for o in expired],))
        overrides = [o for o in overrides if o not in expired]
        effective, matches = reconcile_members(members, overrides, snapshot_at)
    for key, match in matches.items():
        cursor.execute("""UPDATE guild_roster_overrides
                             SET checked_at=%s,matching_polls=CASE WHEN %s THEN matching_polls+1 ELSE 0 END
                           WHERE replace(uuid::text,'-','')=%s""", (snapshot_at, match, key))
    cursor.execute("DELETE FROM guild_roster_overrides WHERE matching_polls>=2 RETURNING uuid::text")
    released = {uuid_key(row[0]) for row in cursor.fetchall()}
    if released:
        by_uuid = {uuid_key(m['uuid']): m for m in effective if uuid_key(m['uuid']) not in released}
        by_uuid.update((uuid_key(m['uuid']), m) for m in members if uuid_key(m['uuid']) in released)
        effective = list(by_uuid.values())
    return effective


def confirm_api_ranks(cursor, members) -> None:
    cursor.execute("""UPDATE guild_roster r SET verified_in_game_rank=m.rank
                        FROM jsonb_to_recordset(%s::jsonb) AS m(uuid UUID, rank TEXT)
                       WHERE r.uuid=m.uuid""",
                   (json.dumps([{'uuid': m['uuid'], 'rank': m['rank']} for m in members]),))


def queue_snapshot_changes(cursor, previous, members, snapshot_at) -> None:
    cursor.execute("SELECT uuid::text FROM guild_roster_overrides")
    observed = {uuid_key(row[0]) for row in cursor.fetchall()}
    current = {uuid_key(m['uuid']): m for m in members}
    for key in previous.keys() | current.keys():
        if key in observed:
            continue
        old, new = previous.get(key), current.get(key)
        old_rank = old['rank'].upper() if old else None
        new_rank = new['rank'].upper() if new else None
        kind = 'join' if not old else 'departure' if not new else 'rank' if old_rank != new_rank else None
        if kind is None:
            continue
        member = new or old
        cursor.execute("""INSERT INTO guild_member_events(kind,uuid,ign,old_rank,new_rank,observed_at,source)
                          VALUES (%s,%s::uuid,%s,%s,%s,%s,'api_poll')""",
                       (kind, member['uuid'], member['name'], old_rank if kind == 'rank' else None,
                        new_rank if kind == 'rank' else None, snapshot_at))


def event_embed_text(event) -> tuple[str, str, str | None]:
    kind = event['kind']
    actor = event.get('actor')
    title = {'join': 'Guild Member Joined', 'leave': 'Guild Member Left', 'kick': 'Guild Member Kicked',
             'departure': 'Guild Member Departed', 'rank': 'Guild Rank Changed'}[kind]
    if kind == 'rank':
        detail = f"{event['old_rank'].title()} → {event['new_rank'].title()}"
    elif kind == 'departure':
        detail = 'Cause unknown'
    else:
        detail = ''
    return title, detail, actor
