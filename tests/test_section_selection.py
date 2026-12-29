import random

from workers.ai.sections import compose, generate, parts, photos

APPROVED = "asset_stock_cafe_dessert__02_about"
UNAPPROVED = "asset_stock_cafe_dessert__01_hero"


def test_hero_approval_controls_draw_and_schema(monkeypatch):
    monkeypatch.setattr(photos, "can_be_hero_background", lambda asset_id: asset_id == APPROVED)
    monkeypatch.setattr(compose, "can_be_hero_background", photos.can_be_hero_background)
    images = {UNAPPROVED: "메뉴판"}
    assert compose.draw_hero("배경 사진으로", images, random.Random(5))[1] != "HeroFull"

    images[APPROVED] = "카페 공간"
    assert compose.draw_hero("배경 사진으로", images, random.Random(5))[1] == "HeroFull"
    schema = generate.schema({"HeroFull": ["background"]}, images, {"HeroFull"})
    hero = schema["$defs"]["HeroFull"]["properties"]["props"]["properties"]
    assert hero["backgroundImage"]["enum"] == [APPROVED]


def test_only_selected_rules_are_sent(monkeypatch):
    monkeypatch.setattr(parts, "catalog", lambda: {
        "x-selection": {
            "HeroFull": {"use": "승인된 배경 사진"},
            "HeroCenter": {"use": "텍스트 중심"},
        },
    })
    guide = generate.selection_guide([{"type": "HeroCenter"}])
    assert "텍스트 중심" in guide
    assert "HeroFull" not in guide
