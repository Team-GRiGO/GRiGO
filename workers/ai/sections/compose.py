"""요청에서 섹션을 말했는지 읽고, 받은 사진으로 만들 수 있는 첫 화면을 고른다. 새 페이지의 구성은 template이 정한다."""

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
    "ServiceGrid": "사진 타일|격자|수업 방식",
    "ItemCards": "하는 일",
    "WorkCards": "작품|작업물|결과물|포트폴리오|갤러리",
    "StepCards": "단계|순서|절차|진행 ?과정",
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


def pattern(words):
    """이 말을 하면서 빼 달라고 하지 않았는지."""
    return re.compile(rf"({words})(?![^.\n]{{0,10}}(빼(?! ?지)|(?<!부담 )(?<!부담)(?<!걱정 )(?<!걱정)(?<!어려움 )(?<!어려움)없이|제외|넣지|필요 ?없))")


SECTION_OMISSION = re.compile(
    r"[^.\n]{0,10}(?:빼(?! ?지)|제외|넣지|필요 ?없)"
    r"|(?:[ \t]*(?:안내|정보|코너))?[은는이가을를도]?[ \t]*(?:(?:섹션|영역|블록)[은는이가을를도]?[ \t]*)?없이"
)


SECTION_JOIN = re.compile(r"(?:[ \t]*(?:[,，·]|과|와|하고|이나|나)[ \t]*|[ \t]+(?:및[ \t]+)?)")


def refused(words, request):
    # "상담 없이"는 제외지만 "상담은 예약 없이 가능"은 상담 안내다.
    # 단어를 먼저 확정해 "메뉴판"을 더 짧은 "메뉴"로 다시 해석하지 않는다.
    mentions = list(re.finditer(words, request))
    if not mentions:
        return False
    # 같은 섹션의 동의어를 나열하면 마지막 단어가 그 묶음의 제외 표현을 받는다.
    ends = [m.end() for m, following in pairwise(mentions)
            if not SECTION_JOIN.fullmatch(request[m.end():following.start()])]
    ends.append(mentions[-1].end())
    return all(SECTION_OMISSION.match(request, end) for end in ends)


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
    if len(photos) > 1 and any(SCREEN.search(about) for about in photos.values()):
        out["HeroScreen"] = ["screen"]
    return out
