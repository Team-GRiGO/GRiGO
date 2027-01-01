import copy
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as public_app

from packages import forms
from packages.local import db, put
from packages.sitespec import PAGE, A, within_edits

control, public = TestClient(app), TestClient(public_app)
# Two kinds of business on purpose: nothing here may depend on one of them.
QUOTE = {
    "title": "견적 요청", "purpose": "견적 안내", "submitLabel": "요청하기", "doneMessage": "곧 연락드려요.",
    "fields": [
        {"id": "phone", "type": "phone", "label": "연락처", "required": True},
        {"id": "kind", "type": "choice", "label": "공사 종류", "required": False, "options": ["도배", "타일"]},
        {"id": "memo", "type": "long", "label": "요청 내용", "required": False},
    ],
}
JOIN = {
    "title": "모임 참가", "purpose": "참가 확인", "submitLabel": "참가하기", "doneMessage": "메일을 확인해 주세요.",
    "fields": [
        {"id": "name", "type": "text", "label": "이름", "required": True},
        {"id": "email", "type": "email", "label": "이메일", "required": True},
    ],
}
GOOD = {"phone": "010-0000-0000", "kind": "타일", "memo": "욕실\n두 곳"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    for name in ("GRIGO_SPLIT_DB_TEST", "GRIGO_FORMS", "GRIGO_FORWARDED_HOPS"):
        monkeypatch.delenv(name, raising=False)
    forms.RECENT.clear()


def live(form=QUOTE, release="r1", site="founder-a", on=True):
    spec = copy.deepcopy(A["spec"]) | ({"form": form} if form else {})
    with db() as c:
        put(c, site, "active", "current", {"siteId": site, "releaseId": release, "spec": spec})
        put(c, site, "forms", "open", on)


def send(key="k1", answers=GOOD, form=QUOTE, site="founder-a", consent=True, **headers):
    body = {"formVersion": forms.form_version(form), "answers": answers, "consent": consent}
    return public.post(f"/sites/{site}/submissions", json=body, headers={"Idempotency-Key": key, **headers})


def manage(path="submissions", site="a", owner=None, **kwargs):
    headers = {"Authorization": f"Bearer dev-{owner or site}"}
    method = control.post if "json" in kwargs else control.get
    return method(f"/v1/sites/founder-{site}/{path}", headers=headers, **kwargs)


def test_same_request_is_stored_once_even_at_the_same_time():
    live()
    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(lambda _: send(), range(10)))
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["submissionId"] for r in results}) == 1
    assert len(manage().json()["items"]) == 1
    assert send(answers=GOOD | {"memo": "다른 내용"}).status_code == 409


def test_closing_rejects_open_tabs_and_keeps_what_was_stored():
    live(on=False)
    assert "formVersion" not in public.get("/sites/founder-a").json()
    assert send().status_code == 403
    assert manage("forms", json={"open": True}).json() == {"open": True}
    assert public.get("/sites/founder-a").json()["formVersion"] == forms.form_version(QUOTE)
    first = send()
    assert first.status_code == 201
    manage("forms", json={"open": False})
    assert send("k2").status_code == 403
    assert send().json() == first.json()
    assert len(manage().json()["items"]) == 1


def test_old_answers_keep_their_labels_after_the_form_or_page_changes():
    live()
    send()
    live(release="r2")  # a new page with the same form
    assert send("k2").status_code == 201
    live(form=JOIN, release="r3")
    assert send("k3").status_code == 409
    assert send("k4", {"name": "가", "email": "a@example.com"}, JOIN).status_code == 201
    live(form=None, release="r4")
    assert send("k5").status_code == 404
    items = manage().json()["items"]
    assert [i["releaseId"] for i in items] == ["r3", "r2", "r1"]
    assert items[-1]["answers"][1] == {"id": "kind", "label": "공사 종류", "type": "choice", "value": "타일"}


def test_only_the_owner_reads_or_switches_a_site():
    live()
    send()
    for path, extra in (("submissions", {}), ("forms", {}), ("forms", {"json": {"open": False}})):
        assert manage(path, owner="b", **extra).status_code == 403
        assert control.get(f"/v1/sites/founder-a/{path}").status_code == 401
    assert manage(site="b").json() == {"items": [], "next": None}
    other = manage().json()["items"][0]["submissionId"]
    assert manage(f"submissions?before={other}", site="b").status_code == 404


@pytest.mark.parametrize("answers, wrong", [
    ({}, {"phone"}),
    ({"phone": "   "}, {"phone"}),
    ({"phone": "12-34"}, {"phone"}),
    ({"phone": "전화 주세요"}, {"phone"}),
    (GOOD | {"kind": "미장"}, {"kind"}),
    (GOOD | {"memo": "가" * 2001}, {"memo"}),
    (GOOD | {"memo": "\x00"}, {"memo"}),
    (GOOD | {"other": "값"}, {"other"}),
])
def test_wrong_answers_are_named_and_not_stored(answers, wrong):
    live()
    result = send(answers=answers)
    assert result.status_code == 422 and set(result.json()["detail"]["fields"]) == wrong
    assert manage().json()["items"] == []


def test_consent_and_email_are_required():
    live(form=JOIN)
    result = send(answers={"name": "가", "email": "a@b"}, form=JOIN, consent=False)
    assert set(result.json()["detail"]["fields"]) == {"email", "consent"}


def test_limits_per_visitor_and_per_day(monkeypatch):
    live()
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "2")
    one = {"X-Forwarded-For": "9.9.9.9, 1.1.1.1, 10.0.0.1"}
    for n in range(forms.PER_SENDER):
        # The visitor can write anything on the left, so it must not count as someone else.
        assert send(f"a{n}", **{"X-Forwarded-For": f"{n}.9.9.9, 1.1.1.1, 10.0.0.1"}).status_code == 201
    assert send("a9", **one).status_code == 429
    assert send("a0", **one).status_code == 201  # a retry
    two = {"X-Forwarded-For": "2.2.2.2, 10.0.0.1"}
    assert send("b0", **two).status_code == 201
    monkeypatch.setattr(forms, "DAILY_SUBMISSIONS", 6)
    assert send("c0", **{"X-Forwarded-For": "3.3.3.3, 10.0.0.1"}).status_code == 429


def test_changing_ipv6_addresses_in_one_network_is_one_visitor(monkeypatch):
    live()
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "1")
    codes = [send(f"k{n}", **{"X-Forwarded-For": f"2001:db8:1:2::{n}"}).status_code for n in range(forms.PER_SENDER + 1)]
    assert codes == [201] * forms.PER_SENDER + [429]
    assert send("other", **{"X-Forwarded-For": "2001:db8:1:3::1"}).status_code == 201
    # The same IPv4 visitor in both notations, and a neighbour.
    codes = [send(f"v{n}", **{"X-Forwarded-For": ("::ffff:" if n % 2 else "") + "1.1.1.1"}).status_code for n in range(forms.PER_SENDER + 1)]
    assert codes[-2:] == [201, 429]
    assert send("next", **{"X-Forwarded-For": "1.1.1.2"}).status_code == 201


def test_list_pages_do_not_skip_or_repeat(monkeypatch):
    live()
    monkeypatch.setattr(forms, "PAGE_SIZE", 2)
    ids = [send(f"k{n}").json()["submissionId"] for n in range(5)]
    found, before = [], ""
    while True:
        page = manage("submissions" + (f"?before={before}" if before else "")).json()
        found += [i["submissionId"] for i in page["items"]]
        if not (before := page["next"]):
            break
    assert found == ids[::-1]


def test_real_login_server_needs_both_settings(monkeypatch):
    live()
    monkeypatch.setenv("GRIGO_AUTH_MODE", "oauth")
    assert send().status_code == 403
    assert manage("forms", json={"open": True}).status_code == 503
    assert manage("forms", json={"open": False}).status_code == 200
    monkeypatch.setenv("GRIGO_FORMS", "1")
    for hops in ("", "0", "-1", "abc", "1.5"):
        monkeypatch.setenv("GRIGO_FORWARDED_HOPS", hops)
        assert not forms.enabled()
        assert send().status_code == 403
    monkeypatch.setenv("GRIGO_FORWARDED_HOPS", "2")
    assert forms.enabled()


def test_split_databases_take_no_submissions(monkeypatch):
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "1")
    assert send().status_code == 501
    assert manage().status_code == 501
    assert manage("forms", json={"open": True}).status_code == 501


def bad(**change):
    return QUOTE | change


@pytest.mark.parametrize("form", [
    bad(fields=[]),
    bad(fields=QUOTE["fields"][1:]),  # no way to reply
    bad(fields=[QUOTE["fields"][0]] * 2),
    bad(fields=[QUOTE["fields"][0] | {"id": "consent"}]),
    bad(fields=[QUOTE["fields"][0], {"id": "x", "type": "text", "label": "주민 등록 번호", "required": False}]),
    bad(fields=[QUOTE["fields"][0], {"id": "x", "type": "choice", "label": "종류", "required": False}]),
    bad(fields=[QUOTE["fields"][0], {"id": "x", "type": "file", "label": "파일", "required": False}]),
    bad(title="<b>신청</b>"),
    bad(script="alert(1)"),
])
def test_forms_outside_the_format_are_refused(form):
    PAGE.validate_python(A["spec"] | {"form": QUOTE})
    with pytest.raises(ValidationError):
        PAGE.validate_python(A["spec"] | {"form": form})


def test_apply_button_needs_a_form():
    button = {"id": "go", "type": "button", "text": "신청하기", "targetId": "open-apply"}
    page = A["spec"] | {"blocks": [*A["spec"]["blocks"], button]}
    PAGE.validate_python(page | {"form": JOIN})
    with pytest.raises(ValidationError):
        PAGE.validate_python(page)


def test_founder_edits_and_words_keep_the_form():
    from workers.ai.edit import edit

    page = A["spec"] | {"form": QUOTE}
    assert within_edits(A["spec"], page) and within_edits(page, A["spec"])
    assert edit(page, "새 제목")["spec"]["form"] == PAGE.validate_python(page).model_dump(exclude_none=True)["form"]
    sections = {"schemaVersion": 2, "pageType": "landing", "siteName": "가게", "theme": "clean-blue", "blocks": [
        {"id": name, "type": kind, "variant": "basic", "props": {}}
        for name, kind in (("top", "HeroFull"), ("mid", "StepCards"), ("end", "SiteFooter"))
    ]}
    assert within_edits(sections, sections | {"form": JOIN})
    assert not within_edits(sections, sections | {"form": JOIN, "theme": "bold-mono"})


def test_real_publish_and_restore_bring_the_form_back(monkeypatch):
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")

    def post(path, body, key):
        headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": key}
        result = control.post(f"/v1/sites/founder-a/{path}", headers=headers, json=body)
        assert result.status_code == 202, result.text

    def publish(form, key):
        draft = manage("draft").json()
        post("releases", {"jobId": draft["jobId"], "revision": draft["revision"], "spec": draft["spec"] | {"form": form}}, key)

    post("generations", {"prompt": A["prompt"]}, "make")
    publish(QUOTE, "p1")
    manage("forms", json={"open": True})
    assert send("k1").status_code == 201
    publish(JOIN, "p2")
    assert send("k2").status_code == 409
    assert send("k3", {"name": "가", "email": "a@example.com"}, JOIN).status_code == 201
    first = manage("releases").json()[-1]
    post("releases", {"expectedGeneration": 2, "targetGeneration": 1, "targetHash": first["specHash"]}, "back")
    assert public.get("/sites/founder-a").json()["formVersion"] == forms.form_version(QUOTE)
    assert send("k4").status_code == 201
    assert [i["answers"][0]["label"] for i in manage().json()["items"]] == ["연락처", "이름", "연락처"]


def test_receipts_are_scoped_to_site_release_and_korean_day():
    from packages.visits import KST
    from datetime import datetime, timedelta

    live()
    assert manage("report").json()["journey"]["receivedCount"] == 0
    assert send().status_code == send().status_code == 201
    assert send(key="bad", consent=False).status_code == 422
    assert send(key="other").status_code == 201
    midnight = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    with db() as c:
        c.execute("UPDATE submissions SET created=? WHERE request_key=?",
                  (forms.stamp(midnight - timedelta(microseconds=1)), "other"))
    daily = manage("report")
    assert daily.json()["journey"]["receivedCount"] == 1
    assert GOOD["phone"] not in daily.text and "answers" not in daily.text
    assert manage("journey?base=r1&days=1&yesterday=true").json()["receivedCount"] == 1
    assert manage("journey?base=r1&days=30").json()["receivedCount"] == 2
    assert manage("journey?base=r1&days=7", owner="b").status_code == 403
    live(release="r2")
    assert manage("report").json()["journey"]["receivedCount"] == 0
    live(form=None)
    assert "receivedCount" not in manage("report").text
    assert manage("journey?base=r1&days=7").json() is None
