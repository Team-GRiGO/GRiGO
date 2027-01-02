"""새 페이지는 템플릿대로 나온다. 구성과 모양을 무작위로 뽑지 않고, AI는 색을 바꾸지 못한다."""

import json
import re
from copy import deepcopy
from itertools import pairwise

import pytest

from packages.sitespec import PAGE, ROOT, NotPageRequest

pytest.importorskip("workers.ai.sections.components.build", reason="private components missing")

from workers.ai import provider
from workers.ai.sections import parts, photos, template
from workers.ai.sections.edit import usable
from workers.ai.sections.generate import generate, page_errors, to_page

MENU = ". 아메리카노 4,500원, 라떼 5,500원, 케이크 7천 원"
CAFE, CODING, LAW = "동네 카페 홈페이지 만들어줘", "코딩 수업 소개 페이지", "변호사 사무실 홈페이지"


def types(request):
    return [x["type"] for x in template.plan(request, next(iter(photos.match(request)), None))]


def text(title):
    return {"title": title, "description": "처음 오셔도 편하게 이용할 수 있어요."}


PROPS = {
    "SiteHeader": {"menu": [{"label": "소개", "target": "AboutSplit"}]},
    "HeroStats": {**text("편하게 들러 주세요"), "accent": "편하게", "button": {"label": "자세히 보기", "action": "open-apply"},
                  "visual": {"kind": "color"}, "stats": [], "social": []},
    "ItemCards": {"label": "하는 일", "title": "이런 일을 해요", "cards": [{**text(x), "visual": {"kind": "none"}} for x in ("하나", "둘", "셋")]},
    "MenuBoard": {"heading": text("메뉴"), "groups": [
        {"title": x, "visual": {"kind": "none"}, "items": [{"title": "예시 메뉴", "description": "", "amount": ""}]} for x in ("커피", "음료", "디저트")]},
    "AboutSplit": {"label": "소개", "title": "한 분씩 천천히 도와드려요.", "body": "", "photo": {"kind": "none"}, "stats": []},
    "StepCards": {"heading": text("이렇게 진행해요"), "steps": [
        {**text(x), "mark": {"kind": "none"}, "headColor": i} for i, x in enumerate(("문의하기", "살펴보기", "시작하기"), 1)]},
    "ContactBand": {**text("궁금한 점이 있나요?"), "button": {"label": "자세히 보기", "action": "open-apply"}},
    "SiteFooter": {"links": ["terms"]},
}


@pytest.fixture
def ask(monkeypatch):
    sent = {}
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")

    def fake(rules, message, check, *_):
        sent.update(rules=rules, message=message)
        wanted = re.findall(r"필수: (\w+)\(([\w-]+)\)", message)
        page = {"siteName": "모두의 가게", "sections": [
            {"type": name, "variant": variant, "props": deepcopy(PROPS[name])} for name, variant in wanted], **sent.get("extra", {})}
        page = sent.get("edit", lambda x: x)(page)
        content = [{"text": json.dumps(page, ensure_ascii=False)}]
        return check(json.dumps({"stopReason": "end_turn", "output": {"message": {"content": content}}}).encode())

    monkeypatch.setattr(provider, "ask", fake)
    return sent


def test_order_follows_the_catalog():
    order = parts.catalog()["x-sets"]["photo"]["order"]
    for request in (CAFE, CODING, LAW, "동아리 소개"):
        names = types(request)
        assert names == [x for x in order if x in names]
        assert {"ItemCards", "MenuBoard"} & set(names) and not {"ItemCards", "MenuBoard"} <= set(names)


@pytest.mark.parametrize("request_text, board", [
    (CAFE + MENU, True), ("동네 식당 소개" + MENU, True), ("미용실 가격표를 보여줘. 커트 2만 원, 펌 8만 원, 염색 7만 원", True),
    (CAFE, True), ("동네 식당 소개", True), ("미용실 가격표를 보여줘", True),  # 받은 메뉴가 없으면 예시로 채운다
    ("제빵 원데이 클래스" + MENU, False), ("카페 학원" + MENU, False), (CODING, False), ("동네 카페, 메뉴판은 빼줘" + MENU, False),
    ("동네 카페 소개, 메뉴는 빼줘", False), ("동네 카페, 메뉴 없이 소개만", False),
])
def test_menu_board(request_text, board):
    names = types(request_text)
    assert ("MenuBoard" in names) is board and ("PriceCards" in names) is not board


def test_refused_sections_are_left_out():
    assert "ReviewCards" in types(CODING)
    assert not {"ReviewCards", "StepCards"} & set(types(CODING + ". 후기는 빼줘. 단계 안내는 필요 없어"))
    kept = types(CODING + ". 문의는 부담 없이 전화 주세요. 가격은 부담 없이 1회 2만 원")
    assert {"ContactBand", "PriceCards"} <= set(kept)


@pytest.mark.parametrize("request_text, color", [
    (CAFE, "#F04A00"), ("동네 식당 소개", "#F04A00"), (CODING, "#0E1116"), (LAW, "#1A3DFF"),
    ("동물병원 소개", "#1A3DFF"), ("동아리 소개", "#0E1116"), ("세무사 사무실 홈페이지", "#3182F6"), ("인테리어 업체 소개", "#3182F6"),
])
def test_color_by_topic(request_text, color):
    assert template.color(next(iter(photos.match(request_text)), None)) == color


def test_every_configured_topic_exists_once():
    known = photos.inventory()["topics"]
    listed = [t for x in template.DATA["looks"].values() for t in x["topics"]]
    assert len(listed) == len(set(listed)) and set(listed) | set(template.DATA["menuTopics"]) <= set(known)


def test_renderer_knows_every_color():
    code = (ROOT / "packages/renderer/section-page.js").read_text("utf8")
    known = code.split("const PHOTO_LOOKS = {")[1].split("\n};")[0]
    assert set(re.findall(r'^  "(#[0-9A-F]{6})":', known, re.MULTILINE)) == {x["color"] for x in template.DATA["looks"].values()}


@pytest.mark.parametrize("request_text", [CAFE, CAFE + MENU, CODING, LAW, "동아리 소개", "초등 영어 학원"])
def test_same_request_gives_the_same_filled_page(ask, request_text):
    first = generate(request_text)["spec"]
    assert all(generate(request_text)["spec"] == first for _ in range(20))
    PAGE.validate_python(first)
    assert first["set"] == "photo" and not {"font", "fill", "space"} & set(first)
    blocks = {b["type"]: b for b in first["blocks"]}
    hero = blocks["HeroStats"]["props"]
    assert hero["visual"]["kind"] == "strip" and len(hero["visual"]["sides"]) == 4 and hero["accent"] == ""
    assert blocks["ContactBand"]["variant"] == "photo" and blocks["AboutSplit"]["props"]["photo"]["kind"] == "photo"
    cards = blocks["MenuBoard"]["props"]["groups"] if "MenuBoard" in blocks else blocks["ItemCards"]["props"]["cards"]
    used = [c["visual"]["image"] for c in cards]
    assert all(a != b for a, b in pairwise(used))
    images = dict.fromkeys(re.findall(r"asset_[\w-]+", str(first)), "")
    # 시안의 주황은 흰 바탕 대비가 4.5보다 낮다. 확정한 색이라 이 한 가지만 다르다.
    assert all(e.startswith("brandColor") for e in page_errors(to_page(first), request_text, images))


def test_ai_cannot_choose_the_look(ask):
    plain = generate(CODING)["spec"]
    ask["extra"] = {"brandColor": "#FF00FF", "font": "jua", "theme": "bold-mono", "fill": "solid", "space": "wide"}
    assert generate(CODING)["spec"] == plain
    assert generate(CODING + ". 파란색으로 해줘")["spec"]["brandColor"] == plain["brandColor"]
    form = json.loads(ask["rules"].rsplit("\n", 1)[1])
    assert not {"brandColor", "font", "theme"} & (set(form["properties"]) | set(form["required"]))
    assert "asset_stock" not in ask["rules"] + ask["message"]


def test_only_rules_for_this_page_are_sent(ask):
    generate(CODING)
    assert "HeroFull" not in ask["rules"] and "ClassCards" not in ask["rules"]
    assert "StepCards" in ask["rules"]


@pytest.mark.parametrize("words, without", [
    ("사진 없이", True), ("사진 없는 페이지", True), ("사진은 필요 없어", True), ("사진은 빼줘", True), ("사진 넣지 마", True),
    ("사진은 빼지 말고 크게 넣어줘", False), ("올릴 사진 없는데 만들어줘", False), ("사진을 많이 넣어줘", False),
])
def test_no_photo_words(words, without):
    assert bool(template.NO_PHOTO.search(words)) is without


def test_refused_price_list_stays_out():
    assert not {"MenuBoard", "PriceCards"} & set(types("미용실, 가격표는 빼줘" + MENU))


def test_example_menu_has_no_made_up_price(ask):
    spec = generate(CAFE)["spec"]
    board = next(b["props"] for b in spec["blocks"] if b["type"] == "MenuBoard")
    assert all(item["amount"] == "" for group in board["groups"] for item in group["items"])
    assert "MenuBoard에 넣을 메뉴를 받지 못했으면" in ask["rules"]

    def price(page):
        next(s for s in page["sections"] if s["type"] == "MenuBoard")["props"]["groups"][0]["items"][0]["amount"] = "4,500원"
        return page

    ask["edit"] = price
    with pytest.raises(ValueError, match="요청에 없는 숫자"):
        generate(CAFE)


def test_missing_sections_can_be_added_later(ask):
    spec = generate(CODING)["spec"]
    assert "PriceCards" not in [b["type"] for b in spec["blocks"]]
    for request, name in (("가격 섹션 추가해줘. 커트 2만 원", "PriceCards"), ("오시는 길을 넣어줘", "PlaceInfo"), ("자주 묻는 질문 추가", "FaqList")):
        assert name in usable(to_page(spec), request)
    assert set(usable(to_page(spec), "다른 섹션을 추가해줘")) <= set(template.rule()["sections"])


def test_rules_use_the_template_limit(ask):
    generate(CODING)
    assert not re.search(r"헤더와 푸터를 포함해 최대 9개", ask["rules"])


def test_no_photo_request_keeps_text_only(ask):
    spec = generate("동네 카페 홈페이지, 사진 없이")["spec"]
    assert "asset_" not in json.dumps(spec)
    assert {b["type"]: b["variant"] for b in spec["blocks"]}["ContactBand"] == "plain"


NOTE = {"id": "photo", "title": "사진 확인", "detail": "선택한 사진을 확인해 주세요.", "required": True}


@pytest.mark.parametrize("notes, kept", [([], []), ([NOTE], [NOTE]), ([{"id": "broken"}], [])])
def test_notes_stay_outside_the_page(ask, notes, kept):
    ask["extra"] = {"notes": notes}
    result = generate(CODING)
    assert result.get("notes", []) == kept and "notes" not in result["spec"]


def test_wrong_answers_are_rejected(ask):
    def change(page, edit):
        edit(page["sections"])
        return page

    for edit in (
        lambda s: s.pop(3),  # 필수 섹션이 빠짐
        lambda s: s.insert(2, s.pop(3)),  # 순서가 바뀜
        lambda s: s[1]["props"].update(description="98765원이에요."),  # 요청에 없는 숫자
    ):
        ask["edit"] = lambda page, edit=edit: change(page, edit)
        with pytest.raises(ValueError):
            generate(CODING)
    # 첨부한 글에 있는 숫자는 받은 사실이다. 마지막 edit이 숫자를 넣는다.
    spec = generate(CODING, files=[("notes.txt", "수강료 98,765원")])["spec"]
    assert spec["blocks"][1]["props"]["description"] == "98765원이에요."
    ask["edit"] = lambda _: {"pageType": "none", "notes": []}
    with pytest.raises(NotPageRequest):
        generate("안녕")
