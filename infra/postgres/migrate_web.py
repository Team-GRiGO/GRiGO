"""Read-only SQLite snapshot rehearsal. Commit only with the app stopped."""
import argparse
import json
import sqlite3
import subprocess
from contextlib import nullcontext

import psycopg

# Only identifiers from this list enter SQL. Legacy snapshots may have none
# of these tables. Name the columns so a changed SQLite layout cannot silently
# swap fields or drop a new one.
FEATURE_TABLES = {
    "booking_sessions": ("control", "site,id,title,starts,ends,closes,cancel_until,capacity,open"),
    "booking_founder_cancels": ("control", "site,id"),
    "visits": ("runtime", "site,event_id,day,release_id,visitor_id,type,block_id"),
    "visit_hours": ("runtime", "site,event_id,hour"),
    "submissions": ("runtime", "site,id,request_key,digest,created,release_id,form,answers,member_id,status"),
    "bookings": ("runtime", "site,id,request_key,digest,created,session_id,member_id,session,answers,status,cancelled"),
    "voice_entries": (
        "runtime",
        "site,id,request_key,digest,created,release_id,kind,member_id,voice_version,survey_version,config,payload,moderation",
    ),
    "voice_refinements": ("runtime", "site,entry_id,status,redacted_summary,rating,normalized_choices,pii_masked,updated"),
    "order_stock": ("control", "site,item_id,stock"),
    "order_founder_cancels": ("control", "site,id"),
    "orders": ("runtime", "site,id,request_key,digest,created,expires,member_id,total,answers,status,cancelled"),
    "order_items": ("runtime", "site,order_id,position,item_id,name,price,quantity"),
    "module_notices": ("runtime", "site,module,record_id,created,state,attempt"),
}


def runtime_visible(site, kind, key, data):
    # Must match the SELECT-only runtime_public policy in web_orders.sql.
    return (
        kind in ("active", "publication")
        or (kind in ("collect", "domains", "published-pages") and key == "current")
        or (kind in ("forms", "customers", "booking", "orders") and key == "open")
        or (kind == "voice" and key in ("open", "config"))
        or (kind == "domain" and site == "studio")
        or (kind == "catalog-item" and json.loads(data)["visible"])
    )


def source_rows(source, table, columns):
    names = {r[1] for r in source.execute(f"PRAGMA table_info({table})")}
    if not names:
        return []
    if names != set(columns.split(",")):
        raise ValueError("Unexpected source columns: " + table)
    condition = " WHERE site <> 'admin'" if table == "logins" else ""
    return source.execute(f"SELECT {columns} FROM {table}{condition}").fetchall()


def transfer_features(source, conn, scope):
    # The public role cannot read submission answers or the notice queue.
    # Check all existing values through control before attempting either
    # import, then compare every field again after both roles commit.
    for table, (writer, columns) in FEATURE_TABLES.items():
        if scope not in (writer, "control", "verify"):
            continue
        rows = source_rows(source, table, columns)
        if scope == writer:
            params = ",".join(["%s"] * len(columns.split(",")))
            with conn.cursor() as cursor:
                cursor.executemany(
                    f"INSERT INTO {table} ({columns}) VALUES ({params}) ON CONFLICT DO NOTHING",
                    rows,
                )
        if scope in ("control", "verify"):
            actual = set(conn.execute(f"SELECT {columns} FROM {table}").fetchall())
            expected = set(rows)
            if len(expected) != len(rows) or not actual <= expected:
                raise ValueError("Target differs: " + table)
            if (scope == "verify" or writer == "control") and actual != expected:
                raise ValueError("Target incomplete: " + table)
        print(scope, table, len(rows), "source rows")


def verify_published_images(records, conn, apply):
    """Compare the runtime projection separately. The raw editor row stays private."""
    from packages.section_images import selected

    wanted = {"active": "current", "published-pages": "current", "publication": "reopenUntil", "files": "editor"}
    photos = {}
    shown = {}
    for site, kind, key, data in records:
        if wanted.get(kind) == key:
            photos.setdefault(site, {})[kind] = json.loads(data)
        elif kind == "catalog-item":
            item = json.loads(data)
            if item["visible"] and item["image"]:
                shown.setdefault(site, set()).add(item["image"])
    expected = set()
    for site, values in photos.items():
        if not values.get("active") or values.get("publication") is not None:
            continue
        pages = [values["active"], *(values.get("published-pages") or [])]
        assets = selected(*(page.get("spec", {}) for page in pages)) | shown.get(site, set())
        for asset in assets:
            digest = (values.get("files") or {}).get(asset, {}).get("digest")
            if not digest:
                raise ValueError("Missing published image digest")
            expected.add((site, asset, digest))
    actual = set(conn.execute("SELECT site,asset,digest FROM grigo.published_image_digests").fetchall())
    if not actual <= expected or (apply and actual != expected):
        raise ValueError("Target differs: published image digests")
    print("runtime published image digests", len(actual), "matched")


def migrate(source, connect, apply=False):
    # The public API reads active releases written by the control API.
    records = source_rows(source, "records", "site,kind,id,data")
    logins = source_rows(source, "logins", "site,kind,id,provider,value,expires")
    if not records:
        raise ValueError("Unexpected empty source")
    if any(site == "admin" and kind == "member" for site, kind, _, _ in records):
        raise ValueError("Unexpected administrator membership in OAuth records")
    for scope in ("control", "runtime"):
        with connect(scope) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
            for table, rows, query in (
                ("records", records, "INSERT INTO records VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING"),
                ("logins", logins, "INSERT INTO logins VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING"),
            ):
                if table == "records":
                    subset = [row for row in rows if (row[1] != "member" or row[0] == "studio") == (scope == "control")]
                    visible = [row for row in rows if runtime_visible(*row)] if scope == "runtime" else []
                else:
                    subset = [row for row in rows if (row[0] == "studio") == (scope == "control")]
                    visible = []
                with conn.cursor() as cursor:
                    cursor.executemany(query, subset)
                if table == "records":
                    links = [(site, key, json.loads(value)) for site, kind, key, value in subset if kind == "member"]
                    with conn.cursor() as cursor:
                        cursor.executemany(
                            "INSERT INTO accounts(site,user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                            [(site, user) for site, _, user in links],
                        )
                        cursor.executemany(
                            "INSERT INTO oauth_links(site,subject_key,user_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                            links,
                        )
                    linked = conn.execute("SELECT site,subject_key,user_id,provider FROM oauth_links").fetchall()
                    accounts = conn.execute("SELECT site,user_id FROM accounts").fetchall()
                    # A frozen SQLite snapshot cannot attest a provider, even on retry.
                    if any(provider is not None for _, _, _, provider in linked):
                        raise ValueError("Unverified OAuth provider: " + scope + "; stop and reconcile")
                    if set(links) != {(site, key, user) for site, key, user, _ in linked} or set(accounts) != {(site, user) for site, _, user in links}:
                        raise ValueError("Identity mismatch: " + scope)
                    print(scope, "OAuth links", len(links), "matched")
                # Runtime reads published data after the control transaction commits.
                actual = set(conn.execute("SELECT * FROM " + table).fetchall())
                target = set(subset + visible)
                if visible and not apply:
                    # Control rolls back in rehearsal. Compare any already
                    # committed public rows with all four fields in the source.
                    target = set(subset) | (actual & set(visible))
                if actual != target:
                    raise ValueError("Target differs: " + scope + "/" + table)
                print(scope, table, len(subset), "matched")
            if scope == "runtime":
                verify_published_images(records, conn, apply)
            transfer_features(source, conn, scope)
            if not apply:
                conn.rollback()
    if apply:
        with connect("control") as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
            transfer_features(source, conn, "verify")
            print("All feature tables matched")


def connect(scope):
    from packages.rds import connection_settings

    return psycopg.connect(
        **connection_settings(scope),
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000",
    )


def ensure_stopped():
    services = subprocess.check_output(
        ["systemctl", "list-units", "--type=service", "--state=active,activating,deactivating,reloading",
         "--no-legend", "grigo-web*", "grigo-check*", "grigo-worker*", "grigo-recovery*"], text=True
    )
    if services.strip():
        raise SystemExit("Stop application writers and checkers before migration")
    # Include older workers launched manually without the shared directory lock.
    pattern = r"(^|[[:space:]/])(workers[./]checks[./]main|packages[./]edge_recovery)(\.py)?([[:space:]]|$)"
    found = subprocess.run(
        ["pgrep", "-f", pattern], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    )
    if found.returncode != 1:
        raise SystemExit("Stop standalone workers and recovery tools, then recheck their status")


def main():
    from packages.cutover import DATA_ROOT, maintenance_lock

    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with maintenance_lock(migrating=True) if args.apply else nullcontext():
        if args.apply:
            ensure_stopped()
        source_path = DATA_ROOT / "mock.sqlite"
        with sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True) as snapshot:
            snapshot.execute("BEGIN")
            if snapshot.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise SystemExit("Source integrity failure")
            migrate(snapshot, connect, args.apply)


if __name__ == "__main__":
    main()
