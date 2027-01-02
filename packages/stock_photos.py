"""Stock photos pinned to the release. No lookup of withheld source files."""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STOCK = re.compile(
    r"assets/(stock_[\w-]+)\.svg|(?:asset_)?(stock_[\w-]+)|/?sections/photos/(stock_[\w-]+)\.webp"
)
# Shared by the API preflight and AI edit scope without importing the private catalog.
HERO_SCOPE = re.compile(r"첫\s*(?:화면|섹션)|히어로|hero|메인(?!\s*페이지)|맨\s*위", re.I)


def references(value, *, section=False):
    if isinstance(value, dict):
        if value.get("pageType") == "landing" and "blocks" in value and not section:
            if value.get("schemaVersion") == 1:
                return  # plain text blocks do not use renderer stock photos
            section = value.get("schemaVersion") == 2
        for key, child in value.items():
            yield from references(key, section=section)
            yield from references(child, section=section)
    elif isinstance(value, list):
        for child in value:
            yield from references(child, section=section)
    elif isinstance(value, str) and (match := STOCK.fullmatch(value)):
        yield next(name for name in match.groups() if name) + ".webp"


def approved(root):
    receipt = json.loads((root / ".local-data/component-release.json").read_bytes())
    if receipt["lock"] != json.loads((root / "components.lock.json").read_bytes()):
        raise ValueError("Component lock differs from the preflight receipt")
    files = {
        name.removeprefix("photos/"): value for name, value in receipt["web"]["studio"].items()
        if name.startswith("photos/")
    }
    if len(files) != receipt["lock"]["photos"]["count"]:
        raise ValueError("Incomplete stock photo receipt")
    return files


def require_receipt():
    """Reject a stale installation before claiming a generation or calling the model."""
    from fastapi import HTTPException

    try:
        return approved(ROOT)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "STOCK_PHOTO_CHECK_FAILED") from None


def matches(file, expected):
    return (expected is not None and not file.is_symlink() and file.is_file()
            and hashlib.sha256(file.read_bytes()).hexdigest() == expected)


def edit_choices(images):
    """A previous draft is not evidence that a stock photo can still be used."""
    from fastapi import HTTPException

    allowed = {}
    for key, description in images.items():
        if STOCK.fullmatch(key):
            try:
                require_available(key)
            except HTTPException as exc:
                if exc.detail not in {"STOCK_PHOTO_CHECK_FAILED", "STOCK_PHOTO_UNAVAILABLE"}:
                    raise
                continue
        allowed[key] = description
    return allowed


def _introduced(before, after):
    """Exact slots matter. A held image cannot move between cards or fields."""
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key, value in after.items():
            if key not in before:
                yield from references(key)
            yield from _introduced(before.get(key), value)
    elif isinstance(before, list) and isinstance(after, list):
        for index, value in enumerate(after):
            yield from _introduced(before[index] if index < len(before) else None, value)
    else:
        yield from references(after)


def check_page_changes(before, after) -> frozenset[str]:
    """Return held files only after verifying every use in this exact draft."""
    required = set(references(after))
    if not required:
        return frozenset()
    files = require_receipt()
    held = required - files.keys()
    if before and before.get("schemaVersion") == after.get("schemaVersion") == 2 and held:
        def by_id(page):
            return {**page, "blocks": {block["id"]: block for block in page["blocks"]}}

        # Reordering a section preserves its identity. Renaming a slot,
        # copying a reference or undoing a deletion is a new use.
        required.intersection_update(files)
        required.update(_introduced(by_id(before), by_id(after)))
    _require_files(required, files)
    return frozenset(held)


@contextmanager
def page_photo_errors(page):
    """Report only a validated page path and user-visible block positions to the owner."""
    from fastapi import HTTPException

    try:
        yield
    except HTTPException as error:
        path = page.get("path", "")
        if error.detail != "STOCK_PHOTO_UNAVAILABLE" or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", path):
            raise
        affected = affected_blocks(page["spec"])
        if not affected:
            raise
        raise HTTPException(409, f"STOCK_PHOTO_UNAVAILABLE:{path}:{affected}") from None


def require_publishable(home, pages):
    require_available(home)
    for page in pages:
        with page_photo_errors(page):
            require_available(page)


def affected_blocks(page):
    from fastapi import HTTPException

    affected = []
    for index, block in enumerate(page["blocks"], start=1):
        try:
            require_available(block)
        except HTTPException as error:
            if error.detail != "STOCK_PHOTO_UNAVAILABLE":
                raise
            affected.append(str(index))
    return ",".join(affected)


def check_photo_edit(page, request, selected):
    """Don't spend quota on an edit which cannot repair every held photo."""
    from fastapi import HTTPException

    try:
        require_available(page)
        return
    except HTTPException as error:
        if error.detail != "STOCK_PHOTO_UNAVAILABLE":
            raise

    affected = affected_blocks(page)
    # Only an explicit, unrestricted replacement can fix a held image through
    # AI. No prompt construction or private component files are needed here.
    replace = re.search(r"사진|이미지|\b(?:photo|image)s?\b", request, re.I)
    scoped = selected or HERO_SCOPE.search(request) or re.search(r"제목|컬러|색상|title|colou?r", request, re.I)
    if not affected or not replace or scoped:
        raise HTTPException(409, "STOCK_PHOTO_REPLACE_FIRST:" + affected)


def require_available(*pages):
    """Historical data stays immutable. Reject re-use before changing any live state."""
    required = {name for page in pages for name in references(page)}
    if required:
        _require_files(required, require_receipt())


def _require_files(required, files):
    from fastapi import HTTPException

    try:
        studio = ROOT / "apps/studio"
        # Local development serves public directly. A built release must match
        # its actual export, even if a different file remains in public.
        dev = (
            os.getenv("GRIGO_DEV_STUDIO_PUBLIC") == "1"
            and not os.getenv("GRIGO_CONTROL_ORIGIN", "").startswith("https://")
            and not os.getenv("GRIGO_PUBLISH_STACK")
        )
        base = "out" if not dev and (studio / "out").exists() else "public"
        folder = studio / base / "sections/photos"
        if any(not matches(folder / name, files.get(name)) for name in required):
            raise HTTPException(409, "STOCK_PHOTO_UNAVAILABLE")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "STOCK_PHOTO_CHECK_FAILED") from None
