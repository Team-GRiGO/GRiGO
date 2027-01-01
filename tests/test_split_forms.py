"""#107. Opt-in, disposable PostgreSQL only. Exercise the existing HTTP contracts."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_forms import GOOD, JOIN, QUOTE, control, manage, public, send
from test_postgres_boundaries import PROTOTYPE, isolated_databases, split_urls  # noqa: F401

from infra.smoke.check_postgres_connection import validate_dsn
from packages import forms, modules
from packages.release_delivery import ReleaseEvent, apply, checksum
from packages.sitespec import A
from packages.split_runtime import session
from workers.release.worker import run_once

SITE = "founder-a"
OTHER = "founder-b"
ROOT = "/v1/sites/" + SITE
PAGE = "/sites/" + SITE


@pytest.fixture(scope="module")
def form_roles():
    base = os.getenv("GRIGO_POSTGRES_INTEGRATION_URL")
    if not base:
        pytest.skip("Set GRIGO_POSTGRES_INTEGRATION_URL to an isolated disposable local cluster")
    validate_dsn(base, local=True)
    created, logins = [], {}
    with psycopg.connect(base, autocommit=True) as admin:
        if admin.execute("SELECT 1 FROM pg_roles WHERE rolname IN ('grigo_forms_owner','grigo_forms_public')").fetchone():
            pytest.skip("Dedicated test role names must be unused")
        try:
            for kind in ("public", "owner"):
                role = "grigo_forms_" + kind
                admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role)))
                created.append(role)
                for target in ("sandbox", "live"):
                    login, password = "grigo_t_" + uuid4().hex, uuid4().hex
                    admin.execute(sql.SQL(
                        "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE {}"
                    ).format(sql.Identifier(login), sql.Literal(password), sql.Identifier(role)))
                    created.append(login)
                    logins[kind, target] = (login, password)
            yield logins
        finally:
            for role in reversed(created):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def connected(form_roles, isolated_databases, split_urls, monkeypatch):  # noqa: F811
    base, dbs, _, _ = isolated_databases
    monkeypatch.setattr(modules, "RECENT", {})
    with psycopg.connect(base, autocommit=True) as admin:
        for (kind, target), (login, password) in form_roles.items():
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(dbs[target]), sql.Identifier(login)
            ))
            monkeypatch.setenv(
                f"GRIGO_TEST_FORMS_{kind.upper()}_{target.upper()}_URL",
                make_conninfo(base, dbname=dbs[target], user=login, password=password),
            )
    for target in ("sandbox", "live"):
        with psycopg.connect(split_urls[target]) as db:
            db.execute((PROTOTYPE / "forms-grants.sql").read_text(encoding="utf8"))
    return split_urls


def publish(urls, site=SITE, target="live", form=QUOTE):
    generation = 2 if site == OTHER else 1
    event = ReleaseEvent(
        request_id=uuid4().hex, site_id=site, target=target, expected_generation=generation - 1,
        generation=generation, release_id=f"v{generation}", spec=A["spec"] | {"form": form},
    )
    with psycopg.connect(urls[target], autocommit=True) as conn:
        apply(conn, event, checksum(event), target=target)


def test_once_transaction_and_permissions(connected, monkeypatch):
    assert manage("forms", json={"open": True}).status_code == 409
    publish(connected)
    assert manage("forms").json() == {"open": False}
    assert "formVersion" not in public.get(PAGE).json()
    assert send().status_code == 403
    assert manage("forms", owner="b", json={"open": True}).status_code == manage(owner="b").status_code == 403
    with monkeypatch.context() as missing:
        missing.delenv("GRIGO_TEST_CONTROL_URL")
        assert manage("forms", json={"open": True}).status_code == 503
    assert manage("forms", json={"open": True}).json() == {"open": True}
    assert public.get(PAGE).json()["formVersion"] == forms.form_version(QUOTE)
    assert send(consent=False).status_code == send(answers={}).status_code == 422
    with psycopg.connect(connected["live"], autocommit=True) as admin:
        admin.execute("REVOKE INSERT ON grigo_modules.module_notices FROM grigo_forms_public")
        failed = send()
        assert failed.status_code == 503 and GOOD["phone"] not in failed.text
        assert manage().json()["items"] == []
        admin.execute("GRANT INSERT ON grigo_modules.module_notices TO grigo_forms_public")
        with ThreadPoolExecutor(3) as pool:
            accepted = list(pool.map(lambda _: send(), range(3)))
        assert {r.status_code for r in accepted} == {201}
        assert len({r.json()["submissionId"] for r in accepted}) == 1
        assert admin.execute("SELECT module,record_id,state FROM grigo_modules.module_notices").fetchall() == [
            ("forms", accepted[0].json()["submissionId"], "waiting")
        ]
    assert send(answers=GOOD | {"memo": "other"}).status_code == 409
    with monkeypatch.context() as unavailable:
        unavailable.delenv("GRIGO_TEST_FORMS_OWNER_LIVE_URL")
        assert manage().status_code == 501
        assert send().json() == accepted[0].json()
    with monkeypatch.context() as unavailable:
        unavailable.delenv("GRIGO_TEST_FORMS_PUBLIC_LIVE_URL")
        assert send().status_code == 501
        assert "formVersion" not in public.get(PAGE).json()
        assert len(manage().json()["items"]) == 1
    monkeypatch.setattr(forms, "DAILY_SUBMISSIONS", 1)
    assert send("later").status_code == 429
    assert manage("forms", json={"open": False}).json() == {"open": False}
    assert send("later").status_code == 403 and send().json() == accepted[0].json()
    assert len(manage().json()["items"]) == 1
    with session(SITE, "forms", owner=False) as raw:
        for query in (
            "SELECT answers FROM grigo_forms.submissions",
            "UPDATE grigo_forms.settings SET is_open=true",
            "UPDATE grigo_delivery.active SET generation=1",
            "INSERT INTO grigo_modules.module_notices VALUES ('founder-a','booking','fake','0','waiting',0)",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
                raw.execute(query)
    with session(OTHER, "forms", owner=True) as raw:
        assert raw.execute("SELECT answers FROM grigo_forms.submissions").fetchall() == []
        assert raw.execute("SELECT site FROM grigo_forms.settings").fetchall() == []
        with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
            raw.execute("UPDATE grigo_forms.submissions SET answers='{}'")
    with psycopg.connect(connected["control"]) as admin:
        assert admin.execute("SELECT to_regclass('public.submissions'), to_regclass('public.module_notices')").fetchone() == (None, None)


def test_sites_and_worker_targets_do_not_mix(connected, monkeypatch):
    monkeypatch.setattr(modules, "PER_SENDER", 1)
    publish(connected)
    publish(connected, OTHER)
    publish(connected, target="sandbox")
    assert manage("forms", json={"open": True}).status_code == 200
    first = send().json()["submissionId"]
    assert send("second").status_code == 429
    assert send(site=OTHER).status_code == 403
    assert manage("forms", site="b", json={"open": True}).status_code == 200
    second = send(site=OTHER).json()["submissionId"]
    assert first != second
    assert manage("submissions?before=" + first, site="b").status_code == 404
    monkeypatch.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
    monkeypatch.setenv("GRIGO_DELIVERY_TARGET", "sandbox")
    assert manage().json()["items"] == [] and send().status_code == 403
    assert manage("forms", json={"open": True}).status_code == 200
    third = send().json()["submissionId"]
    assert third not in (first, second)
    assert manage("submissions?before=" + first).status_code == 404
    assert [r["submissionId"] for r in manage().json()["items"]] == [third]
    monkeypatch.setenv("GRIGO_DELIVERY_TARGET", "live")
    assert [r["submissionId"] for r in manage().json()["items"]] == [first]
    monkeypatch.setenv("GRIGO_TEST_FORMS_PUBLIC_SANDBOX_URL", os.environ["GRIGO_TEST_FORMS_PUBLIC_LIVE_URL"])
    assert send().status_code == public.get(PAGE).status_code == 503
    monkeypatch.setenv("GRIGO_TEST_FORMS_OWNER_LIVE_URL", os.environ["GRIGO_TEST_FORMS_PUBLIC_LIVE_URL"])
    assert manage().status_code == 503


def test_delivered_version_restore_and_history(connected, monkeypatch):
    def post(path, key, body):
        response = control.post(ROOT + path, headers={
            "Authorization": "Bearer dev-a", "Idempotency-Key": key,
        }, json=body)
        assert response.status_code == 202
        return response.json()

    def deliver(request):
        with psycopg.connect(connected["control"], autocommit=True) as worker:
            assert run_once(worker, lambda target: psycopg.connect(connected[target])) == (1, 0)
        receipt = manage("releases/" + request["requestId"])
        assert receipt.json()["status"] == "live"

    def release(key, form):
        draft = manage("draft").json()
        return post("/releases", key, {
            "jobId": draft["jobId"], "revision": draft["revision"], "spec": draft["spec"] | {"form": form},
        })

    created = post("/generations", "job", {"prompt": A["prompt"]})
    assert manage("generations/" + created["jobId"]).status_code == 200
    first = release("publish-1", QUOTE)
    assert manage("forms", json={"open": True}).status_code == 409
    assert send().status_code == 404
    deliver(first)
    assert manage("forms", json={"open": True}).status_code == 200
    one = send()
    assert one.status_code == 201
    second = release("publish-2", JOIN)
    assert public.get(PAGE).json()["formVersion"] == forms.form_version(QUOTE)
    assert manage("forms", json={"open": False}).status_code == 200
    assert send("closed").status_code == 403
    deliver(second)
    assert "formVersion" not in public.get(PAGE).json()
    assert manage("forms", json={"open": True}).status_code == 200
    assert send().json() == one.json() and send("stale").status_code == 409
    assert send("join", {"name": "가", "email": "a@example.test"}, JOIN).status_code == 201
    original = manage("releases").json()[-1]
    deliver(post("/releases", "restore", {
        "expectedGeneration": 2, "targetGeneration": 1, "targetHash": original["specHash"],
    }))
    assert public.get(PAGE).json()["formVersion"] == forms.form_version(QUOTE)
    assert send("restored").status_code == 201
    monkeypatch.setattr(forms, "PAGE_SIZE", 2)
    batch = manage().json()
    last = manage("submissions?before=" + batch["next"]).json()
    assert last["next"] is None
    items = batch["items"] + last["items"]
    history = manage("releases").json()
    assert [r["generation"] for r in history] == [3, 2, 1]
    assert [r["releaseId"] for r in items] == [r["releaseId"] for r in history]
    assert [r["answers"][0]["label"] for r in items] == ["연락처", "이름", "연락처"]
