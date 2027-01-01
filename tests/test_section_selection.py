import random

import pytest

from workers.ai.sections import compose

APPROVED = "asset_stock_cafe_dessert__02_about"
UNAPPROVED = "asset_stock_cafe_dessert__01_hero"


@pytest.fixture
def approval(monkeypatch):
    monkeypatch.setattr(compose, "can_be_hero_background", lambda asset_id: asset_id == APPROVED)


@pytest.fixture
def generate():
    pytest.importorskip("workers.ai.sections.components.build", reason="private components missing")
    from workers.ai.sections import generate

    return generate


def test_hero_approval_controls_draw(approval):
    images = {UNAPPROVED: "메뉴판"}
    assert compose.draw_hero("배경 사진으로", images, random.Random(5))[1] != "HeroFull"
    images[APPROVED] = "카페 공간"
    assert compose.draw_hero("배경 사진으로", images, random.Random(5))[1] == "HeroFull"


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
