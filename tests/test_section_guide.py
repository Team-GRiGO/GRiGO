"""안내형 템플릿. 정한 업종은 안내형 그대로 나오고, 저장하고 고칠 수 있다."""

import json
import re
from copy import deepcopy

import pytest

from packages.sitespec import PAGE, ROOT, within_edits
from packages.visits import has_button

pytest.importorskip("workers.ai.sections.components.build", reason="private components missing")

from workers.ai import provider
from workers.ai.sections import parts, photos, template
from workers.ai.sections.edit import edit
from workers.ai.sections.generate import generate, page_errors, to_page

TAX, HOME = "세무사 사무실 홈페이지", "인테리어 업체 홈페이지"
FULL = ["SiteHeader", "HeroPicks", "GuideRow", "GuideRow", "GuideRow", "GuideCompare", "GuideBand", "SiteFooter"]
REVIEWS = "후기: 친절해요 김하나, 빨라요 이두나, 좋아요 박세나, 편해요 최네나"
ROW = {"title": "자료만 보내면 끝나요", "description": "나머지는 저희가 정리해요.",
       "link": {"label": "문의하기", "action": "open-apply"}, "visual": {"kind": "none"}}
CARD = {"title": "처음 맡길 때", "description": "처음이라 궁금할 때"}
PROPS = {
    "SiteHeader": {"menu": [{"label": "서비스", "target": "GuideRow"}, {"label": "더 보기", "target": "GuideRow"}, {"label": "비교", "target": "GuideCompare"}]},
    "HeroPicks": {"notice": {"title": "상담 예약", "label": "신청하기", "action": "open-apply"}, "title": "어려운 일, 하나씩\n무엇부터 도울까요?",
                  "cards": [{"title": "맡기는\n" + x, "description": "끝까지 챙겨요"} for x in ("하나", "둘", "셋")]},
    "GuideRow": ROW,
    "GuideCompare": {"label": "내게 맞는", "title": "서비스 비교하기", "action": "open-apply", "cards": [CARD] * 3},
    "GuideReviews": {"title": "먼저 맡긴 분들의 말", "quotes": [
        {"text": a, "who": b} for a, b in (("친절해요", "김하나"), ("빨라요", "이두나"), ("좋아요", "박세나"), ("편해요", "최네나"))]},
    "GuideBand": {"title": "다음 일정도 미리 알려 드려요", "description": "날짜를 외우지 않아도\n저희가 챙겨요.", "label": "신청하기", "action": "open-apply"},
    "SiteFooter": {"links": ["terms"]},
}


def reply(check, data):
    content = [{"text": json.dumps(data, ensure_ascii=False)}]
    return check(json.dumps({"stopReason": "end_turn", "output": {"message": {"content": content}}}).encode())


@pytest.fixture
def ask(monkeypatch):
    sent = {"optional": False}
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")

    def fake(rules, message, check, *_):
        sent.update(rules=rules, message=message)
        if "answer" in sent:
            return reply(check, sent["answer"])
        slots = re.findall(r"(필수|선택): (\w+)\(([\w-]+)\)", message)
        return reply(check, {"siteName": "모두의 가게", "brandColor": "#FF00FF", "sections": [
            {"type": name, "variant": variant, "props": deepcopy(PROPS[name])}
            for need, name, variant in slots if need == "필수" or sent["optional"]]})

    monkeypatch.setattr(provider, "ask", fake)
    return sent


def rows(spec):
    return [b["props"]["visual"] for b in spec["blocks"] if b["type"] == "GuideRow"]


@pytest.mark.parametrize("request_text, coins", [(TAX, True), (HOME, False)])
def test_template_comes_out_whole(ask, request_text, coins):
    spec = generate(request_text)["spec"]
    PAGE.validate_python(spec)
    assert generate(request_text)["spec"] == spec
    assert spec["set"] == "guide" and spec["brandColor"] == "#3182F6"
    assert [b["type"] for b in spec["blocks"]] == FULL
    assert spec["blocks"][1]["props"]["coins"] is coins
    assert [v["kind"] for v in rows(spec)] == (["photo", "art", "art"] if coins else ["photo"] * 3)
    compare = spec["blocks"][5]["props"]["cards"]
    assert len({c["image"] for c in compare}) > 1
    assert [m["target"] for m in spec["blocks"][0]["props"]["menu"]] == ["GuideRow", "GuideCompare"]
    images = dict.fromkeys(re.findall(r"asset_[\w-]+", str(spec)), "")
    assert page_errors(to_page(spec), request_text, images) == []
    assert "asset_stock" not in ask["rules"] + ask["message"]
    assert "버튼과 링크를 누르면 신청 화면이 열려요" in ask["rules"]


def test_reviews_only_when_given(ask):
    ask["optional"] = True
    with pytest.raises(ValueError, match="그대로 옮기지 않음"):
        generate(TAX)
    spec = generate(f"{TAX}. {REVIEWS}")["spec"]
    assert [b["type"] for b in spec["blocks"]] == FULL[:6] + ["GuideReviews"] + FULL[6:]
    PAGE.validate_python(spec)


def test_guide_never_gets_a_menu_board(ask):
    names = [x["type"] for x in template.plan(HOME + ". 가격표: 도배 20만 원, 장판 30만 원, 조명 5만 원", "interior_remodeling")]
    assert "MenuBoard" not in names


def test_refused_parts_and_photos(ask):
    names = [x["type"] for x in template.plan(TAX + ". 비교는 빼줘", photos.match(TAX)[0])]
    assert "GuideCompare" not in names
    spec = generate(HOME + ", 사진 없이")["spec"]
    assert "asset_" not in json.dumps(spec) and [v["kind"] for v in rows(spec)] == ["none"] * 3


@pytest.mark.parametrize("request_text", ["인테리어 디자인 수업 소개", "세무사 시험 강의 홈페이지"])
def test_lessons_use_the_photo_template(request_text):
    topic = next(iter(photos.match(request_text)), None)
    assert topic in template.DATA["guideTopics"]
    assert template.pick(topic, request_text) == template.SET
    assert template.color(topic, request_text) != parts.GUIDE["color"]
    assert "HeroPicks" not in [x["type"] for x in template.plan(request_text, topic)]


@pytest.mark.parametrize("request_text", [TAX, HOME])
def test_cards_point_at_rows_and_buttons_count(ask, request_text):
    spec = generate(request_text)["spec"]
    ids = [b["id"] for b in spec["blocks"] if b["type"] == "GuideRow"]
    hero = spec["blocks"][1]
    assert [c["row"] for c in hero["props"]["cards"]] == ids
    assert {b["type"] for b in spec["blocks"] if has_button(b)} == {"HeroPicks", "GuideRow", "GuideCompare", "GuideBand"}
    assert '"row":' not in ask["rules"]
    new = deepcopy(hero["props"])
    new["title"] = "새 제목"
    for card in new["cards"]:
        del card["row"]
    ask["answer"] = {"changes": [{"op": "replace", "id": hero["id"], "section": {"type": "HeroPicks", "variant": "cards", "props": new}}]}
    changed = edit(spec, "첫 화면 제목을 새로 써줘", hero["id"])["spec"]["blocks"][1]["props"]
    assert changed["title"] == "새 제목" and [c["row"] for c in changed["cards"]] == ids


def test_configured_topics():
    known = photos.inventory()["topics"]
    data = template.DATA
    assert set(data["coinTopics"]) <= set(data["guideTopics"]) <= set(known)
    assert not set(data["guideTopics"]) & set(data["menuTopics"])


def test_saved_page_can_be_edited_by_hand(ask):
    spec = generate(TAX)["spec"]
    new = deepcopy(spec)
    new["blocks"][2], new["blocks"][5] = new["blocks"][5], new["blocks"][2]
    new["blocks"][1]["props"]["notice"]["title"] = "새 안내"
    new["blocks"][3]["props"]["link"]["label"] = "물어보기"
    new["blocks"][4]["background"] = "tint"
    del new["blocks"][6]
    assert within_edits(spec, new)
    assert not within_edits(spec, {**spec, "set": "photo"})


def test_chat_edit_keeps_the_template(ask):
    spec = generate(TAX)["spec"]
    row = spec["blocks"][2]
    ask["answer"] = {"changes": [{"op": "replace", "id": row["id"], "section": {
        "type": "GuideRow", "variant": "row", "props": {**row["props"], "title": "새 제목이에요"}}}]}
    new = edit(spec, "첫 설명 줄의 제목을 새로 써줘", row["id"])["spec"]
    PAGE.validate_python(new)
    assert new["blocks"][2]["props"] == {**row["props"], "title": "새 제목이에요"}
    assert [b for i, b in enumerate(new["blocks"]) if i != 2] == [b for i, b in enumerate(spec["blocks"]) if i != 2]
    offered = set(re.findall(r'"const": "([A-Z]\w+)"', ask["rules"]))
    assert offered <= set(parts.GUIDE["order"])
    ask["answer"] = {"changes": [{"op": "add", "after": row["id"], "section": {"type": "ContactBand", "variant": "plain", "props": {
        "title": "문의", "description": "물어보세요.", "button": {"label": "문의하기", "action": "open-apply"}}}}]}
    with pytest.raises(ValueError, match="안내형에 쓸 수 없는 섹션"):
        edit(spec, "상담 띠를 추가해줘")


def test_renderer_draws_every_section():
    code = (ROOT / "packages/renderer/section-page.js").read_text("utf8")
    drawn = code.split("const guideDraw = {")[1].split("\n};")[0]
    assert set(re.findall(r"^  (\w+):", drawn, re.MULTILINE)) == set(parts.GUIDE["order"])
    assert f'GUIDE_COLOR = "{parts.GUIDE["color"]}"' in code
    lengths = (ROOT / "apps/studio/public/sections/lengths.js").read_text("utf8")
    assert all(f'"{name}":' in lengths for name in parts.GUIDE["sections"])
    for art in parts.GUIDE["sections"]["GuideRow"]["props"]["visual"]["anyOf"][1]["properties"]["art"]["enum"]:
        assert (ROOT / f"apps/studio/public/sections/graphics/{art}.png").is_file()
