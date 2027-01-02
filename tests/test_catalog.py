"""#206. Products of one site: managed by its founder, searched by its visitors."""

import io
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from main import app
from PIL import Image
from runtime import app as public_app

from packages import catalog, section_images
from packages.local import db, get, put
from packages.sitespec import A

control, public = TestClient(app), TestClient(public_app)
SITE = "founder-a"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    with db() as c:
        for site in (SITE, "founder-b"):
            put(c, site, "active", "current", {"siteId": site, "releaseId": "r1", "spec": A["spec"]})


def manage(path="", body=None, site="a", owner=None, key="k"):
    headers = {"Authorization": f"Bearer dev-{owner or site}", "Idempotency-Key": key}
    url = f"/v1/sites/founder-{site}/catalog/items{path}"
    return control.get(url, headers=headers) if body is None else control.post(url, headers=headers, json=body)


def add(name, price=1000, site="a", **more):
    reply = manage(body={"name": name, "price": price, **more}, site=site, key=quote(name))
    assert reply.status_code == 201, reply.text
    return reply.json()


def found(site=SITE, **query):
    reply = public.get(f"/sites/{site}/catalog", params=query)
    assert reply.status_code == 200, reply.text
    return reply.json()


def names(**query):
    return [i["name"] for i in found(**query)["items"]]


def photo():
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, "PNG")
    reply = control.post(
        f"/v1/sites/{SITE}/files?name=p.png&purpose=editor", content=out.getvalue(),
        headers={"Authorization": "Bearer dev-a", "Idempotency-Key": "photo"},
    )
    assert reply.status_code == 201, reply.text
    return "asset_upload_" + reply.json()["fileId"]


def test_conditions_apply_together_and_can_be_reset():
    # Two different kinds of business share one structure.
    add("도자기 원데이 클래스", 45000, category="수업", description="초보자 환영")
    add("도자기 정규반", 180000, category="수업")
    add("도자기 컵", 22000, category="소품")
    add("Haircut", 25000, category="Salon")

    assert names() == ["Haircut", "도자기 컵", "도자기 정규반", "도자기 원데이 클래스"]
    assert names(q="도자기", category="수업", maxPrice=100000) == ["도자기 원데이 클래스"]
    assert names(q="도자기", sort="priceAsc") == ["도자기 컵", "도자기 원데이 클래스", "도자기 정규반"]
    assert names(q="도자기", sort="priceDesc", minPrice=45000) == ["도자기 정규반", "도자기 원데이 클래스"]
    assert names(sort="name")[0] == "Haircut"
    assert names(q="환영 클래스") == names(q="\u1103\u1169\u110c\u1161\u1100\u1175 초보자") == ["도자기 원데이 클래스"]
    assert names(q="HAIR") == ["Haircut"]
    nothing = found(q="도자기", category="Salon")
    assert nothing == {"items": [], "total": 0, "next": None, "categories": ["Salon", "소품", "수업"]}


def test_hidden_and_other_sites_items_never_show():
    shown, other = add("보이는 상품", category="가"), add("다른 사이트", site="b", category="나")
    hidden = add("숨긴 상품", category="다", visible=False, description='"visible": true')
    page = found()
    assert [i["itemId"] for i in page["items"]] == [shown["itemId"]]
    assert (page["total"], page["categories"]) == (1, ["가"])
    assert "visible" not in page["items"][0]
    for item in (hidden, other):
        assert names(q=item["name"]) == []
        assert public.get(f"/sites/{SITE}/catalog/{item['itemId']}").status_code == 404
    assert public.get(f"/sites/{SITE}/catalog/{shown['itemId']}").json()["name"] == "보이는 상품"
    assert public.get(f"/sites/{SITE}").json()["catalog"] is True

    assert manage(owner="b").status_code == 403
    assert manage("/" + shown["itemId"], {"name": "x", "price": 1}, site="b").status_code == 404
    assert manage("/" + shown["itemId"] + "/remove", {}, site="b").status_code == 204
    assert len(manage().json()) == 2

    assert manage("/" + shown["itemId"], {"name": "x", "price": 1, "visible": False}).status_code == 200
    assert public.get(f"/sites/{SITE}/catalog/{shown['itemId']}").status_code == 404
    assert "catalog" not in public.get(f"/sites/{SITE}").json()


def test_nothing_shows_while_the_site_is_closed():
    item = add("상품")
    with db() as c:
        put(c, SITE, "publication", "reopenUntil", 4102444800)
    assert public.get(f"/sites/{SITE}/catalog").status_code == 404
    assert public.get(f"/sites/{SITE}/catalog/{item['itemId']}").status_code == 404


def test_founder_creates_once_replaces_and_removes(monkeypatch):
    first = add("상품", 1000, category="가")
    assert add("상품", 1000, category="가") == first
    assert manage(body={"name": "다른 내용", "price": 1}, key=quote("상품")).status_code == 409
    changed = manage("/" + first["itemId"], {"name": "상품", "price": 2000}).json()
    assert changed == {**first, "price": 2000, "category": None}
    assert found()["items"][0]["price"] == 2000
    monkeypatch.setattr(catalog, "MOST", 1)
    assert manage(body={"name": "둘째", "price": 1}, key="2").json()["detail"] == "ITEM_LIMIT"
    for _ in range(2):
        assert manage("/" + first["itemId"] + "/remove", {}).status_code == 204
    assert manage().json() == [] and found()["items"] == []
    assert manage("/" + first["itemId"], {"name": "x", "price": 1}).status_code == 404


@pytest.mark.parametrize("wrong", [
    {"price": -1}, {"price": 1.5}, {"price": "1000"}, {"price": catalog.MAX_PRICE + 1}, {"name": " "},
    {"name": "<b>"}, {"description": "\0"}, {"image": "asset_stock_cafe"}, {"stock": 3},
])
def test_wrong_values_are_refused(wrong):
    assert manage(body={"name": "상품", "price": 1000, **wrong}).status_code == 422


def test_pages_hold_24_and_follow_next():
    with db() as c:
        for n in range(30):
            catalog.save(c, SITE, catalog.ItemInput(name=f"상품 {n:02}", price=n))
    first = found(sort="priceAsc")
    rest = found(sort="priceAsc", offset=first["next"])
    assert (len(first["items"]), first["total"], rest["next"]) == (24, 30, None)
    assert [i["price"] for i in first["items"] + rest["items"]] == list(range(30))


def test_photo_is_public_only_while_its_item_shows(monkeypatch):
    asset = photo()
    url = f"/sites/{SITE}/images/{asset}"
    assert manage(body={"name": "x", "price": 1, "image": "asset_upload_" + "0" * 32}).status_code == 422
    item = add("사진 상품", image=asset)
    assert public.get(url).status_code == 200
    assert public.get(url.replace("founder-a", "founder-b")).status_code == 404
    # Room is made from photos nothing uses. This one is in use.
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    with db() as c:
        section_images.free_unused_pins(c, SITE, incoming=frozenset({"asset_upload_" + "1" * 32}))
        assert asset in get(c, SITE, "files", "editor")
    body = {"name": "사진 상품", "price": 1, "image": asset}
    assert manage("/" + item["itemId"], {**body, "visible": False}).status_code == 200
    assert public.get(url).status_code == 404
