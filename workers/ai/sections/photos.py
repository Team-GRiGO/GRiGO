"""요청에 맞는 공용 사진을 고른다. 사진은 배포할 때 받아 GRiGO 주소(/sections/photos)에서 보여준다.

shortcut: 업종 낱말로만 찾는다. 맞는 업종이 없으면 사진 없이 만든다. 업종이 자주 빗나가면 임베딩 검색으로 바꾼다.
"""

import re
from functools import lru_cache

from .parts import COMPONENTS, PREFIX, load_json

# 업종 이름에는 없지만 수업 요청에 자주 나오는 말
MORE = {
    "cafe_dessert": ["커피", "바리스타", "라떼", "원두", "핸드드립"],
    "bakery_patisserie": ["베이킹", "제과", "제빵", "쿠키", "마카롱", "케이크", " 빵", "빵 "],
    "pub_wine_cocktail": ["와인", "칵테일"],
    "korean_restaurant_bbq": ["고깃집", "백반"],
    "western_brunch_dining": ["식당", "음식점", "맛집", "밥집"],
    "jewelry_handmade_craft": ["반지", "쥬얼리", "귀걸이", "목걸이", "팔찌", "은공예", "금속공예", "세공", "액세서리"],
    "flower_lifestyle_sub": ["꽃", "플라워", "플로리스트", "부케"],
    "beauty_cosmetics_store": ["향수", "조향", "메이크업", "화장품"],
    "nail_lash_waxing": ["네일"],
    "coding_it_bootcamp": ["코딩", "파이썬", "프로그래밍", "자바", "개발자 과정", "웹 개발", "앱 개발", "엑셀", "데이터 분석"],
    "photo_video_studio": ["사진 촬영", "사진 수업", "사진 강좌", "사진 클래스", "사진 찍는", "카메라", "영상 편집"],
    "hagwon_language_academy": ["영어", "일본어", "중국어", "외국어", "토익", "수능", "입시"],
    "fitness_pilates_yoga": ["요가", "필라테스", "헬스"],
    "golf_tennis_futsal": ["골프", "테니스"],
    "securities_asset_mgmt": ["주식", "재테크"],
}
# 수업 소개에 흔히 섞이는 말이라 업종을 정하는 데 쓰지 않는다
IGNORE = {"강사", "작가", "클래스", "단체", "이벤트", "플랫폼", "핸드메이드", "공사", "조명", "음료", "식당", "미디어", "투자", "스튜디오", "협회", "조합", "창업", "학교", "학과", "포트폴리오", "프리랜서", "개발자", "시청", "교통", "전력", "비데", "리스", "공약", "면접", "채용", "회의실대여", "학원", "포럼", "세미나", "음악학원"}
# 수업의 형태를 말하는 업종. 주제에 맞는 업종이 없을 때만 쓴다
FORMS = {"hobby_oneday_class", "online_course_elearning", "vocational_certification", "hobby_club_community"}
# 업종과 다른 장면이거나 남의 상표가 크게 나온 사진
SKIP = {PREFIX + x for x in (
    "cafe_dessert__01_hero", "flower_lifestyle_sub__01_hero", "vocational_certification__02_about", "vocational_certification__05_detail_cta",
    "beauty_cosmetics_store__01_hero", "online_course_elearning__03_feature_1", "fashion_brand_store__03_feature_1", "government_municipality__01_hero",
    "broadcast_ott_streaming__03_feature_1", "global_overseas_shopping__04_feature_2", "hobby_oneday_class__04_feature_2")}
SLOTS = {"01_hero": "첫 화면용", "02_about": "소개용", "03_feature_1": "카드용", "04_feature_2": "카드용", "05_detail_cta": "신청 띠용"}


def pattern(tag):
    """두 글자나 영어 낱말은 다른 낱말 속에서 찾지 않는다. "계절"의 "절", "바리스타"의 "리스" 같은 것이다."""
    word = re.escape(tag)
    return rf"(?<![A-Za-z]){word}(?![A-Za-z])" if tag.isascii() else rf"(?<![가-힣]){word}" if len(tag) == 2 else word


@lru_cache(1)
def topics():
    """{업종: (찾을 낱말, {이미지 ID: 설명})}. AI로 만든 사진은 쓰지 않기로 해서 뺀다."""
    shared = inventory()
    photos = {a["id"]: a for a in shared["assets"]}
    out = {}
    for topic, info in shared["topics"].items():
        ready = [photos[i] for i in info["assets"] if photos[i]["source"] == "pixabay" and i not in SKIP]
        more = MORE.get(topic, [])
        tags = ready[0]["tags"] if ready else []
        words = [re.escape(w) for w in more] + [pattern(t) for t in tags if len(t) > 1 and t not in IGNORE and t not in more]
        if not words or topic.startswith("fallback_"):
            continue
        out[topic] = re.compile("|".join(words), re.IGNORECASE), {a["id"]: f"예비 사진: {info['name']}, {SLOTS[a['slot']]}" for a in ready}
    return out


def match(request):
    """[업종]. 요청에 낱말이 많이 나온 순서."""
    found = {}
    for topic, (words, _) in topics().items():
        if hits := list(words.finditer(request)):
            found[topic] = topic not in FORMS, sum(len(h[0].strip()) for h in hits), -hits[0].start()
    return sorted(found, key=found.get, reverse=True)


def find(request):
    """{이미지 ID: 설명}. 요청에 낱말이 가장 많이 나온 업종 하나의 사진만 준다. 없으면 비어 있다."""
    return next((topics()[topic][1] for topic in match(request) if topics()[topic][1]), {})


def common():
    """{이미지 ID: 설명}. 업종에 맞는 사진이 한 장도 없을 때 쓰는 공통 사진."""
    return {a["id"]: f"예비 사진: 공통, {SLOTS[a['slot']]}" for a in inventory()["assets"]
            if a["topic"] == "fallback_modern_office" and a["source"] == "pixabay"}


@lru_cache(1)
def inventory():
    return load_json(COMPONENTS / "photos.json")
