"""Disposable object store for the split-DB proof. No HTTP/static access to its directory.

Only a checked, immutable WebP copy is shared. The active generation in the
target DB is the access list. Do not mount either upload directory on a CDN.
"""
import hashlib
import os
import re
import tempfile
from pathlib import Path

from fastapi import HTTPException, Response

from packages import section_images
from packages.split_runtime import session


class ImageUnavailable(ValueError):
    """An incomplete image release requires a new, explicit publish request."""


def store():
    root = os.getenv("GRIGO_TEST_IMAGE_DIR", "")
    if not root:
        raise HTTPException(501, "Image delivery requires shared storage")
    path = Path(root)
    try:
        if (os.getenv("GRIGO_STORAGE") != "postgres-test" or os.getenv("GRIGO_SPLIT_DB_TEST") != "1"
                or not path.is_absolute() or root.startswith(("//", "\\\\"))
                or path.parent == path or path.resolve(strict=True) != path or not path.is_dir()):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(503, "Invalid test image store") from None
    return path


def _path(site, digest, target):
    if not (target in ("sandbox", "live") and re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,63}", site)
            and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)):
        raise HTTPException(404)
    # One component only: no path supplied by a visitor or a mutable subdirectory.
    key = hashlib.sha256(f"{target}:{site}:{digest}".encode()).hexdigest()
    return store() / f"{key}.webp"


def _bytes(site, digest, target):
    path = _path(site, digest, target)
    try:
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        with path.open("rb") as src:
            data = src.read(section_images.MAX_IMAGE + 1)
    except OSError:
        raise HTTPException(404) from None
    if (len(data) > section_images.MAX_IMAGE or data[:4] != b"RIFF" or data[8:12] != b"WEBP"
            or hashlib.sha256(data).hexdigest() != digest):
        raise HTTPException(404)
    return data


def stage(conn, site, spec, pages, target):
    assets = section_images.selected(spec, *(p["spec"] for p in pages))
    if not assets:
        return None  # Preserve the checksum of events without uploaded images.
    manifest = {}
    for asset in sorted(assets):
        digest = section_images.image_digest(conn, site, asset)
        path = _path(site, digest, target)
        try:
            # The control side already sanitized and pinned this exact asset.
            data = section_images._read(site, asset, digest)
            if len(data) > section_images.MAX_IMAGE:
                raise HTTPException(409, "SITE_IMAGE_UNAVAILABLE")
            # A prior attempt may have left a damaged copy. Never reuse it or
            # follow a symlink. Replace only with bytes matching the pinned hash.
            if path.is_symlink():
                raise HTTPException(409, "SITE_IMAGE_UNAVAILABLE")
            try:
                _bytes(site, digest, target)
            except HTTPException:
                with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                    temporary = Path(folder) / "staged"
                    temporary.write_bytes(data)
                    os.replace(temporary, path)
            _bytes(site, digest, target)
        except (OSError, HTTPException):
            raise HTTPException(409, "SITE_IMAGE_UNAVAILABLE") from None
        manifest[asset] = digest
    return manifest


def verify(site, images, target):
    try:
        for asset, digest in images.items():
            if not section_images.UPLOAD.fullmatch(asset):
                raise HTTPException(404)
            _bytes(site, digest, target)
    except HTTPException:
        raise HTTPException(409, "SITE_IMAGE_UNAVAILABLE") from None


def verify_event(event):
    """Run before activation, including additional pages in the same generation."""
    images = event.images or {}
    pages = event.pages or []
    selected = section_images.selected(
        event.spec.model_dump(exclude_none=True), *(p.spec.model_dump(exclude_none=True) for p in pages)
    )
    if set(images) != selected:
        raise ImageUnavailable("Release image list does not match the selected images")
    try:
        verify(event.site_id, images, event.target)
    except HTTPException:
        raise ImageUnavailable("Release image copy is unavailable") from None


def serve(site, asset, if_none_match):
    if not section_images.UPLOAD.fullmatch(asset):
        raise HTTPException(404)
    with session(site, "images", owner=False) as raw:
        row = raw.execute(
            "SELECT images FROM grigo_delivery.active "
            "WHERE site_id=%s AND generation>0 AND reopen_until IS NULL", (site,),
        ).fetchone()
        digest = row[0].get(asset) if row else None
    if not digest:
        raise HTTPException(404)
    # Recheck the bytes even for a conditional request. Missing or damaged
    # objects cannot turn into a 304 or expose the original control upload.
    data = _bytes(site, digest, os.getenv("GRIGO_RUNTIME_TARGET", "live"))
    etag = f'"{digest}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
    tags = {item.strip().removeprefix("W/") for item in if_none_match.split(",")}
    if etag in tags or if_none_match.strip() == "*":
        return Response(status_code=304, headers=headers)
    return Response(data, media_type="image/webp", headers=headers)
