import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Lock

from packages.local import db, get, put

WAIT = 0.5  # seconds a save may wait for the database
PERIOD = "SELECT data FROM records WHERE site='*' AND kind='ai-call' AND id>=? AND id<?"
INSERT = "INSERT INTO records VALUES(?,?,?,?) ON CONFLICT (site,kind,id) DO NOTHING"
TOKENS = ("input", "cacheRead", "cacheWrite", "output")
UNFINISHED = dict.fromkeys(("result", *TOKENS, "latencyMs")) | {"usage_status": "unknown"}
started = None  # when this server started, if it is one
waiting = {}  # records not stored yet, by key: lost if the server is killed
lock = Lock()  # guards waiting; never held while waiting for the database


def now():
    return datetime.now(UTC)


def stamp(at):
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def start():
    global started
    started = now()  # kept first: the save below can fail
    with db(wait=WAIT) as conn:
        since(conn)


def since(conn, at=None):
    key = ("*", "ai-call-since", "current")
    mine = stamp(min((time for time in (started, at) if time), default=now()))
    stored = get(conn, *key)
    if stored is None or mine < stored:  # a server that began later may have saved first
        put(conn, *key, mine)
        stored = mine
    return datetime.fromisoformat(stored)


def save(record):
    # The id starts with the time, so a period is a range of the primary key.
    key = record["startedAt"] + "-" + record["attemptId"]
    with lock:
        if "result" in record or key not in waiting:  # a late start must not replace a result
            waiting[key] = dict(record)  # a copy: the caller changes its record later
    with flushed(WAIT):
        pass


def stop():
    if waiting:
        with flushed(WAIT):
            pass


@contextmanager
def flushed(wait=None):
    """Open the database with the waiting records stored. They wait on if this fails."""
    with db(wait=wait) as conn:
        with lock:  # read inside the transaction, so an older value never lands on a newer one
            rows = dict(waiting)
        first = min((record["startedAt"] for record in rows.values()), default=None)
        counting = since(conn, first and datetime.fromisoformat(first))
        for key, record in rows.items():
            data = UNFINISHED | record
            if "result" in record:
                put(conn, "*", "ai-call", key, data)
            else:  # insert only: a late start must not erase a result
                conn.execute(INSERT, ("*", "ai-call", key, json.dumps(data)))
            # This link finds the calls of one task without scanning every call.
            link = (record["jobId"] or record["taskId"], "ai-task-call", key)
            conn.execute(INSERT, (*link, json.dumps(None)))
        yield conn, counting
    with lock:
        for key, record in rows.items():
            if waiting.get(key) is record:  # not a newer value saved meanwhile
                del waiting[key]


def sent(rows):
    """Leave out the calls cancelled before they were sent."""
    calls = (json.loads(data) for (data,) in rows)
    return [call for call in calls if call["result"] != "stopped"]


def status(record, at):
    if record["result"] is not None:
        return record["usage_status"]
    age = at - datetime.fromisoformat(record["startedAt"])
    return "running" if age < timedelta(minutes=10) else "unknown"


def period(start, end):
    with flushed() as (conn, counting):
        rows = conn.execute(PERIOD, (stamp(start), stamp(end))).fetchall()
    return counting, sent(rows)


def task(task_id):
    with flushed() as (conn, counting):
        rows = conn.execute(
            "SELECT call.data FROM records AS link JOIN records AS call ON "
            "call.site='*' AND call.kind='ai-call' AND call.id=link.id "
            "WHERE link.site=? AND link.kind='ai-task-call'", (task_id,)
        ).fetchall()
    return counting, sorted(sent(rows), key=lambda row: row["order"])
