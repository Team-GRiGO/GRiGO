"""Read-only EC2 preflight for retired blocks and unavailable stock images."""

import json
import os
import sqlite3
import stat
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from packages.stock_photos import approved, matches, references
from workers.ai.sections.legacy import SECTIONS

try:
    from packages.cutover import RDS_REQUIRED, maintenance_lock
except ModuleNotFoundError as exc:
    if exc.name != "packages.cutover":
        raise
    # SQLite-only releases must also detect a host that has already switched.
    RDS_REQUIRED = Path("/etc/systemd/system/grigo-web@.service.d/90-rds-required.conf")
    maintenance_lock = None

ROOT = Path(__file__).resolve().parents[1]
# Page state and restorable inputs only. Never inspect logins, form answers or visits.
PAGE_KINDS = ("active", "published-pages")
HISTORICAL = (
    "draft", "page-drafts", "release-history", "release-input", "page-originals",
    "job", "job-input", "proposal",
)


def has_retired(value, blocks=False):
    """Only inspect structured references. Text can mention a retired design."""
    if isinstance(value, list):
        return any(has_retired(item, blocks) for item in value)
    if not isinstance(value, dict):
        return False
    if blocks and any(isinstance(value.get(k), str) and value[k] in SECTIONS for k in ("type", "target")):
        return True
    return any(has_retired(v, blocks or k == "blocks") for k, v in value.items())


def storage():
    try:
        marker = RDS_REQUIRED.lstat()
    except FileNotFoundError:
        expected = "sqlite"
    else:
        if not stat.S_ISREG(marker.st_mode) or not marker.st_size:
            raise SystemExit("Invalid RDS cutover marker")
        expected = "rds"
    if (os.getenv("GRIGO_STORAGE", "sqlite") != expected
            or os.getenv("GRIGO_PREFLIGHT_STORAGE", expected) != expected
            or os.getenv("GRIGO_SPLIT_DB_TEST") == "1"):
        raise SystemExit("Database configuration does not match the cutover marker")
    return expected


@contextmanager
def snapshot(database):
    if database is not None:
        # Never call packages.local.db() here. It creates missing files and tables.
        uri = database.resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.execute("PRAGMA query_only = ON")
            yield conn, "?"
        return

    try:
        from packages.rds import SEOUL_CA, transaction

        if not all(os.getenv(key, "").strip() for key in ("GRIGO_RDS_HOST", "GRIGO_RDS_CONTROL_PASSWORD")):
            raise RuntimeError
        ca = Path(SEOUL_CA)
        if not ca.is_file() or not ca.stat().st_size or not os.access(ca, os.R_OK):
            raise RuntimeError
        # The runtime role cannot see draft or recovery rows under RLS.
        with transaction("control", read_only=True) as conn:
            yield conn, "%s"
    except Exception:
        # Never include connection details or row data in a deployment error.
        raise SystemExit("Cannot verify saved pages in RDS. Deployment stopped.") from None


def check_saved(root, database, publish_dir=None):
    files = approved(root)
    if publish_dir:
        # The static publisher copies the entire tree, even files not used by this page.
        folder = publish_dir / "sections/photos"
        if not folder.is_dir() or folder.is_symlink():
            raise SystemExit("Static publisher has no verified photo directory")
        for file in folder.iterdir():
            if not matches(file, files.get(file.name)):
                raise SystemExit("Unapproved or different photo in the static publisher")

    blocked, warnings, retired = Counter(), Counter(), Counter()
    required = set()
    kinds = PAGE_KINDS + HISTORICAL
    with snapshot(database) as (conn, bind):
        marks = ",".join(bind for _ in kinds)
        # Read publication state in the same snapshot as the page.
        # Both a future and an expired deadline mean the site is offline.
        query = f"""SELECT p.kind,p.data,s.data FROM records AS p
                    LEFT JOIN records AS s ON s.site=p.site
                        AND s.kind='publication' AND s.id='reopenUntil'
                    WHERE p.kind IN ({marks})"""
        for kind, data, state in conn.execute(query, kinds):
            row = json.loads(data)
            if has_retired(row):
                retired[kind] += 1
            names = set(references(row))
            deadline = json.loads(state) if state is not None else None
            archive = kind in HISTORICAL or type(deadline) in (int, float)
            if names - files.keys():
                (warnings if archive else blocked)[kind] += 1
            if not archive:
                required.update(names)
    if retired:
        counts = ", ".join(f"{key}={retired[key]}" for key in sorted(retired))
        raise SystemExit("Migrate retired sections on a verified copy before deployment. Affected rows by kind: " + counts)
    if warnings:
        counts = ", ".join(f"{key}={warnings[key]}" for key in sorted(warnings))
        print("Warning: draft, offline or historical photos cannot be reused until reviewed. Affected rows by kind: " + counts)
    if blocked:
        counts = ", ".join(f"{key}={blocked[key]}" for key in sorted(blocked))
        raise SystemExit("Saved content references unapproved photos. Affected rows by kind: " + counts)
    for name in required:
        file = root / "apps/studio/out/sections/photos" / name
        if not matches(file, files[name]):
            raise SystemExit("Saved photo absent or changed in the new release")
        if publish_dir and not (publish_dir / "sections/photos" / name).is_file():
            raise SystemExit("Saved photo absent from the static publisher")
    print(f"Saved stock photo references verified ({len(required)} distinct files)")


def main():
    mode = storage()
    database = None
    if mode == "sqlite":
        data = Path(os.getenv("GRIGO_DATA", ""))
        if not data.is_absolute():
            raise SystemExit("Cannot verify the configured database. Require an absolute SQLite data directory.")
        database = data / "mock.sqlite"
    elif maintenance_lock is None:
        raise SystemExit("This release cannot verify RDS. Deployment stopped.")
    static = os.getenv("GRIGO_PUBLISH_DIR")
    if os.getenv("GRIGO_PUBLISH_STACK") and not static:
        raise SystemExit("No static publisher directory configured")
    with maintenance_lock() if maintenance_lock else nullcontext():
        storage()
        check_saved(ROOT, database, Path(static) if static else None)
        storage()  # Also reject a concurrent cutover or rollback from a direct CLI check.


if __name__ == "__main__":
    main()
