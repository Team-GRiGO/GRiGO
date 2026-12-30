"""새 페이지의 구성(섹션 종류, 개수, 순서)을 매번 새로 뽑는다. AI를 부르지 않는다. 글은 generate가 쓴다."""

import random
import re
from itertools import pairwise

LOGO = re.compile("로고")
SCREEN = re.compile("(?<!첫 )화면|캡처|스크린샷")  # 공용 사진 설명의 "첫 화면용"은 캡처가 아니다
# 운영자가 준 자료만 싣는 섹션. 그런 말이 있을 때만 자리를 만들고, 자료가 모자라면 AI가 뺀다.
GIVEN = {
    "ClassCards": "(수업|강좌|클래스) ?목록|(여러|다른|[두세네2-9]) ?(가지|개)?의? ?(수업|강좌|클래스)",
    "ScheduleList": "일정|시간표",
    "EventCards": "행사|이벤트|설명회|발표회",
    "PostCards": "읽을거리|블로그|칼럼|글 ?목록",
    "NewsCards": "소식",
    "NoticeList": "공지",
    "CaseCards": "(기관|도입|기업) ?사례",
    "ReviewCards": "후기|리뷰|수강평",
    "ServiceBand": "자료실",
}
# 자료 없이도 쓸 수 있는 섹션. 운영자가 이렇게 말하면 먼저 넣는다.
FREE = {
    "AboutSection": "한 ?문장 소개|큰 문장",
    "AboutSplit": "소개 ?글|공방 소개|브랜드 소개",
    "FeatureCards": "고민|특징|장점",
    "TopicCards": "추천 ?대상|이런 분|누구에게",
    "CategoryCards": "커리큘럼|배우는 (내용|것)|주제별",
    "ServiceTabs": "분야별|탭",
    "ServiceTiles": "아이콘 타일|수업 종류",
    "ServiceGrid": "사진 타일|격자|수업 방식",
    "ItemCards": "하는 일",
    "ToolCards": "도구|준비물|프로그램 소개",
    "WorkCards": "작품|작업물|결과물|포트폴리오|갤러리",
    "StepCards": "단계|순서|절차|진행 ?과정",
    "OverviewBand": "한눈에|요약",
    "ServiceRows": "서비스 안내",
    "PlusCards": "이어지는 (과정|수업)|이어 ?듣",
    "FocusTabs": "과정별",
    "PhotoPanels": "세 ?갈래",
    "LinkCards": "바로 ?가기",
    "QuickLinks": "빠른 ?메뉴",
    "MenuCircles": "자주 ?찾는",
    "PhotoStrip": "사진 ?띠|넓은 사진",
    "CtaBanner": "띠 ?배너|배너",
    "ContactBand": "상담|문의",
}
INTRO = ("AboutSection", "AboutSplit")
LEARN = ("CategoryCards", "ServiceTabs", "ServiceTiles", "ServiceGrid", "ItemCards", "ToolCards", "WorkCards", "StepCards")
MORE = ("ServiceRows", "PlusCards", "FocusTabs", "PhotoPanels")  # 배우는 내용과 비슷해서 함께 센다
CLOSING = ("CtaBanner", "ContactBand")
# 내용이나 모양이 비슷해 한 페이지에 함께 두지 않는다.
RIVALS = (INTRO, CLOSING, ("ServiceGrid", "ServiceTiles"), ("FeatureCards", "TopicCards"), ("CategoryCards", "ServiceTabs", "FocusTabs"),
          ("ItemCards", "ToolCards", "ServiceRows"), ("StepCards", "PlusCards"), ("LinkCards", "QuickLinks", "MenuCircles"), ("OverviewBand", "PhotoPanels"))
SLIDING = {"TopicCards", "WorkCards", "ClassCards", "ReviewCards", "NewsCards", "CaseCards"}  # 옆으로 넘기는 카드
# 카드가 나란히 놓여 비슷해 보이는 섹션. 되도록 이어서 두지 않는다.
CARDS = SLIDING | {"FeatureCards", "CategoryCards", "ServiceGrid", "ServiceTiles", "ItemCards", "ToolCards", "StepCards",
                   "PlusCards", "LinkCards", "EventCards", "PostCards"}
DARK = {"OverviewBand", "PhotoPanels", "FocusTabs", "ContactBand"}  # 어두운 띠
BIG_PHOTO = "큰 사진|사진을? ?크게"
HEROES = {
    "HeroFull": f"꽉 찬 사진|배경 사진|{BIG_PHOTO}",
    "HeroScreen": f"캡처|스크린 ?샷|화면을? ?크게|{BIG_PHOTO}",
    "HeroCenter": "제목만|글자?만|미니멀|사진 ?없(이|는)",
    "HeroStats": (
        r"(?:(?:수료생|수강생|누적)[^.\n\d]{0,8}[\d,]+(?:\.\d+)?\s*만?\s*(?:명|건|회)"
        r"|(?:만족도|재수강률|합격률)[^.\n\d]{0,8}\d+(?:\.\d+)?\s*[%점]"
        r"|경력[^.\n\d]{0,8}\d+\s*년)"
    ),
}
# 사진과 업종에 따라 우선순위만 바꾼다. 네 가지 모두 가능할 때의 비율은 4:3:2:1이다.
PHOTO_FIRST = re.compile("카페|커피|디저트|베이커리|식당|음식점|레스토랑|브런치|맛집|병원|의원|치과|숙소|호텔|공방|포트폴리오")
TEXT_FIRST = re.compile("수업|강의|강좌|교육|학원|클래스|부트캠프|SaaS|소프트웨어|모바일 ?앱", re.IGNORECASE)
MAX = 9  # 상단바와 푸터를 포함한 섹션 수. 카탈로그의 한도와 같다


def pattern(words):
    """이 말을 하면서 빼 달라고 하지 않았는지."""
    return re.compile(rf"({words})(?![^.\n]{{0,10}}(빼|없이|제외|넣지|필요 ?없))")


def refused(words, request):
    return bool(re.search(words, request)) and not pattern(words).search(request)


def fits(name, chosen):
    return name not in chosen and not any(name in pair and set(pair) & set(chosen) for pair in RIVALS)


def in_order(body, closing, strict):
    """읽는 순서가 어색하지 않은지. strict면 카드 섹션이 이어지지 않는지도 본다."""
    if strict and any({a, b} <= CARDS for a, b in pairwise(body)):
        return False
    if any(a in SLIDING and b in SLIDING for a, b in pairwise(body)):
        return False
    if any({a, b} <= DARK for a, b in pairwise([*body, closing])):
        return False
    at = {name: i for i, name in enumerate(body)}
    solid = [name for name in body if name not in GIVEN]
    return (
        all(solid.index(name) < 2 for name in INTRO if name in at)
        and all(at.get(name, 1) > 0 for name in ("LinkCards", "ReviewCards", "CaseCards"))
        and at.get("OverviewBand", 2) > 1
        and at.get("QuickLinks", 0) == 0
    )


def can_be_hero_background(asset_id):
    """받은 컴포넌트에 승인 규칙이 있으면 공용 사진은 승인된 것만 첫 화면 배경으로 쓴다."""
    if not asset_id.startswith("asset_stock_"):
        return True
    from . import parts, photos  # 비공개 컴포넌트가 없는 CI에서도 이 파일을 쓴다
    from .components import build

    policy = parts.catalog().get("x-media-policy")
    return policy is None or not build.hero_background_errors(asset_id, policy=policy, inventory=photos.inventory())


def heroes(photos):
    """{첫 화면: [variant]}. 받은 사진으로 만들 수 있는 것만. 기울인 화면 모양은 캡처를 받았을 때만 쓴다."""
    photos = {key: about for key, about in photos.items() if not LOGO.search(about)}
    out = {"HeroStats": ["stats"], "HeroCenter": ["rings", "plain"]}
    if any(can_be_hero_background(key) for key in photos):
        out["HeroFull"] = ["background"]
    if len(photos) > 1:
        out["HeroScreen"] = ["screen" if any(SCREEN.search(about) for about in photos.values()) else "photo"]
    return out


def hero_weights(request: str, ready: dict[str, list[str]]) -> dict[str, int]:
    if ready.get("HeroScreen") == ["screen"]:
        return {"HeroScreen": 4, "HeroCenter": 3, "HeroFull": 2, "HeroStats": 1}
    if PHOTO_FIRST.search(request):
        return {"HeroFull": 4, "HeroCenter": 3, "HeroStats": 2, "HeroScreen": 1}
    if TEXT_FIRST.search(request):
        return {"HeroCenter": 4, "HeroStats": 3, "HeroFull": 2, "HeroScreen": 1}
    return {}


def draw_hero(request, photos, rng):
    ready = {name: variants for name, variants in heroes(photos).items() if not refused(HEROES[name], request)}
    if not ready:
        raise ValueError("선택할 수 있는 첫 화면이 없습니다.")
    asked = [name for name in ready if pattern(HEROES[name]).search(request)]
    if "HeroCenter" in ready and re.search(HEROES["HeroCenter"], request):  # "사진 없이"의 "없이"는 빼 달라는 말이 아니다
        asked = ["HeroCenter"]
    weights = hero_weights(request, ready)
    if asked or not weights:
        hero = rng.choice(asked or list(ready))
    else:
        hero = rng.choices(list(ready), weights=[weights[name] for name in ready])[0]
    headers = {"HeroFull": ["SiteHeaderCta"], "HeroScreen": ["SiteHeaderPill"]}
    return rng.choice(headers.get(hero, ["SiteHeader", "SiteHeaderCta"])), hero, rng.choice(ready[hero])


def draw(request, photos, rng=random):
    """[{type, variant, required}]. photos는 {이미지 ID: 설명}이다. 직전 페이지와 비교하지는 않는다."""
    logos = sum(bool(LOGO.search(about)) for about in photos.values())
    photos = {key: about for key, about in photos.items() if not LOGO.search(about)}
    header, hero, hero_variant = draw_hero(request, photos, rng)
    room = MAX - 3 - (logos > 1)  # 상단바, 첫 화면, 푸터, 로고 띠를 뺀 자리

    out = {name for name, words in {**FREE, **GIVEN}.items() if refused(words, request)}
    if not photos:
        out.add("PhotoStrip")
    asked = [name for name, words in {**GIVEN, **FREE}.items() if name not in out and pattern(words).search(request)]
    closing = next((name for name in asked if name in CLOSING), None) or rng.choice([n for n in CLOSING if n not in out] or CLOSING)

    # 말한 섹션을 먼저 넣는다. 배우는 내용을 넣을 한 자리는 남겨 둔다. 넘기는 카드가 셋 이상이면 떼어 놓을 수 없다.
    first = []
    for name in asked:
        spare = room - 1 - len(first) - (not set(LEARN) & {*first, name})
        if name not in CLOSING and spare > 0 and fits(name, first) and not (name in SLIDING and len(SLIDING & set(first)) > 1):
            first.append(name)
    pool = [name for name in FREE if name not in out and name not in CLOSING]
    # 읽는 순서가 자연스러운 구성이 나올 때까지 나머지를 새로 뽑는다.
    # 운영자가 카드 섹션을 많이 말하면 떼어 놓을 수 없으니, 200번 뽑아도 안 되면 이어지는 것을 받아들인다.
    for tried in range(2000):
        chosen = list(first)
        if not set(LEARN) & set(chosen):
            chosen.append(rng.choice([n for n in LEARN if n in pool and fits(n, chosen)] or LEARN))
        size = max(len(chosen), rng.randint(3, room - 1))
        for name in rng.sample(pool, len(pool)):
            crowded = name in LEARN + MORE and len({*LEARN, *MORE} & set(chosen)) >= 3
            if len(chosen) < size and not crowded and fits(name, chosen):
                chosen.append(name)
        rng.shuffle(chosen)
        if in_order(chosen, closing, tried < 200):
            break

    variants = {
        "AboutSection": ["statement"], "AboutSplit": ["split"], "FeatureCards": ["highlight"], "ServiceTabs": ["tabs"],
        "ServiceGrid": ["gap", "flush"], "ServiceTiles": ["tiles"], "ItemCards": ["row"], "StepCards": ["steps", "stagger"],
        "OverviewBand": ["marquee", "still"], "PhotoStrip": ["pair", "single"] if len(photos) > 1 else ["single"],
        "CtaBanner": ["link"], "ContactBand": ["talk", "plain"], "ScheduleList": ["list"], "NoticeList": ["list", "cards"],
        "ToolCards": ["grid"], "CategoryCards": ["grid"], "LinkCards": ["grid"], "EventCards": ["grid"], "PostCards": ["grid"],
        "ServiceRows": ["split"], "PlusCards": ["joined"], "FocusTabs": ["carousel"], "PhotoPanels": ["panels"], "QuickLinks": ["links"],
        "MenuCircles": ["circles"], "ServiceBand": ["band"],
        **{name: ["carousel"] for name in SLIDING},
    }
    footer = rng.choice([("SiteFooter", "basic"), ("SiteFooterColumns", "columns")])
    page = [(header, {"SiteHeader": "menu", "SiteHeaderCta": "menu-button", "SiteHeaderPill": "basic"}[header]), (hero, hero_variant)]
    page += [("LogoMarquee", "still" if logos < 5 else "marquee")] * (logos > 1)
    page += [(name, rng.choice(variants[name])) for name in [*chosen, closing]]
    return [{"type": name, "variant": variant, "required": name not in GIVEN and name != "LogoMarquee"} for name, variant in [*page, footer]]
