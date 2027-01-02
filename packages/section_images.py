"""Site-scoped photo selections. Attaching a file alone never publishes it."""

import hashlib
import json
import os
import re

from fastapi import HTTPException, Response

from packages.hidden import public_spec
from packages.local import get, put
from packages.sitespec import IMAGE_KEYS, ROOT, within_edits

UPLOAD = re.compile(r"asset_upload_([a-f0-9]{32})")
STOCK = re.compile(r"asset_stock_[A-Za-z0-9_-]+")
CATALOG = "catalog-item"  # records kind, one row per item of packages/catalog.py
SHOWN = '%"visible": true%'  # quotes inside values are escaped, so only the real key matches
MAX_IMAGE = 5_000_000
MAX_PINNED = 50  # Distinct uploads in the working drafts, across all pages.
MAX_PINNED_BYTES = MAX_PINNED * MAX_IMAGE  # Includes photos retained only for recovery.
WEBP = {"content": {"image/webp": {"schema": {"type": "string", "format": "binary"}}}}


def folder(site):
    return ROOT / os.getenv("GRIGO_DATA", ".local-data") / "files" / site


def photo_path(site, asset):
    match = UPLOAD.fullmatch(asset)
    if not match or not re.fullmatch(r"[A-Za-z0-9_-]+", site):
        raise HTTPException(404)
    directory = folder(site)
    path = directory / match[1]
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise HTTPException(404)
    return path


def _slots(value, key=""):
    if isinstance(value, dict):
        for name, child in value.items():
            yield from _slots(child, name)
    elif isinstance(value, list):
        for child in value:
            yield from _slots(child, key)
    elif isinstance(value, str) and key in IMAGE_KEYS:
        yield value


def photo_slots(*specs):
    return {
        image for spec in specs if spec.get("schemaVersion") == 2
        for block in spec.get("blocks", []) for image in _slots(block["props"])
    }


def selected(*specs):
    return {image for image in photo_slots(*specs) if image.startswith("asset_upload_")}


def visible(*specs):
    """Uploads that visitors can see. Photos the founder took off stay private."""
    return selected(*specs) & selected(*map(public_spec, specs))


def catalog_rows(c, site, shown=False):
    """(id, data) of each catalog item."""
    rows = c.execute(
        "SELECT id,data FROM records WHERE site=? AND kind=? AND data LIKE ?",
        (site, CATALOG, SHOWN if shown else "%"),
    ).fetchall()
    return [(key, json.loads(data)) for key, data in rows]


def catalog_photos(c, site, shown=False):
    return {data["image"] for _, data in catalog_rows(c, site, shown) if data["image"]}


def keep_photo(c, site, asset):
    """Pin one uploaded photo outside a page, under the same limits."""
    require_uploads(c, site, {"schemaVersion": 2, "blocks": [{"props": {"image": asset}}]}, pin=True)


def _uploads(c, site):
    return {
        "asset_upload_" + item["fileId"]: item["name"]
        for item in get(c, site, "files", "current") or [] if item["kind"] == "image"
    }


def pinned(c, site):
    return get(c, site, "files", "editor") or {}


def _read(site, asset, digest):
    try:
        data = photo_path(site, asset).read_bytes()
    except OSError:
        raise HTTPException(404) from None
    if (data[:4] != b"RIFF" or data[8:12] != b"WEBP"
            or (digest is not None and hashlib.sha256(data).hexdigest() != digest)):
        raise HTTPException(404)
    return data


def image_digest(c, site, asset, *, preview=False):
    """Authorize within the same snapshot as the page, before touching any files."""
    if not preview and os.getenv("GRIGO_STORAGE") == "rds":
        # Do not grant the public role access to editor metadata or draft uploads.
        row = c.execute(
            "SELECT digest FROM grigo.published_image_digests WHERE site=? AND asset=?",
            (site, asset),
        ).fetchone()
        if not row:
            raise HTTPException(404)
        return row[0]
    saved = pinned(c, site).get(asset)
    if saved:
        return saved["digest"]
    if preview and asset in _uploads(c, site):
        return None
    raise HTTPException(404)


def serve(site, asset, digest, *, preview=False, if_none_match=""):
    """Only public, immutable WebP files may be revalidated by the browser."""
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if not preview:
        if not digest:
            raise HTTPException(404)
        etag = f'"{digest}"'
        headers.update({"Cache-Control": "private, no-cache", "ETag": etag})
        tags = {item.strip().removeprefix("W/") for item in if_none_match.split(",")}
        if etag in tags or if_none_match.strip() == "*":
            photo_path(site, asset)  # A missing or unsafe file must not yield a 304.
            return Response(status_code=304, headers=headers)
    return Response(_read(site, asset, digest), media_type="image/webp", headers=headers)


def free_unused_pins(c, site, *, incoming=frozenset(), expired=None):
    """At capacity, release only unused photos within the writer transaction.

    Reserve the union of every page in this request, including unsaved ones.
    Unlinked file IDs outside the temporary list wait for the next committed
    upload before filesystem cleanup; failed writes therefore lose nothing.
    """
    saved = pinned(c, site)
    if len(saved) + max(1, len(incoming.difference(saved))) <= MAX_PINNED:
        return saved
    temporary = set(_uploads(c, site))
    candidates = {asset for asset in saved if asset not in incoming and UPLOAD.fullmatch(asset)}
    if expired is None and not incoming:
        candidates.intersection_update(temporary)
    if not candidates:
        return saved
    # Use only page-bearing rows under this site's lock, including work that
    # can be recovered after a restart. A possible reference must keep the pin.
    rows = c.execute(
        "SELECT data FROM records WHERE site=? AND kind IN "
        "('draft','page-drafts','page-originals','job','job-input','active','published-pages',"
        "'release-history','release-input','proposal','proposal-pages','catalog-item') AND data LIKE ?",
        (site, "%asset_upload_%"),
    )
    for (data,) in rows:
        candidates.difference_update(m.group(0) for m in UPLOAD.finditer(data))
        if not candidates:
            return saved
    deferred = []
    for asset in candidates:
        if asset not in temporary:
            (expired if expired is not None else deferred).append(asset.removeprefix("asset_upload_"))
        del saved[asset]
    if deferred:
        waiting = get(c, site, "files", "expired") or []
        put(c, site, "files", "expired", waiting + deferred)
    put(c, site, "files", "editor", saved)
    return saved


def _stored_size(site, asset, record):
    if "size" in record:
        return record["size"]
    # Older pins predate size accounting. A missing file must never free its slot.
    try:
        return photo_path(site, asset).stat().st_size
    except (HTTPException, OSError):
        return MAX_IMAGE


def check_pin_limit(c, site, saved, size, *, incoming=None):
    """Preflight an editor upload and recheck its real selection under the writer lock."""
    pending = int(incoming is None)  # The uploaded file has no asset ID yet.
    incoming = incoming or set()
    if len(saved.keys() | incoming) + pending > MAX_PINNED:
        # Job and publication history keep their files, not lifetime editor slots.
        home = get(c, site, "draft", "current") or {}
        pages = get(c, site, "page-drafts", "current") or []
        editing = selected(home.get("spec", {}), *(page["spec"] for page in pages)) | catalog_photos(c, site)
        if (pending or incoming - editing) and len(editing | incoming) + pending > MAX_PINNED:
            raise HTTPException(409, "SITE_IMAGE_LIMIT")
    if size and size + sum(_stored_size(site, key, item) for key, item in saved.items()) > MAX_PINNED_BYTES:
        raise HTTPException(409, "SITE_IMAGE_STORAGE_LIMIT")


def pending_cleanup(c, site, retained):
    """Dequeue only valid, still unreachable file names before upload commits."""
    waiting = get(c, site, "files", "expired")
    if not waiting:
        return []
    active = set(retained).union(_uploads(c, site))
    put(c, site, "files", "expired", [])
    return [
        key for key in waiting if re.fullmatch(r"[a-f0-9]{32}", key)
        and "asset_upload_" + key not in active
    ]


def require_uploads(c, site, spec, pages=(), *, pin=False, keep=()):
    """Only explicit, authenticated edits can pin a sanitized image for future restores."""
    assets = selected(spec, *(page["spec"] for page in pages))
    if not assets:
        return
    if os.getenv("GRIGO_SPLIT_DB_TEST") == "1":
        raise HTTPException(501, "Image delivery requires shared storage")
    saved = pinned(c, site)
    current = _uploads(c, site) if pin else {}
    additional = assets.difference(saved)
    if not additional.issubset(current):
        raise HTTPException(422, "UNKNOWN_SITE_IMAGE")
    if additional and len(saved) + len(additional) > MAX_PINNED:
        saved = free_unused_pins(c, site, incoming=assets.union(keep))
    additions = {}
    for asset in assets:
        try:
            data = _read(site, asset, saved[asset]["digest"] if asset in saved else None)
        except HTTPException:
            raise HTTPException(409, "SITE_IMAGE_UNAVAILABLE") from None
        if asset not in saved:
            additions[asset] = {"label": current[asset], "digest": hashlib.sha256(data).hexdigest(), "size": len(data)}
    if pin:
        check_pin_limit(c, site, saved, sum(item["size"] for item in additions.values()), incoming=assets.union(keep))
    if additions:
        put(c, site, "files", "editor", {**saved, **additions})


def _stock():
    # #281 owns the release receipt. Without that dependency don't admit new stock IDs.
    try:
        from packages import stock_photos
        from workers.ai.sections import compose, photos

        approved = stock_photos.approved(stock_photos.ROOT)
        return {
            asset: (label, compose.can_be_hero_background(asset))
            for _, options in photos.topics().values() for asset, label in options.items()
            if STOCK.fullmatch(asset) and asset.removeprefix("asset_") + ".webp" in approved
        }
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def choices(c, site):
    uploads = {asset: item["label"] for asset, item in pinned(c, site).items()}
    uploads.update(_uploads(c, site))
    images = []
    for asset, name in uploads.items():
        try:
            photo_path(site, asset)
        except HTTPException:
            continue
        images.append({"id": asset, "label": name, "hero": True, "source": "upload"})
    for asset, (name, hero) in _stock().items():
        images.append({"id": asset, "label": name, "hero": hero, "source": "stock"})
    return images


def editable(c, site, original, spec, *, keep=(), saved_draft=None):
    stock = None
    retained = None

    def allowed(asset, *, hero, personal):
        nonlocal stock, retained
        if UPLOAD.fullmatch(asset):
            return True  # verified below against the site's own file records
        if personal or not STOCK.fullmatch(asset):
            return False
        if stock is None:
            stock = _stock()
        from packages.stock_photos import require_available

        if asset not in stock:
            if saved_draft is None:
                # AI input, publication and new pages cannot inherit a private
                # choice. Distinguish a withdrawn asset from a malformed edit.
                require_available(asset)
                return False
            # Only a private save can retain a choice. Compare the complete
            # submitted spec to the last saved slots, never to the AI source.
            if retained is None:
                from packages.stock_photos import check_page_changes

                retained = check_page_changes(saved_draft, spec)
            return asset.removeprefix("asset_") + ".webp" in retained
        if hero and not stock[asset][1]:
            return False
        require_available(asset)
        return True

    if not within_edits(original, spec, allow_image=allowed):
        return False
    require_uploads(c, site, spec, pin=True, keep=keep)
    return True
