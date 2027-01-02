"""Read-only SQLite inventory; prints counts, never record values or sessions."""

import argparse
import sqlite3
import sys
from pathlib import Path

KNOWN = (
    "ai-call", "ai-call-since", "ai-task-call", "aws-cost", "aws-cost-status",
    "active", "booking", "booking-session-key", "catalog-item", "catalog-item-key",
    "collect", "control", "control-key", "control-log",
    "conversion-account", "conversion-since", "creator-appeal", "creator-item",
    "creator-report", "creator-report-key", "creator-report-open", "creator-submit-key",
    "creator-version", "creator-version-key", "customers", "daily-job-count", "draft",
    "file-key", "files", "first-generation", "first-login", "forms", "job", "job-call", "job-input", "job-key", "job-lease", "job-meta", "job-prompt", "job-run",
    "login-start", "login-success", "market-receipt-meta", "member", "mfa-recovery", "orders",
    "personal-site", "proposal", "publication", "publication-key",
    "release", "release-generation", "release-history", "release-input",
    "release-key", "release-pending", "running-jobs", "traffic-since", "voice",
)


def inventory(path: Path) -> tuple[dict[str, int], int, int, int, int, int, int, int]:
    if not path.is_file():
        raise ValueError("Source file does not exist")
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        conn.execute("BEGIN")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "records" not in tables:
            raise ValueError("Expected records table is missing")
        counts = dict.fromkeys(KNOWN, 0)
        unknown = 0
        for kind, count in conn.execute("SELECT kind,COUNT(*) FROM records GROUP BY kind"):
            if kind in counts:
                counts[kind] = count
            else:
                unknown += count
        logins = conn.execute("SELECT COUNT(*) FROM logins").fetchone()[0] if "logins" in tables else 0
        visits = conn.execute("SELECT COUNT(*) FROM visits").fetchone()[0] if "visits" in tables else 0
        applied = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] if "submissions" in tables else 0
        booked = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] if "bookings" in tables else 0
        voiced = conn.execute("SELECT COUNT(*) FROM voice_entries").fetchone()[0] if "voice_entries" in tables else 0
        ordered = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] if "orders" in tables else 0
        return counts, unknown, logins, visits, applied, booked, voiced, ordered


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Existing SQLite mock.sqlite source")
    args = parser.parse_args()
    try:
        counts, unknown, logins, visits, applied, booked, voiced, ordered = inventory(args.path)
    except (sqlite3.Error, ValueError, OSError):
        print("FAILED: cannot read expected SQLite source")
        return 1
    for kind, count in counts.items():
        if count:
            print(f"{kind}: {count}")
    print(f"unknown record kinds: {unknown}")
    print(f"login/state rows: {logins}")
    print(f"visit rows: {visits}")
    print(f"submission rows: {applied}")
    print(f"booking rows: {booked}")
    print(f"voice rows: {voiced}")
    print(f"order rows: {ordered}")
    print("NOTE: counts only; no data was migrated. Do not migrate sessions without a reviewed plan.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
