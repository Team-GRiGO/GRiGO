"""Read-only PostgreSQL connectivity preflight; does not configure the application."""

import argparse
import ipaddress
import os
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict


def validate_dsn(dsn: str, *, local: bool) -> None:
    try:
        opts = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        raise ValueError("Invalid PostgreSQL connection settings") from None
    host = opts.get("host", "")
    if not host or "," in host or opts.get("hostaddr"):
        raise ValueError("Exactly one explicit hostname is required")
    if local:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host.lower() == "localhost"
        if not loopback:
            raise ValueError("Local mode requires a loopback host")
    elif opts.get("sslmode") != "verify-full":
        raise ValueError("Remote connections require sslmode=verify-full")


def check(dsn: str, *, local: bool) -> tuple[bool, bool]:
    validate_dsn(dsn, local=local)
    with psycopg.connect(dsn, connect_timeout=5, application_name="grigo-readiness") as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(
            "SELECT r.rolsuper, r.rolbypassrls, s.ssl "
            "FROM pg_roles r JOIN pg_stat_ssl s ON s.pid = pg_backend_pid() "
            "WHERE r.rolname = current_user"
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("Cannot verify connection role")
        superuser, bypass_rls, tls = row
        return not (superuser or bypass_rls), bool(tls)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="DATABASE_URL", help="Name of environment variable")
    parser.add_argument("--local", action="store_true", help="Allow a loopback-only local database")
    args = parser.parse_args()
    dsn = os.getenv(args.env, "")
    if not dsn:
        print("MISSING: database connection environment variable")
        return 1
    try:
        limited_role, tls = check(dsn, local=args.local)
    except ValueError:
        print("INVALID: database connection settings")
        return 1
    except Exception:  # noqa: BLE001 - never expose driver errors containing secrets
        # Drivers can include URLs and passwords in exception details.
        print("FAILED: database connection or read-only checks")
        return 1
    print("OK: database connection and read-only query")
    print(f"{'OK' if tls else 'NO'}: TLS")
    print(f"{'OK' if limited_role else 'NO'}: role is not superuser and cannot bypass RLS")
    print("NOTE: app integration, table access, tenant isolation and recovery are not verified.")
    return 0 if args.local or (tls and limited_role) else 1


if __name__ == "__main__":
    sys.exit(main())
