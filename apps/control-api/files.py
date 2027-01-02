"""An attachment stays private until the owner selects its cleaned WebP in a public release."""

import asyncio
import hashlib
import io
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from PIL import Image, ImageOps

from packages.local import db, get, once, owner, put
from packages.section_images import (
    MAX_IMAGE, WEBP, check_pin_limit, choices, folder, free_unused_pins, image_digest, pending_cleanup, pinned, serve,
)
from packages.sitespec import Strict

IMAGES = (".jpg", ".jpeg", ".png", ".webp")
TEXTS = (".html", ".htm", ".css", ".js", ".jsx", ".ts", ".tsx", ".json", ".md", ".txt", ".py")
MAX_TEXT = 100_000
MAX_PIXELS = 25_000_000  # a small file can still decode to gigabytes
SIDE = 2048
KEEP = 50  # the newest files of one site; older ones are deleted
MAX_WAITING = 20  # uploads held in memory at once, over all sites
# One at a time: a decoded image can take 100 MB. A pool of its own, so that uploads
# waiting here do not take the threads that answer every other request.
POOL = ThreadPoolExecutor(1, "upload")
waiting = 0

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/sites/{siteId}", dependencies=[Depends(owner)])


class Uploaded(Strict):
    fileId: str
    name: str
    kind: Literal["image", "text"]
    size: int


class EditorImage(Strict):
    id: str
    label: str
    hero: bool
    source: Literal["stock", "upload"]


class EditorImages(Strict):
    images: list[EditorImage]


@router.get("/editor-images", response_model=EditorImages)
def editor_images(siteId: str, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    with db(read_only=True) as c:
        return {"images": choices(c, siteId)}


@router.get("/editor-images/{assetId}", response_class=Response, responses={200: WEBP})
def preview(siteId: str, assetId: str):
    with db(read_only=True) as c:
        digest = image_digest(c, siteId, assetId, preview=True)
    return serve(siteId, assetId, digest, preview=True)


def as_webp(data):
    """Prove it is an image and drop its metadata, such as where a photo was taken."""
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, "image too large")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((SIDE, SIDE))
            clean = image.convert("RGBA" if image.has_transparency_data else "RGB")
            clean.info.clear()
            out = io.BytesIO()
            clean.save(out, "WEBP", quality=90)
            return out.getvalue()
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - a broken image can raise almost anything
        raise HTTPException(415, "not a readable image") from None


def as_text(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        raise HTTPException(415, "not UTF-8 text")
    if not text.strip():
        raise HTTPException(422, "empty file")
    return text.encode()


def store(site, key, name, kind, data, purpose="attachment"):
    digest = hashlib.sha256(data).hexdigest()
    clean = as_webp(data) if kind == "image" else as_text(data)
    if kind == "image" and len(clean) > MAX_IMAGE:
        raise HTTPException(413, "file too large")
    path = folder(site)
    new, old = [], []

    def create(file):
        retained = free_unused_pins(c, site, expired=old) if kind == "image" else pinned(c, site)
        if kind == "image" and purpose == "editor":
            check_pin_limit(c, site, retained, len(clean))
        old.extend(pending_cleanup(c, site, retained))
        path.mkdir(parents=True, exist_ok=True)
        new.append(file)
        (path / file).write_bytes(clean)
        saved = dict(fileId=file, name=name, kind=kind, size=len(clean))
        files = [*(get(c, site, "files", "current") or []), saved]
        old.extend(f["fileId"] for f in files[:-KEEP] if "asset_upload_" + f["fileId"] not in retained)
        put(c, site, "files", "current", files[-KEEP:])
        return saved

    def remove(ids):
        for file in ids:
            try:
                (path / file).unlink(missing_ok=True)
            except OSError as error:  # a file left on the disk must not fail the upload
                log.warning("file not removed: %s %s %s", site, file, type(error).__name__)

    try:
        with db() as c:
            req = {"name": name, "digest": digest}
            req_digest = hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()
            prior = get(c, site, "file-key", key)
            if prior:
                if prior["digest"] != req_digest:
                    raise HTTPException(409, "key reused")
                saved = prior["result"]
                kept = {f["fileId"] for f in get(c, site, "files", "current") or []}
                if saved["fileId"] not in kept or not (path / saved["fileId"]).is_file():
                    raise HTTPException(
                        410,
                        "FILE_EXPIRED: previously uploaded file is no longer kept; upload again with a new Idempotency-Key",
                    )
            else:
                saved = once(c, site, "file", key, req, create)
    except BaseException:
        remove(new)
        raise
    remove(old)  # only after the commit: until then the site still lists them
    return saved


def attached(c, site, ids):
    """The (name, content) of each file: text as str, an image as WebP bytes."""
    files = {f["fileId"]: f for f in get(c, site, "files", "current") or []}
    try:
        found = [(files[i], (folder(site) / i).read_bytes()) for i in dict.fromkeys(ids)]
    except (KeyError, FileNotFoundError):
        raise HTTPException(422, "unknown file") from None
    return [(f["name"], d if f["kind"] == "image" else d.decode()) for f, d in found]


@router.post(
    "/files",
    status_code=201,
    response_model=Uploaded,
    responses={
        409: {"description": "Idempotency conflict, SITE_IMAGE_LIMIT or SITE_IMAGE_STORAGE_LIMIT"},
        410: {"description": "Previously uploaded file expired; re-upload with a new Idempotency-Key"},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload(
    siteId: str,
    request: Request,
    name: str = Query(min_length=1, max_length=200),
    purpose: Literal["attachment", "editor"] = "attachment",
    idempotency_key: str = Header(min_length=1),
):
    """Store one file. The body is the file itself; its name tells image from text."""
    ending = os.path.splitext(name.lower())[1]
    if ending not in IMAGES + TEXTS:
        raise HTTPException(415, "unsupported file type")
    kind = "image" if ending in IMAGES else "text"
    limit = MAX_IMAGE if kind == "image" else MAX_TEXT
    global waiting
    if waiting >= MAX_WAITING:
        raise HTTPException(429, "too many uploads")
    waiting += 1
    try:
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > limit:
                raise HTTPException(413, "file too large")
        args = (siteId, idempotency_key, name, kind, bytes(data), purpose)
        return await asyncio.get_running_loop().run_in_executor(POOL, store, *args)
    finally:
        waiting -= 1
