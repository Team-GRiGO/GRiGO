"""Live application queries as the two restricted roles on disposable PostgreSQL 17."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Event
from time import monotonic

import psycopg
import pytest
from fastapi import HTTPException, Request
from jobs import discard_input, release_lease
from releases import edge_switch
from test_rds_oauth import cluster as cluster
from test_rds_oauth import install
from test_rds_oauth import pytestmark as pytestmark

from infra.postgres.migrate_web import migrate
from packages import (
    booking,
    customers,
    domains,
    forms,
    incidents,
    modules,
    operator_recovery,
    rds,
    visits,
)
from packages.admin_cognito import RECOVERY
from packages.local import PostgresConnection, db, get, put
from packages.login import login_store
from packages.sitespec import A

SITE = "founder-a"
ANSWER = {"name": "Test", "phone": "010-0000-0000"}
FORM = booking.CONTACT | {
    "title": "Contact", "purpose": "Reply", "submitLabel": "Send", "doneMessage": "Thanks"
}


@pytest.fixture
def web(cluster, monkeypatch):
    open_db, connect = cluster
    install(open_db)
    monkeypatch.setattr(modules, "RECENT", {})
    return connect


def test_admin_snapshot_is_read_only_and_does_not_wait_for_writer(web):
    from packages import rds

    # Keep the first connection's authentication outside the 100 ms reader test.
    with db(read_only=True):
        pass
    with web("control") as writer:
        rds.lock(writer)
        with db(read_only=True, wait=0.1) as reader:
            assert reader.execute("SHOW transaction_read_only").fetchone() == ("on",)
            assert reader.execute("SHOW transaction_isolation").fetchone() == ("repeatable read",)
            assert reader.execute("SELECT count(*) FROM records").fetchone()[0] >= 0
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            with db(read_only=True, wait=0.1) as reader:
                put(reader, SITE, "draft", "trial", {})


def test_existing_records_and_partitions_use_byte_order_after_upgrade(cluster):
    open_db, _ = cluster
    with open_db() as owner:
        # Simulate the earlier initializer even on a cluster with a C locale.
        owner.execute('ALTER TABLE grigo.records ALTER COLUMN id TYPE text COLLATE "default"')
    install(open_db)
    with open_db() as owner:
        assert owner.execute("""
            SELECT bool_and(a.attcollation = 'pg_catalog."C"'::regcollation)
            FROM pg_partition_tree('grigo.records') AS t
            JOIN pg_attribute AS a ON a.attrelid = t.relid AND a.attname = 'id'
        """).fetchone() == (True,)
    with db() as conn:
        for key in ("j:1", "j:retry:2", "j0:1", "j;1"):
            put(conn, SITE, "job-call", key, 1)
        put(conn, "another", "job-call", "j:1", 1)
        discard_input(conn, SITE, "j")
        remaining = conn.execute("SELECT site,id FROM records WHERE kind='job-call'").fetchall()
        assert set(remaining) == {(SITE, "j0:1"), (SITE, "j;1"), ("another", "j:1")}


def test_static_origin_does_not_join_writer_queue(web):
    setup_site()
    with db() as writer:
        domains.bind(writer, SITE, ["pending"])
        # The old committed mapping stays visible without waiting on this writer.
        assert forms.static_origin_allowed(SITE, "https://sample.grigo.site")
        assert not forms.static_origin_allowed(SITE, "https://pending.grigo.site")
        with rds.origin_reader() as conn:
            assert conn.execute("SHOW transaction_read_only").fetchone() == ("on",)
            assert conn.execute("SELECT current_user").fetchone() == ("grigo_web_runtime",)
            with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                conn.execute("UPDATE records SET data='null' WHERE false")
    assert forms.static_origin_allowed(SITE, "https://pending.grigo.site")
    assert not forms.static_origin_allowed(SITE, "https://sample.grigo.site")


def test_committed_public_snapshot_while_another_connection_is_publishing(web):
    from fastapi import Response
    from runtime import public, published_page

    setup_site()
    with db() as conn:
        put(conn, SITE, "published-pages", "current", [])
    with web("control") as writer:
        rds.lock(writer)
        control = PostgresConnection(writer)
        put(control, SITE, "publication", "reopenUntil", "next")
        with ThreadPoolExecutor(max_workers=8) as pool:
            reads = [pool.submit(public, SITE, Response()) for _ in range(4)]
            reads += [pool.submit(published_page, "sample", Response()) for _ in range(4)]
            for result in reads:
                page = result.result(timeout=5)
                assert (page["releaseId"] if isinstance(page, dict) else page.releaseId) == "r1"
    assert public(SITE, Response()).status_code == 503
    assert published_page("sample", Response()).status_code == 503


def test_origin_burst_and_pool_session_cleanup(web):
    from threading import Barrier

    setup_site()
    ready = Barrier(12)

    def read(i):
        ready.wait(timeout=5)
        host = "sample" if i < 8 else f"unregistered-{i}"
        return forms.static_origin_allowed(SITE, f"https://{host}.grigo.site")

    with ThreadPoolExecutor(max_workers=12) as pool:
        assert list(pool.map(read, range(12))) == [True] * 8 + [False] * 4
    assert not forms._ORIGIN_CHECKS
    assert rds._POOLS["origin"][1].get_stats()["pool_size"] <= 4
    with db("runtime") as conn:
        conn.execute("SET application_name='must_not_escape'")
        conn.execute("SET lock_timeout='7ms'")
    with db("runtime") as conn:
        assert conn.execute("SHOW application_name").fetchone() != ("must_not_escape",)
        assert conn.execute("SHOW lock_timeout").fetchone() == ("6s",)
        assert conn.execute("SELECT current_user").fetchone() == ("grigo_web_runtime",)
    with db() as conn:
        assert conn.execute("SELECT current_user").fetchone() == ("grigo_web_control",)


def test_exhausted_pool_uses_the_token_logging_budget_and_is_retryable(web):
    from packages import usage

    with db():
        pass
    pool = rds._POOLS["control"][1]
    assert 40 <= pool.max_waiting < 100
    with ExitStack() as held:
        for _ in range(4):
            held.enter_context(pool.connection(timeout=5))
        start = monotonic()
        with pytest.raises(HTTPException) as error, db(wait=usage.WAIT):
            pytest.fail("borrowed a fifth connection")
        assert 0.3 <= monotonic() - start < 2
        assert error.value.status_code == 503 and error.value.headers == {"Retry-After": "1"}
    with db() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_concurrent_edge_switches_leave_connections_for_journal_and_logins(web, monkeypatch):
    from threading import Barrier

    from fastapi import BackgroundTasks, Request
    from incidents import incident_feed
    from releases import history, publication, status
    from submissions import forms as form_settings

    from packages import edge_recovery
    from packages.local import publication_db

    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated-test")
    setup_site()
    with db() as conn:
        put(conn, SITE, "release-pending", "current", "expired")
        put(conn, SITE, "release", "expired", {"requestId": "expired", "status": "pending"})
        put(conn, SITE, "release-input", "expired", {"deadline": 1})
    switching = Barrier(5)
    complete = Barrier(5)

    def publish(number):
        site = f"founder-{number}"

        def switch():
            switching.wait(timeout=10)
            # All four outer transactions are waiting for the CDN with durable
            # reservations. Recording the previous pointer needs a second lease.
            with publication_db(journal=True) as journal:
                record = get(journal, site, "edge-switch", "current")
                assert record["operation"] == "publish"
                put(journal, site, "edge-switch", "current", {**record, "originals": {}})
            complete.wait(timeout=10)

        with publication_db() as conn:
            edge_switch(conn, site, [f"item-{number}"], "publish", switch)
            assert get(conn, site, "edge-switch", "current") is None

    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = [pool.submit(publish, number) for number in range(4)]
        switching.wait(timeout=10)
        try:
            publisher = rds._POOLS["publisher"][1]
            assert publisher.get_stats()["pool_available"] == 0
            with login_store() as conn:
                assert conn.execute("SELECT current_user").fetchone() == ("grigo_web_control",)
            with web("control") as writer:
                rds.lock(writer)
                assert publication(SITE)["status"] == "live"
                assert form_settings(SITE, BackgroundTasks()) == {"open": True}
                assert edge_recovery.recover(SITE, check_only=True) == "idle"
            # The following reads can write a legacy baseline, expire an
            # abandoned request or settle a previous incident.
            assert history(SITE)[0]["releaseId"] == "r1"
            assert status(SITE, "expired")["errorCode"] == "PUBLISH_TIMEOUT"
            assert incident_feed(Request({"type": "http", "headers": []})).incidents == []
        finally:
            complete.wait(timeout=10)
        for job in pending:
            job.result(timeout=12)
    assert rds._POOLS["publisher"][1].get_stats()["pool_size"] == 4
    assert rds._POOLS["journal"][1].get_stats()["pool_size"] <= 2


def test_static_publication_gets_longer_lock_wait_but_not_longer_query_timeout(web, monkeypatch):
    from releases import publication_db

    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated-test")
    with publication_db() as conn:
        assert conn.execute("SHOW lock_timeout").fetchone() == ("6s",)
        assert conn.execute("SHOW statement_timeout").fetchone() == ("12s",)
    with db() as conn:
        assert conn.execute("SHOW statement_timeout").fetchone() == ("12s",)


def test_edge_finalization_waits_for_a_concurrent_writer_after_success(web):
    acquired = Event()
    deliveries = []

    def hold_writer():
        with web("control") as writer:
            rds.lock(writer)
            acquired.set()
            writer.execute("SELECT pg_sleep(0.5)")

    with ThreadPoolExecutor(max_workers=1) as pool, db() as conn:
        # Shorten the initial connection limits to reproduce contention quickly.
        conn.execute("SET lock_timeout = '50ms'")
        conn.execute("SET statement_timeout = '100ms'")

        def delivered():
            deliveries.append(pool.submit(hold_writer))
            assert acquired.wait(timeout=5)

        edge_switch(conn, SITE, ["sample"], "publish", delivered)
        assert len(deliveries) == 1
        deliveries[0].result(timeout=5)
        assert get(conn, SITE, "edge-switch", "current") is None
        assert get(conn, "studio", "edge-reservation", "sample") is None
        assert conn.execute("SHOW lock_timeout").fetchone() == ("6s",)
        assert conn.execute("SHOW statement_timeout").fetchone() == ("12s",)


def test_transient_cleanup_and_lock_budget(web):
    with db() as conn:
        put(conn, SITE, "job", "j", {"status": "succeeded"})
        for kind in ("draft", "job-lease", "job-run", "job-input", "job-prompt"):
            put(conn, SITE, kind, "j", "token")
        put(conn, SITE, "job-call", "j:1", 1)
        put(conn, "*", "incident", "i", {
            "siteId": SITE, "id": "i", "status": "closed", "closedAt": "2021-01-01T00:00:00+00:00"
        })
        release_lease(conn, SITE, "j", "token")
        discard_input(conn, SITE, "j")
        incidents.settle(conn)
        assert get(conn, "*", "incident", "i") is None
        put(conn, "*", "incident", "active", {"status": "open"})
        assert conn.execute("DELETE FROM records RETURNING id").fetchall() == []
        assert {r[0] for r in conn.execute("SELECT kind FROM records")} == {"draft", "job", "job-prompt", "incident"}
        # A second connection cannot take the writer lock, and must honour wait.
        # Warm the spare connection first. Cold checkout has its own budget test.
        with rds._POOLS["control"][1].connection(timeout=5):
            pass
        with pytest.raises(HTTPException) as error, db(wait=0.05):
            pytest.fail("a competing writer acquired the lock")
        assert error.value.status_code == 503 and error.value.detail == "DATABASE_BUSY"
        assert error.value.headers == {"Retry-After": "1"}
    with web("runtime") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM records")


def test_first_writer_timeout_is_safe_to_retry_on_the_same_connections(web, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app as control
    from runtime import app as runtime

    setup_site()
    # Drop the fixture's pool before measuring a single physical connection.
    # Resizing an already populated pool can leave spare backends until idle.
    rds.close_pools()
    pids = {}
    for role in ("control", "runtime"):
        with db(role) as conn:
            pool = rds._POOLS[role][1]
            pool.resize(0, 1)
            assert pool.get_stats()["pool_size"] == 1
            pids[role] = conn.execute("SELECT pg_backend_pid()").fetchone()
    founder, visitor = TestClient(control, follow_redirects=False), TestClient(runtime)

    def submit():
        return visitor.post(
            f"/sites/{SITE}/submissions",
            json={"formVersion": forms.form_version(FORM), "answers": ANSWER, "consent": True},
            headers={"Idempotency-Key": "private-test-request"},
        )

    with web("control") as holder, monkeypatch.context() as shorter:
        rds.lock(holder)
        take_lock = rds.lock
        shorter.setattr(rds, "lock", lambda conn, wait=None: take_lock(conn, 0.05))
        for response in (founder.get("/v1/auth/google/start"), submit()):
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "1"
            assert response.json() == {"detail": "DATABASE_BUSY"}
            assert not response.cookies
        assert holder.execute("SELECT count(*) FROM logins").fetchone() == (0,)
        assert holder.execute("SELECT count(*) FROM submissions").fetchone() == (0,)
    for role, pid in pids.items():
        with db(role) as conn:
            assert conn.execute("SELECT pg_backend_pid()").fetchone() == pid
            assert conn.execute("SHOW lock_timeout").fetchone() == ("6s",)
    assert founder.get("/v1/auth/google/start").status_code == 307
    saved = submit()
    assert saved.status_code == 201 and submit().json() == saved.json()
    with db(read_only=True) as conn:
        assert conn.execute("SELECT count(*) FROM submissions").fetchone() == (1,)


def test_lock_loss_after_switch_preserves_the_reservation_instead_of_retry(web, monkeypatch):
    sent = []
    with web("control") as holder:
        def switch():
            sent.append("acknowledged")
            rds.lock(holder)

        monkeypatch.setattr(rds, "reacquire_after_switch", lambda conn: rds.lock(conn, 0.05))
        with pytest.raises(psycopg.errors.LockNotAvailable), db() as conn:
            edge_switch(conn, SITE, ["sample"], "publish", switch)
    assert sent == ["acknowledged"]
    with db(read_only=True) as conn:
        assert get(conn, SITE, "edge-switch", "current")["operation"] == "publish"
        assert get(conn, "studio", "edge-reservation", "sample") == SITE


def test_existing_operator_flow_keeps_login_boundary(web):
    with login_store() as conn:
        for kind in ("cognito-flow", "cognito-session", "cognito-mfa"):
            conn.execute("INSERT INTO logins VALUES ('admin', ?, 'k', '', 'test', 4102444800)", (kind,))
        conn.execute("INSERT INTO logins VALUES ('studio', 'session', 's', 'google', 'test', 4102444800)")
        assert conn.execute("UPDATE logins SET value='touch' RETURNING kind").fetchall() == [("cognito-session",)]
    with login_store("runtime") as conn:
        assert conn.execute("SELECT site FROM logins").fetchall() == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with login_store("runtime") as conn:
            conn.execute("INSERT INTO logins VALUES ('other', 'cognito-session', 'k', '', 'test', 4102444800)")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db("runtime") as conn:
            put(conn, "admin", "member", "k", "not-a-member")


def test_operator_recovery_needs_no_more_than_web_privileges(web):
    with login_store() as conn:
        for kind in ("cognito-flow", "cognito-session", "cognito-mfa"):
            conn.execute("INSERT INTO logins VALUES ('admin', ?, 'k', '', 'test', 4102444800)", (kind,))
    assert operator_recovery.end_logins() == 1
    assert operator_recovery.end_logins("request") == 0
    with db() as conn:
        assert get(conn, *RECOVERY)["requestId"] == "request"
        assert conn.execute("SELECT count(*) FROM logins WHERE site='admin'").fetchone() == (0,)


def setup_site():
    with db() as conn:
        put(conn, SITE, "active", "current", {
            "siteId": SITE, "releaseId": "r1", "spec": A["spec"] | {"form": FORM}
        })
        put(conn, SITE, "draft", "current", {"hidden": True})
        put(conn, SITE, "forms", "private", {"hidden": True})
        put(conn, SITE, "published-pages", "current", [{"path": "about"}])
        domains.bind(conn, SITE, ["sample"])
        visits.set_collecting(conn, SITE, False)
        customers.set_open(conn, SITE, True)
        forms.set_open(conn, SITE, True)
        booking.set_open(conn, SITE, True)


def take_requests():
    submission = forms.Submission(formVersion=forms.form_version(FORM), answers=ANSWER, consent=True)
    with forms.form_store("runtime") as conn:
        first = forms.receive(conn, SITE, "req", submission, "test")
        assert first == forms.receive(conn, SITE, "req", submission, "test")
    with booking.booking_store() as conn:
        tomorrow = datetime.now(UTC) + timedelta(days=1)
        session = booking.save(conn, SITE, booking.SessionInput(
            title="Open day", startsAt=tomorrow, endsAt=tomorrow + timedelta(hours=2), capacity=1
        ))
    with booking.booking_store("runtime") as conn:
        request = booking.Reservation(
            sessionId=session["sessionId"], sessionVersion=session["sessionVersion"], answers=ANSWER, consent=True,
        )
        item = booking.reserve(conn, SITE, "member1", "book", request)
        assert booking.reserve(conn, SITE, "member1", "book", request) == item
        assert booking.offered(conn, SITE)["sessions"][0]["left"] == 0
    return item["bookingId"]


def store_image_fixture():
    first, extra, private = ("asset_upload_" + char * 32 for char in "abc")
    data = b"RIFF0000WEBPsynthetic"
    digest = sha256(data).hexdigest()
    pins = {a: {"label": "not-public.webp", "digest": digest, "size": len(data)} for a in (first, extra, private)}

    def page(props):
        return {"spec": {"schemaVersion": 2, "blocks": [{"props": props}]}}

    with db() as conn:
        put(conn, SITE, "files", "editor", pins)
        put(conn, SITE, "files", "current", [{"name": "unpublished upload"}])
        put(conn, SITE, "active", "current", page({"image": first, "title": private}))
        put(conn, SITE, "published-pages", "current", [page({"items": [{"avatars": [extra]}]})])
        put(conn, "other-site", "files", "editor", pins)
    return first, extra, private, data


def test_public_role_reads_only_released_image_digests(web, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from runtime import app

    from packages import publish_assets, section_images

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_PUBLISH_STACK", raising=False)
    first, extra, private, data = store_image_fixture()
    directory = section_images.folder(SITE)
    directory.mkdir(parents=True)
    for asset in (first, extra, private):
        (directory / asset.removeprefix("asset_upload_")).write_bytes(data)
    with db("runtime", read_only=True) as conn:
        assert get(conn, SITE, "files", "editor") is None
        assert get(conn, SITE, "files", "current") is None
        assert section_images.image_digest(conn, SITE, first) == sha256(data).hexdigest()
        assert set(conn.execute("SELECT site,asset FROM grigo.published_image_digests")) == {(SITE, first), (SITE, extra)}
    client = TestClient(app)
    url = f"/sites/{SITE}/images/"
    for asset in (first, extra):
        response = client.get(url + asset)
        assert (response.status_code, response.content) == (200, data)
        assert client.get(url + asset, headers={"If-None-Match": response.headers["etag"]}).status_code == 304
    assert client.get(url + private).status_code == 404
    assert client.get("/sites/other-site/images/" + first).status_code == 404
    # The photo manifest is a snapshot read, not a competing writer.
    monkeypatch.setattr(publish_assets, "_files", lambda *_: {})
    with db() as writer:
        spec = get(writer, SITE, "active", "current")["spec"]
        _, photos = publish_assets._stage(tmp_path, [spec], SITE)
        assert photos
        put(writer, SITE, "publication", "reopenUntil", 4102444800)
    assert client.get(url + first).status_code == 404
    with db("runtime", read_only=True) as conn:
        assert conn.execute("SELECT * FROM grigo.published_image_digests").fetchall() == []


def test_public_role_reads_only_shown_catalog_items_and_their_photos(web, tmp_path, monkeypatch):
    from packages import catalog, page_links, section_images

    with monkeypatch.context() as source_env:
        source_env.setenv("GRIGO_STORAGE", "sqlite")
        source_env.setenv("GRIGO_DATA", str(tmp_path))
        first, extra, private, _ = store_image_fixture()
        rows = {
            key: dict(name=name, description='"visible": true', price=1000, category=None, image=image,
                      visible=visible, createdAt="")
            for key, name, image, visible in (("item_a", "Shown", private, True), ("item_b", "Hidden", None, False))
        }
        with db() as conn:
            for key, row in rows.items():
                put(conn, SITE, catalog.KIND, key, row)
    with sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True) as source:
        for apply in (False, True, False):
            migrate(source, web, apply=apply)
    with db("runtime", read_only=True) as conn:
        assert [key for key, _ in section_images.catalog_rows(conn, SITE)] == ["item_a"]
        assert [i["name"] for i in catalog.search(conn, SITE)["items"]] == ["Shown"]
        assert catalog.showing(conn, SITE) and page_links.catalog_item(conn, SITE, "item_b") is None
        assert set(conn.execute("SELECT asset FROM grigo.published_image_digests")) == {(first,), (extra,), (private,)}
    with db() as conn:
        assert catalog.save(conn, SITE, catalog.ItemInput(name="New", price=1))["name"] == "New"
        put(conn, SITE, catalog.KIND, "item_a", rows["item_a"] | {"visible": False})
        catalog.remove(conn, SITE, "item_b")
        assert get(conn, SITE, catalog.KIND, "item_b") is None
    with db("runtime", read_only=True) as conn:
        assert [i["name"] for i in catalog.search(conn, SITE)["items"]] == ["New"]
        assert set(conn.execute("SELECT asset FROM grigo.published_image_digests")) == {(first,), (extra,)}
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db("runtime") as conn:
        put(conn, SITE, catalog.KIND, "item_x", rows["item_a"])


def test_photo_migration_matches_the_public_projection(web, tmp_path, monkeypatch):
    with monkeypatch.context() as source_env:
        source_env.setenv("GRIGO_STORAGE", "sqlite")
        source_env.setenv("GRIGO_DATA", str(tmp_path))
        first, extra, _, _ = store_image_fixture()
    with sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True) as source:
        migrate(source, web)
        migrate(source, web, apply=True)
        migrate(source, web)
    with db("runtime", read_only=True) as conn:
        assert set(conn.execute("SELECT asset FROM grigo.published_image_digests")) == {(first,), (extra,)}


def test_visitor_events_host_and_module_permissions(web):
    from packages import local

    setup_site()
    # The split form adapter still imports the earlier connection name.
    with web("runtime") as raw:
        records = local.TestPostgresConnection(raw)
        assert isinstance(records, PostgresConnection)
        assert domains.resolve(records, "sample") == SITE
        assert get(records, SITE, "draft", "current") is None
    visit = visits.Event(eventId="v", visitorId="reader", releaseId="r1", type="visit")
    with visits.visit_store("runtime") as conn:
        assert get(conn, SITE, "draft", "current") is None
        assert get(conn, SITE, "forms", "private") is None
        assert domains.resolve(conn, "sample") == SITE
        assert domains.published_pages(conn, SITE) == [{"path": "about"}]
        assert customers.accepting(conn, SITE)
        with pytest.raises(HTTPException, match="collection is off"):
            visits.record(conn, SITE, visit)
    with db() as conn:
        visits.set_collecting(conn, SITE, True)
    with visits.visit_store("runtime") as conn:
        for _ in range(2):
            visits.record(conn, SITE, visit)
            visits.record(conn, SITE, visits.Event(
                eventId="c", visitorId="reader", releaseId="r1", type="click", blockId="details"
            ))
    with visits.visit_store() as conn:
        assert visits.visit_report(conn, SITE)["cta"] == {"seen": 1, "clicked": 1}
        assert visits.visit_detail(conn, SITE)["hourlyVisitorDays"] == 1
        assert conn.execute("SELECT COUNT(*) FROM visits").fetchone() == (2,)
    assert forms.static_origin_allowed(SITE, "https://sample.grigo.site")
    assert not forms.static_origin_allowed("founder-b", "https://sample.grigo.site")
    booking_id = take_requests()
    with forms.form_store() as conn:
        first_sub = forms.listing(conn, SITE)["items"][0]
        assert first_sub["answers"][0]["value"] == "Test"
        assert forms.mark(conn, SITE, first_sub["submissionId"], "done")["status"] == "done"
        assert conn.execute("SELECT count(*) FROM module_notices").fetchone() == (2,)
    with booking.booking_store("runtime") as conn:
        assert booking.ahead(conn, SITE)
        assert booking.cancel(conn, SITE, "member1", booking_id)["status"] == "cancelled"
        assert booking.offered(conn, SITE)["sessions"][0]["left"] == 1
    assert modules.deliver(lambda *args: True) == 2
    assert modules.deliver(lambda *args: True) == 0
    for scope, query in (
        ("control", "INSERT INTO visits VALUES ('s','k','d','r','v','visit',NULL)"),
        ("control", "UPDATE bookings SET member_id='other'"),
        ("control", "UPDATE submissions SET answers='{}'"),
        ("runtime", "SELECT answers FROM submissions"),
        ("runtime", "SELECT * FROM module_notices"),
        ("runtime", "UPDATE booking_sessions SET capacity=10"),
        ("runtime", "UPDATE bookings SET member_id='other'"),
        ("runtime", "INSERT INTO booking_founder_cancels VALUES ('s','b')"),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with web(scope) as conn:
                conn.execute(query)


def test_founder_booking_cancel_and_conversions_on_rds(web, monkeypatch):
    from packages import conversions
    from packages.login import Founder

    monkeypatch.setenv("GRIGO_CONVERSIONS", "1")
    setup_site()
    booking_id = take_requests()
    with booking.booking_store() as conn:
        cancelled = booking.cancel(conn, SITE, None, booking_id)
        assert cancelled["status"] == "cancelled"
        assert cancelled["cancelledBy"] == "founder"
    with booking.booking_store("runtime") as conn:
        assert booking.mine(conn, SITE, "member1", booking_id)["cancelledBy"] == "founder"

    founder = Founder(userId="u-conv", provider="google", name="Conv", profileImageUrl=None, siteId=SITE)
    now_ts = int(datetime.now(UTC).timestamp())
    request = Request({"type": "http", "client": ("203.0.113.7", 1), "headers": []})
    with login_store() as conn:
        conversions.login_started(conn, "attempt-rds-1", now_ts + 600, request)
        conversions.login_succeeded(conn, "attempt-rds-1", founder, new=True, real=False)
        conversions.generation_accepted(conn, founder)
    with db("runtime") as conn:
        assert conn.execute("SELECT * FROM logins WHERE kind='landing'").fetchall() == []
    now_dt = datetime.now(UTC)
    _, logins_summary, accounts = conversions.period(
        now_dt - timedelta(minutes=5), now_dt + timedelta(minutes=5), now_dt, timedelta(minutes=5)
    )
    assert logins_summary[:2] == (1, 1)
    assert len(accounts) == 1 and accounts[0][1] is True and accounts[0][2] is not None


def test_job_finish_survives_long_writer_lock(web, monkeypatch):
    import jobs

    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    job_id = "job-lock-7s"
    with db() as conn:
        put(conn, SITE, "job", job_id, {"jobId": job_id, "status": "running", "baseRelease": None})
        jobs.save_input(conn, SITE, job_id, "make page", None, 0)

    acquired = Event()

    def hold_writer():
        with web("control") as writer:
            rds.lock(writer)
            acquired.set()
            writer.execute("SELECT pg_sleep(7)")

    with ThreadPoolExecutor(max_workers=1) as pool:
        holder = pool.submit(hold_writer)
        assert acquired.wait(timeout=5)
        jobs.finish(SITE, job_id, "make page", None, 0)
        holder.result(timeout=12)

    with db() as conn:
        assert get(conn, SITE, "job", job_id)["status"] == "succeeded"
        assert get(conn, SITE, "job-input", job_id) is None


def test_job_finish_preserves_recovery_input_on_database_busy(web, monkeypatch):
    from contextlib import contextmanager

    import jobs

    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "be1")
    job_id = "job-busy-keep"
    with db() as conn:
        put(conn, SITE, "job", job_id, {"jobId": job_id, "status": "running", "baseRelease": None})
        jobs.save_input(conn, SITE, job_id, "make page", None, 0)

    @contextmanager
    def busy_db(*args, **kwargs):
        raise HTTPException(503, "DATABASE_BUSY", headers={"Retry-After": "1"})
        yield

    monkeypatch.setattr(jobs, "db", busy_db)
    jobs.finish(SITE, job_id, "make page", None, 0)

    with db() as conn:
        assert get(conn, SITE, "job", job_id)["status"] == "running"
        assert get(conn, SITE, "job-input", job_id) is not None


def test_feature_migration_matches_original_and_detects_drift(web, tmp_path, monkeypatch):
    with monkeypatch.context() as original:
        original.setenv("GRIGO_STORAGE", "sqlite")
        original.setenv("GRIGO_DATA", str(tmp_path))
        setup_site()
        with login_store():
            pass
        booking_id = take_requests()
        with booking.booking_store() as conn:
            booking.cancel(conn, SITE, None, booking_id)
        with visits.visit_store("runtime") as conn:
            conn.execute("INSERT INTO visits VALUES ('s','v','2026-12-30','r','sample','visit',NULL)")
            conn.execute("INSERT INTO visit_hours VALUES ('s','v',14)")
    source = sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        migrate(source, web)
        with web("control") as conn:
            for table in (
                "booking_sessions", "booking_founder_cancels", "visits", "visit_hours",
                "submissions", "bookings", "module_notices",
            ):
                assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        def interrupt_runtime(scope):
            if scope == "runtime":
                raise RuntimeError("simulated interruption")
            return web(scope)

        with pytest.raises(RuntimeError, match="simulated interruption"):
            migrate(source, interrupt_runtime, apply=True)
        migrate(source, web)
        migrate(source, web, apply=True)
        migrate(source, web, apply=True)
        migrate(source, web)
        with db("runtime") as conn:
            assert not visits.collecting(conn, SITE)
            assert forms.accepting(conn, SITE)
            assert booking.accepting(conn, SITE)
        with db() as conn:
            assert conn.execute("SELECT hour FROM visit_hours").fetchall() == [(14,)]
            assert conn.execute("SELECT COUNT(*) FROM module_notices").fetchone() == (2,)
            assert len(forms.listing(conn, SITE)["items"]) == 1
            assert len(booking.listing(conn, SITE)["items"]) == 1
            conn.execute("UPDATE module_notices SET attempt=2")
        with pytest.raises(ValueError, match="Target differs: module_notices"):
            migrate(source, web)
    finally:
        source.close()


def test_voice_permissions_and_migration_on_rds(web, tmp_path, monkeypatch):
    from packages import voice

    setup_site()
    cfg = voice.VoiceConfig(
        review=voice.ReviewConfig(enabled=True, prompt="후기를 남겨주세요", tags=["친절"], requireComment=False),
        survey=voice.SurveyConfig(enabled=False),
        consentPurpose="서비스 개선 목적",
    )
    with db() as conn:
        saved = voice.save_config(conn, SITE, cfg)
        voice.set_open(conn, SITE, True)
    with db("runtime", read_only=True) as conn:
        assert voice.offered(conn, SITE)["open"] is True
    sub = voice.VoiceSubmission(
        kind="review",
        voiceVersion=saved["voiceVersion"],
        rating=5,
        comment="좋아요 010-1111-2222",
        tags=["친절"],
        consent=True,
    )
    with voice.voice_store("runtime") as conn:
        first = voice.receive(conn, SITE, "k-rds-1", sub, "127.0.0.1")
        again = voice.receive(conn, SITE, "k-rds-1", sub, "127.0.0.1")
        assert again["entryId"] == first["entryId"]
    with voice.voice_store() as conn:
        listed = voice.listing(conn, SITE)["items"]
        assert len(listed) == 1 and listed[0]["refinement"]["piiMasked"] is True
        assert voice.moderate(conn, SITE, first["entryId"], "approved")["moderation"] == "approved"
        assert voice.summary(conn, SITE)["reviews"]["count"] == 1
    for scope, query in (
        ("runtime", "SELECT payload FROM voice_entries"),
        ("runtime", "SELECT redacted_summary FROM voice_refinements"),
        ("runtime", "UPDATE voice_entries SET moderation='approved'"),
        ("control", "UPDATE voice_entries SET payload='{}'"),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with web(scope) as conn:
                conn.execute(query)


def test_voice_migration_on_rds(web, tmp_path, monkeypatch):
    from packages import voice

    cfg = voice.VoiceConfig(
        review=voice.ReviewConfig(enabled=True, prompt="후기를 남겨주세요", tags=["친절"], requireComment=False),
        survey=voice.SurveyConfig(enabled=False),
        consentPurpose="서비스 개선 목적",
    )
    with monkeypatch.context() as src_env:
        src_env.setenv("GRIGO_STORAGE", "sqlite")
        src_env.setenv("GRIGO_DATA", str(tmp_path))
        setup_site()
        with login_store():
            pass
        with db() as conn:
            src_saved = voice.save_config(conn, SITE, cfg)
            voice.set_open(conn, SITE, True)
        with voice.voice_store("runtime") as conn:
            voice.receive(
                conn,
                SITE,
                "k-mig-1",
                voice.VoiceSubmission(
                    kind="review",
                    voiceVersion=src_saved["voiceVersion"],
                    rating=4,
                    comment="migrated 010-2222-3333",
                    tags=["친절"],
                    consent=True,
                ),
                "127.0.0.1",
            )
    with sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True) as source:
        migrate(source, web)
        migrate(source, web, apply=True)
        migrate(source, web)
    with db("runtime", read_only=True) as conn:
        assert voice.offered(conn, SITE)["open"] is True
    with voice.voice_store() as conn:
        items = voice.listing(conn, SITE)["items"]
        assert len(items) == 1 and items[0]["refinement"]["piiMasked"] is True


def test_orders_permissions_and_migration_on_rds(web, tmp_path, monkeypatch):
    from packages import catalog, orders

    def sell_and_order():
        with orders.order_store() as conn:
            customers.set_open(conn, SITE, True)
            orders.set_open(conn, SITE, True)
            item = catalog.save(conn, SITE, catalog.ItemInput(name="Cup", price=catalog.MAX_PRICE))["itemId"]
            orders.set_stock(conn, SITE, item, orders.StockInput(left=3, was=None))
        body = orders.OrderInput(
            items=[{"itemId": item, "quantity": 2, "price": catalog.MAX_PRICE}], answers=ANSWER, consent=True
        )
        with orders.order_store("runtime") as conn:
            return item, body, orders.place(conn, SITE, "member1", "order", body)

    with monkeypatch.context() as original:
        original.setenv("GRIGO_STORAGE", "sqlite")
        original.setenv("GRIGO_DATA", str(tmp_path))
        setup_site()
        with login_store():
            pass
        item, body, placed = sell_and_order()
        with orders.order_store("runtime") as conn:
            again = orders.place(conn, SITE, "member2", "order", body.model_copy(
                update={"items": [body.items[0].model_copy(update={"quantity": 1})]}))
        with orders.order_store() as conn:
            gone = orders.cancel(conn, SITE, None, again["orderId"])
    with sqlite3.connect((tmp_path / "mock.sqlite").as_uri() + "?mode=ro", uri=True) as source:
        migrate(source, web)
        migrate(source, web, apply=True)
        migrate(source, web)
    with db("runtime", read_only=True) as conn:
        assert orders.offered(conn, SITE) == {"open": True, "items": [{"itemId": item, "left": 1}]}
        assert orders.mine(conn, SITE, "member2", gone["orderId"]) == gone and gone["cancelledBy"] == "founder"

    modules.RECENT.clear()

    def last(member):
        one = body.model_copy(update={"items": [body.items[0].model_copy(update={"quantity": 1})]})
        try:
            with orders.order_store("runtime") as conn:
                return orders.place(conn, SITE, member, "last", one)["status"]
        except HTTPException as error:
            return error.detail

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sorted(pool.map(last, [f"m{n}" for n in range(6)])) == ["OUT_OF_STOCK"] * 5 + ["waiting"]
    monkeypatch.setattr(orders, "PAGE_SIZE", 1)
    with orders.order_store("runtime") as conn:
        assert orders.listing(conn, SITE, "nobody") == {"items": [], "next": None}
        assert orders.place(conn, SITE, "member1", "order", body) == placed
        assert placed["total"] == 2 * catalog.MAX_PRICE
        for _ in range(2):
            assert orders.cancel(conn, SITE, "member1", placed["orderId"])["status"] == "cancelled"
    with orders.order_store("runtime") as conn:
        newer = orders.place(conn, SITE, "member1", "newer", body)
        assert orders.listing(conn, SITE, "member1") == {"items": [newer], "next": newer["orderId"]}
        older = orders.listing(conn, SITE, "member1", newer["orderId"])
        assert [o["orderId"] for o in older["items"]] == [placed["orderId"]] and older["next"] is None

    def race(scope, member):
        with orders.order_store(scope) as conn:
            return orders.cancel(conn, SITE, member, newer["orderId"])["cancelledBy"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        who = list(pool.map(lambda n: race("control", None) if n % 2 else race("runtime", "member1"), range(6)))
    assert len(set(who)) == 1 and who[0] in ("member", "founder")
    with orders.order_store() as conn:
        founder = conn.execute("SELECT 1 FROM order_founder_cancels WHERE id=?", (newer["orderId"],)).fetchall()
        assert len(founder) == (who[0] == "founder")
        assert newer["orderId"] in [o["orderId"] for o in orders.listing(conn, SITE, None, status="cancelled")["items"]]
        assert orders.stock(conn, SITE) == [{"itemId": item, "left": 2}]
        assert orders.set_stock(conn, SITE, item, orders.StockInput(left=9, was=2))["left"] == 9
    for scope, query in (
        ("runtime", "UPDATE order_stock SET stock=10"),
        ("runtime", "INSERT INTO order_stock VALUES ('s','i',1)"),
        ("runtime", "DELETE FROM orders"),
        ("runtime", "UPDATE orders SET total=0"),
        ("runtime", "UPDATE order_items SET price=0"),
        ("runtime", "INSERT INTO order_founder_cancels VALUES ('s','o')"),
        ("control", "UPDATE orders SET total=0"),
        ("control", "DELETE FROM orders"),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with web(scope) as conn:
                conn.execute(query)


def test_orders_survive_failures_and_expire_on_rds(cluster, web, monkeypatch):
    from packages import catalog, orders

    open_db, _ = cluster
    setup_site()
    with orders.order_store() as conn:
        orders.set_open(conn, SITE, True)
        cup, haircut = (
            catalog.save(conn, SITE, catalog.ItemInput(name=name, price=1000))["itemId"] for name in ("Cup", "Haircut")
        )
        for item in (cup, haircut):
            orders.set_stock(conn, SITE, item, orders.StockInput(left=1, was=None))
    body = orders.OrderInput(
        items=[{"itemId": item, "quantity": 1, "price": 1000} for item in (cup, haircut)], answers=ANSWER, consent=True
    )

    def place(member="member1"):
        with orders.order_store("runtime") as conn:
            return orders.place(conn, SITE, member, "order", body)

    def state():
        with db("runtime", read_only=True) as conn:
            left = {i["itemId"]: i["left"] for i in orders.offered(conn, SITE)["items"]}
            return left[cup], left[haircut], len(orders.listing(conn, SITE, "member1")["items"])

    # The second line fails after the order and its first line were written.
    with open_db() as owner:
        owner.execute("ALTER TABLE grigo.order_items ADD CONSTRAINT broken CHECK (position < 1)")
    with pytest.raises(psycopg.errors.CheckViolation):
        place()
    assert state() == (1, 1, 0)
    with open_db() as owner:
        owner.execute("ALTER TABLE grigo.order_items DROP CONSTRAINT broken")

    # Another writer keeps the lock longer than an order waits.
    with web("control") as writer:
        rds.lock(writer)
        with pytest.raises(HTTPException) as busy:
            place()
    assert (busy.value.status_code, busy.value.detail) == (503, "DATABASE_BUSY")
    assert state() == (1, 1, 0)
    placed = place()
    assert place() == placed
    assert state() == (0, 0, 1)

    real = orders.now
    monkeypatch.setattr(orders, "now", lambda: forms.stamp(datetime.now(UTC) + orders.HOLD + timedelta(minutes=1)))
    assert state() == (1, 1, 1)
    with orders.order_store("runtime") as conn:
        for _ in range(2):
            assert orders.cancel(conn, SITE, "member1", placed["orderId"])["status"] == "expired"
    assert state() == (1, 1, 1)
    monkeypatch.setattr(orders, "now", real)
    with pytest.raises(HTTPException, match="OUT_OF_STOCK"):
        place("member2")
