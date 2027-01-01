import json
import random
from copy import deepcopy
from inspect import signature
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as runtime

from packages.sitespec import PAGE, A, NotPageRequest, site_name, within_edits
from workers.ai import provider

COMPONENTS = Path(__file__).resolve().parents[1] / "workers/ai/sections/components"
components = pytest.mark.skipif(
    not (COMPONENTS / "catalog.json").exists(), reason="private components missing"
)
SITE = "/v1/sites/founder-a/"
AUTH = {"Authorization": "Bearer dev-a"}
control = TestClient(app)


@pytest.fixture
def page():
    kinds = ["SiteHeader", "HeroFull", "CategoryCards", "ClassCards", "SiteFooter"]
    blocks = [
        {"id": f"el_{i}", "type": kind, "variant": "basic", "props": {}}
        for i, kind in enumerate(kinds)
    ]
    button = {
        "label": "보기",
        "target": "ClassCards",
        "icon": "star",
        "kind": "link",
        "url": "/a",
    }
    blocks[2]["props"] = {
        "title": "수업",
        "cards": [{"description": "소개", "image": "asset_a", "button": button}],
    }
    return {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "공방",
        "theme": "clean-blue",
        "brandColor": "#ABC123",
        "blocks": blocks,
    }


def test_sections(page):
    assert PAGE.validate_python(page).model_dump(exclude_none=True) == page
    blocks = page["blocks"]
    extra = [dict(blocks[2], id=f"more{i}") for i in range(5)]
    for change in (
        {"blocks": [*blocks, blocks[2]]},
        {"blocks": blocks[:-1] + extra + blocks[-1:]},
        {"brandColor": "#abc123"},
        {"brandColor": "#ABC"},
        {"brandColor": "ABC123"},
        {"brandColor": "#ABCDEG"},
        {"fill": "striped"},
        {"space": "huge"},
        {"unknown": True},
    ):
        with pytest.raises(ValidationError):
            PAGE.validate_python(page | change)


@pytest.mark.parametrize("fill", ["gradient", "solid"])
@pytest.mark.parametrize("space", ["narrow", "normal", "wide"])
def test_section_style(page, fill, space):
    styled = dict(page, fill=fill, space=space)
    assert PAGE.validate_python(styled).model_dump(exclude_none=True) == styled
    assert not within_edits(styled, dict(styled, theme="warm-paper"))
    assert not within_edits(styled, dict(styled, fill="solid" if fill == "gradient" else "gradient"))
    assert not within_edits(styled, dict(styled, space="wide" if space == "normal" else "normal"))


@pytest.mark.parametrize(
    ("text", "name"),
    [("동네 빵집\n대표 메뉴 세 가지", "동네 빵집 대표 메뉴 세 가지"), ("<b>꽃집</b>", "b 꽃집 /b"), ("<>\n", "내 사이트"), ("가" * 19 + "\n나", "가" * 19)],
)
def test_site_name_from_free_text(page, text, name):
    assert site_name(text) == name
    assert PAGE.validate_python({**page, "siteName": site_name(text)})


@components
def test_shape(page, monkeypatch):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    themes, fills, spaces = set(), set(), set()
    for _ in range(200):
        styled = page.copy()
        colors.shape(styled, "코딩 학원 소개 페이지")
        themes.add(styled["theme"])
        fills.add(styled["fill"])
        spaces.add(styled["space"])
    assert themes == {"clean-blue", "warm-paper", "bold-mono"}
    assert fills == {"gradient", "solid"}
    assert spaces == {"narrow", "normal", "wide"}


@components
@pytest.mark.parametrize("prompt, key, value", [
    ("모서리는 각지게", "theme", "warm-paper"),
    ("차분한 분위기", "theme", "warm-paper"),
    ("단색으로", "fill", "solid"),
    ("그라데이션 없이", "fill", "solid"),
    ("그라데이션으로", "fill", "gradient"),
])
def test_shape_request(page, monkeypatch, prompt, key, value):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    for _ in range(20):
        styled = dict(page, theme="warm-paper")
        colors.shape(styled, prompt)
        assert styled[key] == value


@pytest.mark.parametrize(
    "order, allowed",
    [
        ("01324", True),
        ("0134", True),
        ("012234", False),
        ("014", False),
        ("10234", False),
        ("02134", False),
        ("01243", False),
        ("1234", False),
        ("0234", False),
        ("0123", False),
    ],
)
def test_order(page, order, allowed):
    blocks = [page["blocks"][int(i)] for i in order]
    assert within_edits(page, dict(page, blocks=blocks)) is allowed


def test_hand_edits(page):
    edited = deepcopy(page)
    section = edited["blocks"][2]
    props = section["props"]
    cards = props["cards"]
    button = cards[0]["button"]
    props["title"] = "새 수업"
    cards[0]["description"] = "가" * 400
    button["label"] = "신청"
    edited["siteName"] = "학교"
    assert within_edits(page, edited)
    for obj, key, value in (
        (edited, "siteName", "<학교>"),
        (edited, "brandColor", "#112233"),
        (section, "type", "OtherCards"),
        (section, "variant", "wide"),
        (section, "id", "unknown"),
        (cards[0], "image", "asset_b"),
        *((button, k, "other") for k in ("target", "icon", "kind", "url")),
        *((props, "title", t) for t in ("", "  ", "가" * 401, "<글", "글>")),
        (props, "cards", []),
        (props, "cards", cards * 2),
    ):
        old, obj[key] = obj[key], value
        assert not within_edits(page, edited), (key, value)
        obj[key] = old
    props["text"] = "추가"
    assert not within_edits(page, edited)
    del props["text"], props["title"]
    assert not within_edits(page, edited)
    assert not within_edits(A["spec"], page)
    assert not within_edits(page, A["spec"])


def test_hidden_parts(page):
    """뺀 부분은 이름만 적는다. 다시 넣는 것도 손으로 고친 것이다."""
    def hide(*parts):
        edited = deepcopy(page)
        edited["blocks"][2]["hidden"] = list(parts)
        return edited

    edited = hide("title", "cards.0", "cards.0@site-icon.1", "@site-visual.0")
    assert PAGE.validate_python(edited).blocks[2].hidden == edited["blocks"][2]["hidden"]
    assert within_edits(page, edited)
    assert within_edits(edited, page)
    for bad in ("", "<b>", "제목", "cards.0@site-icon", "a" * 121):
        with pytest.raises(ValidationError):
            PAGE.validate_python(hide(bad))
    with pytest.raises(ValidationError):
        PAGE.validate_python(hide())


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)


def post(path, body):
    return control.post(
        SITE + path, headers={**AUTH, "Idempotency-Key": path}, json=body
    )


def read(created):
    assert created.status_code == 202
    path = SITE + "generations/" + created.json()["jobId"]
    job = control.get(path, headers=AUTH).json()
    assert job["status"] == "succeeded"
    return job


def test_default_generation():
    assert (
        read(post("generations", {"prompt": A["prompt"]}))["spec"]["schemaVersion"] == 1
    )


@pytest.fixture
def draft(monkeypatch):
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    job = read(post("generations", {"prompt": A["prompt"]}))
    assert job["spec"]["schemaVersion"] == 2
    return {k: job[k] for k in ("jobId", "revision", "spec")}


def save(draft):
    version = control.get(SITE + "draft", headers=AUTH).json()["version"]
    return post("draft", dict(draft, version=version))


def test_keys_sent_before_hidden_existed_still_match(page):
    """배포 전에 접수된 수정과 공개 요청을 같은 키로 다시 보내면 409가 아니라 처음 결과가 온다."""
    from packages.local import db, put
    from packages.sitespec import spec_hash

    unset = dict.fromkeys(("tone", "font", "brandColor", "fill", "space", "form"))
    before = {**unset, **deepcopy(page)}  # hidden이 없던 서버가 계산하던 모양
    edit = {"revision": 1, "spec": page, "request": "제목 바꿔줘"}
    publish = {"jobId": "job", "revision": 1, "spec": page, "pages": [{"path": "about", "title": "소개", "spec": page}]}
    with db() as c:
        put(c, "founder-a", "job-key", "generations/job/edits", {
            "digest": spec_hash({"jobId": "job", **edit, "selected": None, "spec": before}),
            "result": {"jobId": "first", "status": "running"}})
        put(c, "founder-a", "release-key", "releases", {
            "digest": spec_hash({**publish, "spec": before, "pages": [{**publish["pages"][0], "spec": before}]}),
            "result": {"requestId": "first", "status": "pending"}})
    again = post("generations/job/edits", edit)
    assert (again.status_code, again.json().get("jobId")) == (202, "first")
    again = post("releases", publish)
    assert (again.status_code, again.json().get("requestId")) == (202, "first")
    # 뺀 부분이 든 요청은 다른 요청이다.
    changed = deepcopy(page)
    changed["blocks"][2]["hidden"] = ["title"]
    assert post("generations/job/edits", {**edit, "spec": changed}).status_code == 409
    assert post("releases", {**publish, "spec": changed}).status_code == 409


@components
def test_publish(draft):
    draft["spec"]["blocks"][1]["props"]["title"]["line1"] = "새 수업"
    saved = save(draft)
    assert saved.status_code == 200 and saved.json()["spec"] == draft["spec"]
    assert post("releases", draft).status_code == 202
    assert TestClient(runtime).get("/sites/founder-a").json()["spec"] == draft["spec"]


@components
def test_button_target(draft):
    draft["spec"]["blocks"][1]["props"]["secondaryButton"]["target"] = "AboutSection"
    assert save(draft).status_code == 422
    assert post("releases", draft).status_code == 422


@components
def test_edit_job(draft):
    body = {"spec": draft["spec"], "revision": draft["revision"], "request": "짧게"}
    done = read(post(f"generations/{draft['jobId']}/edits", body))
    assert done["jobId"] != draft["jobId"]
    assert done["spec"]["schemaVersion"] == 2


def test_default_tokens():
    assert signature(provider.ask).parameters["tokens"].default == 4096


@pytest.fixture
def reply(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    data = {}

    def ask(rules, message, check, stopped, kind, tokens=4096, files=()):
        assert tokens > 4096
        data.update(message=message, files=files)
        content = [{"text": json.dumps(data["answer"])}]
        raw = {"stopReason": "end_turn", "output": {"message": {"content": content}}}
        return check(json.dumps(raw).encode())

    monkeypatch.setattr(provider, "ask", ask)
    monkeypatch.setattr(
        "workers.ai.sections.photos.find",
        lambda _: {
            "asset_hero-bg": "배경",
            "asset_avatar": "강사",
            "asset_banner-art": "배너",
        },
    )
    example = json.loads(
        (COMPONENTS / "examples/site-weekend-data.json").read_text("utf8")
    )
    header, hero, _, about, category, classes, _, banner, footer = example["sections"]
    data["about"] = about
    data["menu"] = header["props"]["menu"][:3]
    header["props"]["menu"] = data["menu"][1:]
    data["blocks"] = [header, hero, category, classes, banner, footer]
    return data


@components
@pytest.mark.parametrize("notices", [[], [{"id": "photo", "title": "사진 확인", "detail": "선택한 사진을 확인해 주세요.", "required": True}], [{"id": "broken"}]])
def test_generate(reply, monkeypatch, notices):
    from workers.ai.sections.generate import generate, to_page, to_spec

    sections = [
        {"type": b["type"], "variant": b["variant"], "props": b["props"]}
        for b in reply["blocks"]
    ]
    plan = [
        {"type": s["type"], "variant": s["variant"], "required": True} for s in sections
    ]
    monkeypatch.setattr("workers.ai.sections.compose.draw", lambda *_: plan)
    reply["answer"] = {"theme": "clean-blue", "sections": sections, "notes": notices}
    prompt = json.dumps(sections, ensure_ascii=False)
    result = generate(prompt)
    expected = notices if notices and "required" in notices[0] else []
    assert result.get("notes", []) == expected
    spec = result["spec"]
    assert "notes" not in spec
    assert all(spec[key] for key in ("theme", "fill", "space"))
    PAGE.validate_python(spec)
    page = to_page(spec)
    assert (page["fill"], page["space"]) == (spec["fill"], spec["space"])
    assert to_spec(page) == spec
    blocks = spec["blocks"]
    assert [(b["type"], b["variant"]) for b in blocks] == [
        (s["type"], s["variant"]) for s in sections
    ]
    message = reply["message"].split("<요청>")[0]
    for s in sections:
        _, found, message = message.partition(f"{s['type']}({s['variant']})")
        assert found
    # 인사나 질문이면 페이지로 만들지 않는다(#93).
    page = reply["answer"]
    reply["answer"] = {"pageType": "none", "notes": []}
    with pytest.raises(NotPageRequest):
        generate("안녕")
    reply["answer"] = page
    for bad in (
        sections[:2] + sections[3:],
        sections[:2] + sections[2:4][::-1] + sections[4:],
    ):
        reply["answer"]["sections"] = bad
        with pytest.raises(ValueError):
            generate(prompt)
    for key, value in (
        ("description", "98765원"),
        ("backgroundImage", "asset_unknown"),
    ):
        reply["answer"]["sections"] = deepcopy(sections)
        reply["answer"]["sections"][1]["props"][key] = value
        with pytest.raises(ValueError):
            generate(prompt)
    # A number written only in an attached text is known, one from nowhere is not.
    reply["answer"]["sections"] = deepcopy(sections)
    reply["answer"]["sections"][1]["props"]["description"] = "98765원"
    files = [("notes.txt", "수강료 98,765원"), ("photo.jpg", b"webp")]
    assert generate(prompt, files=files)["spec"]["blocks"][1]["props"]["description"] == "98765원"
    assert reply["files"] == files


def _saved_sections(name):
    from workers.ai.sections.generate import to_spec

    return to_spec(json.loads((COMPONENTS / "examples" / f"site-{name}.json").read_text("utf8")))


@components
@pytest.mark.parametrize(("name", "kind", "destination"), [
    ("screen-hero", "ToolCards", "ClassCards"),
    ("center-hero", "ServiceTiles", "ServiceRows"),
])
def test_edit_saved_sections_cleans_removed_target(reply, name, kind, destination):
    from workers.ai.sections.edit import edit

    page = _saved_sections(name)
    by_type = {block["type"]: block for block in page["blocks"]}
    source = by_type[kind]
    if kind == "ToolCards":
        cards = source["props"]["cards"]
        cards[0]["button"] = {"label": "보기", "target": destination}
        cards[0]["visual"] = {"kind": "color"}
        for card in cards[1:]:
            card["button"] = {"label": "신청", "target": "open-apply"}
    else:
        tiles = source["props"]["tiles"]
        tiles[0].update(target=destination, mark={"kind": "none"})
        tiles[1]["mark"] = {"kind": "icon", "icon": "check_circle"}
    original = deepcopy(page)
    reply["answer"] = {"changes": [{"op": "remove", "id": by_type[destination]["id"]}]}
    changed = edit(page, "연결된 목록을 삭제해줘")["spec"]
    assert page == original
    assert destination not in {block["type"] for block in changed["blocks"]}
    kept = next(block for block in changed["blocks"] if block["id"] == source["id"])
    assert kept["type"] == kind
    if kind == "ToolCards":
        cards = kept["props"]["cards"]
        assert "button" not in cards[0] and cards[0]["visual"] == {"kind": "graphic", "graphic": "practice"}
        assert cards[1]["button"]["target"] == "open-apply" and "button" not in cards[2]
    else:
        tiles = kept["props"]["tiles"]
        assert tiles[0]["target"] == "none" and all(tile["mark"] == {"kind": "none"} for tile in tiles)


@components
@pytest.mark.parametrize("invented", ["최고", "3개월"])
def test_edit_saved_overview_requires_original_fact(reply, invented):
    from workers.ai.sections.edit import edit

    page = _saved_sections("steps")
    overview = next(block for block in page["blocks"] if block["type"] == "OverviewBand")
    overview["props"]["stats"][0]["value"] = "3회"
    revised = deepcopy(overview)
    ident = revised.pop("id")
    revised["props"]["stats"][0]["value"] = invented
    reply["answer"] = {"changes": [{"op": "replace", "id": ident, "section": revised}]}
    with pytest.raises(ValueError, match="OverviewBand: 운영자가 준 글"):
        edit(page, "요약 수정해줘")
    revised["props"]["stats"][0]["value"] = "공식"
    changed = edit(page, "요약 수정해줘", prompt="공식")["spec"]
    saved = next(block for block in changed["blocks"] if block["id"] == ident)
    assert saved["props"]["stats"][0]["value"] == "공식"


@components
@pytest.mark.parametrize(("name", "kind"), [
    ("screen-hero", "ToolCards"), ("center-hero", "ServiceTiles"), ("steps", "OverviewBand"),
])
def test_retired_section_is_existing_only(name, kind):
    from workers.ai.sections import parts
    from workers.ai.sections.edit import apply, change_schema, usable
    from workers.ai.sections.generate import to_page

    page = to_page(_saved_sections(name))
    legacy = deepcopy(next(block for block in page["sections"] if block["type"] == kind))
    ident = legacy.pop("id")
    other = page["sections"][0]["id"]
    assert kind in parts.MENU and kind not in parts.RULES
    choices = usable(page, "섹션 하나 추가")
    assert kind in choices
    schema = change_schema(choices, {}, set(choices), [s["id"] for s in page["sections"]])
    changes = schema["properties"]["changes"]["items"]["anyOf"]
    add = next(item["properties"]["section"] for item in changes if item["properties"]["op"]["const"] == "add")
    assert all(item["$ref"].rsplit("/", 1)[-1] not in parts.LEGACY_SECTIONS for item in add["anyOf"])
    assert not parts.LEGACY_SECTIONS.intersection(usable(to_page(_saved_sections("weekend-data")), "섹션 추가"))
    for change in ({"op": "add", "after": other}, {"op": "replace", "id": other}):
        with pytest.raises(ValueError, match="기존 자리"):
            apply(page, [dict(change, section=legacy)])
    result = apply(page, [{"op": "replace", "id": ident, "section": legacy}])
    assert any(s["id"] == ident and s["type"] == kind for s in result["sections"])


@components
def test_edit(reply):
    from workers.ai.sections.edit import edit

    blocks = reply["blocks"]
    page = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "주말데이터",
        "theme": "clean-blue",
        "blocks": blocks,
    }
    header, hero, category, classes, banner, footer = blocks

    def run(*changes, reason=None, source=page, files=()):
        reply["answer"] = {"changes": changes, "reason": reason}
        return edit(deepcopy(source), "수업 수정", files=files)

    section = deepcopy(banner)
    ident = section.pop("id")
    section["props"]["title"] = "새 수업"
    changed = run({"op": "replace", "id": ident, "section": section})
    assert changed["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=ident), footer]
    )
    moved = run({"op": "move", "id": classes["id"], "after": hero["id"]})
    assert moved["spec"] == dict(
        page, blocks=[header, hero, classes, category, banner, footer]
    )
    branded = run({"op": "setBrand", "brandColor": "#123ABC"})
    assert branded["spec"] == dict(page, brandColor="#123ABC")
    styled = dict(page, fill="gradient", space="narrow")
    changed = run({"op": "setBrand", "fill": "solid", "space": "wide"}, source=styled)
    assert changed["spec"] == dict(page, fill="solid", space="wide")
    branded = run({"op": "setBrand", "brandColor": "#123ABC"}, source=styled)
    assert branded["spec"] == dict(styled, brandColor="#123ABC")
    full = deepcopy(page)
    full["blocks"].insert(2, reply["about"])
    full["blocks"][0]["props"]["menu"] = reply["menu"]
    removed = run({"op": "remove", "id": reply["about"]["id"]}, source=full)
    assert removed["spec"] == page
    source = dict(page, blocks=blocks[:4] + [footer])
    added = run(
        {"op": "add", "after": classes["id"], "section": section}, source=source
    )
    new = added["spec"]["blocks"][4]["id"]
    assert new not in {b["id"] for b in source["blocks"]}
    assert added["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=new), footer]
    )
    section["props"]["title"] = "모집 98765명"
    priced = {"op": "replace", "id": ident, "section": section}
    with pytest.raises(ValueError):
        run(priced)
    files = [("notes.txt", "모집 98765명")]
    assert run(priced, files=files)["spec"]["blocks"][4]["props"] == section["props"]
    assert reply["files"] == files
    with pytest.raises(ValueError):
        run({"op": "remove", "id": "unknown"})
    with pytest.raises(ValueError):
        run()
    assert run(reason="불가능") == {"spec": page, "reason": "불가능"}


@components
def test_edit_picked_parts(draft):
    """고른 부분은 섹션이 달라도 함께 보내고, 그 글만 바뀐다."""
    blocks = draft["spec"]["blocks"]
    block = next(b for b in blocks if isinstance(b["props"].get("cards"), list) and "title" in b["props"]["cards"][0])
    path = "generations/" + draft["jobId"] + "/edits"
    body = {"revision": draft["revision"], "spec": draft["spec"], "request": "새 글"}
    for bad in ([], ["el_999/title"], ["title"], ["el_001/<b>"]):
        assert post(path, dict(body, parts=bad)).status_code == 422
    parts = [f"{block['id']}/cards.0.title", f"{blocks[1]['id']}/"]
    spec = read(post(path, dict(body, parts=parts)))["spec"]
    block["props"]["cards"][0]["title"] = "새 글"
    assert spec == draft["spec"]


@components
def test_picked_parts_prompt(reply, monkeypatch):
    from workers.ai.sections.edit import picked_parts

    page = {"sections": reply["blocks"]}
    banner = reply["blocks"][4]
    text = picked_parts(page, [banner["id"] + "/title", banner["id"] + "/@site-icon.0", banner["id"] + "/"])
    assert json.dumps(banner["props"]["title"], ensure_ascii=False) in text
    assert "꾸밈 @site-icon.0" in text and "섹션 전체" in text


@components
def test_edit_keeps_hidden_parts(reply):
    """AI가 글만 고치면 뺀 부분은 그대로 빠져 있고, 모양을 바꾸면 이어 쓰지 않는다."""
    from workers.ai.sections.edit import edit, keep_hidden

    page = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "주말데이터",
        "theme": "clean-blue",
        "blocks": deepcopy(reply["blocks"]),
    }
    banner, classes = page["blocks"][4], page["blocks"][3]
    banner["hidden"], classes["hidden"] = ["title"], ["cards.0"]

    def run(section):
        change = {"op": "replace", "id": banner["id"], "section": section}
        reply["answer"] = {"changes": [change], "reason": None}
        return edit(deepcopy(page), "수업 수정")["spec"]["blocks"]

    section = {k: deepcopy(banner[k]) for k in ("type", "variant", "props")}
    section["props"]["title"] = "새 수업"
    after = run(section)
    assert after[4]["hidden"] == ["title"]
    assert after[3]["hidden"] == ["cards.0"]
    changed = deepcopy(page)
    del changed["blocks"][4]["hidden"], changed["blocks"][3]["hidden"]
    changed["blocks"][4]["variant"] = "other"
    changed["blocks"][3]["props"]["cards"].pop()
    kept, shown = keep_hidden(page, changed)
    assert not any("hidden" in b for b in kept["blocks"][4:])
    assert shown >= 1


@components
def test_hidden_cards_follow_ai_edits():
    """AI가 카드를 옮기거나 지워도 다른 카드를 빼지 않는다. 알 수 없으면 다시 보이고 개수를 알린다."""
    from workers.ai.sections.edit import keep_hidden

    def run(cards, *hidden):
        block = {"id": "el_1", "type": "Cards", "variant": "basic"}
        old = {"blocks": [{**block, "props": {"cards": [{"title": t} for t in "가나다"]}, "hidden": list(hidden)}]}
        new = {"blocks": [{**block, "props": {"cards": [{"title": t} for t in cards]}}]}
        kept, shown = keep_hidden(old, new)
        return kept["blocks"][0].get("hidden"), shown

    assert run("가나다", "cards.0", "cards.1.title") == (["cards.0", "cards.1.title"], 0)
    assert run("다나가", "cards.0", "cards.0@site-icon.0") == (["cards.2", "cards.2@site-icon.0"], 0)
    assert run("나다", "cards.0", "cards.2") == (["cards.1"], 0)
    assert run("라나다", "cards.0") == (["cards.0"], 0)
    assert run("나라다", "cards.0") == (None, 1)
    assert run("가나다라", "cards.0") == (["cards.0"], 0)


@components
def test_title_request_changes_picked_title(reply):
    """고른 카드 제목만 바꾸면 통과하고, 고르지 않은 제목을 바꾸면 거절한다."""
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터", "theme": "clean-blue", "blocks": reply["blocks"]}
    cards = reply["blocks"][3]
    path = next(f"cards.0.{k}" for k in ("title", "name") if k in cards["props"]["cards"][0])

    def run(change):
        section = {k: deepcopy(cards[k]) for k in ("type", "variant", "props")}
        change(section["props"])
        reply["answer"] = {"changes": [{"op": "replace", "id": cards["id"], "section": section}], "reason": None}
        return edit(deepcopy(page), "제목 바꿔줘", selected=cards["id"], prompt="새 카드 제목, 다른 카드 제목", picked=[f"{cards['id']}/{path}"])["spec"]["blocks"][3]

    key = path.rpartition(".")[2]
    assert run(lambda p: p["cards"][0].update({key: "새 카드 제목"}))["props"]["cards"][0][key] == "새 카드 제목"
    with pytest.raises(ValueError, match="고른 부분"):
        run(lambda p: p["cards"][1].update({key: "다른 카드 제목"}))


@components
def test_title_request_with_other_parts_picked(reply):
    """설명이나 꾸밈만 고르고 제목을 바꾸라고 하면 그 카드와 섹션의 제목만 바꿀 수 있다."""
    from workers.ai.sections.edit import check_scope

    cards = reply["blocks"][3]
    page = {"sections": deepcopy(reply["blocks"])}
    page["sections"][3]["props"].setdefault("title", "수업")
    key = next(k for k in ("title", "name") if k in cards["props"]["cards"][0])

    def run(change, *picked):
        new = deepcopy(page)
        change(new["sections"][3]["props"])
        check_scope(page, new, "제목 바꿔줘", None, None, [], [f"{cards['id']}/{p}" for p in picked])

    for picked in ("cards.0.description", "cards.0@site-icon.0"):
        run(lambda p: p["cards"][0].update({key: "새 제목"}), picked)
        run(lambda p: p.update(title="새 제목"), picked)
        with pytest.raises(ValueError, match="고른 부분"):
            run(lambda p: p["cards"][1].update({key: "새 제목"}), picked)


@components
@pytest.mark.parametrize("picked", [["el_001/title"], ["el_001/description"], []])
def test_title_request_may_drop_its_accent(picked):
    """새 제목에 없는 강조 문구만 제목과 함께 바뀔 수 있다. 다른 자리와 아직 쓰는 강조 문구는 그대로 둔다."""
    from workers.ai.sections import edit

    props = {"title": "매일 줄여 봐요", "accent": "줄여", "description": "소개"}
    page = {"sections": [{"id": f"el_00{i}", "type": "HeroStats", "variant": "stats", "props": dict(props)} for i in (1, 2)]}

    def run(at=0, **change):
        new = deepcopy(page)
        new["sections"][at]["props"].update(change)
        edit.check_scope(page, new, "제목만 바꿔줘", None if picked else "el_001", None, [], picked)

    run(title="새로운 시작", accent="")
    run(title="새로운 시작", accent="시작")
    run(title="조금씩 줄여 봐요")
    for wrong in (
        {"accent": ""},  # 제목은 그대로
        {"title": "조금씩 줄여 봐요", "accent": ""},  # 아직 제목에 있는 말
        {"title": "새로운 시작", "accent": "없는 말"},
        {"title": "새로운 시작", "accent": "", "description": "다른 소개"},
        {"at": 1, "title": "새로운 시작", "accent": ""},  # 고르지 않은 섹션
    ):
        with pytest.raises(ValueError, match="바꾸세요"):
            run(**wrong)


@components
def test_title_request_stays_inside_any_title_shape():
    """두 줄 제목, 제목 묶음, 조각 제목도 제목만 바꾼다. 제목이 없으면 고른 부분 밖을 바꾸지 않는다."""
    from workers.ai.sections.edit import check_scope

    two = {"line1": "감 대신", "line2": "데이터로"}
    new_two = {"line1": "느낌 말고", "line2": "숫자로"}
    props = {
        "hero": {"title": two, "description": "소개"},
        "cards": {"heading": {"title": dict(two)}, "cards": [{"title": "가", "description": "나"}]},
        "about": {"segments": [{"text": "공방 "}, {"text": "소개"}], "eyebrow": "안내"},
        "links": {"links": [{"label": "가", "note": "나"}, {"label": "다", "note": "라"}]},
    }
    kinds = {"hero": "HeroFull", "cards": "FeatureCards", "about": "AboutSection", "links": "QuickLinks"}
    page = {"siteName": "공방", "sections": [{"id": i, "type": kinds[i], "variant": "basic", "props": p} for i, p in props.items()]}

    def run(picked, selected=None, site=None, **changes):
        new = deepcopy(page)
        new["siteName"] = site or new["siteName"]
        for section in new["sections"]:
            section["props"].update(changes.get(section["id"], {}))
        check_scope(page, new, "제목 바꿔줘", selected, None, [], picked)

    heading = {"heading": {"title": new_two}}
    segments = {"segments": [{"text": "새 공방"}]}
    first = {"links": [{"label": "새 이름", "note": "나"}, props["links"]["links"][1]]}
    for picked, selected, change in (
        (["hero/description"], None, {"hero": {"title": new_two}}),
        (["hero/@site-hero-screen__title.0"], None, {"hero": {"title": new_two}}),
        (["hero/title.line1"], None, {"hero": {"title": {**two, "line1": "느낌 말고"}}}),
        ([], None, {"hero": {"title": new_two}}),
        (["cards/cards.0.description"], None, {"cards": heading}),
        ([], "cards", {"cards": heading}),
        (["about/eyebrow"], None, {"about": segments}),
        ([], "about", {"about": segments}),
        (["links/links.0.label"], None, {"links": first}),
        (["links/links.0@site-icon.0"], None, {"links": first}),
        ([], "links", {"links": first}),
    ):
        run(picked, selected, **change)
        ident = next(iter(change))
        other = {"hero": {"description": "다른 소개"}} if ident != "hero" else {"about": {"eyebrow": "다른 안내"}}
        for wrong in ({**change, **other}, {**change, "site": "다른 이름"}):
            with pytest.raises(ValueError, match="바꾸세요"):
                run(picked, selected, **wrong)
    second = {"links": [props["links"]["links"][0], {"label": "새 이름", "note": "라"}]}
    for picked, change in (
        (["hero/description"], {"hero": {"title": new_two, "description": "다른 소개"}}),
        (["hero/title.line1"], {"hero": {"title": new_two}}),
        (["cards/cards.0.description"], {"cards": {"cards": [{"title": "가", "description": "다른 글"}]}}),
        (["links/links.0.label"], {"links": second}),
        (["links/links.0@site-icon.0"], {"links": second}),
    ):
        with pytest.raises(ValueError, match="고른 부분"):
            run(picked, **change)


@components
def test_new_title_without_accent_is_saved(reply):
    """AI가 강조 문구를 그대로 보내도 서버가 비우고, 제목만 바꾼 것으로 받아들인다."""
    from workers.ai.sections.edit import edit, to_spec
    from workers.ai.sections.parts import fill

    made = json.loads((COMPONENTS / "examples/site-stats-hero.json").read_text("utf8"))
    spec = to_spec(fill(made))
    hero = next(b for b in spec["blocks"] if b["type"] == "HeroStats")
    assert hero["props"]["accent"]
    section = {k: deepcopy(hero[k]) for k in ("type", "variant", "props")}
    section["props"]["title"] = "새로운 시작"
    reply["answer"] = {"changes": [{"op": "replace", "id": hero["id"], "section": section}], "reason": None}
    out = edit(deepcopy(spec), "제목만 바꿔줘", selected=hero["id"], picked=[f"{hero['id']}/title"])["spec"]
    props = next(b for b in out["blocks"] if b["id"] == hero["id"])["props"]
    assert props == {**hero["props"], "title": "새로운 시작", "accent": ""}


@components
def test_edit_of_hidden_part_says_so(reply, monkeypatch):
    """뺀 부분을 AI에게 알리고, 그 부분만 바뀌어 화면이 그대로면 안내한다."""
    from workers.ai import provider
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터", "theme": "clean-blue", "blocks": deepcopy(reply["blocks"])}
    banner = page["blocks"][4]
    banner["hidden"] = ["title"]
    sent, ask = [], provider.ask
    monkeypatch.setattr(provider, "ask", lambda rules, message, *a, **k: sent.append(message) or ask(rules, message, *a, **k))

    def run(**change):
        section = {k: deepcopy(banner[k]) for k in ("type", "variant", "props")}
        section["props"].update(change)
        reply["answer"] = {"changes": [{"op": "replace", "id": banner["id"], "section": section}], "reason": None}
        return edit(deepcopy(page), "수업 수정")["reason"]

    note = "뺀 부분이라 화면에는 보이지 않아요."
    assert run(title="새 수업") == note
    assert f"<뺀부분>\n- {banner['id']}(" in sent[0]
    text = next(k for k, v in banner["props"].items() if k != "title" and isinstance(v, str) and " " in v)
    assert run(title="새 수업", **{text: "수업 안내"}) is None
    del banner["hidden"]
    assert run(title="새 수업") is None
    assert "<뺀부분>" not in sent[-1]


@components
def test_public_page_masks_hidden_words(draft):
    """뺀 글은 초안에만 남고 방문자가 읽는 응답에는 없다."""
    hero = draft["spec"]["blocks"][1]
    words = hero["props"]["description"]
    hero["hidden"] = ["description"]
    assert save(draft).json()["spec"] == draft["spec"]
    assert post("releases", draft).status_code == 202
    seen = TestClient(runtime).get("/sites/founder-a").json()["spec"]["blocks"][1]
    assert words not in json.dumps(seen, ensure_ascii=False)
    assert seen["hidden"] == ["description"] and seen["props"]["title"] == hero["props"]["title"]
    assert control.get(SITE + "draft", headers=AUTH).json()["spec"] == draft["spec"]


def test_public_spec_keeps_what_code_reads():
    from packages.hidden import public_spec

    card = {"title": "김하늘", "date": "2027.01.09", "phone": "010-1234-5678", "image": "asset_photo",
            "url": "https://example.org/me", "button": {"label": "신청", "target": "open-apply"}}
    spec = {"blocks": [{"id": "a", "props": {"cards": [card, card]}, "hidden": ["cards.0", "cards.1.phone"]}]}
    first, second = public_spec(spec)["blocks"][0]["props"]["cards"]
    assert first == {"title": "가가가", "date": "1111.11.11", "phone": "111-1111-1111", "image": "asset_photo",
                     "url": "https://example.com", "button": {"label": "가가", "target": "open-apply"}}
    assert second == {**card, "phone": "111-1111-1111"}
    assert spec["blocks"][0]["props"]["cards"][0] == card
    title = {"title": "매일 줄여 봐요", "accent": "줄여 봐요", "price": "9,000원"}
    spec = {"blocks": [{"id": "a", "props": title, "hidden": ["accent", "price"]}]}
    assert public_spec(spec)["blocks"][0]["props"] == {"title": "매일 가가 가가", "accent": "가가 가가", "price": "9,000원"}
    spec["blocks"][0]["hidden"] = ["title"]
    assert public_spec(spec)["blocks"][0]["props"] == {"title": "가가 가가 가가", "accent": "가가 가가", "price": "9,000원"}
    logos = {"items": [{"image": "asset_logo", "alt": "가온 회사"}, {"image": "asset_logo", "alt": "나래 회사"}]}
    spec = {"blocks": [{"id": "a", "props": logos, "hidden": ["items.0.image"]}]}
    assert [i["alt"] for i in public_spec(spec)["blocks"][0]["props"]["items"]] == ["가가 가가", "나래 회사"]


@components
def test_edit_scope(reply, page):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    hero = deepcopy(page["blocks"][1])
    ident = hero.pop("id")
    hero["props"]["title"]["line1"] = "함께 배우는"
    title = {"op": "replace", "id": ident, "section": hero}
    style = {"op": "setBrand", "brandColor": "#123ABC", "font": "jua"}
    reply["answer"] = {"changes": [title]}
    result = edit(page, "제목을 바꿔줘")["spec"]
    assert result["blocks"][1] == dict(hero, id=ident)
    assert result["blocks"][2:] == page["blocks"][2:]
    with pytest.raises(ValueError, match="다른 모양"):
        edit(page, "Hero를 바꿔줘")
    extra = deepcopy(title)
    extra["section"]["props"]["description"] = "함께 시작해요."
    reply["answer"] = {"changes": [extra]}
    with pytest.raises(ValueError, match="title"):
        edit(page, "첫 화면 제목을 바꿔줘")
    reply["answer"] = {"changes": [style]}
    assert edit(page, "전체적인 분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua")
    reply["answer"] = {"changes": [dict(style, tone="hapnida")]}
    assert edit(page, "분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua", tone="hapnida")
    with pytest.raises(ValueError, match="디자인"):
        edit(page, "디자인을 바꿔줘")
    reason = "지원하지 않는 변경이에요."
    reply["answer"] = {"changes": [], "reason": reason}
    for request in ("제목을 바꿔줘", "디자인을 바꿔줘", "첫 화면 바꿔줘"):
        assert edit(page, request) == {"spec": page, "reason": reason}
    reply["answer"] = {"changes": [style, title]}
    for request in ("제목을 바꿔줘", "전체적인 분위기를 바꿔줘"):
        with pytest.raises(ValueError):
            edit(page, request)
    reply["answer"] = {"changes": [], "reason": "정확한 강좌명을 알려주세요."}
    with pytest.raises(ValueError, match="강좌명"):
        edit(page, "직장인을 위한 강의로 수정")


@components
@pytest.mark.parametrize("prompt", [
    "대표 색만 바꿔줘",
    "페이지 전체 색을 바꿔줘",
    "메인 색상을 파란색으로 바꿔줘",
    "메인 컬러 변경해줘",
    "첫 화면은 그대로 두고 대표 색만 바꿔줘",
])
def test_brand_preserves_hand_edited_footer(reply, page, prompt):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["blocks"][-1]["props"]["copyright"] = "© 공방"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": "#123ABC"}]}
    page["form"] = {"title": "신청"}  # the model never sees it, and it stays
    result = edit(deepcopy(page), prompt)
    assert result["spec"] == dict(page, brandColor="#123ABC")


@components
@pytest.mark.parametrize("request_, pick", [("첫 화면을 다른 걸로 바꿔줘", False), ("이거 다른 섹션으로 바꿔줘", True)])
@pytest.mark.parametrize("kind, header", [("HeroFull", "SiteHeaderCta"), ("HeroStats", "SiteHeaderCta"), ("HeroScreen", "SiteHeaderPill")])
def test_edit_swaps_hero(reply, page, request_, pick, kind, header, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old, button = page["blocks"][1], {"label": "자세히 보기", "action": "open-apply"}
    text = {"title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.", "primaryButton": button}
    props = {
        "HeroFull": {**text, "backgroundImage": "asset_banner-art"},
        "HeroScreen": {**text, "backgroundImage": "asset_banner-art", "image": "asset_hero-bg"},
        "HeroStats": {"title": "주말 데이터 수업", "accent": "", "description": "직접 해 봐요.", "button": button, "visual": {"kind": "color"}, "stats": []},
    }[kind]
    variant = {"HeroFull": "background", "HeroScreen": "screen", "HeroStats": "stats"}[kind]
    section = {"type": kind, "variant": variant, "props": props}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    blocks = edit(deepcopy(page), request_, old["id"] if pick else None)["spec"]["blocks"]
    assert [b["type"] for b in blocks[:2]] == [header, kind]
    assert [b["id"] for b in blocks] == [b["id"] for b in page["blocks"]]
    assert blocks[2:] == page["blocks"][2:]
    guide = reply["message"].split("</섹션안내>")[0]
    assert all(f"- {name}: " in guide for name in ("HeroFull", "HeroStats", "HeroCenter", "HeroScreen"))

def center(hero):
    return {"id": hero["id"], "type": "HeroCenter", "variant": "plain", "props": {
        "title": "주말 데이터 수업", "description": "직접 해 봐요.",
        "button": {"label": "자세히 보기", "action": "open-apply"},
    }}


@components
def test_selected_hero_limits(reply, page, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old = page["blocks"][1] = center(page["blocks"][1])
    request_ = "이거 다른 섹션으로 바꿔줘"
    section = {"type": "HeroScreen", "props": {
        "title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.",
        "primaryButton": old["props"]["button"], "backgroundImage": "asset_banner-art", "image": "asset_hero-bg",
    }}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    for invalid in ("photo", "background-photo"):
        section["variant"] = invalid
        with pytest.raises(ValueError, match="첫 화면 후보"):
            edit(deepcopy(page), request_, old["id"])
    section["variant"] = "screen"
    changes = reply["answer"]["changes"]
    changes.append({"op": "setBrand", "brandColor": "#123ABC"})
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "대표 색은 그대로 두고 첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="대표 색상만"):
        edit(deepcopy(page), "첫 화면은 그대로 두고 대표 색만 바꿔줘")
    both = edit(deepcopy(page), "메인 색상을 바꾸고 첫 화면도 교체해줘")["spec"]
    assert both["brandColor"] == "#123ABC" and both["blocks"][1]["type"] == "HeroScreen"
    changes[-1] = {"op": "remove", "id": page["blocks"][2]["id"]}
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    changes.pop()

    menu = [{"label": "과정", "target": "CategoryCards", "children": [
        {"label": "교육과정", "target": "CategoryCards"},
        {"label": "수업안내", "target": "ClassCards"},
    ]}, {"label": "수업", "target": "ClassCards", "children": []}]
    page["blocks"][0].update(type="SiteHeaderMenu", variant="dropdown", props={"menu": deepcopy(menu)})
    changed = edit(deepcopy(page), request_, old["id"])["spec"]["blocks"]
    assert changed[0]["variant"] == "dropdown"
    assert changed[0]["props"]["menu"] == menu
    assert "HeroFull" not in reply["message"].split("</섹션안내>")[0]


@components
def test_hero_requires_enough_menu_targets(reply, page):
    from workers.ai.sections.edit import edit, usable

    header, hero, category, _, _, footer = reply["blocks"]
    header.update(type="SiteHeader", variant="menu", props={"menu": [{"label": "과정", "target": "CategoryCards"}]})
    page["blocks"] = [header, center(hero), category, footer]
    choices = usable({"sections": page["blocks"]}, "첫 화면 교체", {"a": "사진", "b": "사진"})
    assert not {"HeroFull", "HeroScreen"} & choices.keys()
    result = edit(page, "첫 화면을 배경 사진으로 바꿔줘")
    assert result["spec"] == page and "메뉴" in result["reason"]


@components
def test_edit_keeps_current_hero_variant():
    from workers.ai.sections.edit import usable

    photos = {"a": "예비 사진", "b": "예비 사진"}
    current = {"sections": [{"type": "HeroScreen", "variant": "background-photo"}]}
    assert set(usable(current, "제목을 바꿔줘", photos)["HeroScreen"]) == {"background-photo"}
    current["sections"][0]["variant"] = "photo"
    assert usable(current, "첫 화면 바꿔줘", photos)["HeroScreen"] == ["photo"]
    assert "HeroStats" not in usable(current, "후기를 넣어줘", photos)
    assert "AboutSection" in usable(current, "아래에 섹션을 추가해줘", photos, "HeroScreen")
    assert "AboutSection" not in usable(current, "다른 섹션으로 바꿔줘", photos, "HeroScreen")


def test_extra_page_undo_after_main_changed(page, tmp_path, monkeypatch):
    from packages.local import db, put
    from sites import AdditionalPage, checked_pages, store_pages

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    site = "founder-a"
    with db() as conn:
        def save(spec):
            item = AdditionalPage(path="about", title="About", spec=spec)
            store_pages(conn, site, checked_pages(conn, site, [item]))

        put(conn, site, "draft", "current", {"spec": page})
        save(page)
        put(conn, site, "draft", "current", {"spec": A["spec"]})
        shortened = deepcopy(page)
        del shortened["blocks"][3]
        save(shortened)
        save(page)
