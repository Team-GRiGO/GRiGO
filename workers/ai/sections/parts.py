"""AI가 쓴 섹션 페이지를 다듬고 검사한다. 사진을 채우고, 없는 메뉴와 지어낸 내용을 거른다.

사이트 이름, 로고, 안내문, 사업자 정보를 넣는 입력 칸이 아직 없어서 AI가 요청에서 옮긴다. 강좌 ID는 코드가 붙인다.
"""

import re
from functools import lru_cache
from pathlib import Path

from packages.sitespec import SITE_NAME

from . import legacy
from .components.build import FOOTERS, HEADERS, NOT_SECTIONS, find_targets, load_json

COMPONENTS = Path(__file__).resolve().parent / "components"
GUIDE = load_json(Path(__file__).with_name("guide.json"))  # 안내형 템플릿
PREFIX = "asset_stock_"  # 공용 사진 ID의 앞부분

RULES = """

## 헤더, 첫 화면, 푸터
- siteName에는 운영자가 준 사이트나 단체 이름을 쓰고, 없으면 강좌명을 짧게 쓰세요. logo에는 운영자가 로고라고 올린 이미지만 쓰세요.
- HeroFull과 HeroScreen의 두 줄은 이어 읽으면 한 문장이 되게 쓰고, 둘째 줄에 강좌명이나 핵심 낱말을 두세요. HeroStats와 HeroCenter의 title에는 강좌명을 넣으세요. HeroBrand는 siteName이 크게 보이니 title에는 무엇을 배우는지 쓰세요.
- 헤더 메뉴에는 이 페이지의 본문 섹션을 나온 순서대로 넣으세요. LogoMarquee, PhotoStrip, CtaBanner는 메뉴에 넣을 수 없어요.
- HeroFull과 HeroScreen의 secondaryButton은 이 페이지의 다른 섹션으로 보내세요. 실제로 배치한 섹션만 선택하세요.
- theme은 모서리 모양이에요. 요청에 모서리나 분위기에 대한 말이 없으면 clean-blue(둥근 모서리)를 쓰세요.
- FeatureCards에는 방문자가 겪을 만한 고민 세 가지를 쓰세요. 결과나 효과를 약속하지 마세요.
- 푸터 links는 운영자가 따로 말하지 않으면 terms, privacy, refund를 모두 넣으세요.

## 운영자가 준 자료
- 운영자가 제목, 설명, 버튼에 쓸 문장을 이미 써 주었고 칸에 들어가면 고치지 말고 그대로 쓰세요. 이때는 랜딩페이지 문구 규칙보다 우선해요. 길어서 줄일 때도 기간, 요일, 시간, 장소, 강사, 대상 같은 사실은 빠뜨리지 마세요.
- 후기, 이름, 별점, 숫자 카드의 숫자, 안내문, 사업자 정보, 강좌명은 받은 표기를 한 글자도 바꾸지 말고 옮기세요. 길면 이어진 일부만 옮기세요. 받은 것이 없으면 그 항목이나 섹션을 빼세요.
- ReviewCards의 후기에는 이름과 별점이 모두 있어야 해요. 둘 중 하나라도 받지 못한 후기는 넣지 말고 reason에 알리세요.
- 숫자 카드(stats)는 네 장이 한 묶음이에요. 숫자 네 개와 후기 한 줄을 모두 받았을 때만 넣고, 모자라면 무엇이 모자란지 reason에 알리세요. 쓸 사진이 없으면 photo.image는 null로 두세요.
- ScheduleList의 period와 NoticeList의 date만은 서버 대신 옮겨 쓰세요. 운영자가 연도까지 준 날짜만 2027.01.09처럼 쓰고, 연도를 모르면 null로 두고 받은 날짜를 description에 그대로 쓰세요.
- 강좌 ID는 서버가 붙여요. 운영자가 서로 다른 수업을 둘 이상 말했으면 ClassCards에 하나씩 담으세요. headColor는 1, 2, 3을 차례로 쓰세요.
- 같은 내용을 여러 섹션에 되풀이하지 마세요. 섹션마다 그 수업의 다른 면을 쓰세요.

## 사진
- 이미지가 있으면 첫 화면에 먼저 쓰고(HeroStats와 HeroBrand는 visual을 photo로), 남은 것은 숫자 카드의 사진, CtaBanner 순서로 쓰세요. 같은 사진을 두 번 쓰지 마세요.
- 숫자 카드 배경(covers)과 ClassCards의 photo에는 운영자가 올린 사진만 쓰세요.
- 예비 사진도 PhotoStrip, AboutSplit, ServiceGrid, PostCards, EventCards, ScheduleList의 사진 칸에 쓸 수 있어요. PhotoStrip의 alt에는 그 사진의 설명을 짧게 옮기세요. ContactBand의 side와 photo는 운영자가 올린 사진이 있거나 띠에 사진을 넣어 달라고 했을 때만 쓰세요.
- "예비 사진"은 다른 곳에서 찍은 참고용이에요. 운영자가 올린 사진을 먼저 쓰고, 새로 올린 사진이 있으면 예비 사진부터 바꾸세요. 첫 화면에는 "첫 화면용"이라고 적힌 예비 사진을 쓰세요. 예비 사진은 로고, 사람, 기관 사례(CaseCards) 자리에 쓰지 말고, 우리 공간, 수강생, 완성 작품이라고 쓰지 마세요."""

# 새 페이지에도 쓰는 자료 규칙.
GIVEN_RULES = "\n".join(x for x in RULES.split("## 운영자가 준 자료\n")[1].split("\n\n")[0].split("\n") if not re.search("ClassCards|네 장이 한 묶음", x))

# These remain editable on their original blocks until stored pages are migrated.
# Keep them out of the template and the instructions for new generations.
LEGACY_SECTIONS = legacy.SECTIONS

# 운영자가 준 글에 그대로 있어야 하는 칸. 지어낸 후기와 실적을 막는다.
VERBATIM = {
    "FactCards": ["items.value"],
    "AboutSection": ["stats.photo.value", "stats.quote.value", "stats.quote.quote", "stats.accent.value", "stats.dark.value"],
    "ReviewCards": ["cards.name", "cards.text"],
    "ClassCards": ["cards.title", "cards.instructor.name"],
    "LogoMarquee": ["items.alt"],
    "SiteFooter": ["notice", "business"],
    "SiteFooterColumns": ["notice", "business"],
    "HeroStats": ["stats.value"],
    "AboutSplit": ["stats.value"],
    "PostCards": ["cards.title"],
    "EventCards": ["cards.title"],
    "NoticeList": ["items.title", "items.description"],
    "ScheduleList": ["items.title", "items.tags.label"],
    "NewsCards": ["cards.title"],
    "CaseCards": ["cards.text", "cards.name", "cards.field"],
    "GuideReviews": ["quotes.text", "quotes.who"],
}
PEOPLE = {"logo", "avatar", "avatars", "instructor"}  # 예비 사진을 쓰면 남의 로고나 얼굴을 우리 것으로 보이게 하는 칸


@lru_cache(1)
def catalog():
    data = load_json(COMPONENTS / "catalog.json")
    data["properties"]["siteName"] = {"type": "string", "minLength": 1, "maxLength": 20, "pattern": SITE_NAME, "description": "사이트나 단체 이름"}
    props = lambda name: data["$defs"][name]["properties"]["props"]["properties"]
    for name, field in (("SiteHeader", "logo"), ("SiteHeaderCta", "logo"), *((name, field) for name in FOOTERS for field in ("notice", "business"))):
        del props(name)[field]["x-owner"]
    for name, field, about in (("ScheduleList", "period", "연도까지 받은 기간. 2027.01.09 ~ 2027.01.30처럼 쓴다"), ("NoticeList", "date", "연도까지 받은 날짜. 2027.01.05처럼 쓴다")):
        node = props(name)["items"]["items"]["properties"][field]
        del node["x-owner"]
        node["description"] = about
    props("ClassCards")["cards"]["items"]["properties"]["courseId"]["x-owner"] = "server"
    return add_guide(data)


def add_guide(data):
    """안내형 섹션을 카탈로그에 더한다. 고정한 컴포넌트 버전의 카탈로그에는 없다."""
    defs, closed = data["$defs"], {"additionalProperties": False}
    for name, x in GUIDE["sections"].items():
        defs[name] = {
            "type": "object", "description": x["description"],
            "properties": {
                "id": {"$ref": "#/$defs/ElementId", "x-owner": "server"}, "type": {"const": name},
                "variant": {"type": "string", "enum": [x["variant"]]},
                "props": {"type": "object", "properties": x["props"], "required": x["required"], **closed},
            },
            "required": ["id", "type", "variant", "props"], **closed,
        }
        defs["Section"]["anyOf"].append({"$ref": f"#/$defs/{name}"})
    defs["SectionTarget"]["enum"] += GUIDE["targets"]
    data["properties"]["set"]["enum"].append("guide")
    return data


def menu_limits(kind):
    return catalog()["$defs"][kind]["properties"]["props"]["properties"]["menu"]


NO_BUTTON = {"label": "", "target": "none"}
MARKED = {"StepCards": "steps", "ServiceRows": "rows", "PlusCards": "cards", "QuickLinks": "links"}
LINKED = {"ServiceRows": "rows", "PlusCards": "cards", "FocusTabs": "slides", "PhotoPanels": "panels", "MenuCircles": "items"}  # 갈 곳이 없으면 링크만 뺀다


def fill(page):
    """서버가 정하는 값을 채우고, 지운 섹션을 가리키는 메뉴와 버튼을 뺀다."""
    types = {s["type"] for s in page["sections"]}
    for s in page["sections"]:
        p = s["props"]
        ok = types - {s["type"]}  # 자기 자신으로 가는 버튼은 눌러도 그대로다
        if s["type"] == "AboutSection" and "stats" in p:
            p["stats"]["photo"].setdefault("image", None)  # 사진이 없다는 null은 provider가 다른 null과 함께 지운다
        if s.get("variant") == "marquee" and s["type"] == "ReviewCards" and len(p["cards"]) < 4:
            s["variant"] = "carousel"  # 흐르는 띠는 후기가 4개부터다
        if s["type"] == "LogoMarquee" and not 5 <= len(p["items"]) <= 6:  # 5~6개는 흘러도 멈춰도 된다
            s["variant"] = "still" if len(p["items"]) < 5 else "marquee"
        if s["type"] == "CategoryCards" and not all(c.get("icon") for c in p["cards"]):  # 일부 카드에만 있으면 빠뜨린 것처럼 보인다
            for card in p["cards"]:
                card.pop("icon", None)
        if s["type"] in LEGACY_SECTIONS:
            legacy.clean(s, ok)
        if s["type"] == "FeatureCards":
            if p["heading"].get("button", {}).get("target") not in ok:
                p["heading"].pop("button", None)
            for card in p["cards"]:
                if card["mark"]["kind"] == "arrow" and card["mark"]["target"] not in ok:
                    card["mark"] = {"kind": "icon", "icon": "check_circle"}
        if s["type"] == "StepCards" and s["variant"] == "stagger" and len({c["visual"]["kind"] for c in p["steps"]}) > 1:
            for card in p["steps"]:
                card["visual"] = {"kind": "color"}
        marked = p.get(MARKED.get(s["type"]), [])
        if s.get("variant") != "stagger":  # 아이콘은 모두 넣거나 모두 뺀다
            cards = marked
            if any(c["mark"]["kind"] == "none" for c in cards):
                for card in cards:
                    card["mark"] = {"kind": "none"}
        if s["type"] == "ContactBand":  # 사진은 side와 photo에만 있다
            if s["variant"] not in ("side", "photo"):
                p.pop("image", None)
            elif "image" not in p:
                s["variant"] = "talk"
        if s["type"] == "HeroStats" and p["accent"] not in p["title"]:
            p["accent"] = ""
        if "target" in p.get("heading", {}).get("button", {}) and s["type"] != "FeatureCards":  # 넘기는 카드의 제목 옆 버튼은 뺄 수 없어 비워 둔다
            button = p["heading"]["button"]
            if button["target"] not in ok | {"open-apply"} or not button["label"]:
                p["heading"]["button"] = dict(NO_BUTTON)
        for card in p.get(LINKED.get(s["type"]), []):
            if card["target"] not in ok | {"open-apply"}:
                card["target"] = "none"
        if s["type"] == "ServiceRows" and (p["button"]["target"] not in ok | {"open-apply"} or not p["button"]["label"]):
            p["button"] = dict(NO_BUTTON)
        if s["type"] == "ServiceGrid" and (p["lead"]["button"]["target"] not in ok | {"open-apply"} or not p["lead"]["button"]["label"]):
            p["lead"]["button"] = dict(NO_BUTTON)
        if s["type"] in ("NewsCards", "TopicCards", "WorkCards", "ServiceTabs", "PostCards", "EventCards", "NoticeList", "ScheduleList", "ServiceGrid"):
            for card in [c for t in p.get("tabs", []) for c in t["items"]] or p.get("cards") or p.get("items") or p["tiles"]:
                if card["target"] not in ok | {"open-apply"}:
                    card["target"] = "none"
        if s["type"] in ("LinkCards", "QuickLinks"):  # 이동하려고 두는 카드라 갈 곳이 없으면 카드를 뺀다
            key = "cards" if s["type"] == "LinkCards" else "links"
            p[key] = [c for c in p[key] if c["target"] in ok | {"open-apply"}]
        if s["type"] == "SiteFooterColumns":
            for column in p["columns"]:
                column["links"] = [x for x in column["links"] if x["target"] in types | {"terms", "privacy", "refund"}]
            p["columns"] = [c for c in p["columns"] if c["links"]]
        for m in p.get("menu", []):
            if "children" in m:
                m["children"] = [c for c in m["children"] if c["target"] in types]
                if m["children"] and m["target"] not in [c["target"] for c in m["children"]]:
                    m["target"] = m["children"][0]["target"]
        if s["type"] == "SiteHeaderPill":
            s["variant"] = "dropdown" if any(m.get("children") for m in p["menu"] if m["target"] in types) else "basic"
        if s["type"] == "ClassCards":
            for i, card in enumerate(p["cards"], 1):
                card.setdefault("courseId", f"course_{i:03}")
        if s["type"] in FOOTERS and "siteName" in page:
            p.setdefault("copyright", f"© {page['siteName']}. All rights reserved.")
        if s["type"] == "HeroBrand":
            p.setdefault("social", [])  # 꼭 있어야 하는데 AI에게는 맡기지 않는 칸이다. 소셜 링크를 받는 곳이 아직 없다
        if "menu" in p:
            p["menu"] = [m for m in p["menu"] if m["target"] in types][:menu_limits(s["type"])["maxItems"]]
        if s["type"] == "SiteHeaderMenu" and (len(p["menu"]) < 2 or not any(m.get("children") for m in p["menu"])):  # 펼칠 것이 없으면 기본 헤더다
            s.update(type="SiteHeader", variant="menu")
            for m in p["menu"]:
                m.pop("children", None)
        if p.get("secondaryButton", {}).get("target", "HeroFull") not in types:
            p.pop("secondaryButton", None)
    return page


MENU = {"AboutSection": "소개", "FeatureCards": "이런 고민", "CategoryCards": "배우는 내용", "ClassCards": "수업 목록", "ReviewCards": "수강 후기",
                  "NewsCards": "소식", "ServiceTabs": "수업 분야", "TopicCards": "주제", "LinkCards": "바로 가기", "WorkCards": "작업 보기", "CaseCards": "기관 사례", "ContactBand": "신청 안내",
        "AboutSplit": "소개", "ItemCards": "하는 일", "ServiceGrid": "수업 방식", "StepCards": "수업 단계", "PostCards": "읽을거리", "EventCards": "행사",
        "NoticeList": "공지", "ScheduleList": "일정", "ServiceRows": "수업 안내", "PlusCards": "이어 듣기", "FocusTabs": "과정", "PhotoPanels": "주제", "QuickLinks": "바로 가기", "MenuCircles": "자주 찾기", "ServiceBand": "자료실",
        "MenuBoard": "메뉴", "PriceCards": "가격", "PlaceInfo": "오시는 길", "FaqList": "질문",
        "GuideRow": "서비스", "GuideCompare": "비교", "GuideReviews": "이용 후기", "GuideBand": "신청 안내"}


def menu_label(target, default=None):
    return MENU.get(target, legacy.MENU.get(target, default))


def fit_label(name, kind):
    """펼침 메뉴 헤더는 이름이 4자까지라 "수강 후기"를 "후기"로 줄인다."""
    return name if len(name) <= menu_limits(kind)["items"]["properties"]["label"]["maxLength"] else name.split()[-1]


def short_menu(page, request):
    """AI가 지은 메뉴 이름이 한도를 넘으면 정해진 이름으로 바꾼다. 한 글자 때문에 페이지를 버리지 않는다. 운영자가 메뉴 이름을 정했으면 두고 검사에 맡긴다."""
    kind = page["sections"][0]["type"]
    for item in page["sections"][0]["props"].get("menu", []):
        if len(item["label"]) > menu_limits(kind)["items"]["properties"]["label"]["maxLength"] and not ("메뉴" in request and item["label"] in request):
            item["label"] = fit_label(menu_label(item["target"], item["label"]), kind)
    return page


# ---------------------------------------------------------------- 페이지 검사 (순서와 개수는 build.page_rules가 본다)
def place(section):
    """헤더는 맨 위, 푸터는 맨 아래."""
    return -1 if section["type"] in HEADERS else section["type"] in FOOTERS


def guide_rules(page):
    """안내형 페이지의 순서와 이동할 곳. 컴포넌트의 page_rules는 안내형을 모른다."""
    types = [s["type"] for s in page["sections"]]
    out = []
    if types[:2] != ["SiteHeader", "HeroPicks"] or types[-1] != "SiteFooter" or any(types.count(x) > 1 for x in types if x != "GuideRow"):
        out.append("안내형은 SiteHeader, HeroPicks로 시작해 SiteFooter로 끝나고, GuideRow만 여러 번 쓴다")
    if other := set(types) - set(GUIDE["order"]):
        out.append("안내형에 쓸 수 없는 섹션: " + ", ".join(sorted(other)))
    for target in find_targets([s["props"] for s in page["sections"]]):
        if target not in NOT_SECTIONS and target not in types:
            out.append(f"이동할 섹션이 페이지에 없다 ({target})")
    return out


def values(node, path):
    """점으로 이은 경로의 값을 모두 꺼낸다. 목록은 칸마다 본다."""
    if isinstance(node, list):
        return [v for x in node for v in values(x, path)]
    if not path:
        return [node]
    return values(node[path[0]], path[1:]) if isinstance(node, dict) and path[0] in node else []


def people_photos(node):
    """로고와 사람 자리에 쓴 이미지."""
    if isinstance(node, list):
        return "".join(map(people_photos, node))
    if not isinstance(node, dict):
        return ""
    return "".join(str(v) if k in PEOPLE else people_photos(v) for k, v in node.items())


def squeeze(value):
    return re.sub(r"[\W_]", "", value)


def errors(page, facts):
    out, given = [], squeeze(facts)
    for s in page["sections"]:
        for path in VERBATIM.get(s["type"]) or legacy.VERBATIM.get(s["type"], []):
            for value in values(s["props"], path.split(".")):
                pieces = re.split(r"[,\n/|]", value) if path == "business" else [value]
                out += [f"{s['type']}: 운영자가 준 글을 그대로 옮기지 않음 ({x.strip()[:40]!r}). 준 글이 없으면 뺀다"
                        for x in pieces if squeeze(x) not in given]
        if PREFIX in (str(s["props"]) if s["type"] in ("LogoMarquee", "CaseCards") else people_photos(s["props"])):
            out.append(f"{s['type']}: 로고, 사람, 기관 사례 자리에는 예비 사진을 쓸 수 없다. 운영자가 올린 사진이 없으면 뺀다")
    return out
