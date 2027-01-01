"""Stock photos pinned to the release. No lookup of withheld source files."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STOCK = re.compile(
    r"assets/(stock_[\w-]+)\.svg|(?:asset_)?(stock_[\w-]+)|/?sections/photos/(stock_[\w-]+)\.webp"
)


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


def require_available(*pages):
    """Historical data stays immutable. Reject re-use before changing any live state."""
    from fastapi import HTTPException

    required = {name for page in pages for name in references(page)}
    if not required:
        return
    try:
        files = approved(ROOT)
        studio = ROOT / "apps/studio"
        # Local development serves public directly. A built release must match
        # its actual export, even if a different file remains in public.
        base = "out" if (studio / "out").exists() else "public"
        folder = studio / base / "sections/photos"
        if any(not matches(folder / name, files.get(name)) for name in required):
            raise HTTPException(409, "STOCK_PHOTO_UNAVAILABLE")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(503, "STOCK_PHOTO_CHECK_FAILED") from None
