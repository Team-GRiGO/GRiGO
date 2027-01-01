import json
from datetime import UTC, datetime, timedelta

from packages.local import db, get, put

WAIT = 0.5  # seconds a save may wait for the database
PERIOD = "SELECT data FROM records WHERE site='*' AND kind='ai-call' AND id>=? AND id<?"
INSERT = "INSERT INTO records VALUES(?,?,?,?) ON CONFLICT (site,kind,id) DO NOTHING"
TOKENS = ("input", "cacheRead", "cacheWrite", "output")
UNFINISHED = dict.fromkeys(("result", *TOKENS, "latencyMs")) | {"usage_status": "unknown"}
started = None  # when this server started, if it is one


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
    conn.execute(INSERT, (*key, json.dumps(stamp(started or at or now()))))
    return datetime.fromisoformat(get(conn, *key))


def save(record):
    # The id starts with the time, so a period is a range of the primary key.
    key = record["startedAt"] + "-" + record["attemptId"]
    with db(wait=WAIT) as conn:
        since(conn, datetime.fromisoformat(record["startedAt"]))
        if "result" in record:
            put(conn, "*", "ai-call", key, record)
        else:  # insert only: a late start must not erase a result
            conn.execute(INSERT, ("*", "ai-call", key, json.dumps(UNFINISHED | record)))
        # This link finds the calls of one task without scanning every call.
        link = (record["jobId"] or record["taskId"], "ai-task-call", key)
        conn.execute(INSERT, (*link, json.dumps(None)))


def forget(record):
    """Drop the start of a call that was never sent."""
    key = record["startedAt"] + "-" + record["attemptId"]
    with db(wait=WAIT) as conn:
        for link in (("*", "ai-call", key), (record["jobId"] or record["taskId"], "ai-task-call", key)):
            conn.execute("DELETE FROM records WHERE site=? AND kind=? AND id=?", link)


def status(record, at):
    if record["result"] is not None:
        return record["usage_status"]
    age = at - datetime.fromisoformat(record["startedAt"])
    return "running" if age < timedelta(minutes=10) else "unknown"


def period(start, end):
    with db() as conn:
        counting = since(conn)
        rows = conn.execute(PERIOD, (stamp(start), stamp(end))).fetchall()
    return counting, [json.loads(data) for (data,) in rows]


def task(task_id):
    with db() as conn:
        counting = since(conn)
        rows = conn.execute(
            "SELECT call.data FROM records AS link JOIN records AS call ON "
            "call.site='*' AND call.kind='ai-call' AND call.id=link.id "
            "WHERE link.site=? AND link.kind='ai-task-call'", (task_id,)
        ).fetchall()
    return counting, sorted((json.loads(data) for (data,) in rows), key=lambda row: row["order"])
