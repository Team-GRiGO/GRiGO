from urllib.parse import parse_qs, urlsplit

import pytest
import runtime
from fastapi import Request
from fastapi.testclient import TestClient
from main import app

from packages import oauth
from packages.local import db, put
from packages.login import member_session
from packages.sitespec import A

NEW = "founder-" + "0" * 32
CALLBACK = "https://api.example.test/auth/google/callback"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    for name in ("GRIGO_SPLIT_DB_TEST", "GRIGO_CUSTOMERS", "GRIGO_FORWARDED_HOPS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def real(monkeypatch):
    """Real login where the provider always answers with the same person."""
    monkeypatch.setenv("GRIGO_AUTH_MODE", "oauth")
    monkeypatch.setenv("GRIGO_RUNTIME_ORIGIN", "https://api.example.test")
    monkeypatch.setenv("GRIGO_PUBLIC_ORIGIN", "https://class.example.test")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(oauth, "exchange", lambda *_: ("12", None, None))


@pytest.fixture
def browser():
    with TestClient(runtime.app, base_url="https://api.example.test", follow_redirects=False) as client:
        yield client


def live(site, on=True):
    with db() as c:
        put(c, site, "active", "current", {"siteId": site, "releaseId": "r1", "spec": A["spec"]})
        put(c, site, "customers", "open", on)


def switch(on=None, site="a", owner=None):
    headers = {"Authorization": f"Bearer dev-{owner or site}"}
    url = f"/v1/sites/founder-{site}/customers"
    with TestClient(app) as control:
        return control.get(url, headers=headers) if on is None else control.post(url, headers=headers, json={"open": on})


def start(browser, site):
    return browser.get("/auth/google/start", params={"site": site})


def login(browser, site):
    return browser.get(start(browser, site).headers["location"])


def me(browser, site):
    return browser.get("/auth/me", params={"site": site}).json()


def state_of(response):
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["redirect_uri"] == [CALLBACK]  # one address to register for every site
    return query["state"][0]


def test_login_belongs_to_one_site_and_returns_there(browser):
    for site in ("founder-a", NEW):
        live(site)
    assert login(browser, "founder-a").headers["location"].endswith("/?site=founder-a")
    assert me(browser, "founder-a")["siteId"] == "founder-a"
    assert me(browser, NEW) == me(browser, "founder-b") == {}
    # The session of one site is worth nothing under the cookie name of another.
    browser.cookies.set(f"grigo_student_{NEW}", browser.cookies["grigo_student_founder-a"])
    assert me(browser, NEW) == {}
    browser.cookies.delete(f"grigo_student_{NEW}")
    login(browser, NEW)
    browser.post("/auth/logout", params={"site": "founder-a"})
    assert me(browser, "founder-a") == {}
    assert me(browser, NEW)["siteId"] == NEW


def test_same_person_is_another_member_on_each_site(browser, real, monkeypatch):
    monkeypatch.setenv("GRIGO_CUSTOMERS", "1")
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    live("founder-a")
    # Two logins at once in one browser: each finishes on its own site.
    states = {site: state_of(start(browser, site)) for site in ("founder-a", "founder-b")}
    for site, state in states.items():
        done = browser.get(CALLBACK, params={"state": state, "code": "c"})
        assert done.headers["location"] == f"https://class.example.test/?site={site}"
    a, b = me(browser, "founder-a"), me(browser, "founder-b")
    assert a["memberId"] != b["memberId"]
    login_again = state_of(start(browser, "founder-a"))
    browser.get(CALLBACK, params={"state": login_again, "code": "c"})
    assert me(browser, "founder-a") == a


def test_state_cannot_be_moved_to_another_site(browser, real):
    state = state_of(start(browser, "founder-b"))
    moved = state.replace("founder-b", "founder-a")
    assert browser.get(CALLBACK, params={"state": moved, "code": "c"}).status_code == 400
    page = {"Accept": "text/html"}
    for bad, site in ((moved, "founder-a"), ("//evil.test.x", "founder-b"), ("old", "founder-b")):
        back = browser.get(CALLBACK, params={"state": bad, "code": "c"}, headers=page)
        assert back.headers["location"] == f"https://class.example.test/?site={site}&loginError=1"
    assert me(browser, "founder-a") == me(browser, "founder-b") == {}


def test_missing_and_closed_sites_take_no_login(browser):
    assert start(browser, NEW).status_code == 404
    assert start(browser, "x; Path=/").status_code == 422
    assert browser.post("/auth/logout", params={"site": "a b"}).status_code == 422
    live("founder-a", on=False)
    assert start(browser, "founder-a").status_code == 403
    page = browser.get("/auth/google/start", params={"site": "founder-a"}, headers={"Accept": "text/html"})
    assert page.headers["location"].endswith("/?site=founder-a&loginError=1")
    assert "login" not in browser.get("/sites/founder-a").json()
    assert switch().json() == {"open": False}
    assert switch(True).json() == switch().json() == {"open": True}
    for site in ("founder-a", "founder-b"):
        assert browser.get("/sites/" + site).json()["login"] is True
    login(browser, "founder-a")
    member = me(browser, "founder-a")
    assert member
    waiting = start(browser, "founder-a").headers["location"]
    switch(False)
    assert browser.get(waiting).status_code == 403
    assert me(browser, "founder-a") == {}
    switch(True)
    assert me(browser, "founder-a") == member
    waiting = start(browser, "founder-a").headers["location"]
    with db() as c:
        put(c, "founder-a", "publication", "reopenUntil", "2027-01-08T00:00:00+00:00")
    assert start(browser, "founder-a").status_code == 404
    assert browser.get(waiting).status_code == 404


def test_only_the_owner_switches():
    assert switch(True, owner="b").status_code == switch(owner="b").status_code == 403


def test_real_login_server_needs_the_setting_except_for_the_demo_site(browser, real, monkeypatch):
    live("founder-a")
    assert start(browser, "founder-a").status_code == 403
    assert switch(True).status_code == 503
    assert switch(False, site="b").status_code == 403
    assert switch(site="b").json() == {"open": True}
    assert start(browser, "founder-b").status_code == 307
    monkeypatch.setenv("GRIGO_CUSTOMERS", "1")
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    assert switch(True).status_code == 200
    assert start(browser, "founder-a").status_code == 307


def test_split_databases_cannot_switch(monkeypatch):
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert switch(True).status_code == 501


def test_other_modules_find_the_member_of_a_request(browser):
    live("founder-a")
    login(browser, "founder-a")
    cookie = f"grigo_student_founder-a={browser.cookies['grigo_student_founder-a']}"
    request = Request({"type": "http", "headers": [(b"cookie", cookie.encode())]})
    assert member_session(request, "founder-a").model_dump() == me(browser, "founder-a")
    assert member_session(request, "founder-b") is None
    assert member_session(Request({"type": "http", "headers": []}), "founder-a") is None
