import json
import logging
from contextlib import contextmanager
from datetime import datetime
from os import getenv

from packages.local import db, get, put
from packages.sitespec import B
from packages.usage import INSERT, now, stamp
from packages.workspaces import approved, assignment, demo_sites, owned_ids

# Ids start with a 32-character time, so a period is a range of the primary key.
LOGINS = (
    "SELECT COUNT(*), COUNT(success.id), "
    "COUNT(CASE WHEN success.id IS NULL AND substr(attempt.id,1,32)>? THEN 1 END) "
    "FROM records AS attempt LEFT JOIN records AS success ON "
    "success.site='*' AND success.kind='login-success' AND success.id=attempt.id "
    "WHERE attempt.site='*' AND attempt.kind='login-start' AND attempt.id>=? AND attempt.id<?"
)
ACCOUNTS = (
    "SELECT substr(login.id,1,32), login.data, generation.data "
    "FROM records AS login LEFT JOIN records AS generation ON "
    "generation.site='*' AND generation.kind='first-generation' AND generation.id=substr(login.id,34) "
    "WHERE login.site='*' AND login.kind='first-login' AND login.id>=? AND login.id<?"
)


def enabled():
    return getenv("GRIGO_CONVERSIONS") == "1"


def period(start, end, at, state_ttl):
    bounds = (stamp(start), stamp(end))
    with db() as conn:
        counting = since(conn, stamp(at))
        logins = conn.execute(LOGINS, (stamp(at - state_ttl), *bounds)).fetchone()
        rows = conn.execute(ACCOUNTS, bounds).fetchall()
    accounts = [
        (datetime.fromisoformat(login), json.loads(data)["known"],
         datetime.fromisoformat(json.loads(generated)) if generated else None)
        for login, data, generated in rows
    ]
    return counting, logins, accounts


@contextmanager
def recording(conn):
    """Undo only the recording when it fails, so login or generation carries on."""
    conn.execute("SAVEPOINT conversions")
    try:
        yield
    except Exception as error:  # noqa: BLE001
        conn.execute("ROLLBACK TO SAVEPOINT conversions")
        logging.getLogger(__name__).warning("conversion not saved: %s", type(error).__name__)
    conn.execute("RELEASE SAVEPOINT conversions")


def add(conn, kind, key, data=None):
    conn.execute(INSERT, ("*", kind, key, json.dumps(data)))


def since(conn, at):
    if enabled():
        add(conn, "conversion-since", "current", at)
    first = get(conn, "*", "conversion-since", "current")
    return datetime.fromisoformat(first) if first else None


def login_started(conn, attempt, expires):
    if not enabled():
        return
    with recording(conn):
        at = stamp(now())
        since(conn, at)
        add(conn, "login-start", f"{at}-{attempt}")
        # The callback knows only the attempt, not its start time. Expired logins rows are removed.
        conn.execute("INSERT INTO logins VALUES ('studio', 'landing', ?, '', ?, ?)",
                     (attempt, f"{at}-{attempt}", expires))


def login_succeeded(conn, attempt, founder, *, new, real):
    if not enabled():
        return
    with recording(conn):
        at = stamp(now())
        since(conn, at)
        started = conn.execute(
            "SELECT value FROM logins WHERE site='studio' AND kind='landing' AND id=?", (attempt,)
        ).fetchone()
        if started:
            add(conn, "login-success", started[0], at)
        user = founder.userId
        history = get(conn, "*", "conversion-account", user)
        if history == "counted" or get(conn, "*", "first-generation", user):
            return
        if has_job(conn, founder, real):  # made before counting, or its record was lost
            return
        if started and may_generate(conn, founder, real):
            add(conn, "first-login", f"{at}-{user}", {"known": new or history == "known"})
            put(conn, "*", "conversion-account", user, "counted")
        elif new:
            add(conn, "conversion-account", user, "known")


def may_generate(conn, founder, real):
    user, site = founder.userId, founder.siteId
    if real:
        if not approved(user) or len(demo_sites(user)) > 1:
            return False
        site = assignment(conn, user)
    return owned_ids(conn, user, site) != [B["siteId"]]


def has_job(conn, founder, real):
    user, site = founder.userId, founder.siteId
    if real:  # not assignment(): jobs on a shared demo site may be someone else's
        site = get(conn, "studio", "personal-site", user)
    return any(
        conn.execute("SELECT 1 FROM records WHERE site=? AND kind='job' LIMIT 1", (owned,)).fetchone()
        for owned in owned_ids(conn, user, site)
    )


def generation_accepted(conn, founder):
    if not enabled() or founder is None:  # Local dev-* bearer tokens have no account.
        return
    with recording(conn):
        at = stamp(now())
        since(conn, at)
        add(conn, "first-generation", founder.userId, at)
