"""The forms module: visitors apply on a public page and the founder reads the answers.

The page carries its own form (sitespec.FormConfig), so the form is published and
restored with the page. Answers stay here: never send them to logs, visits or AI.
"""

import hashlib
import json
import logging
import os
import re
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from packages import modules
from packages.sitespec import Strict
from packages.visits import KST, live_page

MODULE = "forms"  # also its settings key and, in capitals, its GRIGO_ setting
DAILY_SUBMISSIONS = 300
PAGE_SIZE = 50
LENGTHS = {"text": 100, "long": 2000, "phone": 20, "email": 254, "choice": 40}
SHAPES = {
    "phone": (r"(?=(?:\D*\d){8})[0-9+() -]+", "전화번호를 확인해 주세요."),
    "email": (r"[^\s@]+@[^\s@]+\.[^\s@]+", "이메일 주소를 확인해 주세요."),
}


class Submission(Strict):
    formVersion: str
    answers: dict[str, str]
    consent: bool


def enabled():
    return modules.enabled(MODULE)


def accepting(conn, site):
    return modules.accepting(conn, MODULE, site)


def form_version(form):
    return hashlib.sha256(json.dumps(form, sort_keys=True).encode()).hexdigest()[:16]


_SUBMISSION_PATH = re.compile(r"^/sites/([a-zA-Z0-9-]+)/(?:submissions|voice(?:/entries)?)$")
_STATIC_HOST_ORIGIN = re.compile(
    r"^https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.grigo\.site$"
)


def submission_site_id(path: str) -> str | None:
    match = _SUBMISSION_PATH.fullmatch(path.rstrip("/"))
    return match.group(1) if match else None


_ORIGIN_CHECKS = {}
_ORIGIN_GUARD = Lock()
_LOG = logging.getLogger(__name__)


def _rds_origin_allowed(site_id, slug):
    """Share only concurrent reads. Never cache a permission after an address changes."""
    import psycopg

    from packages import domains
    from packages.local import PostgresConnection
    from packages.rds import origin_reader

    key = (site_id, slug)
    with _ORIGIN_GUARD:
        pending = _ORIGIN_CHECKS.get(key)
        if pending is None:
            if len(_ORIGIN_CHECKS) >= 64:
                _LOG.warning("Static Origin lookup capacity reached")
                return False
            _ORIGIN_CHECKS[key] = result = Future()
    if pending is not None:
        try:
            return pending.result(timeout=4)
        except TimeoutError:
            _LOG.warning("Static Origin shared lookup timed out")
            return False

    allowed = False
    try:
        with origin_reader() as conn:
            found = slug in domains.addresses(PostgresConnection(conn), site_id)
        allowed = found
    except TimeoutError:
        _LOG.warning("Static Origin lookup capacity reached")
    except (psycopg.Error, OSError, ValueError, RuntimeError, KeyError):
        # Do not expose connection parameters, submitted origins, or account data.
        _LOG.warning("Static Origin database lookup failed")
    finally:
        with _ORIGIN_GUARD:
            _ORIGIN_CHECKS.pop(key)
        result.set_result(allowed)
    return allowed


def static_origin_allowed(site_id: str, origin: str | None) -> bool:
    """Allow credential-free cross-origin submissions only from registered *.grigo.site hosts of site_id."""
    if not origin:
        return False
    match = _STATIC_HOST_ORIGIN.fullmatch(origin)
    if not match:
        return False
    import sqlite3

    from packages import domains
    from packages.cutover import storage_mode
    from packages.local import db
    from packages.sitespec import ROOT
    from packages.visits import split

    if split():
        return False
    slug = match.group(1)
    try:
        if storage_mode() == "sqlite":
            path = ROOT / os.getenv("GRIGO_DATA", ".local-data") / "mock.sqlite"
            if not path.exists():
                return False
            # Read-only lookup with a short timeout so untrusted Origin headers never
            # acquire BEGIN IMMEDIATE or block the event loop / writers.
            # Encode literal '#' and '%' in directory names before adding SQLite options.
            conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
            try:
                return slug in domains.addresses(conn, site_id)
            except sqlite3.OperationalError:
                return False
            finally:
                conn.close()
        if os.getenv("GRIGO_STORAGE") == "rds":
            return _rds_origin_allowed(site_id, slug)
        with db("runtime") as conn:
            return slug in domains.addresses(conn, site_id)
    except Exception:
        return False


def static_cors_headers(origin: str, *, preflight: bool = False) -> dict[str, str]:
    headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    if preflight:
        headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        headers["Access-Control-Allow-Headers"] = "Content-Type, Idempotency-Key"
        headers["Access-Control-Max-Age"] = "600"
    return headers


@contextmanager
def form_store(scope="control"):
    # infra/postgres/prototype/runtime.sql has the same table with its permissions.
    with modules.store(scope) as conn:
        if os.getenv("GRIGO_STORAGE") == "rds":
            yield conn
            return
        conn.execute(
            """CREATE TABLE IF NOT EXISTS submissions (
                site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT,
                release_id TEXT, form TEXT, answers TEXT, member_id TEXT, status TEXT,
                PRIMARY KEY(site, id), UNIQUE(site, request_key)
            )"""
        )
        yield conn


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
    digest = modules.digest_of(body)
    # A retry gets its first result, even after the founder closed or changed the form.
    if old := modules.earlier(conn, "submissions", site, key, digest):
        return {"submissionId": old[0], "receivedAt": old[1]}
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
    modules.limit(MODULE, site, sender)
    result = {"submissionId": uuid4().hex, "receivedAt": stamp(now)}
    conn.execute(
        "INSERT INTO submissions VALUES (?,?,?,?,?,?,?,?,?,?)",
        (site, result["submissionId"], key, digest, result["receivedAt"], page["releaseId"],
         json.dumps(form, ensure_ascii=False), json.dumps(answers, ensure_ascii=False), None, "received"),
    )
    modules.notify(conn, MODULE, site, result["submissionId"], result["receivedAt"])
    return result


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
            "AND created>=? AND created<?",
            (site, release, stamp(first), stamp(after)),
        ).fetchone()[0]


def mark(conn, site, submission, status):
    """Set received or done, and return it as listed."""
    if not conn.execute(
        "UPDATE submissions SET status=? WHERE site=? AND id=?", (status, site, submission)
    ).rowcount:
        raise HTTPException(404, "unknown submission")
    return listing(conn, site, only=submission)["items"][0]


def listing(conn, site, before=None, only=None):
    """The newest submissions, or the ones older than the submission named before."""
    where, values = "site=?", [site]
    if only:
        where, values = where + " AND id=?", [site, only]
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
    modules.set_open(conn, MODULE, site, on)
