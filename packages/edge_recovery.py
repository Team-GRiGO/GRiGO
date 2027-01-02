"""Offline maintenance for a stopped publisher. See infra/publish/README.md."""

import argparse
import logging
import os
import sqlite3
import subprocess
import time
from contextlib import closing

from packages import domains
from packages import publish_assets as assets
from packages.cutover import maintenance_lock, storage_mode
from packages.local import db, get, publication_db, put
from packages.sitespec import ROOT

# No switch is given up on sooner, as it may still be running.
GRACE = 300


class RecoveryBlocked(RuntimeError):
    """Fixed operator guidance only. Never include upstream or journal data."""


class _MarkerChanged(RecoveryBlocked):
    """A different worker advanced or cleared the operation during our read."""


def _check_reservation(conn, site, marker, *, automatic=False):
    """Never touch the edge after the DB changed hands or moved on."""
    if get(conn, site, "edge-switch", "current") != marker:
        raise _MarkerChanged("Reservation changed")
    slugs = marker["slugs"]
    existing = set(domains.addresses(conn, site))
    if not slugs or len(set(slugs)) != len(slugs) or not existing.issubset(slugs):
        raise RecoveryBlocked("Alias list changed")
    for slug in slugs:
        if (get(conn, "studio", "edge-reservation", slug) != site
                or domains.unavailable(conn, site, slug)
                or (slug in existing and domains.resolve(conn, slug) != site)):
            raise RecoveryBlocked("Alias reservation changed")
    request = marker["operation"]
    # Automatic cleanup only unlocks a batch that never changed the edge.
    # Only a release rollback has an approval and a publication generation.
    if automatic or "originals" not in marker or request in {
        "unpublish", "reopen", "forms-reconcile", "forms-open", "forms-close",
    }:
        return
    snapshot = get(conn, site, "release-input", request)
    pending = get(conn, site, "release-pending", "current")
    result = get(conn, site, "release", request) or {}
    generation = get(conn, site, "release-generation", "current") or 0
    active = get(conn, site, "active", "current")
    if (not snapshot or pending != request or result.get("status") != "pending"
            or generation != snapshot.get("baseGeneration")
            or (active and active["releaseId"] != snapshot.get("baseRelease"))):
        raise RecoveryBlocked("Release changed")


def _inspect_db():
    # Opening a misspelled path with db() would bootstrap a new SQLite DB.
    if storage_mode() == "sqlite":
        path = ROOT / os.getenv("GRIGO_DATA", ".local-data") / "mock.sqlite"
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        conn.execute("BEGIN")
        return closing(conn)
    return db(read_only=True)


def restore(site, marker, *, check_only=False):
    if marker.get("stack") != os.getenv("GRIGO_PUBLISH_STACK"):
        raise RecoveryBlocked("Use the same publication stack")
    if "originals" not in marker:
        # New markers are journalled before the first KVS write.
        if "started" not in marker:
            raise RecoveryBlocked("Legacy marker lacks rollback data")
        return "unwritten"
    originals = marker["originals"]
    if not marker.get("stack") or set(originals) != set(marker["slugs"]):
        raise RecoveryBlocked("Incomplete rollback journal")
    if not marker.get("target") or not all(
        assets._can_claim(site, value) for value in [marker["target"], *originals.values()]
    ):
        raise RecoveryBlocked("Unexpected pointer owner")
    etag = assets._store("describe-key-value-store")["ETag"]
    current = {slug: assets._pointer(slug) for slug in marker["slugs"]}
    # The operator must stop publishers, but do not trust a stale journal
    # if another recovery or a database restore raced the network reads.
    with _inspect_db() as conn:
        _check_reservation(conn, site, marker)
    if current == originals:
        return "original"
    if any(value != marker["target"] for value in current.values()):
        raise RecoveryBlocked("Unexpected live pointers, reservation retained")
    if check_only:
        return "target"
    changes = {}
    puts = [{"Key": key, "Value": value} for key, value in originals.items() if value is not None]
    deletes = [{"Key": key} for key, value in originals.items() if value is None]
    if puts:
        changes["Puts"] = puts
    if deletes:
        changes["Deletes"] = deletes
    assets._store("update-keys", IfMatch=etag, **changes)
    if any(assets._pointer(key) != value for key, value in originals.items()):
        raise RecoveryBlocked("Rollback not confirmed")


def recover(site, *, automatic=False, check_only=False):
    # Recheck on the next status read or visibility change. Never compensate a
    # successful batch automatically: that needs a stopped publisher.
    if automatic and check_only:
        raise ValueError("Inspection cannot perform automatic cleanup")
    with (db(read_only=True) if automatic else _inspect_db()) as conn:
        marker = get(conn, site, "edge-switch", "current")
        if not marker:
            return "idle"
        if "started" not in marker:
            if automatic:
                return
            raise RecoveryBlocked("Legacy marker lacks rollback data")
        if time.time() < marker["started"] + GRACE:
            if automatic:
                return
            if check_only:
                return "waiting"
            raise RecoveryBlocked("Wait five minutes after reservation")
        if not automatic:
            _check_reservation(conn, site, marker)
    reason = None
    if automatic:
        if marker.get("stack") != os.getenv("GRIGO_PUBLISH_STACK"):
            return
        if "originals" in marker:
            try:
                current = {key: assets._pointer(key) for key in marker["slugs"]}
            except (assets.PublishError, OSError, TimeoutError, subprocess.TimeoutExpired):
                return
            if current != marker["originals"]:
                # No pointer values or private request data in the alert.
                reason = "target" if all(
                    value == marker["target"] for value in current.values()
                ) else "unexpected"
    else:
        state = restore(site, marker, check_only=check_only)
        if check_only:
            return state
    with publication_db() as conn:
        try:
            _check_reservation(conn, site, marker, automatic=automatic)
        except _MarkerChanged:
            if not automatic:
                raise
            return
        except RecoveryBlocked:
            if not automatic:
                raise
            reason = "changed"
        if reason:
            logging.getLogger(__name__).error("EDGE_RECOVERY_REQUIRED site=%s state=%s", site, reason)
            return
        for slug in marker["slugs"]:
            put(conn, "studio", "edge-reservation", slug, None)
        request = marker["operation"]
        if get(conn, site, "release-pending", "current") == request:
            put(conn, site, "release", request, {
                "requestId": request, "status": "failed", "errorCode": "PUBLISH_FAILED",
            })
        put(conn, site, "edge-switch", "current", None)


def release_alias(site, slug):
    with publication_db() as conn:
        if (get(conn, site, "edge-switch", "current")
                or get(conn, site, "publication", "reopenUntil") is None
                or get(conn, "studio", "edge-reservation", slug)):
            raise RecoveryBlocked("Withdraw the site before releasing an alias")
        pending = get(conn, site, "release-pending", "current")
        if pending and get(conn, site, "release", pending)["status"] == "pending":
            raise RecoveryBlocked("Publication pending")
        names = domains.addresses(conn, site)
        if slug not in names[1:] or domains.resolve(conn, slug) != site:
            raise RecoveryBlocked("Only an owned secondary alias can be released")
        if os.getenv("GRIGO_PUBLISH_STACK"):
            etag = assets._store("describe-key-value-store")["ETag"]
            value = assets._pointer(slug)
            if value is not None:
                if value != assets._json({"owner": assets._owner(site)}).decode():
                    raise RecoveryBlocked("Expected withdrawn pointer")
                assets._store("update-keys", IfMatch=etag, Deletes=[{"Key": slug}])
        put(conn, "studio", "domain", slug, None)
        put(conn, site, "domains", "current", [name for name in names if name != slug])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--release-alias")
    action.add_argument("--check", action="store_true", help="Inspect the journal without rolling it back")
    args = parser.parse_args()
    try:
        with maintenance_lock():
            if args.release_alias is not None:
                release_alias(args.site, args.release_alias)
            elif args.check:
                print("state=" + recover(args.site, check_only=True))
            else:
                recover(args.site)
    except RecoveryBlocked as exc:
        parser.exit(1, f"Recovery blocked: {exc}.\n")
    except Exception as exc:  # noqa: BLE001 - CLI boundary, never expose upstream details
        # Provider responses, raw pointers and database URLs are private.
        parser.exit(1, f"Recovery blocked ({type(exc).__name__}). Check the journal before retrying.\n")


if __name__ == "__main__":
    main()
