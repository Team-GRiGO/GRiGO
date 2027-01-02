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
from packages.section_images import catalog_rows
from packages.visits import live_page

CHANNELS = {
    "email": "발신 주소와 수신 주소",
    "sms": "발신 번호",
    "kakao": "사업자 채널과 발송 문구",
}
ENGINES = {"google": "sitemap", "naver": "sitemap", "daum": "manual"}
# Same IDs as #294. Older installations do not have packages.page_links yet.
LINK_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}")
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
    path: str = Field(max_length=63 + len("?item=") + 64)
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
            # Legacy queued notices only have the opt-in snapshot above.
            # New requests bind their generation before any provider call.
            if (
                record not in prior
                and event.get("delivery") == "pending"
                and cfg.get("generation")
                and event.get("generation", cfg["generation"]) == cfg["generation"]
            ):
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


def _visible(entry):
    return not entry.get("hidden") and entry.get("visible") is not False


def _legacy_key(page):
    # The old editor cannot rename an additional page. Its path and page
    # title survive body edits, including changes to the site name.
    digest = hashlib.sha256(page["title"].encode()).hexdigest()
    return "legacy:" + page["path"] + ":title:" + digest


def _snapshot_key(page):
    # Read keys written before the page body was removed from the identity.
    identity = {
        k: v for k, v in page.items() if k not in ("hidden", "visible", "noindex")
    }
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return "legacy:" + page["path"] + ":" + digest


def _routes(home, published):
    """Return storage key, current visitor route, title and forced exclusion."""
    if _visible(home):
        yield "", "", home.get("siteName") or "홈", home.get("noindex")
    for page in published:
        if not isinstance(page, dict):
            continue
        path = page.get("path")
        if (
            not isinstance(path, str)
            or not re.fullmatch(domains.LABEL, path)
            or path.startswith("xn--")
            or not _visible(page)
        ):
            continue
        page_id = page.get("pageId")
        if page_id is not None and (
            not isinstance(page_id, str)
            or not LINK_ID.fullmatch(page_id)
            or page_id == "home"
        ):
            continue
        key = "id:" + page_id if page_id else _legacy_key(page)
        if page.get("kind") != "detail":
            yield key, path, page["title"], page.get("noindex")
            continue
        # The bare template is a 404. Only use the entries in this release,
        # never the mutable item catalog or an address supplied by a client.
        entries = page.get("entries")
        if not page_id or not isinstance(entries, list):
            continue
        seen = set()
        for item in entries:
            if not isinstance(item, dict) or not _visible(item):
                continue
            item_id = item.get("id")
            if (
                not isinstance(item_id, str)
                or not LINK_ID.fullmatch(item_id)
                or item_id in seen
            ):
                continue
            seen.add(item_id)
            label = item.get("name")
            title = (
                label.strip()[:80]
                if isinstance(label, str) and label.strip()
                else page["title"]
            )
            yield (
                key + ":item:" + item_id,
                path + "?item=" + item_id,
                title,
                page.get("noindex") or item.get("noindex"),
            )


def _saved_metadata(c, site, active, published, *, migrate=False):
    saved = {
        key: row for key, row in _records(c, site, "trial-seo") if isinstance(row, dict)
    }
    # Resolve path-only and full-snapshot rows using the publication on which
    # they were written. Never transfer their text to another occupant.
    previous = [
        key for key in saved
        if re.fullmatch(domains.LABEL, key) or re.fullmatch(r"legacy:[^:]+:[0-9a-f]{64}", key)
    ]
    if not previous:
        return saved
    source = {active["releaseId"]: published}
    missing = {saved[key]["releaseId"] for key in previous if saved[key].get("releaseId")} - source.keys()
    # Release history is append-only. For an unresolvable old key, retry
    # once the archive grows, without loading every snapshot on each visit.
    size = None
    if missing:
        size = c.execute(
            "SELECT count(*) FROM records WHERE site=? AND kind='release-history'", (site,)
        ).fetchone()[0]
    wanted = {
        saved[key]["releaseId"] for key in previous
        if saved[key].get("releaseId") in missing and saved[key].get("checkedHistorySize") != size
    }
    if wanted and size:
        for _, snapshot in _records(c, site, "release-history"):
            if isinstance(snapshot, dict) and snapshot.get("releaseId") in wanted:
                source.setdefault(snapshot["releaseId"], snapshot.get("pages") or [])
                if wanted.issubset(source):
                    break
    for key in previous:
        row = saved[key]
        path = row.get("path", key)
        # An exact old fingerprint is sufficient evidence even without
        # archived history. A bare path alone is never sufficient.
        original = source.get(row.get("releaseId"), published if key != path else [])
        for page in original:
            if (
                not isinstance(page, dict) or page.get("path") != path
                or not isinstance(page.get("title"), str) or page.get("pageId")
            ):
                continue
            if key != path and key != _snapshot_key(page):
                continue
            stable = _legacy_key(page)
            saved.pop(key)
            if row.get("decision", 0) > saved.get(stable, {}).get("decision", -1):
                saved[stable] = row
            if migrate:
                # Only the newest decision for this exact owner survives.
                # Only the owner dashboard or metadata save can persist this.
                put(c, site, "trial-seo", stable, saved[stable])
                put(c, site, "trial-seo", key, None)
            break
        else:
            if migrate and row.get("releaseId") in missing and row.get("checkedHistorySize") != size:
                row["checkedHistorySize"] = size
                put(c, site, "trial-seo", key, row)
    return saved


def _legacy_exclusions(saved):
    # Two titles can occupy the same path at different times. An inclusion
    # overrides only the opt-out stored under that exact identity.
    return {
        key: row for key, row in saved.items()
        if key and not key.startswith("id:") and row.get("listed") is False
    }


def _page_key(key):
    # Different items of a detail page belong to the same page ID.
    return key.partition(":item:")[0] if key.startswith("id:") else key


def _reviewed_by(row):
    # Earlier releases stamped every missing opt-out with a number. Only
    # trust a receipt naming a distinct reviewed ID for this exact decision.
    parent = row.get("reviewedByIdV2", "")
    if (
        row.get("reviewedForIds") == row.get("decision", 0)
        and isinstance(parent, str) and parent.startswith("id:") and LINK_ID.fullmatch(parent[3:])
        and parent not in row.get("separate", ())
    ):
        return parent
    return None


def _overlap(source, row, page):
    # Use the published page title, never the owner's custom search title.
    path = row.get("path", source)
    title = page.get("title")
    same_title = isinstance(title, str) and source == _legacy_key({"path": path, "title": title})
    return int(path == page["path"]) + int(same_title)


def _review_pairs(saved, current, published):
    """One reviewed parent ID can cover at most one old exclusion."""
    legacy = _legacy_exclusions(saved)
    still_old = {p.get("path") for p in published if isinstance(p, dict) and not p.get("pageId")}
    waiting = {
        source for source, row in legacy.items()
        if row.get("path", source) not in still_old and not _reviewed_by(row)
    }
    if not waiting:
        return {}
    used = {_reviewed_by(row) for row in legacy.values()}
    reviews = {}
    for key, _ in current:
        parent = _page_key(key)
        if key.startswith("id:") and parent not in used:
            reviews[parent] = max(reviews.get(parent, -1), saved.get(key, {}).get("confirmedAtV2", -1))
    direct, strengths, choices = {}, {}, {}
    for page in published:
        if not isinstance(page, dict) or not isinstance(page.get("pageId"), str):
            continue
        parent = "id:" + page["pageId"]
        if parent not in reviews:
            continue
        scores = {
            source: _overlap(source, row, page) for source, row in legacy.items()
            if parent not in row.get("separate", ())
        }
        best = max(scores.values(), default=-1)
        possible = {
            source for source in waiting if scores.get(source) == best
            and reviews[parent] > legacy[source].get("decision", 0)
        }
        if best > 0 and len(possible) == 1:
            source = possible.pop()
            if best > strengths.get(source, 0):
                direct[source], strengths[source] = parent, best
        elif possible:
            choices[parent] = possible

    # A rename and a move can remove both clues. Release unrelated future
    # defaults only when every remaining exclusion has a distinct review.
    # Never consume a partial or ambiguous subset by iteration order.
    assigned = {}

    def assign(source, seen):
        for parent, candidates in choices.items():
            if source not in candidates or parent in seen:
                continue
            seen.add(parent)
            if parent not in assigned or assign(assigned[parent], seen):
                assigned[parent] = source
                return True
        return False

    left = waiting - direct.keys()
    if len(left) <= len(choices) and all(assign(source, set()) for source in sorted(left)):
        direct.update({source: parent for parent, source in assigned.items()})
    return direct


def _exclusion(rows, target=""):
    parent = _page_key(target)
    return max(
        (row.get("decision", 0) for row in rows if parent not in row.get("separate", ())),
        default=-1,
    )


def _metadata(c, site, *, migrate=False, remember=False):
    active = live_page(c, site)
    if not active:
        return [], {}, set(), []
    # No arbitrary host or unpublished page can be injected by the browser.
    hostname = "preview-" + hashlib.sha256(site.encode()).hexdigest()[:16] + ".test"
    published = domains.published_pages(c, site)
    saved = _saved_metadata(c, site, active, published, migrate=migrate or remember)
    # An item hidden or removed after publishing is a 404 for visitors.
    shown = {"", *(item for item, _ in catalog_rows(c, site, shown=True))}
    routes = [r for r in _routes(active["spec"], published) if r[0].partition(":item:")[2] in shown]
    # A published ID (including its detail items) cannot also be the legacy
    # page next to it. Only absent IDs can represent a rollback to old data.
    by_id = {
        "id:" + p["pageId"]: p for p in published
        if isinstance(p, dict) and isinstance(p.get("pageId"), str) and LINK_ID.fullmatch(p["pageId"])
        and p["pageId"] != "home"
    }
    present = set(by_id)
    # A page added after an opt-out may have been absent when the owner
    # saved it. Coexistence proves these exact identities are distinct, even
    # after one disappears. Never extend that proof to an unknown ID.
    # A hidden legacy page did not participate in review, but it still
    # proves a neighbouring ID cannot have been converted from it.
    old = {
        _legacy_key(page) for page in published
        if isinstance(page, dict) and not page.get("pageId")
        and isinstance(page.get("path"), str) and isinstance(page.get("title"), str)
    }
    if old and present:
        for key, row in saved.items():
            if row.get("listed") is not False or _page_key(key) not in old | present:
                continue
            peers = present if key in old else old
            known = set(row.get("separate", ()))
            if not peers.issubset(known):
                row["separate"] = sorted(known | peers)
                if remember:
                    put(c, site, "trial-seo", key, row)
    legacy = _legacy_exclusions(saved)
    path_exclusions = {}
    for source, row in legacy.items():
        path = row.get("path", source)
        path_exclusions[path] = max(path_exclusions.get(path, -1), row.get("decision", 0))
    # A pageId can change kind. Keep text and explicit inclusions local to
    # their route. A newer exclusion in the other kind needs confirmation.
    # Siblings of an excluded item remain independent.
    parent_exclusions, item_exclusions = {}, {}
    for source, row in saved.items():
        if source.startswith("id:") and row.get("listed") is False:
            parent = _page_key(source)
            index = parent_exclusions if source == parent else item_exclusions
            index[parent] = max(index.get(parent, -1), row.get("decision", 0))
    identified = [
        row for key, row in saved.items()
        if key.startswith("id:") and _page_key(key) not in present
        and row.get("listed") is False
    ]
    # A later exclusion takes precedence over a stale opt-in in the other
    # format. Text is never copied between different identities.
    current, cutoffs = [], {}
    for key, path, title, excluded in routes:
        meta = saved.get(key, {})
        if key.startswith("id:"):
            parent = _page_key(key)
            # A new ID reusing the old path or title still needs its own
            # decision. A later item of an already reviewed parent does not.
            bucket = (parent, bool(meta))
            if bucket not in cutoffs:
                cutoffs[bucket] = _exclusion((
                    row for source, row in legacy.items()
                    if meta or not (reviewed := _reviewed_by(row))
                    or (reviewed != parent and _overlap(source, row, by_id[parent]))
                ), key)
            cutoff = cutoffs[bucket]
            related = item_exclusions if key == parent else parent_exclusions
            cutoff = max(cutoff, related.get(parent, -1))
        elif key:
            cutoff = _exclusion(identified, key)
            cutoff = max(cutoff, path_exclusions.get(path, -1))
        else:
            cutoff = -1
        pending = (
            not excluded and meta.get("listed") is not False
            and meta.get("decision", 0) <= cutoff
        )
        current.append((
            key,
            {
                "title": meta.get("title", title),
                "description": meta.get("description", title),
                "listed": not excluded and not pending and meta.get("listed", True) is True,
                **({"reviewRequired": True} if pending else {}),
                "path": path,
                "releaseId": active["releaseId"],
                "canonical": "https://" + hostname + "/" + path,
            },
        ))
    # An empty detail template, hidden page or forced opt-out is not an
    # opportunity to review a route. Do not mark the conversion complete.
    unrouted = present - {_page_key(key) for key, _, _, forced in routes if not forced}
    return current, saved, unrouted, published


def pages(c, site, *, remember=False):
    current, *_ = _metadata(c, site, remember=remember)
    return [page for _, page in current]


def save_metadata(c, site, body):
    current, saved, unrouted, published = _metadata(c, site, migrate=True)
    matches = [
        key
        for key, page in current
        if page["path"] == body.path and page["releaseId"] == body.releaseId
    ]
    if len(matches) != 1:
        raise HTTPException(409, "PAGE_CHANGED")
    key = matches[0]
    decision = 1 + max((row.get("decision", 0) for row in saved.values()), default=0)
    row = {**body.model_dump(), "decision": decision}
    if key and not body.listed:
        # Preserve proof that these pages were distinct, even after a restore
        # removes one of them from the current publication.
        row["separate"] = sorted(set(saved.get(key, {}).get("separate", ())) | {
            _page_key(other) for other, _ in current
            if other and other.startswith("id:") != key.startswith("id:")
        })
    pending = {
        other for other, page in current
        if other.startswith("id:") and page.get("reviewRequired")
    }
    if key in pending:
        row["confirmedAtV2"] = decision
    elif "confirmedAtV2" in saved.get(key, {}):
        row["confirmedAtV2"] = saved[key]["confirmedAtV2"]
    saved[key] = row
    put(c, site, "trial-seo", key, row)
    if pending != {key} or unrouted:
        return
    for source, parent in _review_pairs(saved, current, published).items():
        entry = saved[source]
        put(c, site, "trial-seo", source, {
            **entry, "reviewedForIds": entry.get("decision", 0), "reviewedByIdV2": parent,
        })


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


def search(c, site, *, remember=False):
    public = pages(c, site, remember=remember)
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
        "search": search(c, site, remember=True),
    }
