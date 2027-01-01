# PostgreSQL readiness (preparation only)

The APIs use `packages.local` and default to SQLite. An opt-in `postgres-test`
mode translates this mock's queries to PostgreSQL and only accepts a loopback
host. It uses one transaction advisory lock to serialize the entire mock store,
mirroring SQLite's `BEGIN IMMEDIATE`; it is not a scalable production design.
It writes only to the configured local test database and does not migrate SQLite
data. Do not expose it publicly or use it for customer data.

`python -m infra.smoke.inventory_sqlite PATH_TO_MOCK_SQLITE` opens an existing
SQLite file read-only and prints only counts of known record kinds, a total for
unknown kinds, and the number of login/state rows. It does not inspect values or
perform an import. An inventory is not a backup or a mapping approval.

The read-only preflight does not install tables, grant roles, configure a connection pool,
or make the API production ready. The database design proposes separate control,
sandbox and live databases and RLS; those boundaries need implementation and
integration, isolation, concurrency, backup and recovery tests.

For an isolated local test only, start the existing `compose.yaml` database and
set a temporary environment variable in the current PowerShell session:

```powershell
docker compose up -d db
$env:DATABASE_URL = 'postgresql://grigo:grigo_local@127.0.0.1:5435/grigo'
.\.venv\Scripts\python.exe infra/smoke/check_postgres_connection.py --local
```

Run integration tests against temporary, randomly named schemas on this local DB:

```powershell
$env:GRIGO_POSTGRES_INTEGRATION_URL = 'postgresql://grigo:grigo_local@127.0.0.1:5435/grigo'
.\.venv\Scripts\python.exe -m pytest -q tests/test_postgres_local_integration.py
```

The test creates and drops only its own temporary schemas. To exercise the mock
application manually with PostgreSQL, set `GRIGO_STORAGE=postgres-test` and
`GRIGO_TEST_POSTGRES_URL` to a disposable loopback DB. This creates local tables;
it does not import existing SQLite state. Unset both variables to return to SQLite.

## Separation and restore rehearsal

`tests/test_postgres_boundaries.py` creates four randomly named disposable local
databases and three temporary login roles, revokes public DB access, checks that
each role cannot connect to either other DB, and checks an example row policy and
transaction-local context reset. It copies two synthetic records using the current
SQLite `records` columns into a test table, then copies those rows into a separate
empty database and compares them. It cleans up only resources it created. Run it
with the same `GRIGO_POSTGRES_INTEGRATION_URL` as above. The local admin used by
this test needs CREATE DATABASE and CREATE ROLE.

This is a small in-memory logical copy, not a migration of the real SQLite file.
With `GRIGO_DOCKER_BACKUP_TEST=1`, a separate opt-in test uses `pg_dump` and
`pg_restore` on synthetic disposable local databases and checks restored rows.
It does not test RDS snapshots or point-in-time recovery. No real user data needs
migration according to the project owner. It does not map login state, job
state, active releases or runtime data into the project's proposed v1/v2 schema.
Do not use the exercise as a production migration. A user-set tenant context is
not authentication: the server must first authenticate and authorize the tenant.

`python -m infra.smoke.check_postgres_topology` reads the three separate
`GRIGO_CONTROL_DATABASE_URL`, `GRIGO_SANDBOX_DATABASE_URL` and
`GRIGO_LIVE_DATABASE_URL` variables. It checks three databases and three roles on
one server, cross-database CONNECT restrictions, non-superuser/non-BYPASSRLS
roles, and TLS. `--local` allows loopback-only tests without TLS. It performs no
writes and prints no connection values. This tool checks a subset of the security
requirements and does not wire the three connections into the application.

## Delivery prototype

`packages.release_delivery` and `infra/postgres/prototype/` implement a local-only
outbox, target name and checksum validation, per-site generation fencing and an
idempotent receipt. `GRIGO_SPLIT_DB_TEST=1` connects the mock HTTP publish path to
three separate loopback-only PostgreSQL databases. In this mode, unpublish and
reopen return HTTP 501 before recording an idempotency key or changing a pending
release. Only publish events reach the runtime. Do not rely on this test mode
to take a public site offline. The default SQLite path still supports both actions.
Source writes stay pending until the worker commits the target and acknowledges
delivery. The worker at `python -m workers.release.worker --loop` retries
with backoff, using separate `GRIGO_TEST_WORKER_CONTROL_URL`,
`GRIGO_TEST_WORKER_SANDBOX_URL` and `GRIGO_TEST_WORKER_LIVE_URL` variables; app
URLs are the corresponding `GRIGO_TEST_*_URL` variables. Both sets are required,
and each worker target must match the corresponding app host, port and database.
The runtime DB must have the correct immutable-by-worker `environment` row and
existing sites must be initialized with a verified baseline before any publish.

Tests cover a crash after target commit before source acknowledgment, retries,
competing releases, B login preservation and target isolation. The SQL grant files
exercise distinct API, delivery worker and public API privileges locally. These
files remain a prototype: the real app authentication and tenant boundary,
separately managed production principals, worker deployment and recovery,
schema migrations, baseline provisioning and AWS networking are not verified.
After the worker acknowledges delivery, reading release history, status or the
founder B comparison records the result even if the original tab closed.
This step never enqueues a second publication. A checksum cannot authenticate a
publisher. Keep this mode local and use synthetic data only.

### Founder B restore and reapply (#138, #149)

With the disposable loopback database configured above, run

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_postgres_boundaries.py::test_split_restore_and_reapply_b
```

The three cases use a stubbed model, an earlier V1 fixture and a pre-history
V2 fixture. A skipped test means the database check still needs to run. Before
delivery the request stays pending and visitors see the prior page. After
delivery, V3 restores V1 content and V4 reapplies V2. The test compares the
generation, release ID and content hash, checks the visitor session and rejects
another owner (403) and an outdated proposal (409). The model stub runs once
in the first case and never for the older fixtures.

For a code rollback rehearsal, keep this synthetic database and compare the
same public URL and four history entries from the earlier build. A code switch
must preserve the V4 digest. Newly archived single pages omit empty optional
page lists for older readers. Existing records remain untouched. Older builds
with strict single-page history responses can reject earlier records containing
an explicit empty list or multiple pages. Use a compatible reader for those
records. To restore content, fetch the current generation and target hash and
submit a separately approved restore as a new generation.

The sample password is for local synthetic data only. The local compose volume
persists across `docker compose down`; do not use `down -v` if it contains data.

For a future remote check, supply a database URL through an appropriately secured
environment variable and run without `--local`. The tool requires `verify-full`,
checks TLS and rejects superuser/BYPASSRLS roles, but cannot establish full
least privilege or tenant isolation. Use the correct RDS CA bundle and hostname.
No connection value is printed. Use a separately provisioned migration identity;
do not give the application a master database credential.

Rollback: unset the two test-mode variables to return to SQLite; existing SQLite
data is unchanged. The read-only check itself does not change the schema.
