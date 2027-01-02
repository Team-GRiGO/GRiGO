"""Immediate publish switch for a disposable target with a delivered generation."""

import hashlib
import os
import time
from datetime import UTC, datetime

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from packages.release_delivery import AddressTaken, claim_address
from packages.split_runtime import baseline, session


def _state(raw, site):
    row = raw.execute(
        "SELECT generation,release_id,reopen_until FROM grigo_delivery.active "
        "WHERE site_id=%s AND (generation>0 OR reopen_until IS NOT NULL)",
        (site,),
    ).fetchone()
    if not row and (demo := baseline(site)):
        row = (1, demo["releaseId"], None)
    if not row:
        return {"status": "never", "reopenUntil": None}, None
    deadline = row[2]
    return {
        "status": "live" if deadline is None else "unpublished",
        "reopenUntil": datetime.fromtimestamp(deadline, UTC).isoformat() if deadline is not None else None,
    }, row


def publication(site):
    with session(site, "visibility", owner=True) as raw:
        return _state(raw, site)[0]


def current(site):
    """Generation, release and closure deadline as observed in the target."""
    with session(site, "visibility", owner=True) as raw:
        return _state(raw, site)[1]


def change(
    site, key, action, *, generation, version, pending, check_reopen,
    queued_version=None, slug=None, already_primary=False,
):
    # Keep the original response separate from the current state. A replay
    # can arrive after a reopen or even after another generation went live.
    request = hashlib.sha256(key.encode()).hexdigest()
    with session(site, "visibility", owner=True) as raw:
        receipt = raw.execute(
            "SELECT action, result FROM grigo_delivery.visibility_receipts WHERE site=%s AND request_key=%s",
            (site, request),
        ).fetchone()
        if receipt:
            if receipt[0] != action or receipt[1].pop("slug", None) != slug:
                raise HTTPException(409, "Idempotency key already used")
            withdrawn = receipt[1].pop("withdrawn", None)
            return receipt[1], _state(raw, site)[1], False, withdrawn
        if pending and action != "unpublish":
            raise HTTPException(409, "release in progress")
        state, row = _state(raw, site)
        withdrawn = None
        if pending and row and row[:2] == (generation + 1, queued_version):
            # The worker committed but has not acknowledged the delivery.
            # Close the actual visitor copy and let control record its history.
            generation, version = row[:2]
        elif (not row and version) or (row and row[:2] != (generation, version)):
            raise HTTPException(409, "Release delivery has changed")
        elif pending:
            # The worker and this transaction serialize on the target site.
            # Neither a control rollback nor a later reopen can undo this stop.
            raw.execute(
                "INSERT INTO grigo_delivery.withdrawals(site_id,request_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (site, pending),
            )
            withdrawn = pending
        deadline = row[2] if row else None
        if row and action == "unpublish" and deadline is None:
            deadline = time.time() + 7 * 86400
        elif action == "reopen" and state["status"] != "live":
            if deadline is None or time.time() >= deadline:
                raise HTTPException(409, "publish required")
            from packages.split_images import verify

            images = raw.execute("SELECT images FROM grigo_delivery.active WHERE site_id=%s", (site,)).fetchone()[0]
            verify(site, images, os.getenv("GRIGO_DELIVERY_TARGET", "live"))
            # Control can check the matching release's pages without granting
            # this role access to the unpublished spec. Replays returned above.
            check_reopen()
            deadline = None
        elif action == "reopen" and slug is not None and not already_primary:
            raise HTTPException(409, "Site is already live")
        if action == "reopen" and slug is not None:
            try:
                claim_address(raw, site, slug)
            except AddressTaken:
                raise HTTPException(409, "DOMAIN_TAKEN") from None
        changed = row is not None and row[2] != deadline
        if changed:
            if raw.execute(
                "UPDATE grigo_delivery.active SET reopen_until=%s WHERE site_id=%s AND generation=%s AND release_id=%s",
                (deadline, site, generation, version),
            ).rowcount != 1:
                raise HTTPException(409, "Release delivery has changed")
            state, row = _state(raw, site)
        result = dict(state)
        if slug is not None:
            result["slug"] = slug
        if withdrawn:
            result["withdrawn"] = withdrawn
        raw.execute(
            "INSERT INTO grigo_delivery.visibility_receipts (site,request_key,action,result) VALUES (%s,%s,%s,%s)",
            (site, request, action, Jsonb(result)),
        )
        return state, row, changed, withdrawn
