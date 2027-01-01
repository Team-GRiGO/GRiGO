"""The forms module: visitors apply on a public page and the founder reads the answers.

The page carries its own form (sitespec.FormConfig), so the form is published and
restored with the page. Answers stay here: never send them to logs, visits or AI.
"""

import hashlib
import ipaddress
import json
import logging
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from os import getenv
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from packages.local import db, get, put
from packages.oauth import real_login
from packages.sitespec import Strict
from packages.visits import KST, live_page

log = logging.getLogger(__name__)
DAILY_SUBMISSIONS = 300
PER_SENDER, WINDOW = 5, 600
PAGE_SIZE = 50
LENGTHS = {"text": 100, "long": 2000, "phone": 20, "email": 254, "choice": 40}
SHAPES = {
    "phone": (r"(?=(?:\D*\d){8})[0-9+() -]+", "전화번호를 확인해 주세요."),
    "email": (r"[^\s@]+@[^\s@]+\.[^\s@]+", "이메일 주소를 확인해 주세요."),
}
# shortcut: counted in this process, so no address is stored, and a restart starts over (the daily limit does not).
# Share it when a site runs on more than one server.
RECENT: dict[tuple[str, str], list[float]] = {}
RECENT_LOCK = Lock()


class Submission(Strict):
    formVersion: str
    answers: dict[str, str]
    consent: bool


def hops():
    """How many proxies add to X-Forwarded-For. 0 when unset or not a number from 1 to 9."""
    value = getenv("GRIGO_FORWARDED_HOPS", "")
    return int(value) if re.fullmatch("[1-9]", value) else 0


def enabled():
    """Whether this server may take answers. Real ones need the operator's two settings."""
    if not (real_login(True) or real_login()):
        return True
    return getenv("GRIGO_FORMS") == "1" and hops() > 0


def accepting(conn, site):
    return enabled() and get(conn, site, "forms", "open") is True


def form_version(form):
    return hashlib.sha256(json.dumps(form, sort_keys=True).encode()).hexdigest()[:16]


@contextmanager
def form_store(scope="control"):
    # infra/postgres/prototype/runtime.sql has the same table with its permissions.
    with db(scope) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS submissions (
                site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT,
                release_id TEXT, form TEXT, answers TEXT, member_id TEXT, status TEXT,
                PRIMARY KEY(site, id), UNIQUE(site, request_key)
            )"""
        )
        # One notice to the founder per submission. No answers here: only what to send and how it went.
        conn.execute(
            """CREATE TABLE IF NOT EXISTS notices (
                site TEXT, submission_id TEXT, created TEXT, state TEXT, attempt INTEGER,
                PRIMARY KEY(site, submission_id)
            )"""
        )
        yield conn


def sender_of(request):
    """The visitor's address. Behind proxies only the hop they added can be trusted."""
    added = hops()
    chain = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    if added and len(chain) >= added:
        host = chain[-added].strip()
    else:
        host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 4 or address.ipv4_mapped:
        return str(getattr(address, "ipv4_mapped", None) or address)
    # One visitor can use every address of a /64.
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def limit(site, sender):
    now = time.monotonic()
    with RECENT_LOCK:
        for old in [k for k, times in RECENT.items() if times[-1] <= now - WINDOW]:
            del RECENT[old]
        times = [t for t in RECENT.get((site, sender), []) if t > now - WINDOW]
        if len(times) >= PER_SENDER:
            raise HTTPException(429, "Too many submissions")
        RECENT[site, sender] = [*times, now]


def check(form, body):
    """The answers worth storing, and what is wrong with the others by field id."""
    given = {key: value.strip() for key, value in body.answers.items()}
    known = {field["id"] for field in form["fields"]}
    wrong = {key: "없는 항목이에요." for key in given.keys() - known}
    for field in form["fields"]:
        key, kind = field["id"], field["type"]
        value = given.get(key, "")
        if not value:
            if field["required"]:
                wrong[key] = "꼭 필요한 항목이에요."
        elif len(value) > LENGTHS[kind]:
            wrong[key] = f"{LENGTHS[kind]}자까지 쓸 수 있어요."
        elif re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value):
            wrong[key] = "쓸 수 없는 글자가 있어요."
        elif kind == "choice" and value not in field["options"]:
            wrong[key] = "보기에서 골라 주세요."
        elif kind in SHAPES and not re.fullmatch(SHAPES[kind][0], value):
            wrong[key] = SHAPES[kind][1]
    if not body.consent:
        wrong["consent"] = "동의가 필요해요."
    return {key: value for key, value in given.items() if value}, wrong


def checked(form, body):
    answers, wrong = check(form, body)
    if wrong:
        raise HTTPException(422, {"fields": wrong})
    return answers


def receive(conn, site, key, body, sender):
    digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    # A retry gets its first result, even after the founder closed or changed the form.
    old = conn.execute(
        "SELECT id, digest, created FROM submissions WHERE site=? AND request_key=?", (site, key)
    ).fetchone()
    if old:
        if old[1] != digest:
            raise HTTPException(409, "key reused")
        return {"submissionId": old[0], "receivedAt": old[2]}
    page = live_page(conn, site)
    form = page and page["spec"].get("form")
    if not form:
        raise HTTPException(404, "no public form")
    if not accepting(conn, site):
        raise HTTPException(403, "form is closed")
    if body.formVersion != form_version(form):
        raise HTTPException(409, "form changed")
    answers = checked(form, body)
    now = datetime.now(UTC)
    midnight = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    stored = conn.execute(
        "SELECT COUNT(*) FROM submissions WHERE site=? AND created>=?",
        (site, stamp(midnight)),
    ).fetchone()[0]
    if stored >= DAILY_SUBMISSIONS:
        raise HTTPException(429, "Daily submission limit reached")
    limit(site, sender)
    result = {"submissionId": uuid4().hex, "receivedAt": stamp(now)}
    conn.execute(
        "INSERT INTO submissions VALUES (?,?,?,?,?,?,?,?,?,?)",
        (site, result["submissionId"], key, digest, result["receivedAt"], page["releaseId"],
         json.dumps(form, ensure_ascii=False), json.dumps(answers, ensure_ascii=False), None, "received"),
    )
    # In the same transaction, so neither is stored without the other.
    conn.execute(
        "INSERT INTO notices VALUES (?,?,?,?,?)", (site, result["submissionId"], result["receivedAt"], "waiting", 0)
    )
    return result


def deliver(send):
    """Send each waiting notice and return how many were sent.

    send(site, submission_id) returns True when sent and False when surely not, to try again
    next time. If it raises or this process dies, nobody knows, so the notice stays "sending"
    until settle(): it may have reached the founder, and sending again could repeat it.
    Give the provider the submission id as its idempotency key.

    Nothing calls this yet: #192 picks the channel. Decide there what happens to the
    notices stored before the channel opened.
    """
    with form_store() as conn:
        waiting = conn.execute(
            "SELECT site, submission_id, attempt + 1 FROM notices WHERE state='waiting' ORDER BY created"
        ).fetchall()
    sent = 0
    for site, submission, attempt in waiting:
        with form_store() as conn:
            # Another worker may have taken it since the list was read.
            taken = conn.execute(
                "UPDATE notices SET state='sending', attempt=? "
                "WHERE site=? AND submission_id=? AND state='waiting' AND attempt=?",
                (attempt, site, submission, attempt - 1),
            ).rowcount
        if not taken:
            continue
        try:
            done = send(site, submission)
            if not isinstance(done, bool):  # a forgotten return must not send it twice
                raise TypeError("send must return True or False")
        except Exception as error:  # noqa: BLE001 - one unknown result must not stop the others
            log.warning("notice result unknown: %s", type(error).__name__)
            continue
        settle(site, submission, attempt, done)
        sent += done
    return sent


def settle(site, submission, attempt, sent):
    """Record the known result of one attempt: sent, or surely not sent and waiting again.

    A late or repeated answer about an earlier attempt must not release the one going on now.
    """
    with form_store() as conn:
        conn.execute(
            "UPDATE notices SET state=? WHERE site=? AND submission_id=? AND state='sending' AND attempt=?",
            ("sent" if sent else "waiting", site, submission, attempt),
        )


def stamp(moment):
    """UTC text of one length, so that text order is time order."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def received_count(site, release, start, end):
    """Count saved submissions without reading any form answers or sender details."""
    first = datetime.fromisoformat(start).replace(tzinfo=KST)
    after = datetime.fromisoformat(end).replace(tzinfo=KST) + timedelta(days=1)
    with form_store() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE site=? AND release_id=? "
            "AND status='received' AND created>=? AND created<?",
            (site, release, stamp(first), stamp(after)),
        ).fetchone()[0]


def listing(conn, site, before=None):
    """The newest submissions, or the ones older than the submission named before."""
    where, values = "site=?", [site]
    if before:
        last = conn.execute(
            "SELECT created, id FROM submissions WHERE site=? AND id=?", (site, before)
        ).fetchone()
        if not last:
            raise HTTPException(404, "unknown submission")
        where += " AND (created, id) < (?, ?)"
        values += last
    rows = conn.execute(
        f"SELECT id, created, release_id, status, form, answers FROM submissions WHERE {where} "
        "ORDER BY created DESC, id DESC LIMIT ?",
        (*values, PAGE_SIZE + 1),
    ).fetchall()
    items = []
    for submission, created, release, status, form, answers in rows[:PAGE_SIZE]:
        answers = json.loads(answers)
        items.append({
            "submissionId": submission, "receivedAt": created, "releaseId": release, "status": status,
            "answers": [
                {"id": f["id"], "label": f["label"], "type": f["type"], "value": answers[f["id"]]}
                for f in json.loads(form)["fields"] if f["id"] in answers
            ],
        })
    return {"items": items, "next": items[-1]["submissionId"] if len(rows) > PAGE_SIZE else None}


def set_open(conn, site, on):
    put(conn, site, "forms", "open", on)
