"""Resolves logged guild wars into won or lost once territory ownership moves.

The Verge client can only read the tower boss bar, which tags the defender by
prefix, so every war lands as 'pending' with no guild name. A capture by The
Aquarium within minutes of a war ending is that war's result, and the exchange
supplies what the client cannot see: the defender's full name and whether the
territory was their headquarters.

Captures are confirmed as the tracker sees them. The sweep is the catch-up for
wars whose capture the bot never saw live, and the only way a loss is ever
recorded - losing a war changes nothing about who owns the territory.
"""

import datetime
from dataclasses import dataclass

from Helpers.database import DB
from Helpers.logger import ERROR, INFO, log

TAQ_GUILD_NAME = "The Aquarium"
CAPTURE_LAG_MS = 180_000
CAPTURE_SKEW_MS = 60_000
SWEEP_GRACE_MS = 600_000


@dataclass
class WarCapture:
    territory: str
    defender_guild: str
    defender_prefix: str
    defender_hq: bool
    captured_at: datetime.datetime


def acquired_time(value) -> datetime.datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(value).rstrip("Z"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def captures_from_changes(owner_changes: dict, previous: dict) -> list[WarCapture]:
    captures = []
    for territory, change in (owner_changes or {}).items():
        new_info = change.get("new") or {}
        old_info = change.get("old") or {}
        if new_info.get("owner") != TAQ_GUILD_NAME:
            continue
        captured_at = acquired_time(new_info.get("acquired"))
        defender = old_info.get("owner")
        prefix = old_info.get("prefix")
        if not captured_at or not defender or not prefix:
            continue
        captures.append(WarCapture(
            territory=territory,
            defender_guild=defender,
            defender_prefix=prefix,
            defender_hq=bool((previous.get(territory) or {}).get("hq")),
            captured_at=captured_at,
        ))
    return captures


def capture_matches_war(captured_at: datetime.datetime, ended_at_ms: int) -> bool:
    captured_ms = int(captured_at.timestamp() * 1000)
    return captured_ms - CAPTURE_LAG_MS <= ended_at_ms <= captured_ms + CAPTURE_SKEW_MS


def confirm_captures(owner_changes: dict, previous: dict) -> int:
    captures = captures_from_changes(owner_changes, previous)
    if not captures:
        return 0

    db = None
    confirmed = 0
    try:
        db = DB()
        db.connect()
        for capture in captures:
            captured_ms = int(capture.captured_at.timestamp() * 1000)
            db.cursor.execute("""
                UPDATE guild_wars SET
                    outcome = 'won',
                    captured_at = %s,
                    confirmed_at = now(),
                    defender_guild = coalesce(defender_guild, %s),
                    defender_hq = coalesce(defender_hq, %s),
                    updated_at = now()
                WHERE id = (
                    SELECT id FROM guild_wars
                    WHERE territory = %s AND defender_prefix = %s AND outcome = 'pending'
                      AND ended_at BETWEEN %s AND %s
                    ORDER BY abs(ended_at - %s)
                    LIMIT 1
                )
            """, (
                capture.captured_at, capture.defender_guild, capture.defender_hq,
                capture.territory, capture.defender_prefix,
                captured_ms - CAPTURE_LAG_MS, captured_ms + CAPTURE_SKEW_MS,
                captured_ms,
            ))
            if db.cursor.rowcount:
                confirmed += db.cursor.rowcount
                log(INFO, f"War on {capture.territory} vs {capture.defender_guild} won",
                    context="war_log")
        db.connection.commit()
    except Exception as e:
        log(ERROR, f"Failed to confirm war captures: {e}", context="war_log")
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass
    return confirmed


def sweep_outcome(war_ended_at_ms: int, exchanged_at, territory_info: dict | None):
    if exchanged_at and capture_matches_war(exchanged_at, war_ended_at_ms):
        return "won", exchanged_at
    info = territory_info or {}
    owner = (info.get("guild") or {}).get("name")
    if owner != TAQ_GUILD_NAME:
        return ("lost", None) if owner else ("unconfirmed", None)
    acquired = acquired_time(info.get("acquired"))
    if acquired and capture_matches_war(acquired, war_ended_at_ms):
        return "won", acquired
    return "unconfirmed", None


def sweep_pending(territories: dict, now_ms: int | None = None) -> dict:
    cutoff = (now_ms or int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)) - SWEEP_GRACE_MS
    resolved = {}

    db = None
    try:
        db = DB()
        db.connect()
        # A win can outlive the territory: the exchange log still holds the capture after the
        # territory has flipped back, which current ownership no longer shows.
        db.cursor.execute("""
            SELECT w.id::text, w.territory, w.ended_at, e.exchange_time, e.defender_name
            FROM guild_wars w
            LEFT JOIN LATERAL (
                SELECT exchange_time, defender_name FROM territory_exchanges
                WHERE territory = w.territory AND attacker_name = %s
                  AND extract(epoch FROM exchange_time) * 1000
                      BETWEEN w.ended_at - %s AND w.ended_at + %s
                ORDER BY abs(extract(epoch FROM exchange_time) * 1000 - w.ended_at)
                LIMIT 1
            ) e ON true
            WHERE w.outcome = 'pending' AND w.ended_at < %s
        """, (TAQ_GUILD_NAME, CAPTURE_SKEW_MS, CAPTURE_LAG_MS, cutoff))
        pending = db.cursor.fetchall()
        for war_id, territory, ended_at, exchanged_at, defender in pending:
            outcome, captured_at = sweep_outcome(
                ended_at, exchanged_at, (territories or {}).get(territory))
            db.cursor.execute("""
                UPDATE guild_wars
                SET outcome = %s, captured_at = coalesce(captured_at, %s),
                    defender_guild = coalesce(defender_guild, %s),
                    confirmed_at = now(), updated_at = now()
                WHERE id = %s::uuid AND outcome = 'pending'
            """, (outcome, captured_at, defender if outcome == "won" else None, war_id))
            if db.cursor.rowcount:
                resolved[outcome] = resolved.get(outcome, 0) + 1
        db.connection.commit()
        if resolved:
            log(INFO, f"Swept pending wars: {resolved}", context="war_log")
    except Exception as e:
        log(ERROR, f"Failed to sweep pending wars: {e}", context="war_log")
    finally:
        if db:
            try:
                db.close()
            except Exception:
                pass
    return resolved
