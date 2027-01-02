import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import releases
from fastapi.testclient import TestClient
from main import app
from runtime import app as runtime
from test_admin import ACCOUNTS, COGNITO_SETTINGS, control, enter
from test_releases import draft, headers
from test_visits import SECTIONS

from packages import (
    admin_cognito,
    admin_login,
    catalog,
    domains,
    edge_recovery,
    incidents,
    login,
    publish_assets,
)
from packages.local import db, get, put
from packages.login import digest, login_store
from workers.checks import main as worker

A, B = "founder-a", "founder-b"
OTHER = "founder-" + "c" * 32
RELEASES = f"/v1/sites/{A}/releases"
URL = "/v1/admin/incidents"
BROKEN = ["BLOCK_MISSING"]


@pytest.fixture
def site(tmp_path, monkeypatch):
    """founder-a with a checked V1 and a fresh V2, and another site that passed its check."""
    settings = {
        **COGNITO_SETTINGS,
        "GRIGO_DATA": str(tmp_path),
        "GRIGO_STORAGE": "sqlite",
        "GRIGO_DELAY": "0",
        "GRIGO_PUBLISH_DELAY": "0",
        "GRIGO_ROLE": "all",
        "GRIGO_ADMIN_ACCOUNTS": ",".join(ACCOUNTS),
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    clock = [time.time()]
    monkeypatch.setattr(incidents, "now", lambda: clock[0])
    with TestClient(app) as browser, TestClient(runtime) as public:
        env = SimpleNamespace(
            control=browser, public=public, clock=clock, broken=set(), patch=monkeypatch
        )
        # What the browser would find on each site. None is a checker error.
        monkeypatch.setattr(
            worker,
            "browse",
            lambda s, view: BROKEN if (s, view["releaseId"]) in env.broken else [],
        )
        with db() as conn:
            page = {"siteId": OTHER, "releaseId": "a-other", "spec": releases.A["spec"]}
            put(conn, OTHER, "active", "current", page)
            releases.archive(conn, OTHER, 1, "a-other", page["spec"])
            incidents.queue_check(conn, OTHER, 1, "a-other", releases.spec_hash(page["spec"]))
        publish(env, "V1")
        worker.run_once()
        env.v1 = live(env)
        publish(env, "V2")
        env.v2 = live(env)
        env.broken.add((A, env.v2["releaseId"]))
        sign_in(browser)
        yield env


@pytest.mark.parametrize("feature", ["apply", "booking"])
def test_operator_can_restore_a_checked_site_without_turning_intake_back_on(site, feature):
    from test_page_links import FORM, button

    from packages import booking, customers, forms

    module = booking if feature == "booking" else forms
    site.patch.setenv("GRIGO_PAGE_LINKS", "1")
    site.broken.clear()
    worker.run_once()
    with db() as conn:
        if feature == "booking":
            customers.set_open(conn, A, True)
        module.set_open(conn, A, True)
    body = draft(site.control, "V3")
    body["spec"].update(form=FORM, links=[button("ask", kind="feature", feature=feature)])
    assert site.control.post(RELEASES, headers=headers("linked"), json=body).status_code == 202
    linked = live(site)
    worker.run_once()
    publish(site, "V4")
    site.broken.add((A, live(site)["releaseId"]))
    incident = fail_twice(site)
    assert incident["target"]["generation"] == 3
    with db() as conn:
        module.set_open(conn, A, False)
    accepted = approve(site, incident)
    assert accepted.status_code == 200, accepted.text
    assert live(site)["spec"] == linked["spec"]
    with db() as conn:
        assert not module.accepting(conn, A)


@pytest.mark.parametrize("after_selection", [False, True])
@pytest.mark.parametrize("removed", [False, True])
def test_operator_skips_unavailable_item_and_requires_fresh_approval(site, after_selection, removed):
    from test_page_links import article, button, catalog_row

    site.patch.setenv("GRIGO_PAGE_LINKS", "1")
    site.patch.setenv("GRIGO_AI_MODE", "mock")
    site.broken.clear()
    worker.run_once()
    with db() as conn:
        put(conn, A, "catalog-item", "item_one", catalog_row("Workshop", 24000))
    body = draft(site.control, "V3")
    body["spec"]["links"] = [button("details", kind="item", pageId="p_more", itemId="item_one")]
    body.update(pages=[article(kind="detail")], pagesVersion=0)
    response = site.control.post(RELEASES, headers=headers("linked"), json=body)
    assert response.status_code == 202, response.text
    worker.run_once()
    assert check(3)["status"] == "passed"
    publish(site, "V4", pages=[], pagesVersion=1)
    before = live(site)
    site.broken.add((A, before["releaseId"]))
    if after_selection:
        original = fail_twice(site)
        assert original["target"]["generation"] == 3
    with db() as conn:
        if removed:
            catalog.remove(conn, A, "item_one")
        else:
            put(conn, A, "catalog-item", "item_one", catalog_row("Workshop", 24000, visible=False))
    if after_selection:
        rejected = approve(site, original)
        assert rejected.status_code == 422
        assert rejected.json()["detail"] == "ITEM_NOT_FOUND"
        [incident] = feed(site)
        assert incident["version"] > original["version"]
        assert approve(site, original).status_code == 409
    else:
        incident = fail_twice(site)
    assert incident["status"] == "awaiting_approval" and incident["target"]["generation"] == 2
    now = live(site)
    # Only the sign that the shop has something to show is gone with its last item.
    assert before.pop("catalog") and "catalog" not in now
    assert "restore_approved" not in kinds(incident) and now == before
    assert approve(site, incident, "fresh").status_code == 200
    assert live(site)["spec"] == site.v2["spec"]


def add_site(env, name, age, spec=releases.A["spec"]):
    """Another live site. A lower age passed its check later, and OTHER is the oldest."""
    with db() as conn:
        put(conn, name, "active", "current", {"siteId": name, "releaseId": name, "spec": spec})
        releases.archive(conn, name, 1, name, spec)
        incidents.queue_check(conn, name, 1, name, releases.spec_hash(spec))
        queued = get(conn, name, incidents.CHECK, "1")
        passed = {**queued, "status": "passed", "dueAt": env.clock[0] + 1000 - age}
        put(conn, name, incidents.CHECK, "1", passed)


def sign_in(browser, mfa=True):
    pool, client, subject = admin_cognito.config()
    now = int(login.time())
    sid = digest("sid")
    with login_store() as conn:
        conn.execute(
            "INSERT INTO logins VALUES ('admin', 'cognito-session', ?, ?, ?, ?)",
            (sid, admin_cognito.session_generation(pool, client), json.dumps([subject, now]), now + 900),
        )
        if mfa:
            conn.execute(
                "INSERT INTO logins VALUES ('admin', 'cognito-mfa', ?, '', ?, ?)",
                (sid, str(now), now + 300),
            )
    browser.cookies.set(admin_login.COOKIE, "sid")


def publish(env, text, **extra):
    body = {**draft(env.control, text), **extra}
    receipt = env.control.post(RELEASES, headers=headers("publish " + text.lower()), json=body)
    assert receipt.status_code == 202, receipt.text
    return receipt.json()["requestId"]


def live(env, site=A):
    return env.public.get("/sites/" + site).json()


def feed(env):
    response = env.control.get(URL)
    assert response.status_code == 200, response.text
    return response.json()["incidents"]


def fail_twice(env):
    worker.run_once()
    [first] = feed(env)
    assert first["status"] == "checking"
    env.clock[0] += 14
    worker.run_once()
    assert feed(env) == [first]
    env.clock[0] += 1
    worker.run_once()
    [incident] = feed(env)
    return incident


def approve(env, incident, key="approve", **changes):
    return env.control.post(
        f"{URL}/{incident['id']}/restore",
        json={"version": incident["version"], **changes},
        headers={"Idempotency-Key": key},
    )


def kinds(incident):
    return [e["kind"] for e in incident["events"]]


def check(generation, site=A):
    with db() as conn:
        return get(conn, site, incidents.CHECK, str(generation))


@pytest.fixture
def photo_history(site, tmp_path, monkeypatch):
    """Two previously checked photos, followed by a broken third generation."""
    from copy import deepcopy
    from hashlib import sha256
    from packages import stock_photos

    site.broken.clear()
    worker.run_once()
    publish(site, "V3")
    site.broken.add((A, live(site)["releaseId"]))
    monkeypatch.setattr(stock_photos, "ROOT", tmp_path)
    monkeypatch.delenv("GRIGO_DEV_STUDIO_PUBLIC", raising=False)
    (tmp_path / ".local-data").mkdir(exist_ok=True)
    images = tmp_path / "apps/studio/out/sections/photos"
    images.mkdir(parents=True)
    for name in ("earlier", "latest"):
        (images / f"stock_{name}.webp").write_bytes(name.encode())

    def receipt(*names):
        lock = {"photos": {"count": len(names)}}
        (tmp_path / "components.lock.json").write_text(json.dumps(lock))
        files = {f"photos/stock_{name}.webp": sha256(name.encode()).hexdigest() for name in names}
        result = {"lock": lock, "web": {"studio": files}}
        (tmp_path / ".local-data/component-release.json").write_text(json.dumps(result))

    def seed(*, additional=False):
        with db() as conn:
            for gen, name in (("1", "earlier"), ("2", "latest")):
                old = get(conn, A, "release-history", gen)
                page = deepcopy(SECTIONS)
                page["blocks"][1]["props"]["backgroundImage"] = f"asset_stock_{name}"
                if additional and gen == "2":
                    old["pages"] = [{"path": "about", "title": "About", "spec": page}]
                    old["mainSpecHash"] = releases.spec_hash(old["spec"])
                else:
                    old["spec"] = page
                old["specHash"] = releases.release_hash(old["spec"], old.get("pages", []))
                original = get(conn, A, incidents.CHECK, gen)
                assert original["status"] == "passed"
                put(conn, A, "release-history", gen, old)
                put(conn, A, incidents.CHECK, gen, dict(original, specHash=old["specHash"]))

    site.seed = seed
    site.receipt = receipt
    site.unreadable = lambda: (tmp_path / ".local-data/component-release.json").write_text("{}")
    return site


@pytest.mark.parametrize("additional", [False, True])
def test_held_photo_skips_only_unavailable_restore_candidates(photo_history, additional):
    site = photo_history
    site.seed(additional=additional)
    site.receipt("earlier")
    incident = fail_twice(site)
    assert incident["status"] == "awaiting_approval" and incident["target"]["generation"] == 1
    assert "stock_" not in json.dumps(incident)
    assert approve(site, incident).status_code == 200
    assert live(site)["spec"]["blocks"][1]["props"]["backgroundImage"] == "asset_stock_earlier"


@pytest.mark.parametrize("additional", [False, True])
def test_candidate_held_after_selection_requires_new_operator_approval(photo_history, additional):
    site = photo_history
    site.seed(additional=additional)
    site.receipt("earlier", "latest")
    original = fail_twice(site)
    assert original["target"]["generation"] == 2
    before = live(site)
    site.receipt("earlier")
    rejected = approve(site, original)
    detail = "STOCK_PHOTO_UNAVAILABLE" + (":about:2" if additional else "")
    assert rejected.status_code == 409 and rejected.json()["detail"] == detail
    [fresh] = feed(site)
    assert fresh["target"]["generation"] == 1 and fresh["version"] > original["version"]
    assert "restore_approved" not in kinds(fresh) and fresh["restoreRequestId"] is None
    assert approve(site, original).status_code == 409 and live(site) == before
    with db() as conn:
        assert releases.current_generation(conn, A) == 3
        assert get(conn, "*", "incident-restore-key", "approve") is None
        assert get(conn, A, "release-history", "2")["specHash"] == original["target"]["specHash"]
    assert approve(site, fresh, "new-approval").status_code == 200
    assert live(site)["spec"]["blocks"][1]["props"]["backgroundImage"] == "asset_stock_earlier"


def test_all_prior_photos_held_is_manual(photo_history):
    site = photo_history
    site.seed()
    site.receipt("latest")
    original = fail_twice(site)
    site.receipt()
    assert approve(site, original).status_code == 409
    [incident] = feed(site)
    assert (incident["status"], incident["reason"], incident["target"]) == ("manual", "NO_GOOD_VERSION", None)


@pytest.mark.parametrize("after_selection", [False, True])
def test_missing_photo_receipt_waits_for_checker_and_never_selects_older(photo_history, after_selection):
    from fastapi import HTTPException

    site = photo_history
    site.seed()
    site.receipt("earlier", "latest")
    if after_selection:
        original = fail_twice(site)
        site.unreadable()
        rejected = approve(site, original)
        assert rejected.status_code == 503 and rejected.json()["detail"] == "STOCK_PHOTO_CHECK_FAILED"
    else:
        site.unreadable()
        fail_twice(site)
    with db() as conn, pytest.raises(HTTPException, match="STOCK_PHOTO_CHECK_FAILED"):
        incidents.good_version(conn, A, 3)
    [waiting] = feed(site)
    assert (waiting["status"], waiting["reason"], waiting["target"]) == ("checking", None, None)
    assert kinds(waiting)[-1] == "checker_error" and check(3)["checkerError"]
    assert approve(site, waiting).status_code == 409
    site.receipt("earlier", "latest")
    site.clock[0] += 60
    worker.run_once()
    [recovered] = feed(site)
    assert not check(3)["checkerError"]
    assert recovered["status"] == "awaiting_approval" and recovered["target"]["generation"] == 2
    assert recovered["version"] > waiting["version"] and recovered["restoreRequestId"] is None


def test_broken_page_is_restored_only_after_approval_and_a_new_check(site):
    with db() as conn:
        before = conn.execute(
            "SELECT * FROM records WHERE kind='job' OR site IN (?, ?) ORDER BY site, kind, id",
            (B, OTHER),
        ).fetchall()
    incident = fail_twice(site)
    assert (incident["status"], incident["target"]["generation"]) == ("awaiting_approval", 1)
    assert incident["events"][0]["reasons"] == BROKEN
    assert "V1" not in json.dumps(incident)
    assert live(site) == site.v2
    # Watching on without a change adds nothing.
    site.clock[0] += 60
    worker.run_once()
    assert feed(site) == [incident]

    approved = approve(site, incident)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "restoring"
    after = live(site)
    assert after["spec"] == site.v1["spec"]
    assert after["releaseId"] not in (site.v1["releaseId"], site.v2["releaseId"])
    [incident] = feed(site)
    assert (incident["status"], incident["restoredGeneration"]) == ("restoring", 3)
    worker.run_once()
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("closed", "RECOVERED")
    assert incident["recoveredAt"] == incident["closedAt"]
    assert kinds(incident) == [
        "check_failed", "awaiting_approval", "restore_approved", "restore_published", "recovered",
    ]
    assert incident["events"][2]["actor"] == COGNITO_SETTINGS["GRIGO_ADMIN_COGNITO_SUB"]
    site.clock[0] += 60
    worker.run_once()
    assert check(2)["status"] == "void"
    with db() as conn:
        assert before == conn.execute(
            "SELECT * FROM records WHERE kind='job' OR site IN (?, ?) ORDER BY site, kind, id",
            (B, OTHER),
        ).fetchall()


@pytest.mark.parametrize("change", ["started", "published", "unpublish", "reopen", "hash"])
def test_stale_approval_is_refused(site, change):
    incident = fail_twice(site)
    if change == "started":
        site.patch.setattr(releases, "finish_publish", lambda *_: None)
    if change in ("started", "published"):
        publish(site, "V3")
    elif change == "hash":
        with db() as conn:
            page = get(conn, A, "active", "current")
            page["spec"]["blocks"][0]["text"] = "changed"
            put(conn, A, "active", "current", page)
    else:
        for action in ("unpublish", "reopen")[: 1 + (change == "reopen")]:
            path = f"/v1/sites/{A}/{action}"
            assert site.control.post(path, headers=headers(action)).status_code == 200
    with db() as conn:
        generation = releases.current_generation(conn, A)
    assert approve(site, incident).status_code == 409
    with db() as conn:
        assert releases.current_generation(conn, A) == generation
    if change != "started":
        reason = "UNPUBLISHED" if change in ("unpublish", "reopen") else "VERSION_CHANGED"
        assert [(i["status"], i["reason"]) for i in feed(site)] == [("closed", reason)]
    if change == "reopen":
        assert (check(2)["status"], check(2)["failures"]) == ("pending", 0)


@pytest.mark.parametrize("keys", [("one", "one"), ("one", "two")])
def test_simultaneous_approvals_make_one_generation(site, keys):
    incident = fail_twice(site)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda key: approve(site, incident, key).status_code, keys))
    assert sorted(results) == ([200, 200] if keys[0] == keys[1] else [200, 409])
    with db() as conn:
        assert releases.current_generation(conn, A) == 3


def test_approval_follows_the_publishing_pause(site):
    incident = fail_twice(site)
    assert control(site.control, "publish", True, "pause").status_code == 200
    assert approve(site, incident).status_code == 503
    control(site.control, "publish", False, "resume")
    assert approve(site, incident).status_code == 200


@pytest.mark.parametrize(
    ("cause", "status", "reason"),
    [
        ("shared", "confirmed", "SHARED_FAILURE"),
        ("alone", "confirmed", "NO_COMPARISON"),
        ("no target", "manual", "NO_GOOD_VERSION"),
    ],
)
def test_no_approval_without_comparison_or_good_version(site, cause, status, reason):
    if cause == "shared":
        site.broken.add((OTHER, "a-other"))
    else:
        place = (OTHER, "1") if cause == "alone" else (A, "1")
        with db() as conn:
            old = get(conn, place[0], incidents.CHECK, place[1])
            put(conn, place[0], incidents.CHECK, place[1], {**old, "status": "void"})
    incident = fail_twice(site)
    assert (incident["status"], incident["reason"], incident["target"]) == (status, reason, None)
    assert approve(site, incident).status_code == 409
    # The page works again by itself.
    site.broken.clear()
    site.clock[0] += 60
    worker.run_once()
    assert feed(site)[0]["reason"] == "RECOVERED"


@pytest.mark.parametrize(
    ("found", "status", "reason"),
    [
        ([BROKEN, []], "awaiting_approval", None),
        ([BROKEN, None, BROKEN], "confirmed", "SHARED_FAILURE"),
        ([None, None, None], "checking", None),
    ],
)
def test_up_to_three_latest_sites_are_compared_until_one_works(site, found, status, reason):
    # Stored in another order than they were checked.
    for age in (3, 1, 4, 2):
        add_site(site, f"site-{age}", age)
    results = {f"site-{age}": result for age, result in enumerate(found, 1)}
    opened = []

    def browse(name, view):
        if name == A:
            return BROKEN
        opened.append(name)
        return results.get(name, [])

    site.patch.setattr(worker, "browse", browse)
    incident = fail_twice(site)
    assert opened == list(results)
    assert (incident["status"], incident["reason"]) == (status, reason)


@pytest.mark.parametrize("difference", ["format", "path"])
def test_sites_served_another_way_are_not_compared(site, difference):
    if difference == "path":
        site.patch.setenv("GRIGO_PUBLISH_STACK", "test")
        with db() as conn:
            domains.bind(conn, OTHER, ["other"])
    else:
        with db() as conn:
            old = get(conn, OTHER, incidents.CHECK, "1")
            put(conn, OTHER, incidents.CHECK, "1", {**old, "status": "void"})
        add_site(site, "sections", 1, SECTIONS)
    incident = fail_twice(site)
    assert (incident["status"], incident["reason"]) == ("confirmed", "NO_COMPARISON")


def test_comparison_has_the_format_of_the_page_that_failed(site):
    add_site(site, "sections", 2, SECTIONS)
    add_site(site, "landing", 1)
    views, opened = incidents.views, []

    def with_about(conn, name):
        found = views(conn, name)
        return found + [{**found[0], "url": "about", "spec": SECTIONS}] if name == A else found

    def browse(name, view):
        opened.append(name)
        return BROKEN if view["url"] == "about" else []

    site.patch.setattr(incidents, "views", with_about)
    site.patch.setattr(worker, "browse", browse)
    assert fail_twice(site)["status"] == "awaiting_approval"
    assert opened == [A, A, A, A, "sections"]


def test_checker_error_and_change_during_check_never_ask_for_approval(site):
    worker.run_once()
    found = worker.browse
    site.patch.setattr(worker, "browse", lambda *_: None)
    for _ in range(2):
        site.clock[0] += 60
        worker.run_once()
    [incident] = feed(site)
    assert incident["status"] == "checking"
    assert kinds(incident) == ["check_failed", "checker_error"]

    def publish_meanwhile(*args):
        if args[0] == A:
            publish(site, "V3")
        return found(*args)

    site.patch.setattr(worker, "browse", publish_meanwhile)
    site.clock[0] += 60
    worker.run_once()
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("closed", "VERSION_CHANGED")
    assert check(2)["status"] == "void"


@pytest.mark.parametrize("unchecked", [A, OTHER])
def test_checker_error_withdraws_the_approval_until_the_next_check(site, unchecked):
    incident = fail_twice(site)
    found = worker.browse
    site.patch.setattr(
        worker, "browse", lambda name, view: None if name == unchecked else found(name, view)
    )
    for _ in range(2):
        site.clock[0] += 60
        worker.run_once()
    [stopped] = feed(site)
    assert (stopped["status"], stopped["target"]) == ("checking", None)
    assert kinds(stopped).count("checker_error") == 1
    assert approve(site, incident).status_code == 409
    assert approve(site, stopped).status_code == 409
    site.patch.setattr(worker, "browse", found)
    site.clock[0] += 60
    worker.run_once()
    [incident] = feed(site)
    assert incident["status"] == "awaiting_approval"
    assert approve(site, incident, "again").status_code == 200


def checked_at(env):
    return env.control.get(URL).json()["checkedAt"]


def test_heartbeat_follows_the_running_checker(site):
    with db() as conn:
        conn.execute("DELETE FROM records WHERE kind='checker-heartbeat'")
        conn.execute("DELETE FROM records WHERE kind=?", (incidents.CHECK,))
    assert checked_at(site) is None
    worker.run_once()
    first = checked_at(site)
    assert datetime.fromisoformat(first).timestamp() == pytest.approx(site.clock[0], abs=0.001)
    site.clock[0] += 29
    worker.run_once()
    assert checked_at(site) == first
    site.clock[0] += 2
    worker.run_once()
    assert checked_at(site) > first


def unchecked_sites(env):
    return env.control.get(URL).json()["uncheckedSites"]


def test_heartbeat_stops_while_checks_crash(site):
    def crash(*_):
        raise RuntimeError

    with db() as conn:
        conn.execute("DELETE FROM records WHERE kind='checker-heartbeat'")
    site.patch.setattr(worker, "browse", crash)
    for _ in range(3):
        site.clock[0] += 60
        worker.run_once()
        assert checked_at(site) is None
    # The crash leaves no result, but the page must still count as unchecked.
    site.clock[0] += 300
    assert unchecked_sites(site) == 1


def test_page_the_checker_cannot_open_is_counted_and_others_go_on(site):
    found = worker.browse
    site.patch.setattr(worker, "browse", lambda *_: None)
    site.clock[0] += 60
    worker.run_once()
    first = checked_at(site)
    assert unchecked_sites(site) == 1
    # One page that never opens does not make the whole checker look stopped.
    for _ in range(6):
        site.clock[0] += 60
        worker.run_once()
    assert checked_at(site) > first
    assert unchecked_sites(site) == 1
    site.patch.setattr(worker, "browse", found)
    site.clock[0] += 60
    worker.run_once()
    assert unchecked_sites(site) == 0


def test_page_that_was_taken_down_no_longer_counts_as_unchecked(site):
    site.patch.setattr(worker, "browse", lambda *_: None)
    site.clock[0] += 60
    worker.run_once()
    assert unchecked_sites(site) == 1
    assert site.control.post(f"/v1/sites/{A}/unpublish", headers=headers("down")).status_code == 200
    assert unchecked_sites(site) == 0


def test_repeated_run_changes_nothing(site):
    for _ in range(2):
        with db() as conn:
            incidents.record(conn, A, get(conn, A, incidents.CHECK, "2"), "run", BROKEN, True)
    assert check(2)["failures"] == 1
    assert [i["id"] for i in feed(site)] == ["run"]


def test_failed_restore_check_is_manual_until_the_page_works(site):
    incident = fail_twice(site)
    assert approve(site, incident).status_code == 200
    site.broken.add((A, live(site)["releaseId"]))
    for wait in (0, 15):
        site.clock[0] += wait
        worker.run_once()
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("manual", "RESTORE_FAILED")
    assert kinds(incident).count("restore_failed") == 1
    for wait in (59, 1, 60):
        site.clock[0] += wait
        worker.run_once()
    assert feed(site) == [incident]
    assert check(3)["status"] == "pending" and len(check(3)["runs"]) == 4
    site.broken.clear()
    site.clock[0] += 60
    worker.run_once()
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("closed", "RECOVERED")
    assert check(3)["status"] == "passed"


@pytest.mark.parametrize("stopped", [False, True])
def test_failed_restore_release_is_manual_until_approved_again(site, stopped):
    incident = fail_twice(site)
    finish = releases.finish_publish
    site.patch.setattr(releases, "finish_publish", lambda *_: None)
    request = approve(site, incident).json()["restoreRequestId"]
    worker.run_once()
    assert feed(site)[0]["status"] == "restoring"
    # Either the server stopped and the deadline passed, or publishing it failed.
    change = {"deadline": 0} if stopped else {"specHash": "0" * 64}
    with db() as conn:
        snapshot = get(conn, A, "release-input", request)
        put(conn, A, "release-input", request, {**snapshot, **change})
    if not stopped:
        finish(A, request)
    site.clock[0] += 60
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("manual", "RESTORE_FAILED")
    for _ in range(2):
        worker.run_once()
        site.clock[0] += 60
    [incident] = feed(site)
    assert (incident["status"], incident["reason"]) == ("awaiting_approval", None)
    assert live(site) == site.v2
    with db() as conn:
        assert releases.current_generation(conn, A) == 2

    site.patch.setattr(releases, "finish_publish", finish)
    again = approve(site, incident, "again")
    assert again.status_code == 200, again.text
    assert live(site)["spec"] == site.v1["spec"]
    worker.run_once()
    [incident] = feed(site)
    assert (incident["reason"], incident["restoredGeneration"]) == ("RECOVERED", 3)


@pytest.fixture
def halted(site):
    """A restore of a site with its own address whose server died while switching it."""
    site.patch.setenv("GRIGO_PUBLISH_STACK", "test")
    owner = publish_assets._owner(A)
    before, after = (
        publish_assets._json({"owner": owner, "data": name}).decode() for name in ("v2", "v3")
    )
    site.pointers, site.lookups, site.writes = {"shop": before}, [], []
    site.offline = False

    def store(action, **args):
        if action == "describe-key-value-store":
            return {"ETag": "etag"}
        if action == "get-key":
            site.lookups.append(args["Key"])
            if site.offline:
                raise publish_assets.PublishError("SECRET")
            return {"Value": site.pointers[args["Key"]]}
        site.writes.append(action)
        site.pointers.update({row["Key"]: row["Value"] for row in args["Puts"]})

    site.patch.setattr(publish_assets, "_store", store)
    with db() as conn:
        domains.bind(conn, A, ["shop"])
        domains.bind(conn, OTHER, ["other"])  # served the same way, to compare with
    incident = fail_twice(site)
    site.finish = releases.finish_publish
    site.patch.setattr(releases, "finish_publish", lambda *_: None)
    site.request = approve(site, incident).json()["restoreRequestId"]
    site.journal = {"originals": {"shop": before}, "target": after}
    return site


def halt(env, age=301, **journal):
    with db() as conn:
        put(conn, "studio", "edge-reservation", "shop", A)
        put(conn, A, "edge-switch", "current", {
            "nonce": "n", "operation": env.request, "slugs": ["shop"],
            "started": time.time() - age, "stack": "test", **journal,
        })


def marker():
    with db() as conn:
        return get(conn, A, "edge-switch", "current")


def run_for(env, seconds):
    """Run the checker as its loop does, every two seconds."""
    for _ in range(seconds // 2):
        env.clock[0] += 2
        worker.run_once()
    return feed(env)[0]


@pytest.mark.parametrize("journalled", [False, True])
def test_switch_that_changed_nothing_waits_for_a_new_approval(halted, journalled):
    halt(halted, **(halted.journal if journalled else {}))
    incident = run_for(halted, 122)
    assert (incident["status"], incident["reason"]) == ("awaiting_approval", None)
    assert incident["target"]["generation"] == 1
    assert kinds(incident)[-3:] == ["restore_approved", "restore_failed", "awaiting_approval"]
    assert marker() is None and halted.writes == []
    again = approve(halted, incident, "again")
    assert (again.status_code, again.json()["status"]) == (200, "restoring")


def test_switch_that_reached_visitors_is_left_to_a_person(halted):
    halt(halted, **halted.journal)
    halted.pointers["shop"] = halted.journal["target"]
    incident = run_for(halted, 240)
    assert (incident["status"], incident["reason"]) == ("manual", "SWITCH_INTERRUPTED")
    assert kinds(incident).count("switch_interrupted") == 1
    assert marker() and halted.writes == []
    assert halted.pointers["shop"] == halted.journal["target"]
    # The offline tool of infra/publish/README.md.
    edge_recovery.recover(A)
    assert halted.pointers == halted.journal["originals"]
    incident = run_for(halted, 62)
    assert (incident["status"], incident["reason"]) == ("awaiting_approval", None)
    assert approve(halted, incident, "again").status_code == 200


def test_failed_lookups_are_spaced_and_recover_without_a_person(halted, caplog):
    halt(halted, **halted.journal)
    halted.offline = True
    incident = run_for(halted, 62)
    assert (incident["status"], incident["reason"]) == ("manual", "SWITCH_INTERRUPTED")
    assert len(halted.lookups) == 1
    assert run_for(halted, 120) == incident
    assert len(halted.lookups) == 3
    assert "SECRET" not in caplog.text
    halted.offline = False
    incident = run_for(halted, 122)
    assert (incident["status"], incident["reason"]) == ("awaiting_approval", None)
    assert marker() is None


def test_recent_switch_is_left_alone(halted):
    halt(halted, age=0, **halted.journal)
    incident = run_for(halted, 120)
    assert incident["status"] == "restoring"
    assert marker() and halted.lookups == []


def test_switch_without_a_start_time_is_left_to_a_person(halted):
    halt(halted)
    with db() as conn:
        put(conn, A, "edge-switch", "current", {"nonce": "n"})
    assert run_for(halted, 62)["reason"] == "SWITCH_INTERRUPTED"


def test_recovery_error_does_not_stop_other_checks(halted, caplog):
    def fail(*_, **__):
        raise RuntimeError("SECRET")

    halted.patch.setattr(edge_recovery, "recover", fail)
    halt(halted)
    with db() as conn:
        old = get(conn, OTHER, incidents.CHECK, "1")
        put(conn, OTHER, incidents.CHECK, "1", {**old, "status": "pending", "dueAt": 0})
    halted.clock[0] += 60
    worker.run_once()
    assert check(1, OTHER)["status"] == "passed"
    assert feed(halted)[0]["reason"] == "SWITCH_INTERRUPTED"
    assert "RECOVERY_FAILED" in caplog.text and "SECRET" not in caplog.text


def test_interrupted_switch_that_still_finishes_is_checked(halted):
    halt(halted, **halted.journal)
    halted.offline = True
    assert run_for(halted, 62)["reason"] == "SWITCH_INTERRUPTED"
    with db() as conn:
        put(conn, A, "edge-switch", "current", None)
    halted.patch.setattr(publish_assets, "stage", lambda *_: "staged")
    halted.patch.setattr(publish_assets, "switch", lambda *_: None)
    halted.finish(A, halted.request)
    [incident] = feed(halted)
    assert (incident["status"], incident["reason"]) == ("restoring", None)
    assert incident["restoredGeneration"] == 3
    assert run_for(halted, 58)["status"] == "restoring"
    assert run_for(halted, 2)["reason"] == "RECOVERED"


def test_closed_incidents_are_kept_for_90_days(site):
    incident = fail_twice(site)
    site.broken.clear()
    site.clock[0] += 60
    worker.run_once()
    site.clock[0] += 89 * 86400
    assert [i["id"] for i in feed(site)] == [incident["id"]]
    site.clock[0] += 86400
    assert feed(site) == []
    assert approve(site, incident).status_code == 404


def test_newer_closed_incidents_never_hide_an_open_one(site):
    incident = fail_twice(site)
    later = datetime.fromtimestamp(site.clock[0] + 1, UTC).isoformat()
    with db() as conn:
        for number in range(100):
            closed = {**incident, "id": f"closed-{number}", "status": "closed", "openedAt": later, "closedAt": later}
            put(conn, "*", incidents.INCIDENT, closed["id"], {"restoredGeneration": None, **closed})
    found = feed(site)
    assert (found[0]["id"], len(found)) == (incident["id"], 100)


def test_approval_needs_an_administrator_with_recent_mfa(site):
    incident = fail_twice(site)
    with TestClient(app) as other:
        assert other.get(URL).status_code == 401
        other_site = SimpleNamespace(control=other)
        assert approve(other_site, incident).status_code == 401
        with site.patch.context() as local:
            local.delenv("GRIGO_ADMIN_AUTH_MODE")
            enter(other, "eyes")
            assert other.get(URL).json()["mfaUntil"] is None
            assert approve(other_site, incident).status_code == 403
            enter(other)
            assert approve(other_site, incident).status_code == 428
    assert site.control.get(URL).json()["mfaUntil"]
    later = time.time() + 301
    site.patch.setattr(login, "time", lambda: later)
    assert approve(site, incident).status_code == 428
    assert site.control.get(URL).json()["mfaUntil"] is None
    assert live(site) == site.v2


@pytest.fixture
def static(site):
    """The sites are served from their own addresses, where V3 works once it has spread."""
    site.patch.setenv("GRIGO_PUBLISH_STACK", "test")
    site.patch.setattr(publish_assets, "stage", lambda *_: "staged")
    site.patch.setattr(publish_assets, "switch", lambda *_: None)
    site.patch.setattr(publish_assets, "withdraw", lambda *_: None)
    with db() as conn:
        domains.bind(conn, OTHER, ["other"])  # served the same way, to compare with
    publish(site, "V3", slug="shop")  # the first release at this address
    site.found, site.opened = [], []

    def browse(name, _):
        if name == A:
            site.opened.append(site.clock[0])
            return site.found
        return []

    site.patch.setattr(worker, "browse", browse)
    return site


@pytest.mark.parametrize("reason", ["PAGE_UNAVAILABLE", "WRONG_VERSION"])
@pytest.mark.parametrize("reopened", [False, True])
def test_new_version_that_is_still_spreading_opens_no_incident(static, reason, reopened):
    if reopened:
        static.clock[0] += 120  # the time to spread starts again
        for action in ("unpublish", "reopen"):
            path = f"/v1/sites/{A}/{action}"
            assert static.control.post(path, headers=headers(action)).status_code == 200
    start = static.clock[0]
    static.found = [reason]
    worker.run_once()
    for _ in range(149):
        static.clock[0] += 2
        worker.run_once()
    assert [at - start for at in static.opened] == pytest.approx([60, 120, 180, 240])
    assert (check(3)["status"], check(3)["failures"], feed(static)) == ("pending", 0, [])
    static.found = []
    static.clock[0] += 2
    worker.run_once()
    assert (check(3)["status"], feed(static)) == ("passed", [])


def test_page_still_unavailable_after_spreading_is_an_incident(static):
    static.found = []
    static.clock[0] += 60
    worker.run_once()
    assert check(3)["status"] == "passed"
    publish(static, "V4")
    static.found = ["PAGE_UNAVAILABLE"]
    for _ in range(4):
        static.clock[0] += 60
        worker.run_once()
        assert feed(static) == []
    static.clock[0] += 60
    incident = fail_twice(static)
    assert (incident["status"], incident["target"]["generation"]) == ("awaiting_approval", 3)
    assert kinds(incident) == ["check_failed", "awaiting_approval"]


@pytest.mark.parametrize("found", [BROKEN, ["CTA_BROKEN"], ["WRONG_VERSION", *BROKEN]])
def test_broken_content_is_counted_while_the_version_spreads(static, found):
    static.found = found
    static.clock[0] += 60
    assert fail_twice(static)["status"] == "awaiting_approval"


@pytest.mark.parametrize(("failures", "status"), [(1, "checking"), (2, "awaiting_approval")])
def test_uncounted_result_neither_opens_nor_withdraws_an_approval(static, failures, status):
    static.found = BROKEN
    for wait in (60, 15)[:failures]:
        static.clock[0] += wait
        worker.run_once()
    [incident] = feed(static)
    assert incident["status"] == status

    def slow(name, _):
        static.clock[0] += 200  # ends after the time to spread
        return ["PAGE_UNAVAILABLE"] if name == A else None

    static.patch.setattr(worker, "browse", slow)
    static.clock[0] += 60
    worker.run_once()
    assert feed(static) == [incident]
    assert check(3)["failures"] == failures


@pytest.mark.parametrize("works", [True, False])
def test_restored_version_gets_time_to_spread(static, works):
    static.found = BROKEN
    static.clock[0] += 60
    assert approve(static, fail_twice(static)).status_code == 200
    static.found = ["WRONG_VERSION"]
    for _ in range(4):
        static.clock[0] += 60
        worker.run_once()
        [incident] = feed(static)
        assert (incident["status"], kinds(incident)[-1]) == ("restoring", "restore_published")
    if works:
        static.found = []
    for wait in (60, 15):
        static.clock[0] += wait
        worker.run_once()
    [incident] = feed(static)
    expected = ("closed", "RECOVERED") if works else ("manual", "RESTORE_FAILED")
    assert (incident["status"], incident["reason"]) == expected
    assert kinds(incident).count("restore_failed") == (not works)


def test_check_stored_without_a_spreading_time_is_judged_at_once(static):
    with db() as conn:
        old = get(conn, A, incidents.CHECK, "3")
        del old["settlesAt"]
        put(conn, A, incidents.CHECK, "3", {**old, "dueAt": static.clock[0]})
    static.found = ["PAGE_UNAVAILABLE"]
    assert fail_twice(static)["status"] == "awaiting_approval"


def test_operator_can_restore_managed_pages_when_new_writes_are_disabled(site):
    site.patch.setenv("GRIGO_PAGE_LINKS", "1")
    page = {"pageId": "p_info", "kind": "article", "path": "about", "title": "About", "spec": site.v1["spec"]}
    publish(site, "V3", pages=[page], pagesVersion=0)
    worker.run_once()
    assert check(3)["status"] == "passed"
    publish(site, "V4", pages=[dict(page, path="changed")], pagesVersion=1)
    site.broken.add((A, live(site)["releaseId"]))
    site.patch.delenv("GRIGO_PAGE_LINKS")
    incident = fail_twice(site)
    assert incident["target"]["generation"] == 3
    assert approve(site, incident).status_code == 200
    assert live(site)["pages"] == [page]
    with db() as conn:
        assert get(conn, A, "page-drafts", "current")[0]["path"] == "changed"
        assert get(conn, A, "release-history", "5")["restoredFrom"] == 3
    worker.run_once()
    assert feed(site)[0]["reason"] == "RECOVERED"


def test_every_page_at_the_sites_own_address_is_checked_and_restored(site):
    site.patch.setenv("GRIGO_PUBLISH_STACK", "test")
    site.patch.setattr(publish_assets, "stage", lambda *_: "staged")
    site.patch.setattr(publish_assets, "switch", lambda *_: None)
    with db() as conn:
        domains.bind(conn, A, ["shop"])
        domains.bind(conn, OTHER, ["other"])  # served the same way, to compare with
    opened, broken = [], set()

    def browse(_, view):
        opened.append(view["url"])
        return BROKEN if (view["url"], view["releaseId"]) in broken else []

    site.patch.setattr(worker, "browse", browse)

    def about(text):
        spec = {**site.v1["spec"], "blocks": [{"id": "about", "type": "text", "text": text}]}
        return {"path": "about", "title": "소개", "spec": spec}

    publish(site, "V3", pages=[about("첫 소개")], pagesVersion=0)
    worker.run_once()
    assert opened == []
    site.clock[0] += 60
    worker.run_once()
    assert opened == ["https://shop.grigo.site/", "https://shop.grigo.site/about"]
    assert check(3)["status"] == "passed"
    publish(site, "V4", pages=[about("새 소개")], pagesVersion=1)
    broken.add(("https://shop.grigo.site/about", live(site)["releaseId"]))
    site.clock[0] += 60
    incident = fail_twice(site)
    assert (incident["status"], incident["target"]["generation"]) == ("awaiting_approval", 3)

    # Visitors may see either version while the address is being switched.
    with db() as conn:
        put(conn, A, "edge-switch", "current", {"nonce": "n"})
    opened.clear()
    site.clock[0] += 60
    worker.run_once()
    assert opened == []
    assert approve(site, incident, "busy").status_code == 409
    with db() as conn:
        put(conn, A, "edge-switch", "current", None)

    assert approve(site, incident).status_code == 200
    with db() as conn:
        assert domains.published_pages(conn, A) == [about("첫 소개")]
        drafts = get(conn, A, "page-drafts", "current")
    assert drafts == [about("새 소개")]
    site.clock[0] += 60
    worker.run_once()
    assert feed(site)[0]["reason"] == "RECOVERED"


@pytest.mark.parametrize(
    "stdout", ["", "SECRET", '{"ok":true,"reasons":["CTA_BROKEN"]}', '{"ok":false,"reasons":["X"]}']
)
def test_malformed_browser_output_is_a_checker_error(monkeypatch, caplog, stdout):
    calls = []

    def run(command, **kwargs):
        calls.append((command, json.loads(kwargs["input"]), kwargs["timeout"]))
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="SECRET")

    monkeypatch.setattr(worker.subprocess, "run", run)
    view = {"url": "http://127.0.0.1:3001/", "releaseId": "v1", "spec": releases.B["current"]}
    assert worker.browse(B, view) is None
    assert "CHECKER_ERROR" in caplog.text and "SECRET" not in caplog.text
    [(command, job, timeout)] = calls
    assert command[0] == "node" and timeout == 60
    assert [b["id"] for b in job["cta"]] == [
        b["id"] for b in releases.B["current"]["blocks"] if b["type"] == "button"
    ]
