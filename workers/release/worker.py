"""Local delivery worker prototype; caller owns credentials and process lifecycle."""

import argparse
import os
import sys
import time
from collections.abc import Callable

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus

from infra.smoke.check_postgres_connection import validate_dsn
from packages.release_delivery import AddressTaken, ReleaseEvent, deliver


def run_once(control: psycopg.Connection, open_target: Callable, *, limit: int = 20) -> tuple[int, int]:
    """Deliver due events; retries never place exception details in the database."""
    if not control.autocommit or control.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("worker requires an idle autocommit control connection")
    if not 1 <= limit <= 100:
        raise ValueError("invalid worker batch size")
    rows = control.execute(
        "SELECT request_id,payload,attempts FROM grigo_delivery.outbox "
        "WHERE NOT delivered AND next_attempt_at<=clock_timestamp() "
        "AND last_error IS DISTINCT FROM 'AddressTaken' "
        "ORDER BY next_attempt_at,request_id LIMIT %s", (limit,)
    ).fetchall()
    succeeded = failed = 0
    for request_id, payload, attempts in rows:
        try:
            event = ReleaseEvent.model_validate(payload)
            with open_target(event.target) as runtime:
                deliver(control, runtime, request_id, target=event.target)
            succeeded += 1
        except AddressTaken:
            # A new address requires fresh approval. The existing outbox and
            # receipt columns suffice, including on older control schemas.
            failed += 1
            control.execute(
                "UPDATE grigo_delivery.outbox SET attempts=attempts+1, next_attempt_at='infinity', "
                "last_error='AddressTaken' WHERE request_id=%s AND NOT delivered", (request_id,),
            )
        except Exception as error:  # noqa: BLE001 - failure is stored without details
            failed += 1
            delay = min(300, 2 ** min(attempts, 8))
            control.execute(
                "UPDATE grigo_delivery.outbox SET attempts=attempts+1, "
                "next_attempt_at=clock_timestamp()+(%s * interval '1 second'), last_error=%s "
                "WHERE request_id=%s AND NOT delivered", (delay, type(error).__name__, request_id)
            )
    return succeeded, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loop", action="store_true", help="Poll every two seconds until stopped")
    args = parser.parse_args()
    if os.getenv("GRIGO_STORAGE") != "postgres-test" or os.getenv("GRIGO_SPLIT_DB_TEST") != "1":
        print("FAILED: worker requires local split PostgreSQL test mode")
        return 1
    urls = {name: os.getenv(f"GRIGO_TEST_WORKER_{name.upper()}_URL", "") for name in ("control", "sandbox", "live")}
    app_urls = {name: os.getenv(f"GRIGO_TEST_{name.upper()}_URL", "") for name in urls}
    try:
        for url in (*urls.values(), *app_urls.values()):
            validate_dsn(url, local=True)
            if conninfo_to_dict(url).get("service"):
                raise ValueError("service names are not allowed")
        names = [conninfo_to_dict(url).get("dbname", "") for url in urls.values()]
        if len(set(names)) != 3 or not all(names):
            raise ValueError("distinct databases required")
        def identity(url):
            opts = conninfo_to_dict(url)
            return opts.get("host"), opts.get("port", "5432"), opts.get("dbname")

        if any(identity(urls[name]) != identity(app_urls[name]) for name in urls):
            raise ValueError("worker and application database targets differ")
        with psycopg.connect(urls["control"], autocommit=True, connect_timeout=5) as control:
            while True:
                done, failed = run_once(control, lambda target: psycopg.connect(urls[target], connect_timeout=5))
                print(f"delivered={done} retrying={failed}", flush=True)
                if not args.loop:
                    return 0 if not failed else 1
                time.sleep(2)
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001 - never print credentials or driver errors
        print("FAILED: delivery worker connection or configuration")
        return 1


if __name__ == "__main__":
    sys.exit(main())
