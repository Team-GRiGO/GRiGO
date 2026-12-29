"""새 페이지의 겉모습을 고른다. 색은 컴포넌트 문서의 팔레트에서 주제에 맞는 것으로, 글꼴, 모서리, 색 칸, 간격은 정해진 것 가운데 아무거나."""

import random
import re

from .parts import COMPONENTS, load_json

# 안내에 쓰는 이름. 진한 단계만 써서 노랑은 올리브로, 주황은 갈색에 가깝게 보인다.
NAMES = {
    "red": "빨강",
    "orange": "주황·갈색",
    "yellow": "올리브",
    "green": "초록",
    "blue": "파랑",
    "indigo": "남색",
    "violet": "보라",
}
# 흰 글자와의 대비. 4.5보다 낮으면 글자가 안 읽히고, 11을 넘으면 거의 검정으로 보인다.
READABLE = (4.5, 11)
# 위에서부터 처음 맞는 주제를 쓴다. 한 계열만 두면 같은 주제의 페이지가 늘 같은 색이 된다.
TOPICS = [
    ("어린이|키즈|유아|초등", ("orange", "green", "blue", "violet")),
    ("요리|베이킹|제빵|빵|쿠키|케이크|디저트|커피|바리스타|카페|와인", ("orange", "red", "green")),
    ("꽃|플라워|식물|정원|가드닝|텃밭|환경|요가|필라테스|명상|홍차|녹차|다도", ("green", "violet", "yellow")),
    ("향수|향초|캔들|아로마|메이크업|네일|뷰티|반지|주얼리|은공예", ("violet", "red", "indigo")),
    ("코딩|파이썬|프로그래밍|개발자|웹 ?개발|앱 ?개발|데이터|엑셀|인공지능|AI", ("blue", "indigo", "violet")),
    ("재테크|주식|회계|세무|마케팅|창업|취업|면접|자격증", ("indigo", "blue", "green")),
    ("헬스|운동|러닝|마라톤|축구|수영|댄스|클라이밍", ("red", "orange", "blue")),
    ("음악|피아노|보컬|작곡|영상|사진|디자인", ("violet", "indigo", "red")),
    ("그림|드로잉|수채화|미술|도자기|도예|목공|가죽|뜨개|자수|공방|공예", ("orange", "yellow", "red", "indigo")),
    ("영어|일본어|중국어|외국어|회화|글쓰기|독서", ("blue", "green", "orange")),
]
PLAIN = re.compile(r"흑백|무채색|모노톤|회색|색(깔|상)?(은|을)? ?(없이|빼|넣지)")

# 카탈로그의 Font와 같은 이름. shortcut: 마루 부리는 사용 조건을 아직 확인하지 않았다. 실제로 공개하기 전에 확인한다.
FONTS = {"jua": "배민 주아", "paperlogy": "페이퍼로지", "wanted-sans": "원티드 산스", "maru-buri": "마루 부리", "pretendard": "프리텐다드"}
FONT_WORDS = re.compile(r"글꼴|폰트|서체|글씨|글자체|명조|고딕|주아|페이퍼로지|원티드|마루 ?부리|프리텐다드|pretendard", re.IGNORECASE)

THEMES = ("clean-blue", "warm-paper", "bold-mono")  # 모서리 모양만 다르다
CORNER_WORDS = re.compile(r"모서리|둥근|둥글|각진|각지|네모|분위기|느낌|스타일")


def palette():
    """{색 이름: [대표 색으로 쓸 수 있는 헥스]}"""
    low, high = READABLE
    steps = load_json(COMPONENTS / "palette.json")
    return {hue: [s["hex"] for s in steps[hue] if low <= s["white"] <= high] for hue in NAMES}


def paint(page, request, last=None):
    """page에 색이 없으면 골라 넣고 {hue, name, topic}을 돌려준다. 넣지 않았으면 None이다.

    last는 바로 앞 페이지의 hue다. 이어서 같은 계열이 나오지 않게 한다.
    운영자가 정한 색이 있거나 색을 빼 달라고 했으면 건드리지 않는다.
    """
    if page.get("brandColor") or PLAIN.search(request):
        return None
    fits = next((hues for words, hues in TOPICS if re.search(words, request)), None)
    hue = random.choice([h for h in fits or NAMES if h != last])
    page["brandColor"] = random.choice(palette()[hue])
    return {"hue": hue, "name": NAMES[hue], "topic": bool(fits)}


def letter(page, request, last=None):
    """page의 제목 글꼴을 무작위로 골라 넣고 그 이름을 돌려준다. 운영자가 글꼴을 말했으면 AI가 고른 것을 두고 None을 돌려준다.

    말하지 않았는데 AI가 채운 글꼴은 믿지 않는다. 늘 비슷한 것을 고르기 때문이다. last는 바로 앞 페이지의 글꼴이다.
    """
    if page.get("font") and FONT_WORDS.search(request):
        return None
    page["font"] = random.choice([f for f in FONTS if f != last])
    return page["font"]


def shape(page, request):
    """page의 모서리, 색 칸, 섹션 간격을 무작위로 정한다. 운영자가 말한 것은 따른다."""
    if not CORNER_WORDS.search(request):
        page["theme"] = random.choice(THEMES)
    if re.search(r"단색|(그라데이션|그라디언트)[^.\n]{0,10}(빼|없이|말고|제외|넣지)", request):
        page["fill"] = "solid"
    elif re.search("그라데이션|그라디언트", request):
        page["fill"] = "gradient"
    else:
        page["fill"] = random.choice(("gradient", "solid"))
    page["space"] = random.choice(("narrow", "normal", "wide"))
