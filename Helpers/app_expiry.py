"""Retire applications whose ticket closed without an outcome.

An accepted guild applicant has joined once a membership stint opened for
their linked uuid (TAQ-76). If their ticket is closed while no such stint
exists, they ghosted — the application would otherwise stay
'accepted' forever and be counted as a pending join by the website
(TAQ-77), eating an open guild slot that doesn't exist.

An application closed before anyone decided on it expires after
UNDECIDED_EXPIRY_HOURS, so a ticket closed by mistake can still be accepted.
"""

UNDECIDED_EXPIRY_HOURS = 24

FETCH_UNDECIDED_SQL = """\
SELECT id, channel_id FROM applications
 WHERE status = 'pending'
   AND application_type IN ('guild', 'community')
   AND closed_at + make_interval(hours => %s) < NOW()"""

# Re-checks the status so a decision made since the fetch wins.
EXPIRE_UNDECIDED_SQL = "UPDATE applications SET status = 'expired' WHERE id = %s AND status = 'pending'"

# Guarded in SQL as well as in Python so a race with the roster sync can
# never expire a player who did join.
EXPIRE_UNJOINED_SQL = """\
UPDATE applications a SET status = 'expired'
 WHERE a.id = %s
   AND a.status = 'accepted'
   AND a.application_type = 'guild'
   AND NOT EXISTS (
     SELECT 1 FROM discord_links dl
     JOIN membership_stints ms ON ms.uuid = dl.uuid
     WHERE dl.discord_id = CAST(a.discord_id AS BIGINT)
       AND (ms.left_at IS NULL
            OR ms.left_at >= COALESCE(a.submitted_at, a.reviewed_at))
   )"""


def expire_if_never_joined(cursor, app_id, app_type, status):
    """Expire an accepted guild application if its applicant never joined.

    Call when the application's ticket is closed. Returns True if the
    application was expired, False if it was left untouched (wrong
    type/status, or the applicant has joined).
    """
    if status != "accepted" or app_type != "guild":
        return False
    cursor.execute(EXPIRE_UNJOINED_SQL, (app_id,))
    return cursor.rowcount > 0
