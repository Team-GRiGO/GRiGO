import copy
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as public_app

from packages import forms, modules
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
    modules.RECENT.clear()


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
    for n in range(modules.PER_SENDER):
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
    codes = [send(f"k{n}", **{"X-Forwarded-For": f"2001:db8:1:2::{n}"}).status_code for n in range(modules.PER_SENDER + 1)]
    assert codes == [201] * modules.PER_SENDER + [429]
    assert send("other", **{"X-Forwarded-For": "2001:db8:1:3::1"}).status_code == 201
    # The same IPv4 visitor in both notations, and a neighbour.
    codes = [send(f"v{n}", **{"X-Forwarded-For": ("::ffff:" if n % 2 else "") + "1.1.1.1"}).status_code for n in range(modules.PER_SENDER + 1)]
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


def test_founder_marks_a_submission_done_and_back():
    live()
    sent = send().json()["submissionId"]
    path = f"submissions/{sent}"
    before = manage().json()["items"][0]
    assert manage(path, owner="b", json={"status": "done"}).status_code == 403
    assert manage(path, site="b", json={"status": "done"}).status_code == 404
    assert manage(path, json={"status": "cancelled"}).status_code == 422
    for status in ("done", "done", "received"):
        marked = manage(path, json={"status": status})
        assert manage("report").json()["journey"]["receivedCount"] == 1
        assert marked.json() == before | {"status": status} == manage().json()["items"][0]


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


def sections(*buttons):
    return {"schemaVersion": 2, "pageType": "landing", "siteName": "가게", "theme": "clean-blue", "blocks": [
        {"id": "el_001", "type": "HeroFull", "variant": "basic", "props": {
            "title": "open-apply", "menu": [{"label": "수업", "target": "ClassCards"}, {"label": "맨 위", "target": "none"}],
            "cards": [{"button": b} for b in buttons]}},
        {"id": "el_002", "type": "ClassCards", "variant": "basic", "props": {}},
        {"id": "el_003", "type": "SiteFooter", "variant": "basic", "props": {"links": ["terms"]}},
    ]}


@pytest.mark.parametrize("button,unknown", [
    ({"label": "신청", "action": "open-apply"}, False),
    ({"label": "신청", "target": "open-apply"}, False),
    ({"label": "", "action": ""}, False),
    ({"label": "결제", "target": "open-payment"}, True),
    ({"label": "결제", "action": "pay"}, True),
])
def test_publish_refuses_buttons_to_unknown_features(monkeypatch, button, unknown):
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    live()
    before = public.get("/sites/founder-a").json()
    page = sections(button)
    with db() as conn:
        put(conn, "founder-a", "job", "j", {
            "jobId": "j", "revision": 1, "status": "succeeded", "spec": page, "baseRelease": "r1"})
    sent = control.post("/v1/sites/founder-a/releases", json={"jobId": "j", "revision": 1, "spec": page},
                        headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "one"})
    if unknown:
        assert (sent.status_code, sent.json()["detail"]) == (422, "UNKNOWN_FEATURE")
        assert public.get("/sites/founder-a").json() == before
    else:  # no form here: that alone does not stop a page
        assert sent.status_code == 202
        assert public.get("/sites/founder-a").json()["spec"]["blocks"] == page["blocks"]


def test_extra_pages_are_checked_too():
    from packages.sitespec import has_unknown_feature

    page = lambda target: {"path": "more", "spec": sections({"label": "이동", "target": target})}
    assert has_unknown_feature([page("open-payment")]) and not has_unknown_feature([page("ClassCards")])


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

def rows(table):
    with forms.form_store() as c:
        return c.execute(f"SELECT * FROM {table}").fetchall()


def test_trial_checks_like_a_real_one_and_leaves_nothing():
    live()
    send()
    before = rows("submissions"), rows("module_notices"), dict(modules.RECENT)
    trial = {"form": JOIN, "answers": {"name": "가", "email": "a@example.com"}, "consent": True}
    for _ in range(modules.PER_SENDER + 1):  # trials use up no visitor's limit either
        assert manage("forms/trial", json=trial).json() == {"stored": False}
    wrong = manage("forms/trial", json=trial | {"answers": {"name": "가"}, "consent": False})
    assert wrong.status_code == 422 and set(wrong.json()["detail"]["fields"]) == {"email", "consent"}
    assert (rows("submissions"), rows("module_notices"), modules.RECENT) == before
    assert manage("forms/trial", owner="b", json=trial).status_code == 403


def test_notice_is_stored_with_the_submission_or_not_at_all(monkeypatch):
    live()
    send()
    send()
    assert [(r[1], r[2], r[4]) for r in rows("module_notices")] == [("forms", rows("submissions")[0][1], "waiting")]
    with forms.form_store() as c:
        c.execute("CREATE TRIGGER broken BEFORE INSERT ON module_notices BEGIN SELECT RAISE(ABORT, 'disk'); END")
    with pytest.raises(Exception, match="disk"):
        send("k2")
    assert len(rows("submissions")) == 1


def test_notice_is_sent_once_through_failures_restarts_and_two_workers():
    live()
    ids = [send(f"k{n}").json()["submissionId"] for n in range(3)]
    sent = []

    def flaky(module, site, submission):
        if submission == ids[0]:
            return False  # refused, surely not sent
        sent.append(submission)
        if submission == ids[1]:
            raise TimeoutError  # sent, but the answer was lost
        return True

    assert modules.deliver(flaky) == 1
    assert sent == ids[1:]

    def good(module, site, submission):
        sent.append(submission)
        return True

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: modules.deliver(good), range(4))) == 1
    assert sorted(sent) == sorted(ids)  # the unknown one is not sent again
    modules.settle("forms", "founder-a", ids[1], 1, True)
    assert {r[4] for r in rows("module_notices")} == {"sent"}
    modules.settle("forms", "founder-a", ids[0], 2, False)  # a late answer cannot bring back a sent one
    assert modules.deliver(good) == 0
    assert modules.deliver(lambda *_: None) == 0
    assert len(rows("submissions")) == 3


def test_late_answer_about_an_old_attempt_does_not_send_twice():
    live()
    one = send().json()["submissionId"]
    modules.deliver(lambda *_: False)
    again = []

    def slow(module, site, submission):
        again.append(submission)
        modules.settle(module, site, submission, 1, False)  # the first attempt's answer comes again
        assert modules.deliver(lambda *_: again.append("twice") or True) == 0
        return True

    assert modules.deliver(slow) == 1
    assert again == [one]


def test_founder_may_add_or_point_a_button_at_the_form():
    button = {"id": "apply", "type": "button", "text": "신청하기", "targetId": "open-apply"}
    blocks = A["spec"]["blocks"]
    page = A["spec"] | {"form": QUOTE}
    assert within_edits(A["spec"], page | {"blocks": [*blocks, button]})
    moved = [b | {"targetId": "open-apply"} if b["type"] == "button" else b for b in blocks]
    assert within_edits(A["spec"], page | {"blocks": moved})
    assert not within_edits(A["spec"], page | {"blocks": [*blocks, button | {"targetId": blocks[0]["id"]}]})
    assert not within_edits(A["spec"], page | {"blocks": [*blocks, {"id": "new", "type": "card", "text": "글"}]})
    assert not within_edits(A["spec"], page | {"blocks": [button | {"id": blocks[0]["id"]}, *blocks[1:]]})


def reply(data):
    text = json.dumps(data, ensure_ascii=False)
    return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}).encode()


@pytest.fixture
def model(monkeypatch):
    """The replies of a fake model, and what it was sent."""
    replies, seen = [], []

    def call(rules, parts, seconds, used):
        seen.append(parts)
        return reply(replies.pop(0))

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr("workers.ai.provider.openai", lambda tokens: call)
    return replies, seen


@pytest.mark.parametrize("form, text", [(QUOTE, "도배 견적을 받고 싶어요"), (JOIN, "모임 참가 신청을 받게 해줘")])
def test_ai_proposes_a_form_and_changes_nothing(model, form, text):
    replies, seen = model
    live(form=None)
    replies.append({"form": form, "reason": None})
    result = manage("forms/proposal", json={"request": text, "spec": A["spec"]})
    assert result.json() == {"form": form}
    sent = json.loads(seen[0][0])
    assert sent["request"] == text and A["spec"]["blocks"][0]["text"] in sent["page"]
    assert manage("draft").status_code == 404
    assert "form" not in public.get("/sites/founder-a").json()["spec"]


def test_ai_form_is_checked_and_asked_again_once(model):
    replies, seen = model
    secret = QUOTE | {"fields": [*QUOTE["fields"], {"id": "x", "type": "text", "label": "주민등록번호", "required": True}]}
    made_up = QUOTE | {"doneMessage": "24시간 안에 연락드려요."}
    body = {"request": "견적을 받고 싶어요", "spec": A["spec"]}
    replies.extend([{"form": secret, "reason": None}, {"form": made_up, "reason": None}])
    assert manage("forms/proposal", json=body).status_code == 502
    replies.extend([{"form": made_up, "reason": None}, {"form": None, "reason": "결제는 받을 수 없어요."}])
    assert manage("forms/proposal", json=body).json() == {"reason": "결제는 받을 수 없어요."}
    assert "24" in seen[-1][-1]
    replies.append({"form": made_up, "reason": None})
    assert manage("forms/proposal", json=body | {"request": "24시간 안에 답한다고 써줘"}).status_code == 200


def test_proposals_have_their_own_daily_limit(monkeypatch):
    monkeypatch.setenv("GRIGO_DAILY_JOB_LIMIT", "1")
    body = {"request": "문의를 받고 싶어요", "spec": A["spec"]}
    assert manage("forms/proposal", json=body).json()["form"]["fields"]
    assert manage("forms/proposal", json=body).status_code == 429
    assert manage("forms/proposal", owner="b", json=body).status_code == 403


def test_asking_for_a_form_in_an_edit_opens_the_form_step(model, monkeypatch):
    from workers.ai.edit import edit

    replies, _ = model
    replies.append({"changes": [], "reason": None, "form": True})
    done = edit(A["spec"], "문의 받게 해줘")
    assert done["form"] is True and done["spec"]["blocks"] == A["spec"]["blocks"]
    replies.append({"changes": [{"op": "text", "id": A["spec"]["blocks"][0]["id"], "text": "새 제목"}], "reason": None})
    assert "form" not in edit(A["spec"], "제목 바꿔줘")


def test_forms_switch_and_publish_sync_static_host_snapshot(monkeypatch):
    from packages import domains, publish_assets

    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    staged_calls = []
    switched_calls = []

    def fake_stage(site_id, release_id, spec, pages, slugs, *, form_version=None, forms_api=None):
        staged_calls.append((site_id, release_id, slugs, form_version))
        return ("etag", [{"Key": s, "Value": "{}"} for s in slugs], {})

    def fake_switch(site_id, slugs, payload):
        switched_calls.append((site_id, slugs, payload is not None))

    monkeypatch.setattr(publish_assets, "stage", fake_stage)
    monkeypatch.setattr(publish_assets, "switch", fake_switch)

    live(QUOTE, on=False)
    with db() as conn:
        domains.bind(conn, "founder-a", ["my-shop"])

    # Turning forms ON stages and switches the static host with formVersion.
    assert manage("forms", json={"open": True}).status_code == 200
    assert staged_calls[-1] == ("founder-a", "r1", ["my-shop"], forms.form_version(QUOTE))
    assert switched_calls[-1] == ("founder-a", ["my-shop"], True)
    assert manage("forms").json() == {"open": True}

    # Turning forms OFF stages with form_version=None and switches the static host.
    assert manage("forms", json={"open": False}).status_code == 200
    assert staged_calls[-1] == ("founder-a", "r1", ["my-shop"], None)
    assert switched_calls[-1] == ("founder-a", ["my-shop"], True)
    assert manage("forms").json() == {"open": False}

    # A staging failure on open returns 503 and leaves the DB switch unchanged.
    def fail_stage(*args, **kwargs):
        raise publish_assets.PublishError("edge down")

    monkeypatch.setattr(publish_assets, "stage", fail_stage)
    assert manage("forms", json={"open": True}).status_code == 503
    assert manage("forms").json() == {"open": False}

    # Closing succeeds in DB immediately even when CDN staging fails, blocking new submissions.
    monkeypatch.setattr(publish_assets, "stage", fake_stage)
    assert manage("forms", json={"open": True}).status_code == 200
    monkeypatch.setattr(publish_assets, "stage", fail_stage)
    assert manage("forms", json={"open": False}).status_code == 200
    assert manage("forms").json() == {"open": False}
    assert send("k-after-close").status_code == 403

    # Opening while a publish is pending is rejected with 409.
    monkeypatch.setattr(publish_assets, "stage", fake_stage)
    with db() as conn:
        put(conn, "founder-a", "release", "req-pending", {"status": "pending"})
        put(conn, "founder-a", "release-pending", "current", "req-pending")
        put(conn, "founder-a", "release-input", "req-pending", {"deadline": 1e18})
    assert manage("forms", json={"open": True}).status_code == 409
    with db() as conn:
        put(conn, "founder-a", "release-pending", "current", None)

    # Opening during reopen (reopenUntil set + edge-switch active) is also rejected with 409.
    with db() as conn:
        put(conn, "founder-a", "publication", "reopenUntil", 1e18)
        put(conn, "founder-a", "edge-switch", "current", {"nonce": "n1", "operation": "reopen", "slugs": ["my-shop"]})
    assert manage("forms", json={"open": True}).status_code == 409
    with db() as conn:
        put(conn, "founder-a", "publication", "reopenUntil", None)
        put(conn, "founder-a", "edge-switch", "current", None)

    # Closing when edge_switch hits EDGE_RECOVERY_REQUIRED still closes DB first and returns 503.
    assert manage("forms", json={"open": True}).status_code == 200

    def fail_switch_with_journal(site_id, slugs, payload):
        from packages.local import get

        with db() as conn:
            marker = get(conn, site_id, "edge-switch", "current")
            marker["originals"] = {"my-shop": "{}"}
            put(conn, site_id, "edge-switch", "current", marker)
        raise publish_assets.PublishError("timeout")

    monkeypatch.setattr(publish_assets, "switch", fail_switch_with_journal)
    recovery = manage("forms", json={"open": False})
    assert recovery.status_code == 503
    assert recovery.json()["detail"] == "EDGE_RECOVERY_REQUIRED"
    assert manage("forms").json() == {"open": False}
    assert send("k-after-recovery").status_code == 403
    with db() as conn:
        put(conn, "founder-a", "edge-switch", "current", None)
    monkeypatch.setattr(publish_assets, "switch", fake_switch)

    # Publishing a new form (second industry: JOIN) while open passes its formVersion.
    assert manage("forms", json={"open": True}).status_code == 200
    headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "make-static"}
    assert control.post("/v1/sites/founder-a/generations", headers=headers, json={"prompt": A["prompt"]}).status_code == 202
    draft = manage("draft").json()
    pub_headers = {"Authorization": "Bearer dev-a", "Idempotency-Key": "pub-static"}
    assert control.post(
        "/v1/sites/founder-a/releases",
        headers=pub_headers,
        json={"jobId": draft["jobId"], "revision": draft["revision"], "spec": draft["spec"] | {"form": JOIN}},
    ).status_code == 202
    assert staged_calls[-1][2] == ["my-shop"]
    assert staged_calls[-1][3] == forms.form_version(JOIN)


@pytest.mark.parametrize("data_dir", ["plain", "project #1", "reports%23 2"])
def test_runtime_static_host_submissions_cors(tmp_path, monkeypatch, data_dir):
    from packages import domains

    # SQLite parses the file name as a URI for the read-only origin check.
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / data_dir))
    live(QUOTE, on=True)
    with db() as conn:
        domains.bind(conn, "founder-a", ["my-shop"])

    origin = "https://my-shop.grigo.site"
    pre = public.options(
        "/sites/founder-a/submissions",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, idempotency-key",
        },
    )
    assert pre.status_code == 204
    assert pre.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in pre.headers

    posted = send("cors-k1", Origin=origin)
    assert posted.status_code == 201
    assert posted.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in posted.headers

    unregistered = public.options(
        "/sites/founder-a/submissions",
        headers={"Origin": "https://other-shop.grigo.site", "Access-Control-Request-Method": "POST"},
    )
    assert unregistered.headers.get("access-control-allow-origin") != "https://other-shop.grigo.site"
