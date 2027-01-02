import pytest

from workers.ai.sections import compose

APPROVED = "asset_stock_cafe_dessert__02_about"
UNAPPROVED = "asset_stock_cafe_dessert__01_hero"


@pytest.mark.parametrize("words, request_text, excluded", [
    (compose.FREE["ContactBand"], "상담은 예약 없이 가능해요", False),
    (compose.FREE["ContactBand"], "문의는 부담 없이 전화해 주세요", False),
    (compose.FREE["ContactBand"], "상담 없이 소개만", True),
    (compose.FREE["ContactBand"], "상담 섹션은 없이 소개만", True),
    (compose.GIVEN["ReviewCards"], "후기는 로그인 없이 읽어요", False),
    (compose.GIVEN["ReviewCards"], "후기는 필요 없어", True),
    (r"메뉴판|가격표|(?<!상단 )메뉴(?!바)", "메뉴판 없이 카페 소개", True),
    (r"메뉴판|가격표|(?<!상단 )메뉴(?!바)", "가격표 영역 없이 소개", True),
    (r"메뉴판|가격표|(?<!상단 )메뉴(?!바)", "메뉴는 빼줘", True),
    (compose.FREE["ContactBand"], "상담은 빼지 말고 넣어줘", False),
    (compose.FREE["ContactBand"], "상담 없이 소개. 문의는 예약 없이 가능", False),
    (compose.FREE["ContactBand"], "상담과 문의 없이 소개만", True),
    (compose.FREE["ContactBand"], "상담, 문의 없이 소개만", True),
    (compose.FREE["ContactBand"], "문의 및 상담 없이 소개만", True),
    (compose.GIVEN["ReviewCards"], "후기와 리뷰 없이", True),
    (compose.FREE["ContactBand"], "상담과 문의는 예약 없이 가능해요", False),
    (compose.FREE["ContactBand"], "상담과 문의 없이 소개만. 상담은 예약 없이 가능", False),
    (compose.FREE["ContactBand"], "상담과 예약 없이 진행", False),
])
def test_section_refusal_is_attached_to_the_section(words, request_text, excluded):
    assert compose.refused(words, request_text) is excluded


@pytest.fixture
def approval(monkeypatch):
    monkeypatch.setattr(compose, "can_be_hero_background", lambda asset_id: asset_id == APPROVED)


@pytest.fixture
def generate():
    pytest.importorskip("workers.ai.sections.components.build", reason="private components missing")
    from workers.ai.sections import generate

    return generate


def test_hero_approval_controls_choices(approval):
    images = {UNAPPROVED: "메뉴판"}
    assert "HeroFull" not in compose.heroes(images)
    images[APPROVED] = "카페 공간"
    assert "HeroFull" in compose.heroes(images)


def test_hero_approval_controls_schema(approval, generate):
    def backgrounds(images, current=None):
        schema = generate.schema({"HeroFull": ["background"]}, images, {"HeroFull"}, current)
        return schema["$defs"]["HeroFull"]["properties"]["props"]["properties"]["backgroundImage"]["enum"]

    images = {UNAPPROVED: "메뉴판", APPROVED: "카페 공간"}
    assert backgrounds(images) == [APPROVED]
    # 이미 쓰는 배경은 승인되지 않았어도 글만 고칠 때 그대로 둘 수 있다.
    assert backgrounds({UNAPPROVED: "페이지에 있는 이미지"}, UNAPPROVED) == [UNAPPROVED]


def test_only_selected_rules_are_sent(monkeypatch, generate):
    monkeypatch.setattr(generate.parts, "catalog", lambda: {
        "x-selection": {
            "HeroFull": {"use": "승인된 배경 사진"},
            "HeroCenter": {"use": "텍스트 중심"},
        },
    })
    guide = generate.selection_guide([{"type": "HeroCenter"}])
    assert "텍스트 중심" in guide
    assert "HeroFull" not in guide
