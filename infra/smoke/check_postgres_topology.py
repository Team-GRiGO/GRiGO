"""Read-only check of three DB connections; does not provision infrastructure."""

import argparse
import os
import sys

import psycopg

from infra.smoke.check_postgres_connection import validate_dsn

NAMES = ("control", "sandbox", "live")
VARIABLES = {name: f"GRIGO_{name.upper()}_DATABASE_URL" for name in NAMES}


def inspect(urls: dict[str, str], *, local: bool) -> dict[str, bool]:
    for name in NAMES:
        validate_dsn(urls[name], local=local)
    connections = []
    try:
        for name in NAMES:
            connections.append(psycopg.connect(urls[name], connect_timeout=5, application_name="grigo-topology-check"))
        info = []
        for conn in connections:
            conn.execute("SET TRANSACTION READ ONLY")
            info.append(conn.execute(
                "SELECT current_database(), current_user, inet_server_addr()::text, "
                "inet_server_port(), r.rolsuper, r.rolbypassrls, s.ssl "
                "FROM pg_roles r JOIN pg_stat_ssl s ON s.pid=pg_backend_pid() "
                "WHERE r.rolname=current_user"
            ).fetchone())
        if any(row is None for row in info):
            raise RuntimeError("Cannot inspect role")
        dbs = [row[0] for row in info]
        users = [row[1] for row in info]
        same_server = len({(row[2], row[3]) for row in info}) == 1
        separate_dbs = len(set(dbs)) == 3
        separate_roles = len(set(users)) == 3
        limited_roles = all(not row[4] and not row[5] for row in info)
        tls = all(row[6] for row in info)
        cross_denied = same_server and separate_dbs and all(
            not conn.execute("SELECT has_database_privilege(current_user, %s, 'CONNECT')", (db,)).fetchone()[0]
            for i, conn in enumerate(connections) for j, db in enumerate(dbs) if i != j
        )
        return {"same PostgreSQL server": same_server, "three distinct databases": separate_dbs,
                "three distinct roles": separate_roles, "roles do not bypass RLS": limited_roles,
                "cross-database CONNECT denied": cross_denied, "TLS for all connections": tls}
    finally:
        for conn in connections:
            conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Permit loopback-only connections without TLS")
    args = parser.parse_args()
    urls = {name: os.getenv(var, "") for name, var in VARIABLES.items()}
    if not all(urls.values()):
        print("MISSING: set the three GRIGO_*_DATABASE_URL variables")
        return 1
    try:
        checks = inspect(urls, local=args.local)
    except Exception:  # noqa: BLE001 - driver errors may contain credentials
        print("FAILED: topology check; review connection settings and permissions")
        return 1
    for label, passed in checks.items():
        print(f"{'OK' if passed else 'NO'}: {label}")
    print("NOTE: RLS policies, table permissions, migrations and backups require separate tests.")
    required = {key: value for key, value in checks.items() if key != "TLS for all connections" or not args.local}
    return 0 if all(required.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
