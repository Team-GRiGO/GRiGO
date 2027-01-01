"""Offline maintenance for a stopped publisher. See infra/publish/README.md."""

import argparse
import logging
import os
import subprocess
import time

from packages import domains, publish_assets as assets
from packages.local import db, get, put

# No switch is given up on sooner, as it may still be running.
GRACE = 300


def restore(site, marker):
    if marker.get("stack") != os.getenv("GRIGO_PUBLISH_STACK"):
        raise RuntimeError("Use the same publication stack")
    if "originals" not in marker:
        # New markers are journalled before the first KVS write.
        if "started" not in marker:
            raise RuntimeError("Legacy marker lacks rollback data")
        return
    etag = assets._store("describe-key-value-store")["ETag"]
    originals = marker["originals"]
    current = {slug: assets._pointer(slug) for slug in marker["slugs"]}
    if current == originals:
        return
    if set(current) != set(originals) or any(
        value != marker["target"] or not assets._can_claim(site, value)
        for value in current.values()
    ):
        raise RuntimeError("Unexpected live pointers, reservation retained")
    changes = {}
    puts = [{"Key": key, "Value": value} for key, value in originals.items() if value is not None]
    deletes = [{"Key": key} for key, value in originals.items() if value is None]
    if puts:
        changes["Puts"] = puts
    if deletes:
        changes["Deletes"] = deletes
    assets._store("update-keys", IfMatch=etag, **changes)
    if any(assets._pointer(key) != value for key, value in originals.items()):
        raise RuntimeError("Rollback not confirmed")


def recover(site, *, automatic=False):
    # Recheck on the next status read or visibility change. Never compensate a
    # successful batch automatically: that needs a stopped publisher.
    with db() as conn:
        marker = get(conn, site, "edge-switch", "current")
        if not marker:
            return
        if "started" not in marker or time.time() < marker["started"] + GRACE:
            if automatic:
                return
            raise RuntimeError("Wait five minutes after reservation")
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
                logging.getLogger(__name__).error(
                    "EDGE_RECOVERY_REQUIRED site=%s state=%s", site, reason
                )
                return
    else:
        restore(site, marker)
    with db() as conn:
        if get(conn, site, "edge-switch", "current") != marker:
            if automatic:
                return
            raise RuntimeError("Reservation changed")
        for slug in marker["slugs"]:
            if get(conn, "studio", "edge-reservation", slug) != site:
                raise RuntimeError("Alias reservation changed")
            put(conn, "studio", "edge-reservation", slug, None)
        request = marker["operation"]
        if get(conn, site, "release-pending", "current") == request:
            put(conn, site, "release", request, {
                "requestId": request, "status": "failed", "errorCode": "PUBLISH_FAILED",
            })
        put(conn, site, "edge-switch", "current", None)


def release_alias(site, slug):
    with db() as conn:
        if (get(conn, site, "edge-switch", "current")
                or get(conn, site, "publication", "reopenUntil") is None
                or get(conn, "studio", "edge-reservation", slug)):
            raise RuntimeError("Withdraw the site before releasing an alias")
        pending = get(conn, site, "release-pending", "current")
        if pending and get(conn, site, "release", pending)["status"] == "pending":
            raise RuntimeError("Publication pending")
        names = domains.addresses(conn, site)
        if slug not in names[1:] or domains.resolve(conn, slug) != site:
            raise RuntimeError("Only an owned secondary alias can be released")
        if os.getenv("GRIGO_PUBLISH_STACK"):
            etag = assets._store("describe-key-value-store")["ETag"]
            value = assets._pointer(slug)
            if value is not None:
                if value != assets._json({"owner": assets._owner(site)}).decode():
                    raise RuntimeError("Expected withdrawn pointer")
                assets._store("update-keys", IfMatch=etag, Deletes=[{"Key": slug}])
        put(conn, "studio", "domain", slug, None)
        put(conn, site, "domains", "current", [name for name in names if name != slug])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site")
    parser.add_argument("--release-alias")
    args = parser.parse_args()
    if args.release_alias:
        release_alias(args.site, args.release_alias)
    else:
        recover(args.site)
