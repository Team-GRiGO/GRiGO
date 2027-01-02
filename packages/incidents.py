"""Checks of published pages, and the incidents opened when one is broken. No page text."""

import json
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from packages import domains, page_links, stock_photos
from packages.edge_recovery import GRACE
from packages.local import get, put
from packages.sitespec import ExistingPage, Page, Strict, release_hash
from packages.visits import live_page, split

CHECK = "release-check"
INCIDENT = "incident"
HEARTBEAT = "checker-heartbeat"
RETRY = 15
WATCH = 60
BEAT = 30
OVERDUE = 300  # a check this late crashed before it could leave a result
# DNS and CDN changes reach visitors late, and an early lookup caches "no such name".
FIRST_CHECK = 60
SETTLE = 300
UNSETTLED = {"PAGE_UNAVAILABLE", "WRONG_VERSION"}
COMPARISONS = 3
KEEP = timedelta(days=90)
PAGES = TypeAdapter(Page | ExistingPage)

CheckReason = Literal["PAGE_UNAVAILABLE", "WRONG_VERSION", "BLOCK_MISSING", "CTA_BROKEN"]


class Target(Strict):
    generation: int
    releaseId: str
    specHash: str


class IncidentEvent(Strict):
    kind: Literal[
        "check_failed",
        "check_passed",
        "checker_error",
        "shared_failure",
        "no_comparison",
        "awaiting_approval",
        "no_good_version",
        "restore_approved",
        "restore_published",
        "restore_failed",
        "switch_interrupted",
        "version_changed",
        "unpublished",
        "recovered",
    ]
    at: datetime
    actor: str | None
    generation: int
    reasons: list[CheckReason]


class Incident(Strict):
    id: str
    siteId: str
    generation: int
    releaseId: str
    specHash: str
    status: Literal[
        "checking", "confirmed", "awaiting_approval", "restoring", "manual", "closed"
    ]
    reason: (
        Literal[
            "SHARED_FAILURE",
            "NO_COMPARISON",
            "NO_GOOD_VERSION",
            "RESTORE_FAILED",
            "SWITCH_INTERRUPTED",
            "VERSION_CHANGED",
            "UNPUBLISHED",
            "RECOVERED",
        ]
        | None
    )
    target: Target | None
    version: int
    openedAt: datetime
    recoveredAt: datetime | None
    closedAt: datetime | None
    restoreRequestId: str | None
    restoredGeneration: int | None
    events: list[IncidentEvent]


def now():
    return time.time()


def stamp():
    return datetime.fromtimestamp(now(), UTC).isoformat()


def rows(conn, kind):
    # shortcut: reads every record of the kind, add an index when they reach thousands.
    return [
        (site, json.loads(data))
        for site, data in conn.execute(
            "SELECT site, data FROM records WHERE kind=?", (kind,)
        ).fetchall()
    ]


def incidents(conn):
    return [item for _, item in rows(conn, INCIDENT)]


def open_incident(conn, site):
    return next(
        (i for i in incidents(conn) if i["siteId"] == site and i["status"] != "closed"), None
    )


def change(conn, incident, kind, *, reasons=(), actor=None, generation=None, **fields):
    incident.update(fields, version=incident["version"] + 1)
    incident["events"].append(
        {
            "kind": kind,
            "at": stamp(),
            "actor": actor,
            "generation": generation
            or incident["restoredGeneration"]
            or incident["generation"],
            "reasons": list(reasons),
        }
    )
    put(conn, "*", INCIDENT, incident["id"], incident)


def close(conn, incident, kind, reason, **fields):
    change(
        conn, incident, kind, status="closed", reason=reason, closedAt=stamp(), **fields
    )


def static_address(conn, site):
    """Whether the site is served as static files from its own address."""
    return bool(domains.addresses(conn, site) and os.getenv("GRIGO_PUBLISH_STACK"))


def queue_check(conn, site, generation, release_id, digest, incident_id=None):
    """Ask for a check of the generation that just went live."""
    static = static_address(conn, site)
    put(
        conn,
        site,
        CHECK,
        str(generation),
        {
            "generation": generation,
            "releaseId": release_id,
            "specHash": digest,
            "status": "pending",
            "dueAt": now() + (FIRST_CHECK if static else 0),
            "settlesAt": now() + SETTLE if static else 0,
            "runs": [],
            "failures": 0,
            "incidentId": incident_id,
        },
    )
    incident = get(conn, "*", INCIDENT, incident_id) if incident_id else None
    # A switch taken for interrupted can still finish.
    if incident and (
        incident["status"] == "restoring" or incident["reason"] == "SWITCH_INTERRUPTED"
    ):
        change(
            conn,
            incident,
            "restore_published",
            status="restoring",
            reason=None,
            restoredGeneration=generation,
        )


def moved(conn, site, check):
    """Why the page visitors see is no longer the checked one, or None."""
    page = live_page(conn, site)
    if not page:
        return "UNPUBLISHED"
    if (
        get(conn, site, "release-generation", "current") != check["generation"]
        or page["releaseId"] != check["releaseId"]
        or release_hash(page["spec"], domains.published_pages(conn, site)) != check["specHash"]
    ):
        return "VERSION_CHANGED"
    return None


def switching(conn, site):
    """Whether the address is moving between versions, so visitors may see either."""
    return bool(get(conn, site, "edge-switch", "current"))


def abandoned(conn, site):
    """Whether the switch began too long ago to be still running."""
    marker = get(conn, site, "edge-switch", "current")
    return bool(marker) and marker.get("started", 0) + GRACE <= now()


def interrupted(conn):
    """Sites whose restore stopped while switching the address, each at most once per WATCH."""
    found = []
    for incident in incidents(conn):
        site = incident["siteId"]
        waiting = incident["status"] == "restoring" and incident["restoredGeneration"] is None
        if not (waiting or incident["reason"] == "SWITCH_INTERRUPTED") or not abandoned(conn, site):
            continue
        key = str(incident["generation"])
        check = get(conn, site, CHECK, key)
        if check["dueAt"] <= now():
            # Each attempt looks up the live addresses at AWS.
            put(conn, site, CHECK, key, {**check, "dueAt": now() + WATCH})
            found.append(site)
    return found


def flag_interrupted(conn, site):
    """Hand the restore to a person when the recovery attempt left the switch in place."""
    incident = open_incident(conn, site)
    if incident and incident["status"] == "restoring" and abandoned(conn, site):
        change(
            conn, incident, "switch_interrupted", status="manual", reason="SWITCH_INTERRUPTED"
        )


def views(conn, site):
    """Check each public page, sampling item URLs that share a detail template."""
    page = live_page(conn, site)
    pages = [("", page["spec"])]
    static = static_address(conn, site)
    if static:
        url = domains.url(domains.addresses(conn, site)[0])
    else:
        origin = os.getenv("GRIGO_PUBLIC_ORIGIN", "http://127.0.0.1:3001").removesuffix("/")
        url = f"{origin}/?site={site}"
    extra = domains.published_pages(conn, site)
    # The site API only returns pages with managed routing. Legacy additional
    # pages remain reachable on a site's own address, never via ?site= alone.
    if not static and not page_links.managed(extra):
        extra = []
    for stored in extra:
        spec = page_links.expand(page["spec"], stored)["spec"]
        if stored.get("kind") == "detail":
            # Blocks and CTAs are shared. Probe both ends of the published
            # snapshot so retries cover the same URLs even if the catalog changes.
            # An empty template has no public URL.
            entries = stored.get("entries", [])
            if len(entries) > 2:
                entries = (entries[0], entries[-1])
            items = [entry["id"] for entry in entries]
        else:
            items = [None]
        for item in items:
            path = stored["path"] if static else "&" + urlencode({"page": stored["path"]})
            if item is not None:
                path += ("?" if static else "&") + urlencode({"item": item})
            pages.append((path, spec))
    return [
        {"url": url + path, "static": static, "home": not path, "releaseId": page["releaseId"], "spec": spec}
        for path, spec in pages
    ]


def release_failed(conn, site, request_id):
    release = get(conn, site, "release", request_id)
    if release["status"] == "pending" and not split() and not switching(conn, site):
        # A stopped server leaves it pending. No release goes live after its deadline.
        return now() >= get(conn, site, "release-input", request_id)["deadline"]
    return release["status"] == "failed"


def settle(conn):
    """Close or stop open incidents whose page moved on, and delete old ones."""
    for incident in incidents(conn):
        site = incident["siteId"]
        if incident["status"] == "closed":
            if datetime.fromisoformat(incident["closedAt"]) + KEEP <= datetime.fromtimestamp(now(), UTC):
                conn.execute(
                    "DELETE FROM records WHERE site='*' AND kind=? AND id=?",
                    (INCIDENT, incident["id"]),
                )
            continue
        generation = incident["restoredGeneration"] or incident["generation"]
        reason = moved(conn, site, get(conn, site, CHECK, str(generation)))
        if reason:
            close(conn, incident, reason.lower(), reason)
        elif (
            incident["status"] == "restoring"
            and incident["restoredGeneration"] is None
            and release_failed(conn, site, incident["restoreRequestId"])
        ):
            change(conn, incident, "restore_failed", status="manual", reason="RESTORE_FAILED")


def due(conn):
    """(site, check, views) of every check to run now, oldest first."""
    found = []
    for site, check in rows(conn, CHECK):
        if check["status"] != "pending" or check["dueAt"] > now() or switching(conn, site):
            continue
        if moved(conn, site, check):
            put(conn, site, CHECK, str(check["generation"]), {**check, "status": "void"})
        else:
            found.append((site, check, views(conn, site)))
    return sorted(found, key=lambda item: item[1]["dueAt"])


def comparison(conn, site, failed):
    """(site, view) of other live sites that passed their check, latest first.

    Only views delivered and rendered like the failed one can show a shared failure.
    """
    found = []
    for other, check in sorted(rows(conn, CHECK), key=lambda row: row[1]["dueAt"], reverse=True):
        if (
            other != site
            and check["status"] == "passed"
            and not switching(conn, other)
            and not moved(conn, other, check)
        ):
            found += [
                (other, view)
                for view in views(conn, other)
                if view["static"] == failed["static"]
                and view["spec"]["schemaVersion"] == failed["spec"]["schemaVersion"]
            ][:1]
            if len(found) == COMPARISONS:
                break
    return found


def good_version(conn, site, generation):
    """The newest intact checked version with usable photos and links."""
    for number in range(generation - 1, 0, -1):
        entry = get(conn, site, "release-history", str(number))
        check = get(conn, site, CHECK, str(number))
        if (
            not entry
            or not check
            or check["status"] != "passed"
            or not entry["specHash"]
            == check["specHash"]
            == release_hash(entry["spec"], entry.get("pages"))
        ):
            continue
        try:
            visible = page_links.visible_pages(entry["spec"], entry.get("pages", []))
            for spec in (entry["spec"], *(p["spec"] for p in visible)):
                PAGES.validate_python(spec)
        except ValidationError:
            continue
        try:
            page_links.prepare(conn, site, entry["spec"], entry.get("pages", []), restore=True, recovery=True)
            stock_photos.require_available(entry["spec"], entry.get("pages", []))
        except page_links.LinkUnavailable:
            continue
        except HTTPException as error:
            if error.status_code == 409 and error.detail == "STOCK_PHOTO_UNAVAILABLE":
                continue
            # A missing approval receipt is an unknown state, never evidence
            # that this generation is ineligible or an older one is safer.
            raise
        return {k: entry[k] for k in Target.model_fields}
    return None


def checked_at(conn):
    """When the checker last worked, or None before its first run."""
    return (get(conn, "*", HEARTBEAT, "current") or {}).get("at")


def beat(conn):
    """Note that the checker runs. Pages it cannot open are in unchecked_sites."""
    last = checked_at(conn)
    if not last or abs(now() - datetime.fromisoformat(last).timestamp()) >= BEAT:
        put(conn, "*", HEARTBEAT, "current", {"at": stamp()})


def unchecked_sites(conn):
    """How many sites still wait because their page could not be checked."""
    return len({
        site
        for site, check in rows(conn, CHECK)
        if check["status"] == "pending"
        and (check.get("checkerError") or check["dueAt"] < now() - OVERDUE)
        and not moved(conn, site, check)
    })


def judge(conn, incident, reasons, comparison_ok, *, before=None):
    """Decide what a repeated failure needs. Nothing is stored when that is unchanged."""
    target = None
    if comparison_ok is None:
        kind, status, reason = "no_comparison", "confirmed", "NO_COMPARISON"
    elif not comparison_ok:
        kind, status, reason = "shared_failure", "confirmed", "SHARED_FAILURE"
    else:
        target = good_version(conn, incident["siteId"], before or incident["generation"])
        if target:
            kind, status, reason = "awaiting_approval", "awaiting_approval", None
        else:
            kind, status, reason = "no_good_version", "manual", "NO_GOOD_VERSION"
    new = {"status": status, "reason": reason, "target": target}
    if any(incident[k] != v for k, v in new.items()):
        change(conn, incident, kind, reasons=reasons, **new)


def photo_check_failed(conn, incident, check, error):
    """Keep the incident under observation, without offering an unverified restore."""
    if error.status_code != 503 or error.detail != "STOCK_PHOTO_CHECK_FAILED":
        raise error
    check["checkerError"] = True
    if incident["events"][-1]["kind"] != "checker_error":
        change(conn, incident, "checker_error", status="checking", reason=None, target=None)


def refresh_after_target_rejection(conn, incident, error):
    """A replacement target requires its own version and a fresh approval."""
    if error.status_code == 409 or isinstance(error, page_links.LinkUnavailable):
        try:
            judge(conn, incident, (), True, before=incident["target"]["generation"])
            return error
        except HTTPException as unavailable:
            error = unavailable
    site, key = incident["siteId"], str(incident["generation"])
    check = get(conn, site, CHECK, key)
    photo_check_failed(conn, incident, check, error)
    put(conn, site, CHECK, key, check)
    return error


def unsettled(check, reasons):
    """Whether the failure may only mean that visitors cannot reach the new version yet."""
    # By the time the check was due: it can end, or compare other sites, much later.
    return check["dueAt"] < check.get("settlesAt", 0) and UNSETTLED.issuperset(reasons)


def record(conn, site, seen, run_id, reasons, comparison_ok=None):
    """Store one result of the check read by due().

    reasons: [] passed, None the checker itself failed.
    comparison_ok: whether any comparison site works, None without one.
    """
    key = str(seen["generation"])
    check = get(conn, site, CHECK, key)
    # A changed dueAt means another result, or a reopened page, came first.
    if (
        check["status"] != "pending"
        or run_id in check["runs"]
        or check["dueAt"] != seen["dueAt"]
        or switching(conn, site)
    ):
        return
    settle(conn)
    if moved(conn, site, check):
        put(conn, site, CHECK, key, {**check, "status": "void"})
        return
    incident = open_incident(conn, site)
    restored = check["incidentId"] is not None
    # Watching can go on for days. dueAt already refuses results older than these.
    check["runs"] = [*check["runs"], run_id][-20:]
    check["dueAt"] = now() + WATCH
    check["checkerError"] = reasons is None
    if incident and incident["status"] == "restoring" and not restored:
        pass  # The broken page is about to be replaced. Its check must not undo the approval.
    elif reasons is None:
        if incident and incident["events"][-1]["kind"] != "checker_error":
            waiting = incident["status"] == "awaiting_approval"
            # No approval on evidence the checker can no longer confirm.
            fields = {"status": "checking", "target": None} if waiting else {}
            change(conn, incident, "checker_error", **fields)
    elif not reasons:
        check["status"] = "passed"
        if incident:
            close(conn, incident, "recovered", "RECOVERED", recoveredAt=stamp())
    elif unsettled(seen, reasons):
        pass  # Look again after WATCH.
    else:
        check["failures"] += 1
        if check["failures"] == 1:
            check["dueAt"] = now() + RETRY
            if not restored:
                incident = {
                    "id": run_id,
                    "siteId": site,
                    **{k: check[k] for k in Target.model_fields},
                    "status": "checking",
                    "reason": None,
                    "target": None,
                    "version": 0,
                    "openedAt": stamp(),
                    "recoveredAt": None,
                    "closedAt": None,
                    "restoreRequestId": None,
                    "restoredGeneration": None,
                    "events": [],
                }
            if incident:
                change(conn, incident, "check_failed", reasons=reasons)
        elif restored:
            if incident and incident["reason"] != "RESTORE_FAILED":
                change(
                    conn,
                    incident,
                    "restore_failed",
                    reasons=reasons,
                    status="manual",
                    reason="RESTORE_FAILED",
                )
        elif incident:
            try:
                judge(conn, incident, reasons, comparison_ok)
            except HTTPException as error:
                photo_check_failed(conn, incident, check, error)
    put(conn, site, CHECK, key, check)
