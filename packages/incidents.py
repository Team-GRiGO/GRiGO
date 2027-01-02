"""Checks of published pages, and the incidents opened when one is broken. No page text."""

import json
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from packages import domains, stock_photos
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
            **({"cycle": uuid4().hex} if split() else {}),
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


def sync_visibility(conn, site, generation, deadline, changed):
    """Mirror a committed runtime switch, never a historic retry response."""
    previous = get(conn, site, "publication", "reopenUntil")
    if not changed and previous == deadline:
        return
    put(conn, site, "publication", "reopenUntil", deadline)
    key = str(generation)
    check = get(conn, site, CHECK, key)
    if check and check["status"] == "pending":
        put(conn, site, CHECK, key, {**check, "status": "void"})
    incident = open_incident(conn, site)
    if incident and (incident["restoredGeneration"] or incident["generation"]) == generation:
        close(conn, incident, "unpublished", "UNPUBLISHED")
    if deadline is None:
        entry = get(conn, site, "release-history", key)
        if entry:
            queue_check(conn, site, generation, entry["releaseId"], entry["specHash"])


def moved(conn, site, check, *, restoring_to=None):
    """Only incident settlement may accept an approved switch awaiting its receipt."""
    if split():
        from packages.split_runtime import configured

        if configured("visibility", owner=True):
            from packages.split_visibility import current

            # A target commit can outlive a failed control transaction.
            # Check before probing and again before recording a probe result.
            actual = current(site)
            if not actual or actual[2] is not None:
                return "UNPUBLISHED"
            if actual[:2] not in ((check["generation"], check["releaseId"]), restoring_to):
                return "VERSION_CHANGED"
        elif configured("delivery", owner=False):
            # A checker can have only the same read-only role as visitors.
            from fastapi import HTTPException

            from packages.split_delivery import page as public_page

            try:
                delivered = public_page(site=site)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                return "UNPUBLISHED"
            if not delivered:
                return "UNPUBLISHED"
            version = delivered[0]["releaseId"]
            if version != check["releaseId"] and (not restoring_to or version != restoring_to[1]):
                return "VERSION_CHANGED"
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
    """Every public page of the site: its address, delivery path, release and content."""
    page = live_page(conn, site)
    pages = [("", page["spec"])]
    static = static_address(conn, site)
    if static:
        url = domains.url(domains.addresses(conn, site)[0])
        pages += [(p["path"], p["spec"]) for p in domains.published_pages(conn, site)]
    else:
        # Additional pages open only at the site's own address.
        origin = os.getenv("GRIGO_PUBLIC_ORIGIN", "http://127.0.0.1:3001").removesuffix("/")
        url = f"{origin}/?site={site}"
    return [
        {"url": url + path, "static": static, "releaseId": page["releaseId"], "spec": spec}
        for path, spec in pages
    ]


def _restore_state(conn, site, incident):
    """Return the approved switch awaiting its receipt, and whether the request failed."""
    request_id = incident["restoreRequestId"]
    status = get(conn, site, "release", request_id)["status"]
    if status != "pending":
        return None, status == "failed"
    if not split():
        # A stopped server leaves it pending. No release goes live after its deadline.
        return None, not switching(conn, site) and now() >= get(conn, site, "release-input", request_id)["deadline"]
    if get(conn, site, "release-pending", "current") != request_id:
        return None, False
    snapshot = get(conn, site, "release-input", request_id)
    if (
        snapshot.get("incidentId") == incident["id"]
        and snapshot["baseGeneration"] == incident["generation"]
        and snapshot["baseRelease"] == incident["releaseId"]
    ):
        from packages.release_delivery import pending_outcome

        # The operator can see a terminal rejection without waiting for an
        # owner to poll. Incident restores never reserve a new address.
        if pending_outcome(conn, site, request_id) == "failed":
            return None, True
        return (incident["generation"] + 1, snapshot["releaseId"]), False
    return None, False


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
        waiting = incident["status"] == "restoring" and incident["restoredGeneration"] is None
        # Keep only this approved handoff open for queue_check(). Old probes
        # still see VERSION_CHANGED and cannot influence the restored page.
        target, failed = _restore_state(conn, site, incident) if waiting else (None, False)
        reason = moved(conn, site, get(conn, site, CHECK, str(generation)), restoring_to=target)
        if reason:
            close(conn, incident, reason.lower(), reason)
        elif failed:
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
    """The newest intact checked version whose stock photos can still be used."""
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
            for spec in (entry["spec"], *(p["spec"] for p in entry.get("pages", []))):
                PAGES.validate_python(spec)
        except ValidationError:
            continue
        try:
            stock_photos.require_available(entry["spec"], entry.get("pages", []))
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


def refresh_after_photo_rejection(conn, incident, error):
    """A replacement target requires its own version and a fresh approval."""
    if error.status_code == 409:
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
    # A split site may reopen the same generation in the same clock tick.
    if (
        check["status"] != "pending"
        or run_id in check["runs"]
        or check.get("cycle") != seen.get("cycle")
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
