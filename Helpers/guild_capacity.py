"""Open guild slots, and accepting an application only when one is free.

The website applies the same rule in lib/guild-capacity.ts and takes the same
advisory lock, so an accept there and one here cannot share the last slot.
"""

from Helpers.database import DB

GUILD_MEMBER_CAP = 150

# Guild-owned accounts are on the roster and take up a slot like anyone else.
# "Joined" matches app_expiry and the website's countPendingJoins.
_COUNTS_SQL = """\
SELECT (SELECT COUNT(*) FROM guild_roster),
       (SELECT COUNT(*) FROM applications a
         WHERE a.status = 'accepted'
           AND a.application_type = 'guild'
           AND NOT EXISTS (
             SELECT 1 FROM discord_links dl
             JOIN membership_stints ms ON ms.uuid = dl.uuid
             WHERE dl.discord_id = CAST(a.discord_id AS BIGINT)
               AND (ms.left_at IS NULL
                    OR ms.left_at >= COALESCE(a.submitted_at, a.reviewed_at))
           ))"""


class AcceptError(Exception):
    """The application was not accepted; the message is safe to show."""


def accept_guild_application(app_id, now, *, guild_leave_pending=False, already_member=False):
    """Mark a pending guild application accepted, or raise AcceptError.
    An applicant who is already in the guild needs no slot."""
    db = DB()
    db.connect()
    try:
        db.cursor.execute("SELECT pg_advisory_xact_lock(hashtext('guild-accepts'))")
        if not already_member:
            db.cursor.execute(_COUNTS_SQL)
            members, pending = db.cursor.fetchone()
            if members + pending >= GUILD_MEMBER_CAP:
                raise AcceptError(
                    f"No open slot: {members} members and {pending} accepted but not joined, "
                    f"out of {GUILD_MEMBER_CAP}. Free a slot first."
                )
        db.cursor.execute(
            """UPDATE applications
                  SET status = 'accepted', reviewed_at = %s, guild_leave_pending = %s
                WHERE id = %s AND status = 'pending'""",
            (now, guild_leave_pending, app_id),
        )
        if db.cursor.rowcount == 0:
            raise AcceptError("This application has already been decided.")
        db.connection.commit()
    finally:
        db.close()
