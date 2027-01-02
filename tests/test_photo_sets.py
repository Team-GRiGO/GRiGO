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


def catalog_example(name):
    from workers.ai.sections import parts
    from workers.ai.sections.generate import to_spec

    path = parts.COMPONENTS / "examples" / f"site-{name}.json"
    return to_spec({**json.loads(path.read_text("utf8")), "siteName": "Studio"})


def full_photo_page():
    from workers.ai.sections import parts

    catalog = parts.catalog()
    if "set" in catalog["properties"]:
        # Neither official example uses all slots. Keep the primary example's
        # variants and fill its missing slot from the other approved example.
        page = catalog_example("photo-set")
        plain = catalog_example("photo-set-plain")
        assert page["set"] == plain["set"] == "photo"
        assert (len(page["blocks"]), len(plain["blocks"])) == (11, 10)
        order = catalog["x-sets"]["photo"]["order"]
        by_type = {s["type"]: s for s in [*plain["blocks"], *page["blocks"]]}
        assert len(order) == len(by_type) == 12
        page["blocks"] = [by_type[name] for name in order]
    else:
        # The older pin predates photo examples and its schema has no set.
        page = {**catalog_example("weekend-data"), "set": "photo"}
        center = catalog_example("center-hero")["blocks"]
        page["blocks"][3:3] = [catalog_example("screen-hero")["blocks"][2], center[1], center[3]]
    blocks = page["blocks"]
    parts.fill({"sections": blocks, "siteName": page["siteName"]})
    assert {"ToolCards", "ServiceTiles", "OverviewBand"}.isdisjoint(block["type"] for block in blocks)
    for index, block in enumerate(blocks, 1):
        block["id"] = f"el_{index:03}"
    return page


@pytest.fixture
def photo_editor(monkeypatch):
    if not (ROOT / "workers/ai/sections/components/catalog.json").is_file():
        pytest.skip("private components missing")
    import re

    from workers.ai import provider
    from workers.ai.sections.edit import edit
    from workers.ai.sections.generate import page_errors, texts, to_page

    page = full_photo_page()

    def inputs(spec):
        facts = " ".join(texts(spec))
        return facts, dict.fromkeys(re.findall(r"asset_[\w-]+", facts), "Image")

    # Keep the original facts and image choices when the test removes a slot.
    photo_inputs = inputs(page)
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(provider, "openai", lambda _: None)

    def submit(source, *answers):
        calls = []
        facts, images = photo_inputs if source.get("set") == "photo" else inputs(source)
        monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: images)
        assert not page_errors(to_page(source), facts, images)

        def respond(_call, rules, messages, *args, **kwargs):
            content = [{"text": json.dumps(answers[len(calls)])}]
            calls.append((rules, messages))
            return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": content}}}).encode()

        monkeypatch.setattr(provider, "model_call", respond)
        change = answers[0]["changes"][0]
        request = "요청한 부분을 수정해줘"
        if change["op"] == "add":
            request = "일정 섹션을 추가해줘" if change["section"]["type"] == "ScheduleList" else "섹션 하나를 추가해줘"
        result = edit(source, request, prompt=facts)
        assert len(calls) == len(answers)
        if change["op"] == "add":
            assert f'#/$defs/{change["section"]["type"]}"' in calls[0][0]
        assert not page_errors(to_page(result["spec"]), facts, images)
        assert PAGE.validate_python(result["spec"]).model_dump(exclude_none=True) == result["spec"]
        return result, calls

    return page, submit, *photo_inputs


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
    from workers.ai.sections import compose, parts

    page, submit, _, _ = photo_editor
    # Choose only slots the editor can actually offer for a generic add.
    slots = [i for i, block in enumerate(page["blocks"]) if block["type"] in compose.FREE][:3]
    missing = slots[count - 9:]
    index = missing[0]
    extra = {k: v for k, v in page["blocks"][index].items() if k != "id"}
    for i in reversed(missing):
        del page["blocks"][i]
    parts.fill({"sections": page["blocks"], "siteName": page["siteName"]})
    after = page["blocks"][index - 1]["id"]
    result, _ = submit(page, {"changes": [{"op": "add", "after": after, "section": extra}]})
    assert result["spec"]["set"] == "photo" and len(result["spec"]["blocks"]) == count + 1
    assert result["spec"]["blocks"][index]["type"] == extra["type"]


@pytest.mark.parametrize("limit", [9, 12])
def test_ai_limit_retries_before_returning_a_spec(photo_editor, limit):
    page, submit, _, _ = photo_editor
    if limit == 9:
        page = catalog_example("weekend-data")
        assert "set" not in page and len(page["blocks"]) == 9
    section = {k: v for k, v in page["blocks"][-2].items() if k != "id"}
    change = {"op": "add", "after": page["blocks"][3]["id"], "section": section}
    result, calls = submit(page, {"changes": [change]}, {"changes": [], "reason": "자리가 없어요."})
    assert result["reason"] == "자리가 없어요."
    assert result["spec"].get("set") == page.get("set") and len(result["spec"]["blocks"]) == limit
    assert f"포함해 {limit}개까지" in calls[0][0]
    assert f"포함해 최대 {limit}개" in calls[0][0]
    assert f"섹션은 최대 {limit}개" in calls[1][1][-1]


@pytest.fixture
def proposal_headings(monkeypatch):
    """Small synthetic schemas, also used when CI has no private component checkout."""
    def string(limit):
        return {"type": "string", "maxLength": limit}

    def obj(**fields):
        return {"properties": fields}

    split = obj(line1=string(8), line2=string(6))
    definitions = {
        "HeroStats": obj(props=obj(title=string(14))),
        "HeroFull": obj(props=obj(title=split)),
        "ClassCards": obj(props=obj(heading={"$ref": "#/$defs/Heading"})),
        "Heading": obj(title=string(7)),
        "FeatureCards": obj(props=obj(heading=obj(title=split))),
        "ServiceGrid": obj(props={"anyOf": [obj(), obj(lead=obj(title=string(6)))]}),
    }
    monkeypatch.setattr(analyze, "_section_definitions", lambda: definitions)
    page = example()
    page["blocks"][0]["type"] = "HeroStats"
    return page


@pytest.mark.parametrize(("kind", "path", "value", "text", "expected"), [
    ("HeroFull", None, {"line1": "Come", "line2": "Today"}, "Visit\nUs", {"line1": "Visit", "line2": "Us"}),
    ("FeatureCards", "heading", {"line1": "One", "line2": "Two"}, "One\nMore", {"line1": "One", "line2": "More"}),
    ("ClassCards", "heading", "Old", "Welcome", "Welcome"),
    ("ServiceGrid", "lead", "Today", "Now", "Now"),
])
def test_proposal_rewrites_only_the_original_title_slot(proposal_headings, kind, path, value, text, expected):
    from workers.ai.edit import Text

    page = proposal_headings
    block = page["blocks"][0]
    block["type"] = kind
    props = {"title": value, "image": "asset_private", "button": {"target": "secret"}}
    block["props"] = {path: props} if path else props
    source = PAGE.validate_python(page)
    [heading] = analyze.section_titles(source)
    assert heading["text"] == ("\n".join(value.values()) if isinstance(value, dict) else value)
    assert "asset_private" not in str(heading) and "secret" not in str(heading)
    original = deepcopy(page)
    result = analyze.apply(source, [Text(op="text", id="b0", text=text)])
    wanted = deepcopy(page)
    owned = wanted["blocks"][0]["props"]
    (owned[path] if path else owned)["title"] = expected
    assert result.model_dump(exclude_none=True) == wanted
    assert source.model_dump(exclude_none=True) == original == page


def test_proposal_leaves_hidden_titles_alone(proposal_headings):
    page = proposal_headings
    page["blocks"][0].update(type="HeroFull", hidden=["title.line2"])
    page["blocks"][0]["props"]["title"] = {"line1": "첫 줄", "line2": "뺀 줄"}
    [heading] = analyze.section_titles(PAGE.validate_python(page))
    assert heading["text"] == "첫 줄"
    page["blocks"][0]["hidden"] = ["title"]
    assert analyze.section_titles(PAGE.validate_python(page)) == []


@pytest.mark.parametrize(("bad", "valid", "message"), [
    ("한 줄", "두 줄\n제목", "줄 수"),
    ("아주아주아주아주긴 제목\n제목", "짧은\n제목", "1~8"),
    ("제목\n아주아주긴두번째줄", "첫 줄\n둘째 줄", "1~6"),
])
def test_proposal_retries_invalid_two_line_title(proposal_headings, monkeypatch, bad, valid, message):
    from workers.ai import provider

    page = proposal_headings
    block = page["blocks"][0]
    block["type"] = "HeroFull"
    block["props"]["title"] = {"line1": "새로운", "line2": "제목"}
    calls = []

    def respond(_call, rules, messages, *args, **kwargs):
        assert "400자 이하" not in rules and "lineLimits" in rules
        assert "asset_private" not in str(messages) and "contact" not in str(messages)
        value = valid if calls else bad
        calls.append(messages)
        result = {"title": "제목 개선", "about": "글을 줄여 보세요", "evidence": "f1",
                  "changes": [{"op": "text", "id": "b0", "text": value}]}
        content = [{"text": json.dumps(result)}]
        return json.dumps({"stopReason": "end_turn", "output": {"message": {"content": content}}}).encode()

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(provider, "openai", lambda _: None)
    monkeypatch.setattr(provider, "model_call", respond)
    proposal = analyze.analyze(B, page)["spec"]
    assert len(calls) == 2 and message in calls[-1][-1]
    assert proposal["blocks"][0]["props"]["title"] == dict(zip(("line1", "line2"), valid.split("\n")))
    assert within_edits(page, proposal)


def test_proposal_rejects_overlong_heading_and_removed_accent(proposal_headings):
    from workers.ai.edit import Text

    block = proposal_headings["blocks"][0]
    block["props"].update(title="Keep this", accent="Keep")
    source = PAGE.validate_python(proposal_headings)
    assert analyze.section_titles(source)[0]["keep"] == "Keep"
    with pytest.raises(ValueError, match="강조"):
        analyze.apply(source, [Text(op="text", id="b0", text="Lose this")])
    assert analyze.apply(source, [Text(op="text", id="b0", text="Keep it")]).blocks[0].props["accent"] == "Keep"
    block.update(type="ClassCards", props={"heading": {"title": "Title"}})
    with pytest.raises(ValueError, match="1~7"):
        analyze.apply(PAGE.validate_python(proposal_headings), [Text(op="text", id="b0", text="x" * 8)])


def test_proposal_leaves_stale_hero_accent_out_of_title(proposal_headings, monkeypatch):
    from workers.ai.edit import Text

    page = proposal_headings
    page["blocks"][0]["props"].update(title="Today", accent="Past")
    source = PAGE.validate_python(page)
    assert "keep" not in analyze.section_titles(source)[0]
    monkeypatch.setenv("GRIGO_AI_MODE", "mock")
    candidate = analyze.analyze(B, page)["spec"]
    expected = deepcopy(page)
    expected["blocks"][0]["props"]["title"] = "(모의) Today"
    assert candidate == expected
    # The original title governs all changes, including two edits of the same block.
    result = analyze.apply(source, [
        Text(op="text", id="b0", text="Past and now"),
        Text(op="text", id="b0", text="Now"),
    ])
    assert result.blocks[0].props == dict(page["blocks"][0]["props"], title="Now")
    assert source.model_dump(exclude_none=True) == page


def test_proposal_stops_before_model_if_title_limits_are_unknown(monkeypatch):
    import sys

    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    monkeypatch.setattr(analyze, "ask", lambda *a, **kw: pytest.fail("unexpected model call"))
    monkeypatch.setitem(sys.modules, "workers.ai.sections.parts", None)
    with pytest.raises(ValueError, match="컴포넌트"):
        analyze.analyze(B, example())
    monkeypatch.setattr(analyze, "_section_definitions", lambda: {})
    with pytest.raises(ValueError, match="no editable headings"):
        analyze.analyze(B, example())


def test_proposal_uses_installed_limits_for_saved_photo_page(photo_editor):
    from workers.ai.edit import Text

    source = PAGE.validate_python(photo_editor[0])
    headings = analyze.section_titles(source)
    hero = next(item for item in headings if item["id"] == source.blocks[1].id)
    limits = hero["lineLimits"]
    lines = ["x" * limit for limit in limits]
    keep = hero.get("keep", "")
    lines[0] = keep + "x" * (limits[0] - len(keep))
    with pytest.raises(ValueError, match="제목"):
        analyze.apply(source, [Text(op="text", id=hero["id"], text="x" + "\n".join(lines))])
    updated = analyze.apply(source, [Text(op="text", id=hero["id"], text="\n".join(lines))])
    assert updated.set == "photo" and len(updated.blocks) == 12
    assert {b.id for b in source.blocks if "heading" in b.props and b.props["heading"].get("title")} <= {
        item["id"] for item in headings
    }


def test_candidate_only_changes_the_title(monkeypatch, proposal_headings):
    from jobs import Proposal

    original = proposal_headings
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


def test_proposer_cannot_see_media_or_modify_routes(monkeypatch, proposal_headings):
    original = proposal_headings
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
