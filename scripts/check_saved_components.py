"""Read-only EC2 preflight for pages that still reference a removed stock image."""

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Page state and restorable inputs only. Never inspect logins, form answers or visits.
PAGE_KINDS = (
    "active", "published-pages", "release-history", "release-input", "draft",
    "page-drafts", "page-originals", "job", "job-input", "proposal",
)
STOCK = re.compile(
    r"assets/(stock_[\w-]+)\.svg|(?:asset_)?(stock_[\w-]+)|/?sections/photos/(stock_[\w-]+)\.webp"
)


def references(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from references(key)
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)
    elif isinstance(value, str) and (match := STOCK.fullmatch(value)):
        yield next(name for name in match.groups() if name) + ".webp"


def check_saved(root, database, publish_dir=None):
    receipt = json.loads((root / ".local-data/component-release.json").read_bytes())
    if receipt["lock"] != json.loads((root / "components.lock.json").read_bytes()):
        raise SystemExit("Component lock differs from the preflight receipt")
    approved = {
        name.removeprefix("photos/"): value for name, value in receipt["web"]["studio"].items()
        if name.startswith("photos/")
    }
    if len(approved) != receipt["lock"]["photos"]["count"]:
        raise SystemExit("Incomplete stock photo receipt")
    if publish_dir:
        # The static publisher copies the entire tree, even files not used by this page.
        folder = publish_dir / "sections/photos"
        if not folder.is_dir() or folder.is_symlink():
            raise SystemExit("Static publisher has no verified photo directory")
        for file in folder.iterdir():
            if (file.is_symlink() or not file.is_file() or file.name not in approved
                    or hashlib.sha256(file.read_bytes()).hexdigest() != approved[file.name]):
                raise SystemExit("Unapproved or different photo in the static publisher")

    blocked = Counter()
    required = set()
    marks = ",".join("?" for _ in PAGE_KINDS)
    # Never call packages.local.db() here. It creates missing files and tables.
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
        conn.execute("PRAGMA query_only = ON")
        for kind, data in conn.execute(f"SELECT kind,data FROM records WHERE kind IN ({marks})", PAGE_KINDS):
            names = set(references(json.loads(data)))
            if names - approved.keys():
                blocked[kind] += 1
            required.update(names)
    if blocked:
        counts = ", ".join(f"{key}={blocked[key]}" for key in sorted(blocked))
        raise SystemExit("Saved content references unapproved photos. Affected rows by kind: " + counts)
    for name in required:
        file = root / "apps/studio/out/sections/photos" / name
        if (file.is_symlink() or not file.is_file()
                or hashlib.sha256(file.read_bytes()).hexdigest() != approved[name]):
            raise SystemExit("Saved photo absent or changed in the new release")
        if publish_dir and not (publish_dir / "sections/photos" / name).is_file():
            raise SystemExit("Saved photo absent from the static publisher")
    print(f"Saved stock photo references verified ({len(required)} distinct files)")


def main():
    data = Path(os.getenv("GRIGO_DATA", ""))
    if (not data.is_absolute() or os.getenv("GRIGO_STORAGE", "sqlite") != "sqlite"
            or os.getenv("GRIGO_SPLIT_DB_TEST") == "1"):
        raise SystemExit("Cannot verify the configured database. Require an absolute SQLite data directory.")
    static = os.getenv("GRIGO_PUBLISH_DIR")
    if os.getenv("GRIGO_PUBLISH_STACK") and not static:
        raise SystemExit("No static publisher directory configured")
    check_saved(ROOT, data / "mock.sqlite", Path(static) if static else None)


if __name__ == "__main__":
    main()
