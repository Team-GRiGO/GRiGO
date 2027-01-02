"""새 페이지의 템플릿(사진형, 안내형). 섹션 순서, 사진 자리, 색을 코드가 정하고 AI는 글만 쓴다. 같은 요청이면 늘 같은 구성과 모양이 나온다.

템플릿은 업종으로 고른다. 업종마다 쓰는 템플릿, 색, 그림은 looks.json에 둔다.
사진형의 순서와 조건은 컴포넌트 카탈로그의 x-sets, 안내형은 guide.json이 원본이다.
"""

import re
from itertools import cycle, islice
from pathlib import Path

from . import compose, parts
from .components.build import load_json

SET = "photo"  # 안내형으로 정하지 않은 모든 업종
GUIDE = "guide"
THEME = "clean-blue"  # 모서리 모양. 시안과 같은 값이다
DATA = load_json(Path(__file__).with_name("looks.json"))
# 배치를 하나로 정한다. 적지 않은 섹션은 카탈로그의 첫 배치를 쓴다. 상담 띠는 사진을 넣을 때 photo로 바꾼다.
VARIANTS = {"ContactBand": "plain"}
FRAME = {"SiteHeader", "HeroStats", "SiteFooter"}
REFUSABLE = {**compose.FREE, **compose.GIVEN, "PriceCards": "가격|요금|수강료|이용료", "PlaceInfo": "오시는 ?길|위치|지도|약도", "FaqList": "자주 ?묻는|질문|FAQ", "MenuBoard": "메뉴판|가격표|(?<!상단 )메뉴(?!바)", "GuideCompare": "비교", "GuideReviews": compose.GIVEN["ReviewCards"]}
LESSON = re.compile("수업|강의|강좌|교육|클래스|학원|배우")
NO_PHOTO = re.compile("사진 ?(은|을|이|도)? ?(없이|없는(?!데)|필요 ?없|빼(?! ?지)|안 ?넣|(넣|쓰)지 ?(마|말|않))")


def rule():
    return parts.catalog()["x-sets"][SET]


def pick(topic, request=""):
    """업종에 맞는 템플릿. 그 업종을 가르치는 수업이면 사진형을 쓴다."""
    return GUIDE if topic in DATA["guideTopics"] and not LESSON.search(request) else SET


def color(topic, request=""):
    """업종에 맞는 시안 색. 화면 코드(section-page.js)가 이 값을 보고 나머지 색을 시안대로 넣는다."""
    if pick(topic, request) == GUIDE:
        return parts.GUIDE["color"]
    looks = DATA["looks"]
    return next((x["color"] for x in looks.values() if topic in x["topics"]), looks[DATA["default"]]["color"])


def plan(request, topic):
    """[{type, variant, required}]. 자료가 있어야 쓰는 섹션은 선택 자리라 자료가 없으면 AI가 뺀다. 메뉴판은 받은 메뉴가 없어도 예시로 채운다."""
    if pick(topic, request) == GUIDE:
        return guide_plan(request)
    template, defs = rule(), parts.catalog()["$defs"]
    board = "MenuBoard" in template["sections"] and not compose.refused(REFUSABLE["MenuBoard"], request) and (
        bool(re.search("메뉴판|가격표", request)) or topic in DATA["menuTopics"] and not LESSON.search(request))
    skip = set(template["sections"]["MenuBoard"]["replaces"]) if board else {"MenuBoard"}
    skip |= {name for name, words in REFUSABLE.items() if name not in FRAME and compose.refused(words, request)}
    return [
        {"type": name, "variant": VARIANTS.get(name, defs[name]["properties"]["variant"]["enum"][0]),
         "required": not set(template["sections"][name]["needs"]) - {"photos", "menu"}}
        for name in template["order"] if name not in skip
    ]


def guide_plan(request):
    variants = {"SiteHeader": "menu", "SiteFooter": "basic", **{k: v["variant"] for k, v in parts.GUIDE["sections"].items()}}
    return [
        {"type": name, "variant": variants[name], "required": name not in parts.GUIDE["needs"]}
        for name in parts.GUIDE["order"]
        if name not in ("GuideCompare", "GuideReviews") or not compose.refused(REFUSABLE[name], request)
    ]


def settle_guide(page, topic):
    coins = topic in DATA["coinTopics"]
    rows = [s["id"] for s in page["sections"] if s["type"] == "GuideRow"]
    for s in page["sections"]:
        p = s["props"]
        if s["type"] == "SiteHeader":  # 설명 줄은 세 개라 같은 곳으로 가는 메뉴가 겹칠 수 있다
            p["menu"] = list({m["target"]: m for m in reversed(p["menu"])}.values())[::-1]
        if s["type"] == "HeroPicks":
            p["coins"] = coins
            for card, row in zip(p["cards"], rows):  # 줄을 옮기거나 지워도 카드가 제 설명 줄을 가리킨다
                card["row"] = row
        if s["type"] == "SiteFooter":
            p["links"] = ["terms", "privacy", "refund"]
    arts = iter(parts.GUIDE["sections"]["GuideRow"]["props"]["visual"]["anyOf"][1]["properties"]["art"]["enum"] if coins else ())
    for i, s in enumerate(s for s in page["sections"] if s["type"] == "GuideRow"):
        art = next(arts, None) if i else None  # 첫 줄은 사진 자리다
        s["props"]["visual"] = {"kind": "art", "art": art} if art else {"kind": "none"}
    return page


def settle(page, topic=None):
    """템플릿이 보여 주지 않는 칸을 비우고, 코드가 정하는 값을 넣는다."""
    if page["set"] == GUIDE:
        return settle_guide(page, topic)
    types = {s["type"] for s in page["sections"]}
    icons = rule().get("statIcons", {})
    for s in page["sections"]:
        p, kind = s["props"], s["type"]
        if kind == "SiteHeader":
            p["menu"] = p["menu"][:rule()["sections"][kind]["menuMax"]]
        if kind in ("ItemCards", "AboutSplit"):
            p["label"] = ""
        if kind == "HeroStats":
            p.update(accent="", social=[], visual={"kind": "color"})
            for stat in p["stats"]:
                stat.pop("icon", None)
                if icon := next((x for x in ("calendar", "group") if any(w in stat["label"] for w in icons.get(x, []))), None):
                    stat["icon"] = icon
        if kind == "AboutSplit":
            p["photo"] = {"kind": "none"}
            for stat in p["stats"]:
                stat["description"] = ""
        if kind == "ItemCards":
            for card in p["cards"]:
                card["visual"] = {"kind": "none"}
        if kind == "MenuBoard":
            for group in p["groups"]:
                group["visual"] = {"kind": "none"}
        if kind == "StepCards":
            for step in p["steps"]:
                step["mark"] = {"kind": "none"}
        if kind == "ScheduleList":
            p["heading"]["button"] = dict(parts.NO_BUTTON)
            for item in p["items"]:
                item.update(target="none", visual={"kind": "none"})
        if kind == "ReviewCards":
            p["cards"] = p["cards"][:rule()["sections"][kind]["max"]]
            for card in p["cards"]:
                card.pop("avatar", None)
        if kind == "SiteFooter":
            p["links"] = ["terms", "privacy", "refund", *(x for x in rule()["sections"][kind]["links"] if x in types)]
    return page


def fill_photos(page, photos):
    """사진 자리를 모두 채운다. 모자라면 다시 쓰고, 나란한 자리에는 되도록 다른 사진을 둔다. 사진이 없으면 글만 둔다."""
    if not photos:
        return page
    ready = list(photos)

    def first(use):
        return sorted(ready, key=lambda k: use not in photos[k])  # 쓰임이 맞는 사진부터

    cards = cycle(first("카드용"))
    rows = cycle(first("소개용"))
    for s in page["sections"]:
        p, kind = s["props"], s["type"]
        if kind == "GuideRow" and p["visual"]["kind"] == "none":
            p["visual"] = {"kind": "photo", "image": next(rows)}
        if kind == "GuideCompare":
            for card in p["cards"]:
                card["image"] = next(cards)
        if kind in ("ItemCards", "MenuBoard"):
            for card in p["cards" if kind == "ItemCards" else "groups"]:
                card["visual"] = {"kind": "photo", "image": next(cards)}
        if kind == "AboutSplit" and not p["stats"]:
            p["photo"] = {"kind": "photo", "image": first("소개용")[0]}
        if kind == "ContactBand":
            s["variant"] = "photo"
            p["image"] = first("신청 띠용")[0]
        if kind == "HeroStats":
            main = first("첫 화면용")[0]
            sides = cycle([k for k in ready if k != main] or [main])
            p["visual"] = {"kind": "strip", "image": main, "sides": list(islice(sides, 4))}
    return page
