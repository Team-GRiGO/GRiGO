"""A set is part of the page's identity, not an editable heading or a new theme."""

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as runtime

from packages.local import db, put
from packages.sitespec import B, PAGE, ROOT, spec_hash, within_edits
from workers.ai import analyze

SITE = "/v1/sites/founder-a/"
AUTH = {"Authorization": "Bearer dev-a"}


def example(name="Studio", count=12):
    return {
        "schemaVersion": 2, "pageType": "landing", "siteName": name, "theme": "clean-blue",
        "set": "photo", "brandColor": "#AACCEE",
        "blocks": [
            {"id": f"b{i}", "type": "ClassCards", "variant": "basic",
             "props": {"title": f"Heading {i}", "items": [{"question": "When?", "answer": "Today"}],
                       "period": "First month", "target": "contact", "image": "asset_private"}}
            for i in range(count)
        ],
    }


@pytest.mark.parametrize(("style", "count", "ok"), [
    (None, 9, True), (None, 10, False), ("photo", 12, True),
    ("photo", 13, False), ("unknown", 3, False), ("", 1, False),
])
def test_limits_and_legacy_request_digest(style, count, ok):
    spec = dict(example(count=count), set=style)
    if ok:
        result = PAGE.validate_python(spec)
        if style is None:
            del spec["set"]
            assert "set" not in result.model_dump()
        assert result.model_dump(exclude_none=True) == spec
    else:
        with pytest.raises(ValidationError):
            PAGE.validate_python(spec)
        if style is None:
            del spec["set"]
            with pytest.raises(ValidationError):
                PAGE.validate_python(spec)


def test_contracts_explain_the_conditional_limit():
    for api in ("control", "runtime"):
        schema = json.loads((ROOT / f"packages/contracts/{api}.json").read_bytes())["components"]["schemas"]["Sections"]
        assert schema["additionalProperties"] is False
        assert "set" not in schema["required"] and schema["if"]["required"] == ["set"]
        assert schema["if"]["properties"]["set"] == {"const": "photo"}
        assert schema["properties"]["blocks"]["maxItems"] == 12
        assert schema["else"]["properties"]["blocks"]["maxItems"] == 9


@pytest.mark.parametrize("field", ["question", "answer", "period", "monthly", "monthlyLabel", "until"])
def test_photo_words_are_editable_but_navigation_and_set_are_fixed(field):
    before = example(count=5)
    before["blocks"][0]["props"][field] = "Before"
    edited = deepcopy(before)
    edited["blocks"][0]["props"][field] = "After"
    assert within_edits(before, edited)
    assert not within_edits(before, {k: v for k, v in edited.items() if k != "set"})
    for changed in ("target", "image"):
        bad = deepcopy(edited)
        bad["blocks"][0]["props"][changed] = "external"
        assert not within_edits(before, bad)
    edited["blocks"][0]["props"][field] = "<button>"
    assert not within_edits(before, edited)


@pytest.mark.skipif(not (ROOT / "workers/ai/sections/components/catalog.json").is_file(), reason="private components missing")
def test_ai_page_conversion_keeps_set_without_opening_model_style_changes():
    from workers.ai.sections.generate import LOOK, to_page, to_spec

    assert "set" not in LOOK
    spec = example()
    assert to_spec(to_page(spec)) == spec


def test_photo_edit_scope_is_limited_to_text_fields_on_existing_slots():
    original = example(count=4)
    revised = deepcopy(original)
    item = revised["blocks"][2]["props"]["items"][0]
    item.update(question="When do you open?", answer="Tomorrow")
    assert within_edits(original, revised)
    # The same extra props on a legacy page do not expand its edit surface.
    assert not within_edits(
        {k: v for k, v in original.items() if k != "set"},
        {k: v for k, v in revised.items() if k != "set"},
    )
    for field, value in (("answer", ""), ("answer", "a" * 401), ("action", "open-other"),
                         ("target", "external"), ("image", "asset_unknown"), ("url", "/external")):
        invalid = deepcopy(revised)
        invalid["blocks"][2]["props"]["items"][0][field] = value
        assert not within_edits(original, invalid)
    assert not within_edits(original, dict(revised, theme="bold-mono"))


@pytest.fixture
def photo_editor(monkeypatch):
    if not (ROOT / "workers/ai/sections/components/catalog.json").is_file():
        pytest.skip("private components missing")
    import re

    from workers.ai import provider
    from workers.ai.sections import parts
    from workers.ai.sections.edit import edit
    from workers.ai.sections.generate import texts

    def read(name):
        path = parts.COMPONENTS / "examples" / f"site-{name}.json"
        return json.loads(path.read_text("utf8"))["sections"]

    # Use distinct approved components, with the logo strip directly after the hero.
    blocks = read("weekend-data")
    # Avoid the three legacy-only sections from #228, even on an add after remove.
    center = read("center-hero")
    blocks[3:3] = [read("screen-hero")[2], center[1], center[3]]
    parts.fill({"sections": blocks})  # Drop links to destinations outside this fixture.
    assert {"ToolCards", "ServiceTiles", "OverviewBand"}.isdisjoint(block["type"] for block in blocks)
    for index, block in enumerate(blocks, 1):
        block["id"] = f"el_{index:03}"
    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "Studio", "theme": "clean-blue",
            "set": "photo", "blocks": blocks}
    facts = " ".join(texts(page))
    images = dict.fromkeys(re.findall(r"asset_[\w-]+", facts), "Image")
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: images)
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(provider, "openai", lambda _: None)

    def submit(source, *answers):
        calls = []

        def respond(_call, rules, messages, *args, **kwargs):
            content = [{"text": json.dumps(answers[len(calls)])}]
            calls.append((rules, messages))
            return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": content}}}).encode()

        monkeypatch.setattr(provider, "model_call", respond)
        request = "섹션 하나를 추가해줘" if answers[0]["changes"][0]["op"] == "add" else "요청한 부분을 수정해줘"
        result = edit(source, request, prompt=facts)
        assert len(calls) == len(answers)
        assert PAGE.validate_python(result["spec"]).model_dump(exclude_none=True) == result["spec"]
        return result, calls

    return page, submit, facts, images


def test_photo_catalog_copy_and_new_generation_guard(photo_editor):
    from workers.ai.sections import parts
    from workers.ai.sections.generate import finish, page_errors, to_page

    page, _, facts, images = photo_editor
    original = deepcopy(parts.catalog())
    assert page_errors(to_page(page), facts, images) == []
    ordinary = {k: v for k, v in page.items() if k != "set"}
    assert page_errors(to_page(ordinary), facts, images)
    assert parts.catalog() == original
    with pytest.raises(ValueError, match="set"):
        finish({"set": "photo"}, "", {}, [], "")


def test_photo_twelve_remove_add_replace(photo_editor):
    page, submit, _, _ = photo_editor
    old = deepcopy(page)
    removed = page["blocks"][5]
    result, _ = submit(page, {"changes": [{"op": "remove", "id": removed["id"]}]})
    reduced = result["spec"]
    assert reduced["set"] == "photo" and len(reduced["blocks"]) == 11
    assert removed["id"] not in {block["id"] for block in reduced["blocks"]}

    extra = {k: v for k, v in removed.items() if k != "id"}
    result, _ = submit(reduced, {"changes": [{"op": "add", "after": reduced["blocks"][4]["id"], "section": extra}]})
    restored = result["spec"]
    assert len(restored["blocks"]) == 12 and restored["set"] == "photo"
    assert restored["blocks"][5]["type"] == removed["type"]

    section = deepcopy(restored["blocks"][-2])
    ident = section.pop("id")
    section["props"]["title"] = "새 소식"
    result, _ = submit(restored, {"changes": [{"op": "replace", "id": ident, "section": section}]})
    assert result["spec"]["set"] == "photo" and len(result["spec"]["blocks"]) == 12
    assert result["spec"]["blocks"][-2] == dict(section, id=ident)
    assert page == old


@pytest.mark.parametrize("count", [9, 10, 11])
def test_photo_only_can_add_beyond_nine(photo_editor, count):
    page, submit, _, _ = photo_editor
    index = count - 6
    extra = {k: v for k, v in page["blocks"][index].items() if k != "id"}
    del page["blocks"][index:6]
    after = page["blocks"][index - 1]["id"]
    result, _ = submit(page, {"changes": [{"op": "add", "after": after, "section": extra}]})
    assert result["spec"]["set"] == "photo" and len(result["spec"]["blocks"]) == count + 1
    assert result["spec"]["blocks"][index]["type"] == extra["type"]


@pytest.mark.parametrize("limit", [9, 12])
def test_ai_limit_retries_before_returning_a_spec(photo_editor, limit):
    page, submit, _, _ = photo_editor
    if limit == 9:
        page.pop("set")
        del page["blocks"][3:6]
    section = {k: v for k, v in page["blocks"][-2].items() if k != "id"}
    change = {"op": "add", "after": page["blocks"][3]["id"], "section": section}
    result, calls = submit(page, {"changes": [change]}, {"changes": [], "reason": "자리가 없어요."})
    assert result["reason"] == "자리가 없어요."
    assert result["spec"].get("set") == page.get("set") and len(result["spec"]["blocks"]) == limit
    assert f"포함해 {limit}개까지" in calls[0][0]
    assert f"포함해 최대 {limit}개" in calls[0][0]
    assert f"섹션은 최대 {limit}개" in calls[1][1][-1]


def test_candidate_only_changes_the_title(monkeypatch):
    from jobs import Proposal

    original = example()
    snapshot = deepcopy(original)
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    candidate = analyze.analyze(B, original)["spec"]
    assert original == snapshot
    assert candidate["set"] == "photo" and within_edits(original, candidate)
    assert candidate["blocks"][0]["props"]["title"] != original["blocks"][0]["props"]["title"]
    result = Proposal.model_validate(dict(
        prepared=False, candidateHash=spec_hash(candidate), proposalId="proposal",
        baseRelease="base", current=original, candidate=candidate,
    )).model_dump(exclude_none=True)
    assert result["current"] == original and result["candidate"] == candidate


def test_proposer_cannot_see_media_or_modify_routes(monkeypatch):
    original = example()
    monkeypatch.setenv("GRIGO_AI_MODE", next(iter(analyze.LIVE)))

    def ask(rules, message, check, *args, **kwargs):
        assert not any(private in message for private in ("asset_private", "contact", "Today"))
        reply = dict(evidence="f1", title="Change title", about="Try a shorter heading")
        def response(change):
            text = json.dumps(dict(reply, changes=[change]))
            return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": [{"text": text}]}}}).encode()

        for change in (dict(op="text", id="not-there", text="Try"), dict(op="move", id="b1", after=None)):
            with pytest.raises(ValueError):
                check(response(change))
        return check(response(dict(op="text", id="b0", text="Start 0")))

    monkeypatch.setattr(analyze, "ask", ask)
    candidate = analyze.analyze(B, original)["spec"]
    assert candidate["set"] == "photo"
    assert candidate["blocks"][0]["props"]["title"] == "Start 0"


@pytest.mark.parametrize("name", ["공방", "스튜디오"])
def test_photo_set_draft_publish_and_restore(name, tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    pages = [example(name), example(name, count=9)]
    pages[1].pop("set")
    with TestClient(app) as control, TestClient(runtime) as public:
        base = None
        for i, spec in enumerate(pages):
            job = f"job{i}"
            with db() as conn:
                put(conn, "founder-a", "job", job,
                    dict(jobId=job, revision=1, spec=spec, status="succeeded", baseRelease=base))
            prior = control.get(SITE + "draft", headers=AUTH)
            version = prior.json()["version"] if prior.status_code == 200 else 0
            if i == 0:
                spec["blocks"][5]["props"]["items"][0]["answer"] = "Tomorrow"
            body = dict(jobId=job, revision=1, spec=spec)
            saved = control.post(SITE + "draft", json=dict(body, version=version), headers=AUTH)
            assert saved.status_code == 200, saved.text
            assert control.get(SITE + "draft", headers=AUTH).json()["spec"] == spec
            response = control.post(SITE + "releases", json=body, headers={**AUTH, "Idempotency-Key": job})
            assert response.status_code == 202, response.text
            live = public.get("/sites/founder-a").json()
            assert live["spec"] == spec
            base = live["releaseId"]
        target = dict(expectedGeneration=2, targetGeneration=1, targetHash=spec_hash(pages[0]))
        response = control.post(SITE + "releases", json=target, headers={**AUTH, "Idempotency-Key": "restore"})
        assert response.status_code == 202, response.text
        restored = public.get("/sites/founder-a").json()
        assert restored["spec"] == pages[0] and restored["releaseId"] != base
