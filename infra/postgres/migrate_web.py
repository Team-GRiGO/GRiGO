"""Read-only SQLite snapshot rehearsal. Commit only with the app stopped."""
import argparse
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import psycopg


def migrate(source, connect, apply=False):
    # The public API reads active releases written by the control API.
    records = source.execute("SELECT site,kind,id,data FROM records").fetchall()
    logins = source.execute("SELECT site,kind,id,provider,value,expires FROM logins WHERE site <> 'admin'").fetchall()
    if not records:
        raise ValueError("Unexpected empty source")
    for scope in ("control", "runtime"):
        with connect(scope) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (0x475249474F,))
            for table, rows, query in (
                ("records", records, "INSERT INTO records VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING"),
                ("logins", logins, "INSERT INTO logins VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING"),
            ):
                if table == "records":
                    subset = [row for row in rows if (row[1] != "member" or row[0] == "studio") == (scope == "control")]
                    visible = [row for row in rows if row[1] in ("active", "publication")] if scope == "runtime" else []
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
            if not apply:
                conn.rollback()


def connect(scope):
    from packages.rds import seoul_host

    return psycopg.connect(
        host=seoul_host(), dbname="grigo_web", user="grigo_web_" + scope,
        password=os.environ["GRIGO_RDS_" + scope.upper() + "_PASSWORD"],
        sslmode="verify-full", sslrootcert="/etc/grigo/seoul.pem",
        connect_timeout=5, options="-c search_path=pg_catalog,grigo -c lock_timeout=6000",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        services = subprocess.check_output(
            ["systemctl", "list-units", "--type=service", "--state=active,activating,deactivating",
             "--no-legend", "grigo-web*"], text=True
        )
        if services.strip():
            raise SystemExit("Stop application writers before migration")
    source_path = Path("/var/lib/grigo-alpha/mock.sqlite")
    with sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True) as snapshot:
        snapshot.execute("BEGIN")
        if snapshot.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise SystemExit("Source integrity failure")
        migrate(snapshot, connect, args.apply)

