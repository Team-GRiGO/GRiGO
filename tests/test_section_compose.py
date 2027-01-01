import itertools
import random
from collections import Counter

import pytest

from workers.ai.sections import compose

SHORT = "코딩 학원 소개 페이지"
PHOTOS = {"a": "교실", "b": "선생님", "c": "학생들"}
LOGOS = {"x": "학교 로고", "y": "로고 이미지"}
MANY = "후기, 일정, 행사, 공지, 소식, 읽을거리, 단계, 작품을 모두 보여줘"
HEROES = {"HeroFull", "HeroScreen", "HeroStats", "HeroCenter"}
OPTIONAL = {"ReviewCards", "ClassCards", "NewsCards", "PostCards", "EventCards", "NoticeList", "ScheduleList", "CaseCards", "LogoMarquee"}
TEACHING = {"CategoryCards", "ServiceTabs", "ServiceGrid", "ItemCards", "WorkCards", "StepCards"}
RETIRED = {"ToolCards", "ServiceTiles", "OverviewBand"}
SIDEWAYS = {"TopicCards", "WorkCards", "ClassCards", "ReviewCards", "NewsCards", "CaseCards"}
CARDS = SIDEWAYS | {
    "FeatureCards", "CategoryCards", "ServiceGrid", "ItemCards",
    "StepCards", "PlusCards", "LinkCards", "EventCards", "PostCards",
}
EXCLUSIVE = [
    {"AboutSection", "AboutSplit"},
    {"FeatureCards", "TopicCards"}, {"CategoryCards", "ServiceTabs"},
    {"ItemCards", "ServiceRows"},
]


def checked_draw(prompt, photos, seed, allowed=()):
    try:
        page = compose.draw(prompt, photos, random.Random(seed))
    except Exception as exc:
        exc.add_note(f"{seed=} {prompt=} {photos=}")
        raise
    msg = f"{seed=} {prompt=} {photos=} {page=}"
    assert isinstance(page, list) and 6 <= len(page) <= 9, msg
    for item in page:
        assert isinstance(item, dict) and item.keys() == {"type", "variant", "required"}, msg
        assert isinstance(item["type"], str) and isinstance(item["variant"], str), msg
        assert item["required"] is (item["type"] not in OPTIONAL), msg

    types = tuple(item["type"] for item in page)
    seen = set(types)
    assert seen.isdisjoint(RETIRED), msg
    assert len(seen) == len(types), msg
    header, hero, *body, footer = types
    assert not any(t.startswith(("SiteHeader", "SiteFooter", "Hero", "SlideHero")) for t in body), msg
    assert (footer, page[-1]["variant"]) in {
        ("SiteFooter", "basic"), ("SiteFooterColumns", "columns"),
    }, msg

    images = [desc for desc in photos.values() if "로고" not in desc]
    variant = page[1]["variant"]
    assert hero in HEROES, msg
    if hero == "HeroFull":
        assert images and header == "SiteHeaderCta", msg
    elif hero == "HeroScreen":
        assert len(images) >= 2 and header == "SiteHeaderPill", msg
        assert variant in {"photo", "background-photo", "screen"}, msg
        if variant != "photo":  # 화면을 기울여 보여주는 모양이라 캡처가 있어야 한다
            assert any(word in desc for desc in images for word in ("화면", "캡처", "스크린샷")), msg
    else:
        assert header in {"SiteHeader", "SiteHeaderCta"}, msg
        assert variant in ({"stats"} if hero == "HeroStats" else {"rings", "plain"}), msg

    assert (body[-1], page[-2]["variant"]) in {
        ("CtaBanner", "link"), ("ContactBand", "talk"), ("ContactBand", "plain"),
    }, msg
    assert not {"CtaBanner", "ContactBand"}.intersection(body[:-1]), msg
    assert TEACHING.intersection(body), msg
    assert body[0] != "LinkCards", msg
    for pair in EXCLUSIVE:
        assert not pair <= seen, msg
    required = [t for t in body if t not in OPTIONAL]
    assert not {"AboutSection", "AboutSplit"}.intersection(required[2:]), msg
    for left, right in itertools.pairwise(body):
        assert not {left, right} <= SIDEWAYS - OPTIONAL, msg
    if "PhotoStrip" in seen:
        pair = page[types.index("PhotoStrip")]["variant"] == "pair"
        assert len(images) >= (2 if pair else 1), msg
    if "LogoMarquee" in seen:
        assert len(photos) - len(images) >= 2 and body[0] == "LogoMarquee", msg
    assert seen & (OPTIONAL - {"LogoMarquee"}) <= set(allowed), msg
    return types


@pytest.mark.parametrize("prompt, photos, allowed", [
    (SHORT, {}, []),
    (SHORT, LOGOS, []),
    (SHORT, {"a": "교실", **LOGOS}, []),
    (SHORT, {"a": "교실", "b": "수업 화면", "x": "기관 로고"}, []),
    ("수업 목록과 블로그, 설명회, 기관 사례", PHOTOS, ["ClassCards", "PostCards", "EventCards", "CaseCards"]),
    ("여러 강좌와 시간표", PHOTOS | LOGOS, ["ClassCards", "ScheduleList"]),
    (MANY, PHOTOS, ["ReviewCards", "ScheduleList", "EventCards", "NoticeList", "NewsCards", "PostCards"]),
])
def test_page_rules(prompt, photos, allowed):
    for seed in range(300):
        checked_draw(prompt, photos, seed, allowed)


@pytest.mark.parametrize("photos", [{}, PHOTOS])
def test_card_spacing(photos):
    for seed in range(500):
        types = checked_draw(SHORT, photos, seed)
        for left, right in itertools.pairwise(types[2:-2]):
            assert not {left, right} <= CARDS, (seed, types)


def test_many_requests_keep_requested_cards():
    asked = {"ReviewCards", "EventCards", "NewsCards", "PostCards", "StepCards", "WorkCards"}
    for seed in range(300):
        types = checked_draw(MANY, PHOTOS, seed, asked | {"ScheduleList", "NoticeList"})
        assert len(asked.intersection(types)) >= 2, (seed, types)


def test_batch_variety():
    duplicates = overlap = 0
    for start in range(0, 500, 10):
        batch = [checked_draw(SHORT, PHOTOS, seed) for seed in range(start, start + 10)]
        assert len({page[1] for page in batch}) >= 2, start
        for a, b in itertools.combinations(batch, 2):
            duplicates += a == b
            left, right = set(a[2:-1]), set(b[2:-1])
            overlap += len(left & right) / len(left | right)
    assert duplicates / 50 <= 1
    assert overlap / (50 * 45) < 0.5


@pytest.mark.parametrize("prompt, section, wanted", [
    ("단계별로 보여줘", "StepCards", True),
    ("작품을 보여줘", "WorkCards", True),
    ("사진 없이 제목만", "HeroCenter", True),
    ("첫 화면에 사진 없이 만들어줘", "HeroCenter", True),
    ("첫 화면은 배경 사진으로", "HeroFull", True),
    ("수료생 1,200명, 만족도 98%인 영어 수업", "HeroStats", True),
    ("후기를 넣어줘", "ReviewCards", True),
    ("일정을 보여줘", "ScheduleList", True),
    ("후기는 빼줘", "ReviewCards", False),
    ("단계 안내는 필요 없어", "StepCards", False),
])
def test_explicit_request(prompt, section, wanted):
    for seed in range(100):
        types = checked_draw(prompt, PHOTOS, seed, [section] if wanted else [])
        assert (section in types) is wanted, (seed, prompt, types)


def test_repeatable():
    first = compose.draw(SHORT, PHOTOS, random.Random(42))
    assert compose.draw(SHORT, PHOTOS, random.Random(42)) == first


def test_variety():
    plain = [checked_draw(SHORT, {}, seed) for seed in range(200)]
    assert len(set(plain)) > 100
    assert max(Counter(page[1] for page in plain).values()) <= 150

    pages = [checked_draw(SHORT, PHOTOS, seed) for seed in range(500)]
    heroes = Counter(page[1] for page in pages[:200])
    assert heroes.keys() == HEROES - {"HeroScreen"} and max(heroes.values()) <= 100, heroes
    expected = TEACHING | {"AboutSection", "AboutSplit", "FeatureCards", "TopicCards", "LinkCards", "CtaBanner", "ContactBand", "PhotoStrip"}
    assert expected <= set().union(*pages)


@pytest.mark.parametrize("prompt", ["공방 도구와 준비물을 한눈에", "여행 프로그램 소개, 아이콘 타일과 요약"])
def test_retired_types_never_enter_new_plans(prompt):
    assert RETIRED.isdisjoint(compose.FREE.keys() | compose.GIVEN.keys() | set(compose.LEARN))
    for seed in range(100):
        checked_draw(prompt, PHOTOS, seed)


def test_stock_photo_is_not_a_screenshot():
    photos = {"a": "예비 사진: 원데이클래스, 첫 화면용", "b": "예비 사진: 원데이클래스, 카드용"}
    for seed in range(300):
        hero = compose.draw(SHORT, photos, random.Random(seed))[1]
        assert hero["type"] != "HeroScreen", seed


@pytest.mark.parametrize("prompt", ["첫 화면에 사진을 크게 보여줘", "꽃꽂이 수업, 큰 사진으로 시작"])
def test_big_photo_request(prompt):
    drawn = {compose.draw(prompt, PHOTOS, random.Random(seed))[1]["type"] for seed in range(100)}
    assert drawn == {"HeroFull"}


@pytest.mark.parametrize("prompt, photos, preferred", [
    ("동네 카페 예약·주문 사이트를 만들어줘", PHOTOS, "HeroFull"),
    ("동네 병원 소개", PHOTOS, "HeroFull"),
    ("파이썬 강좌 소개", PHOTOS, "HeroCenter"),
    ("SaaS 소개", {"a": "제품 캡처", "b": "배경"}, "HeroScreen"),
])
def test_hero_priority_keeps_variety(prompt, photos, preferred):
    rng = random.Random(127)
    counts = Counter(compose.draw_hero(prompt, photos, rng)[1] for _ in range(1000))
    expected = HEROES if preferred == "HeroScreen" else HEROES - {"HeroScreen"}
    assert counts.keys() == expected
    assert counts.most_common(1)[0][0] == preferred, counts
    assert counts[preferred] < 500


def test_cafe_request_overrides_priority():
    for seed in range(50):
        assert compose.draw_hero("카페 소개, 사진 없이", PHOTOS, random.Random(seed))[1] == "HeroCenter"
        assert compose.draw_hero("카페 소개, 배경 사진으로", PHOTOS, random.Random(seed))[1] == "HeroFull"


def test_hero_exclusions_and_stats():
    photos = {"a": "사진", "b": "사진"}

    def drawn(prompt):
        return {compose.draw_hero(prompt, photos, random.Random(seed))[1] for seed in range(100)}

    assert len(drawn("수강생을 위한 3주 코딩 강의")) > 1
    assert drawn("수강생 120명 코딩 강의") == {"HeroStats"}
    assert "HeroFull" not in drawn("카페 소개, 배경 사진은 빼줘")
    assert not drawn("수업 소개, 첫 화면에 큰 사진은 넣지 마") & {"HeroFull", "HeroScreen"}
