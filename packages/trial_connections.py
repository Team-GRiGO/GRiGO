"""Deterministic local providers for connection, delivery and search rehearsals.

No provider credentials or network calls. The application's real module_notices
rows are read-only here. Every simulated transition is in a trial namespace.
"""

import hashlib
import json
import re
import secrets
import time
from html import escape
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from packages import domains
from packages.local import get, once, put
from packages.visits import live_page

CHANNELS = {
    "email": "발신 주소와 수신 주소",
    "sms": "발신 번호",
    "kakao": "사업자 채널과 발송 문구",
}
ENGINES = {"google": "sitemap", "naver": "sitemap", "daum": "manual"}
Channel = Literal["email", "sms", "kakao"]
Engine = Literal["google", "naver", "daum"]
Scenario = Literal["ok", "offline", "lost"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Consent(Strict):
    channel: Channel
    consent: Literal[True]


class Proof(Strict):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Delivery(Strict):
    scenario: Scenario
    sample: bool


class MapSettings(Strict):
    address: str = Field(max_length=160)
    state: Literal["connected", "offline", "off"]

    @field_validator("address")
    @classmethod
    def normalize(cls, value):
        address = value.strip()
        if not address or re.search(r"[\x00-\x1f\x7f]", address):
            raise ValueError("Address required")
        return address


class Metadata(Strict):
    releaseId: str = Field(min_length=1, max_length=150)
    path: str = Field(max_length=63)
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=200)
    listed: bool

    @field_validator("title", "description")
    @classmethod
    def normalize(cls, value):
        if not value.strip() or re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError("Text required")
        return value.strip()


class SearchChange(Strict):
    provider: Engine
    action: Literal["verify", "submit", "manual", "disconnect"]
    revision: str
    outage: bool = False


def _records(c, site, kind):
    for key, data in c.execute(
        "SELECT id,data FROM records WHERE site=? AND kind=?", (site, kind)
    ):
        yield key, json.loads(data)


def channel(c, site):
    return get(c, site, "trial-channel", "current") or {"state": "off"}


def begin(c, site, consent):
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = {
        "state": "pending",
        "channel": consent.channel,
        "code": code,
        "expires": int(time.time()) + 300,
    }
    put(c, site, "trial-channel", "current", challenge)
    return challenge


def approve(c, site, proof):
    challenge = channel(c, site)
    if (
        challenge["state"] != "pending"
        or challenge["expires"] <= time.time()
        or challenge["code"] != proof.code
    ):
        raise HTTPException(409, "UNCONFIRMED_CHANNEL")
    # Only records accepted after opt-in may be rehearsed. Earlier and
    # disconnected tenants' backlogs must never be retroactively sent.
    cursor = c.execute(
        "SELECT coalesce(max(rowid),0) FROM module_notices WHERE site=?", (site,)
    ).fetchone()[0]
    # Replacing a record changes its SQLite rowid. A previously accepted
    # order must not become eligible when its delivery status is updated.
    existing = [key for key, _ in _records(c, site, "trial-outbox")]
    put(
        c,
        site,
        "trial-channel",
        "current",
        {
            "state": "verified",
            "channel": challenge["channel"],
            "generation": uuid4().hex,
            "after": cursor,
            "priorOrders": existing,
        },
    )


def disconnect(c, site):
    put(c, site, "trial-channel", "current", {"state": "off"})


def _notices(c, site, cfg):
    if cfg["state"] != "verified":
        return
    for module, record in c.execute(
        "SELECT module, record_id FROM module_notices WHERE site=? AND rowid>? "
        "AND module IN ('forms','booking') AND state='waiting' ORDER BY rowid",
        (site, cfg["after"]),
    ):
        yield module + ":" + record
    prior = set(cfg.get("priorOrders", ()))
    if "priorOrders" in cfg:
        for record, event in _records(c, site, "trial-outbox"):
            if record not in prior and event.get("delivery") == "pending":
                yield "order:" + record
    for record, generation in _records(c, site, "trial-notice-example"):
        if generation == cfg["generation"]:
            yield "sample:" + record


def outbox(c, site):
    cfg = channel(c, site)
    counts = {"waiting": 0, "unknown": 0, "sent": 0}
    for key in _notices(c, site, cfg):
        row = get(c, site, "trial-delivered", key)
        counts[row or "waiting"] += 1
    return counts


def dispatch(c, site, body, key):
    cfg = channel(c, site)
    if cfg["state"] != "verified":
        raise HTTPException(409, "UNCONFIRMED_CHANNEL")

    def run(request_id):
        if body.sample:
            put(c, site, "trial-notice-example", request_id, cfg["generation"])
        if body.scenario == "offline":
            return request_id
        for record in _notices(c, site, cfg):
            if get(c, site, "trial-delivered", record) == "sent":
                continue
            # An ambiguous response is queried before retry, even after restart.
            if get(c, site, "trial-notice-provider", record):
                put(c, site, "trial-delivered", record, "sent")
            else:
                put(
                    c,
                    site,
                    "trial-notice-provider",
                    record,
                    {"channel": cfg["channel"], "receipt": uuid4().hex},
                )
                put(
                    c,
                    site,
                    "trial-delivered",
                    record,
                    "unknown" if body.scenario == "lost" else "sent",
                )
        return request_id

    once(
        c,
        site,
        "trial-notify",
        key,
        {"generation": cfg["generation"], **body.model_dump()},
        run,
    )
    return outbox(c, site)


def address(c, site):
    return get(c, site, "trial-address", "current")


def pages(c, site):
    active = live_page(c, site)
    if not active:
        return []
    # No arbitrary host or unpublished page can be injected by the browser.
    hostname = "preview-" + hashlib.sha256(site.encode()).hexdigest()[:16] + ".test"
    primary = active["spec"].get("siteName") or "홈"
    catalog = [{"title": primary, "path": ""}, *domains.published_pages(c, site)]
    result = []
    for entry in catalog:
        path = entry["path"]
        if (
            (path and not re.fullmatch(domains.LABEL, path))
            or entry.get("kind") == "detail"  # The bare template has no visitor route.
            or entry.get("hidden")
            or entry.get("visible") is False
        ):
            continue
        meta = get(c, site, "trial-seo", path)
        # Search opt-out and editable content belong to the page path.
        # Only the proof of submission belongs to a particular release.
        if not meta:
            meta = {
                "title": entry["title"],
                "path": path,
                "description": entry["title"],
                "releaseId": active["releaseId"],
                "listed": True,
            }
        meta["releaseId"] = active["releaseId"]
        if entry.get("noindex"):
            meta = {**meta, "listed": False}
        result.append({**meta, "canonical": "https://" + hostname + "/" + path})
    return result


def save_metadata(c, site, body):
    if not any(
        p["path"] == body.path and p["releaseId"] == body.releaseId
        for p in pages(c, site)
    ):
        raise HTTPException(409, "PAGE_CHANGED")
    put(c, site, "trial-seo", body.path, body.model_dump())


def html_head(page):
    robots = "index,follow" if page["listed"] else "noindex,nofollow"
    return (
        f"<title>{escape(page['title'])}</title>\n"
        f'<meta name="description" content="{escape(page["description"])}">\n'
        f'<link rel="canonical" href="{escape(page["canonical"])}">\n'
        f'<meta name="robots" content="{robots}">'
    )


def sitemap(public):
    urls = "".join(
        f"<url><loc>{escape(p['canonical'])}</loc></url>\n"
        for p in public
        if p["listed"]
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + urls
        + "</urlset>"
    )


def search(c, site):
    public = pages(c, site)
    revision = hashlib.sha256(json.dumps(public, sort_keys=True).encode()).hexdigest()
    providers = {}
    for provider, method in ENGINES.items():
        saved = get(c, site, "trial-search", provider) or {}
        state = (
            saved.get("state", "off") if saved.get("revision") == revision else "off"
        )
        providers[provider] = {"method": method, "state": state, "indexed": None}
    return {
        "revision": revision,
        "providers": providers,
        "pages": [{**p, "head": html_head(p)} for p in public],
        "sitemap": sitemap(public),
    }


def search_action(c, site, body):
    snapshot = search(c, site)
    if body.revision != snapshot["revision"]:
        raise HTTPException(409, "PAGE_CHANGED")
    provider = snapshot["providers"][body.provider]
    if body.action == "disconnect":
        put(c, site, "trial-search", body.provider, None)
        return
    if not any(p["listed"] for p in snapshot["pages"]):
        raise HTTPException(409, "PUBLISHED_PAGE_REQUIRED")
    if body.outage:
        raise HTTPException(503, "PROVIDER_UNAVAILABLE")
    if body.action == "verify":
        state = provider["state"] if provider["state"] != "off" else "verified"
    else:
        if provider["state"] == "off":
            raise HTTPException(409, "VERIFY_FIRST")
        if (body.action == "manual") != (provider["method"] == "manual"):
            raise HTTPException(409, "WRONG_SUBMISSION_METHOD")
        state = "requested" if body.action == "manual" else "submitted"
    put(
        c,
        site,
        "trial-search",
        body.provider,
        {"state": state, "revision": body.revision},
    )


def dashboard(c, site):
    cfg = channel(c, site)
    current = {k: cfg[k] for k in ("channel", "state", "expires", "code") if k in cfg}
    if current.get("expires", float("inf")) <= time.time():
        current = {"state": "expired"}
    return {
        "mode": "trial",
        "connection": current,
        "outbox": outbox(c, site),
        "address": address(c, site),
        "search": search(c, site),
    }
