import json
import random
from copy import deepcopy
from inspect import signature
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from runtime import app as runtime

from packages.sitespec import PAGE, A, NotPageRequest, site_name, within_edits
from workers.ai import provider

COMPONENTS = Path(__file__).resolve().parents[1] / "workers/ai/sections/components"
components = pytest.mark.skipif(
    not (COMPONENTS / "catalog.json").exists(), reason="private components missing"
)
SITE = "/v1/sites/founder-a/"
AUTH = {"Authorization": "Bearer dev-a"}
control = TestClient(app)


@pytest.fixture
def page():
    kinds = ["SiteHeader", "HeroFull", "CategoryCards", "ClassCards", "SiteFooter"]
    blocks = [
        {"id": f"el_{i}", "type": kind, "variant": "basic", "props": {}}
        for i, kind in enumerate(kinds)
    ]
    button = {
        "label": "보기",
        "target": "ClassCards",
        "icon": "star",
        "kind": "link",
        "url": "/a",
    }
    blocks[2]["props"] = {
        "title": "수업",
        "cards": [{"description": "소개", "image": "asset_a", "button": button}],
    }
    return {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "공방",
        "theme": "clean-blue",
        "brandColor": "#ABC123",
        "blocks": blocks,
    }


def test_sections(page):
    assert PAGE.validate_python(page).model_dump(exclude_none=True) == page
    blocks = page["blocks"]
    extra = [dict(blocks[2], id=f"more{i}") for i in range(5)]
    for change in (
        {"blocks": [*blocks, blocks[2]]},
        {"blocks": blocks[:-1] + extra + blocks[-1:]},
        {"brandColor": "#abc123"},
        {"brandColor": "#ABC"},
        {"brandColor": "ABC123"},
        {"brandColor": "#ABCDEG"},
        {"fill": "striped"},
        {"space": "huge"},
        {"unknown": True},
    ):
        with pytest.raises(ValidationError):
            PAGE.validate_python(page | change)


@pytest.mark.parametrize("fill", ["gradient", "solid"])
@pytest.mark.parametrize("space", ["narrow", "normal", "wide"])
def test_section_style(page, fill, space):
    styled = dict(page, fill=fill, space=space)
    assert PAGE.validate_python(styled).model_dump(exclude_none=True) == styled
    assert not within_edits(styled, dict(styled, theme="warm-paper"))
    assert not within_edits(styled, dict(styled, fill="solid" if fill == "gradient" else "gradient"))
    assert not within_edits(styled, dict(styled, space="wide" if space == "normal" else "normal"))


@pytest.mark.parametrize(
    ("text", "name"),
    [("동네 빵집\n대표 메뉴 세 가지", "동네 빵집 대표 메뉴 세 가지"), ("<b>꽃집</b>", "b 꽃집 /b"), ("<>\n", "내 사이트"), ("가" * 19 + "\n나", "가" * 19)],
)
def test_site_name_from_free_text(page, text, name):
    assert site_name(text) == name
    assert PAGE.validate_python({**page, "siteName": site_name(text)})


@components
def test_shape(page, monkeypatch):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    themes, fills, spaces = set(), set(), set()
    for _ in range(200):
        styled = page.copy()
        colors.shape(styled, "코딩 학원 소개 페이지")
        themes.add(styled["theme"])
        fills.add(styled["fill"])
        spaces.add(styled["space"])
    assert themes == {"clean-blue", "warm-paper", "bold-mono"}
    assert fills == {"gradient", "solid"}
    assert spaces == {"narrow", "normal", "wide"}


@components
@pytest.mark.parametrize("prompt, key, value", [
    ("모서리는 각지게", "theme", "warm-paper"),
    ("차분한 분위기", "theme", "warm-paper"),
    ("단색으로", "fill", "solid"),
    ("그라데이션 없이", "fill", "solid"),
    ("그라데이션으로", "fill", "gradient"),
])
def test_shape_request(page, monkeypatch, prompt, key, value):
    from workers.ai.sections import colors

    monkeypatch.setattr(colors, "random", random.Random(42))
    for _ in range(20):
        styled = dict(page, theme="warm-paper")
        colors.shape(styled, prompt)
        assert styled[key] == value


@pytest.mark.parametrize(
    "order, allowed",
    [
        ("01324", True),
        ("0134", True),
        ("012234", False),
        ("014", False),
        ("10234", False),
        ("02134", False),
        ("01243", False),
        ("1234", False),
        ("0234", False),
        ("0123", False),
    ],
)
def test_order(page, order, allowed):
    blocks = [page["blocks"][int(i)] for i in order]
    assert within_edits(page, dict(page, blocks=blocks)) is allowed


def test_hand_edits(page):
    edited = deepcopy(page)
    section = edited["blocks"][2]
    props = section["props"]
    cards = props["cards"]
    button = cards[0]["button"]
    props["title"] = "새 수업"
    cards[0]["description"] = "가" * 400
    button["label"] = "신청"
    edited["siteName"] = "학교"
    assert within_edits(page, edited)
    for obj, key, value in (
        (edited, "siteName", "<학교>"),
        (edited, "brandColor", "#11223Z"),
        (section, "type", "OtherCards"),
        (section, "variant", "wide"),
        (section, "id", "unknown"),
        (cards[0], "image", "asset_b"),
        *((button, k, "other") for k in ("target", "icon", "kind", "url")),
        *((props, "title", t) for t in ("", "  ", "가" * 401, "<글", "글>")),
        (props, "cards", []),
        (props, "cards", cards * 2),
    ):
        old, obj[key] = obj[key], value
        assert not within_edits(page, edited), (key, value)
        obj[key] = old
    props["text"] = "추가"
    assert not within_edits(page, edited)
    del props["text"], props["title"]
    assert not within_edits(page, edited)
    assert not within_edits(A["spec"], page)
    assert not within_edits(page, A["spec"])


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_DELAY", "0")
    monkeypatch.setenv("GRIGO_PUBLISH_DELAY", "0")
    monkeypatch.setenv("GRIGO_ROLE", "all")
    monkeypatch.delenv("GRIGO_DAILY_JOB_LIMIT", raising=False)


def post(path, body):
    return control.post(
        SITE + path, headers={**AUTH, "Idempotency-Key": path}, json=body
    )


def read(created):
    assert created.status_code == 202
    path = SITE + "generations/" + created.json()["jobId"]
    job = control.get(path, headers=AUTH).json()
    assert job["status"] == "succeeded"
    return job


def test_default_generation():
    assert (
        read(post("generations", {"prompt": A["prompt"]}))["spec"]["schemaVersion"] == 1
    )


@pytest.fixture
def draft(monkeypatch):
    monkeypatch.setenv("GRIGO_SECTIONS", "1")
    job = read(post("generations", {"prompt": A["prompt"]}))
    assert job["spec"]["schemaVersion"] == 2
    return {k: job[k] for k in ("jobId", "revision", "spec")}


def save(draft):
    version = control.get(SITE + "draft", headers=AUTH).json()["version"]
    return post("draft", dict(draft, version=version))


@components
def test_publish(draft):
    draft["spec"]["blocks"][1]["props"]["title"]["line1"] = "새 수업"
    saved = save(draft)
    assert saved.status_code == 200 and saved.json()["spec"] == draft["spec"]
    assert post("releases", draft).status_code == 202
    assert TestClient(runtime).get("/sites/founder-a").json()["spec"] == draft["spec"]


@components
def test_button_target(draft):
    draft["spec"]["blocks"][1]["props"]["secondaryButton"]["target"] = "AboutSection"
    assert save(draft).status_code == 422
    assert post("releases", draft).status_code == 422


@components
def test_edit_job(draft):
    body = {"spec": draft["spec"], "revision": draft["revision"], "request": "짧게"}
    done = read(post(f"generations/{draft['jobId']}/edits", body))
    assert done["jobId"] != draft["jobId"]
    assert done["spec"]["schemaVersion"] == 2


@components
@pytest.mark.parametrize("candidates", [{}, {"asset_stock_reviewed": "배경"}])
def test_repair_withheld_full_hero_without_eligible_background(reply, page, monkeypatch, candidates):
    from workers.ai.sections import edit

    monkeypatch.setattr(edit.photos, "find", lambda _: candidates)
    monkeypatch.setattr(edit.compose, "can_be_hero_background", lambda _: False)
    monkeypatch.setattr(edit, "edit_choices", lambda _: candidates)
    page["blocks"] = reply["blocks"]
    held = page["blocks"][1]
    held.update(type="HeroFull", variant="background",
                props={"backgroundImage": "asset_stock_held", "title": {"line1": "주말 데이터 수업"}})
    alternative = {
        "type": "HeroStats", "variant": "stats",
        "props": {
            "title": "주말 데이터 수업", "accent": "", "description": "직접 해 봐요.",
            "button": {"label": "자세히 보기", "action": "open-apply"},
            "visual": {"kind": "color"}, "stats": [],
        },
    }
    reply["answer"] = {"changes": [{"op": "replace", "id": held["id"], "section": alternative}]}
    fixed = edit.edit(deepcopy(page), "공용 사진을 모두 바꿔줘")["spec"]
    assert fixed["blocks"][1]["type"] == "HeroStats"
    assert "asset_stock_held" not in json.dumps(fixed)


def test_default_tokens():
    assert signature(provider.ask).parameters["tokens"].default == 4096


@pytest.mark.parametrize("color", ["white", "gray", "tint", "#0F191C", "#FCFFFA"])
def test_edit_colors_and_reset(page, color):
    changed = deepcopy(page)
    changed["brandColor"] = "#BADA55"
    changed["blocks"][2]["background"] = color
    assert within_edits(page, changed)
    assert PAGE.validate_python(changed).model_dump(exclude_none=True) == changed
    reset = deepcopy(page)
    reset.pop("brandColor")
    assert within_edits(changed, reset)


@pytest.mark.parametrize("color", ["#FFF", "#abcd12", "url(x)", "#00000000", "red", 12])
def test_invalid_colors(page, color):
    for key, block in [("brandColor", False), ("background", True)]:
        changed = deepcopy(page)
        (changed["blocks"][1] if block else changed)[key] = color
        assert not within_edits(page, changed)
        with pytest.raises(ValidationError):
            PAGE.validate_python(changed)


def test_old_edit_and_publish_digests(page):
    from jobs import Edit
    from releases import Edited
    from packages.sitespec import release_hash, spec_hash

    legacy = dict(page, font=None, tone=None, fill=None, space=None, form=None)
    assert Edit(revision=1, request="수정", spec=page).model_dump()["spec"] == legacy
    child = {"path": "more", "title": "더 보기", "spec": page}
    published = Edited(revision=1, jobId="j", spec=page, pages=[child])
    assert published.model_dump()["pages"][0]["spec"] == legacy
    assert release_hash(published.spec.model_dump(exclude_none=True), []) == spec_hash(page)
    changed = deepcopy(page)
    changed["blocks"][1]["background"] = "#FEEEDD"
    assert release_hash(changed, []) != spec_hash(page)


@pytest.fixture
def manual_draft(page, monkeypatch):
    monkeypatch.delenv("GRIGO_SECTIONS", raising=False)
    monkeypatch.setattr(provider, "generate", lambda *a, **kw: deepcopy(page))
    job = read(post("generations", {"prompt": A["prompt"]}))
    return {k: job[k] for k in ("jobId", "revision", "spec")}


def upload_image(owner="a", key="photo", text=False, *, purpose="editor"):
    import io
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (24, 12), "green").save(output, "PNG")
    reply = control.post(
        f"/v1/sites/founder-{owner}/files",
        headers={"Authorization": f"Bearer dev-{owner}", "Idempotency-Key": key},
        params={"name": "memo.txt"} if text else {"name": "photo.png", "purpose": purpose},
        content=b"secret" if text else output.getvalue(),
    )
    assert reply.status_code == 201
    return "asset_upload_" + reply.json()["fileId"]


def select_photo(draft, asset):
    draft["spec"]["blocks"][2]["props"]["cards"][0]["image"] = asset


def test_upload_requires_owner_and_image_slot(manual_draft, monkeypatch, tmp_path):
    from packages import stock_photos

    # Missing approval evidence must not depend on the local component checkout.
    monkeypatch.setattr(stock_photos, "ROOT", tmp_path / "missing-approval")
    draft = manual_draft
    own, other, text = upload_image(), upload_image("b"), upload_image(key="text", text=True)
    menu = SITE + "editor-images"
    listed = control.get(menu, headers=AUTH).json()["images"]
    assert [item["id"] for item in listed if item["source"] == "upload"] == [own]
    assert control.get(menu + "/" + own, headers={"Authorization": "Bearer dev-b"}).status_code == 403
    assert control.get(menu + "/" + other, headers=AUTH).status_code == 404
    for asset in (other, text, "asset_stock_", "asset_stock_unknown", "asset_upload_../", "https://outside.test/x"):
        select_photo(draft, asset)
        # A well-formed stock ID requires the receipt even on the first use.
        status = 503 if asset == "asset_stock_unknown" else 422
        assert save(draft).status_code == status
        assert post("releases", draft).status_code == status
        edit = dict(spec=draft["spec"], request="수정", revision=draft["revision"])
        assert post(f"generations/{draft['jobId']}/edits", edit).status_code == status
        pages = [dict(path="more", title="추가", spec=draft["spec"])]
        assert post("pages", dict(version=0, pages=pages)).status_code == status
    select_photo(draft, own)
    draft["spec"]["blocks"][2]["props"]["cards"][0]["button"]["url"] = own
    assert save(draft).status_code == 422


def test_published_image_revalidates_after_read_transaction(manual_draft, monkeypatch, tmp_path):
    import hashlib
    import sqlite3
    import files

    from packages import section_images

    photo = upload_image()
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    assert post("releases", manual_draft).status_code == 202
    url = "/sites/founder-a/images/" + photo
    public = TestClient(runtime)
    calls = []
    lookup, read = section_images.image_digest, section_images._read

    def snapshot(conn, *args, **kwargs):
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        calls.append(conn)
        return lookup(conn, *args, **kwargs)

    def outside_transaction(*args):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            calls[-1].execute("SELECT 1")
        return read(*args)

    monkeypatch.setattr(section_images, "image_digest", snapshot)
    monkeypatch.setattr(files, "image_digest", snapshot)
    monkeypatch.setattr(section_images, "_read", outside_transaction)
    first = public.get(url)
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"
    etag = '"' + hashlib.sha256(first.content).hexdigest() + '"'
    assert first.headers["etag"] == etag
    assert public.get(url, headers={"If-None-Match": '"old"'}).content == first.content
    conditional = {"If-None-Match": etag}
    preview = control.get(SITE + "editor-images/" + photo, headers={**AUTH, **conditional})
    assert preview.content == first.content and "etag" not in preview.headers
    assert preview.headers["cache-control"] == "private, no-store"

    monkeypatch.setattr(section_images, "_read", lambda *_: pytest.fail("read on a cache hit"))
    for value in (etag, '"other", W/' + etag, "*"):
        cached = public.get(url, headers={"If-None-Match": value})
        assert cached.status_code == 304 and cached.content == b""
        assert cached.headers["etag"] == etag and cached.headers["cache-control"] == "private, no-cache"
    path = tmp_path / "files" / "founder-a" / photo.removeprefix("asset_upload_")
    path.rename(path.with_suffix(".away"))
    assert public.get(url, headers=conditional).status_code == 404
    path.with_suffix(".away").rename(path)
    monkeypatch.setattr(section_images, "_read", read)
    assert post("unpublish", {}).status_code == 200
    assert public.get(url, headers=conditional).status_code == 404


def test_batch_reclaims_unreferenced_before_limit_and_keeps_other_pages(manual_draft, monkeypatch):
    from packages import section_images
    from packages.local import db, put

    monkeypatch.setattr(section_images, "MAX_PINNED", 3)
    spare, preserved, first, second = [upload_image(key=f"img-{i}") for i in range(4)]
    with db() as conn:
        for asset in (spare, preserved):
            select_photo(manual_draft, asset)
            section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
        put(conn, "founder-a", "draft", "current", {"jobId": manual_draft["jobId"], "spec": manual_draft["spec"]})
    pages = []
    for index, asset in enumerate((first, second, preserved)):
        select_photo(manual_draft, asset)
        pages.append(dict(path=f"p{index}", title="A page", spec=deepcopy(manual_draft["spec"])))
    result = post("pages", dict(version=0, pages=pages))
    assert result.status_code == 200, result.text
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {first, second, preserved}


def test_expired_unused_pin_can_be_replaced_and_discarded_after_commit(manual_draft, monkeypatch):
    import files
    from packages import section_images
    from packages.local import db

    monkeypatch.setattr(files, "KEEP", 1)
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    first = upload_image()
    select_photo(manual_draft, first)
    with db() as conn:
        section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
    monkeypatch.setattr(section_images, "MAX_PINNED", 2)
    second = upload_image(key="second")
    original = section_images.photo_path("founder-a", first)
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    select_photo(manual_draft, second)
    assert save(manual_draft).status_code == 200
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {second}
    assert original.exists()
    upload_image(key="note", text=True)
    assert not original.exists()


def test_draft_return_to_original_recovers_capacity(manual_draft, monkeypatch):
    from packages import section_images
    from packages.local import db

    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    original = deepcopy(manual_draft)
    photo = upload_image()
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    assert save(original).status_code == 200
    with db() as conn:
        assert not section_images.pinned(conn, "founder-a")
    new = upload_image(key="next")
    select_photo(manual_draft, new)
    assert save(manual_draft).status_code == 200
    # A temporary attachment is not lost when a draft releases its pin.
    assert control.get(SITE + "editor-images/" + photo, headers=AUTH).status_code == 200


@pytest.mark.parametrize("kind", [
    "release-history", "release-input", "published-pages", "job", "job-input", "draft", "page-drafts", "active",
])
def test_cleanup_keeps_history_and_unlinks_only_expired_files(kind, manual_draft, monkeypatch, tmp_path):
    import files
    from packages import section_images
    from packages.local import db, put

    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    monkeypatch.setattr(files, "KEEP", 1)
    asset = upload_image()
    select_photo(manual_draft, asset)
    assert save(manual_draft).status_code == 200
    folder = tmp_path / "files" / "founder-a"
    path = folder / asset.removeprefix("asset_upload_")
    upload_image(key="note", text=True)
    with db() as conn:
        put(conn, "founder-a", "draft", "current", None)
        put(conn, "founder-a", kind, "prior", {"spec": manual_draft["spec"]})
        assert asset in section_images.free_unused_pins(conn, "founder-a", expired=[])
        put(conn, "founder-a", kind, "prior", None)
        put(conn, "founder-b", kind, "prior", {"spec": manual_draft["spec"]})
    assert path.exists()
    upload_image(key="fresh")
    assert not path.exists()
    with db() as conn:
        assert asset not in section_images.pinned(conn, "founder-a")


def test_editor_photo_limit_preserves_pins_and_inflight_files(manual_draft, monkeypatch, tmp_path):
    from packages import section_images
    from packages.local import db

    assert section_images.MAX_PINNED == 50
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    photo = upload_image()
    pending = upload_image(key="pending")
    select_photo(manual_draft, photo)
    assert save(manual_draft).status_code == 200
    folder = tmp_path / "files" / "founder-a"
    initial = {item.name: item.read_bytes() for item in folder.iterdir()}
    assert len(initial) == 2
    select_photo(manual_draft, pending)
    rejected = save(manual_draft)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_LIMIT"
    assert post("pages", dict(version=0, pages=[dict(path="more", title="More", spec=manual_draft["spec"])])).status_code == 409
    # The stored idempotency result still works, but no additional image is written.
    assert upload_image() == photo
    rejected = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "overflow"},
        params={"name": "new.webp", "purpose": "editor"}, content=next(iter(initial.values())),
    )
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_LIMIT"
    assert {item.name: item.read_bytes() for item in folder.iterdir()} == initial
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {photo}
    # Ordinary attachments can still be sent, but cannot bypass the selection cap.
    select_photo(manual_draft, upload_image(key="attached", purpose="attachment"))
    assert save(manual_draft).json()["detail"] == "SITE_IMAGE_LIMIT"
    select_photo(manual_draft, photo)
    assert post("releases", manual_draft).status_code == 202
    assert TestClient(runtime).get("/sites/founder-a/images/" + photo).status_code == 200
    assert upload_image(owner="b")
    assert upload_image(key="notes", text=True)


def test_fifty_recoverable_photos_do_not_exhaust_draft_slots(manual_draft):
    from packages import section_images
    from packages.local import db, put

    previous = [upload_image(key=f"old-{i}") for i in range(50)]
    with db() as conn:
        for index, photo in enumerate(previous):
            select_photo(manual_draft, photo)
            section_images.require_uploads(conn, "founder-a", manual_draft["spec"], pin=True)
            kind = ("job", "release-history", "release-input")[index % 3]
            put(conn, "founder-a", kind, f"old-{index}", {"spec": manual_draft["spec"]})
    newest = upload_image(key="next")
    select_photo(manual_draft, newest)
    assert save(manual_draft).status_code == 200
    assert control.get(SITE + "editor-images/" + previous[0], headers=AUTH).status_code == 200
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {*previous, newest}


@pytest.mark.parametrize("legacy", [True, False])
def test_retained_bytes_include_old_jobs_and_keep_ordinary_attachments(manual_draft, monkeypatch, legacy):
    from packages import section_images
    from packages.local import db, put

    assert section_images.MAX_PINNED_BYTES == 250_000_000
    original = deepcopy(manual_draft)
    first = upload_image()
    data = section_images.photo_path("founder-a", first).read_bytes()
    monkeypatch.setattr(section_images, "MAX_PINNED_BYTES", len(data))
    select_photo(manual_draft, first)
    assert save(manual_draft).status_code == 200
    with db() as conn:
        put(conn, "founder-a", "job", "old", {"spec": manual_draft["spec"]})
        if legacy:
            pins = section_images.pinned(conn, "founder-a")
            del pins[first]["size"]
            put(conn, "founder-a", "files", "editor", pins)
    assert save(original).status_code == 200
    rejected = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "editor-overflow"},
        params={"name": "new.webp", "purpose": "editor"}, content=data,
    )
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_STORAGE_LIMIT"
    attached = control.post(
        SITE + "files", headers={**AUTH, "Idempotency-Key": "ordinary"},
        params={"name": "new.webp"}, content=data,
    )
    assert attached.status_code == 201
    select_photo(manual_draft, "asset_upload_" + attached.json()["fileId"])
    rejected = save(manual_draft)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "SITE_IMAGE_STORAGE_LIMIT"
    assert save(original).status_code == 200
    select_photo(manual_draft, first)
    assert save(manual_draft).status_code == 200
    assert control.get(SITE + "editor-images/" + first, headers=AUTH).content == data
    with db() as conn:
        assert set(section_images.pinned(conn, "founder-a")) == {first}


def test_photo_visibility_and_restore(manual_draft, monkeypatch, tmp_path):
    from packages import section_images
    from packages.sitespec import spec_hash
    import files

    public = TestClient(runtime)
    draft = manual_draft
    original = deepcopy(draft)
    photo = upload_image()
    image_url = "/sites/founder-a/images/" + photo
    preview = control.get(SITE + "editor-images/" + photo, headers=AUTH)
    assert preview.headers["content-type"] == "image/webp"
    assert public.get(image_url).status_code == 404
    draft["spec"]["brandColor"] = "#2B1A66"
    draft["spec"]["blocks"][2]["background"] = "tint"
    select_photo(draft, photo)
    assert save(draft).json()["spec"] == draft["spec"]
    assert public.get(image_url).status_code == 404
    assert post("releases", draft).status_code == 202
    current = public.get("/sites/founder-a").json()
    assert current["spec"] == draft["spec"]
    assert public.get(image_url).content == preview.content
    assert public.get(image_url.replace("founder-a", "founder-b")).status_code == 404
    assert post("unpublish", {}).status_code == 200
    assert public.get(image_url).status_code == 404
    assert post("reopen", {}).status_code == 200
    assert public.get(image_url).content == preview.content

    # One editing slot. Release history retains the first photo without occupying
    # that slot once the owner removes it from the saved draft.
    monkeypatch.setattr(section_images, "MAX_PINNED", 1)
    monkeypatch.setattr(files, "KEEP", 1)
    original.update(revision=draft["revision"] + 1, baseRelease=current["releaseId"])
    assert save(original).status_code == 200
    next_photo = upload_image(key="next")
    assert public.get(image_url).content == preview.content
    second = dict(deepcopy(draft), baseRelease=current["releaseId"], revision=draft["revision"] + 1)
    second["spec"].pop("brandColor")
    second["spec"]["blocks"][2].pop("background")
    select_photo(second, next_photo)
    releases = SITE + "releases"
    second_key = {**AUTH, "Idempotency-Key": "second"}
    assert control.post(releases, headers=second_key, json=second).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == second["spec"]
    assert public.get(image_url).status_code == 404

    restore = dict(targetGeneration=1, expectedGeneration=2, targetHash=spec_hash(draft["spec"]))
    key = {**AUTH, "Idempotency-Key": "restore"}
    path = tmp_path / "files" / "founder-a" / photo.removeprefix("asset_upload_")
    path.write_bytes(b"wrong")
    assert control.post(releases, headers=key, json=restore).status_code == 409
    assert public.get("/sites/founder-a").json()["spec"] == second["spec"]
    path.write_bytes(preview.content)
    assert control.post(releases, headers=key, json=restore).status_code == 202
    assert public.get("/sites/founder-a").json()["spec"] == draft["spec"]
    assert public.get(image_url).content == preview.content
    assert public.get(image_url.replace(photo, next_photo)).status_code == 404


def test_stock_choices_require_approval_and_respect_personal_slots(page, monkeypatch):
    import sys
    from types import SimpleNamespace
    import packages
    from packages import section_images

    asset = "asset_stock_sample"
    checked = []
    receipt = SimpleNamespace(require_available=checked.append)
    monkeypatch.setitem(sys.modules, "packages.stock_photos", receipt)
    monkeypatch.setattr(packages, "stock_photos", receipt, raising=False)
    monkeypatch.setattr(section_images, "_stock", lambda: {asset: ("Sample", False)})
    new = deepcopy(page)
    select_photo({"spec": new}, asset)
    assert section_images.editable(None, "founder-a", page, new)
    assert checked == [asset]
    for target in (page, new):
        target["blocks"][2]["type"] = "CaseCards"
    assert not section_images.editable(None, "founder-a", page, new)
    for target in (page, new):
        target["blocks"][2]["type"] = "CategoryCards"
        target["blocks"][1]["props"]["backgroundImage"] = "asset_original"
    new["blocks"][1]["props"]["backgroundImage"] = asset
    assert not section_images.editable(None, "founder-a", page, new)


def test_static_build_only_stages_selected_images(manual_draft, monkeypatch, tmp_path):
    from packages import publish_assets as assets

    root = tmp_path / "public"
    for name in ("_next/static/page.js", "sections/site.css", "sections/page.js", "sections/start.js",
                 "sections/lengths.js", "sections/review/render.js", "sections/photos/upload_leaked.webp"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b'fetch("/__published.json")')
    (root / "index.html").write_text('<html><body><script src="/_next/static/page.js"></script></body></html>')
    upload_image(key="private")
    asset = upload_image()
    select_photo(manual_draft, asset)
    assert save(manual_draft).status_code == 200
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setattr(assets, "_aws", lambda: ({"Bucket": "fake", "PhotoLayout": "site-set-v1"}, None, None))
    stored = {}
    monkeypatch.setattr(assets, "_verify_or_upload", lambda s3, bucket, key, data: stored.update({key: data}))
    build, photos = assets._stage(root, [manual_draft["spec"]], "founder-a")
    images = {k: v for k, v in stored.items() if k.endswith(".webp")}
    assert f"build/{build}/index.html" in stored
    assert list(images) == [f"public/{assets._owner('founder-a')}/photos/{photos}/{asset[6:]}.webp"]
    assert next(iter(images.values())) == control.get(SITE + "editor-images/" + asset, headers=AUTH).content
    select_photo(manual_draft, "asset_stock_missing")
    with pytest.raises(assets.PublishError, match="stock_missing.webp"):
        assets._files(root, [manual_draft["spec"]])


@pytest.fixture
def reply(monkeypatch):
    monkeypatch.setenv("GRIGO_AI_MODE", "openai")
    data = {}

    def ask(rules, message, check, stopped, kind, tokens=4096, files=()):
        assert tokens > 4096
        data.update(message=message, files=files)
        content = [{"text": json.dumps(data["answer"])}]
        raw = {"stopReason": "end_turn", "output": {"message": {"content": content}}}
        return check(json.dumps(raw).encode())

    monkeypatch.setattr(provider, "ask", ask)
    monkeypatch.setattr(
        "workers.ai.sections.photos.find",
        lambda _: {
            "asset_hero-bg": "배경",
            "asset_avatar": "강사",
            "asset_banner-art": "배너",
        },
    )
    example = json.loads(
        (COMPONENTS / "examples/site-weekend-data.json").read_text("utf8")
    )
    header, hero, _, about, category, classes, _, banner, footer = example["sections"]
    data["about"] = about
    data["menu"] = header["props"]["menu"][:3]
    header["props"]["menu"] = data["menu"][1:]
    data["blocks"] = [header, hero, category, classes, banner, footer]
    return data


@components
@pytest.mark.parametrize("notices", [[], [{"id": "photo", "title": "사진 확인", "detail": "선택한 사진을 확인해 주세요.", "required": True}], [{"id": "broken"}]])
def test_generate(reply, monkeypatch, notices):
    from workers.ai.sections.generate import generate, to_page, to_spec

    sections = [
        {"type": b["type"], "variant": b["variant"], "props": b["props"]}
        for b in reply["blocks"]
    ]
    plan = [
        {"type": s["type"], "variant": s["variant"], "required": True} for s in sections
    ]
    monkeypatch.setattr("workers.ai.sections.compose.draw", lambda *_: plan)
    reply["answer"] = {"theme": "clean-blue", "sections": sections, "notes": notices}
    prompt = json.dumps(sections, ensure_ascii=False)
    result = generate(prompt)
    expected = notices if notices and "required" in notices[0] else []
    assert result.get("notes", []) == expected
    spec = result["spec"]
    assert "notes" not in spec
    assert all(spec[key] for key in ("theme", "fill", "space"))
    PAGE.validate_python(spec)
    page = to_page(spec)
    assert (page["fill"], page["space"]) == (spec["fill"], spec["space"])
    assert to_spec(page) == spec
    blocks = spec["blocks"]
    assert [(b["type"], b["variant"]) for b in blocks] == [
        (s["type"], s["variant"]) for s in sections
    ]
    message = reply["message"].split("<요청>")[0]
    for s in sections:
        _, found, message = message.partition(f"{s['type']}({s['variant']})")
        assert found
    # 인사나 질문이면 페이지로 만들지 않는다(#93).
    page = reply["answer"]
    reply["answer"] = {"pageType": "none", "notes": []}
    with pytest.raises(NotPageRequest):
        generate("안녕")
    reply["answer"] = page
    for bad in (
        sections[:2] + sections[3:],
        sections[:2] + sections[2:4][::-1] + sections[4:],
    ):
        reply["answer"]["sections"] = bad
        with pytest.raises(ValueError):
            generate(prompt)
    for key, value in (
        ("description", "98765원"),
        ("backgroundImage", "asset_unknown"),
    ):
        reply["answer"]["sections"] = deepcopy(sections)
        reply["answer"]["sections"][1]["props"][key] = value
        with pytest.raises(ValueError):
            generate(prompt)
    # A number written only in an attached text is known, one from nowhere is not.
    reply["answer"]["sections"] = deepcopy(sections)
    reply["answer"]["sections"][1]["props"]["description"] = "98765원"
    files = [("notes.txt", "수강료 98,765원"), ("photo.jpg", b"webp")]
    assert generate(prompt, files=files)["spec"]["blocks"][1]["props"]["description"] == "98765원"
    assert reply["files"] == files


def _saved_sections(name):
    from workers.ai.sections.generate import to_spec

    return to_spec(json.loads((COMPONENTS / "examples" / f"site-{name}.json").read_text("utf8")))


@components
@pytest.mark.parametrize(("name", "kind", "destination"), [
    ("screen-hero", "ToolCards", "ClassCards"),
    ("center-hero", "ServiceTiles", "ServiceRows"),
])
def test_edit_saved_sections_cleans_removed_target(reply, name, kind, destination):
    from workers.ai.sections import parts
    from workers.ai.sections.edit import apply, edit
    from workers.ai.sections.generate import to_page, to_spec

    page = _saved_sections(name)
    current = kind in parts.catalog()["$defs"]
    if not current:
        # No private retired examples on the new pin. Exercise the same cleanup
        # on a minimal saved block without asking the provider to author it.
        props = ({"cards": [{"visual": {"kind": "color"}} for _ in range(3)]}
                 if kind == "ToolCards" else {"tiles": [{"target": "none"} for _ in range(2)]})
        page["blocks"] = [
            dict(type=kind, id="old", variant="basic", props=props),
            dict(type=destination, id="gone", variant="basic", props={}),
        ]
    by_type = {block["type"]: block for block in page["blocks"]}
    source = by_type[kind]
    if kind == "ToolCards":
        cards = source["props"]["cards"]
        cards[0]["button"] = {"label": "보기", "target": destination}
        cards[0]["visual"] = {"kind": "color"}
        for card in cards[1:]:
            card["button"] = {"label": "신청", "target": "open-apply"}
    else:
        tiles = source["props"]["tiles"]
        tiles[0].update(target=destination, mark={"kind": "none"})
        tiles[1]["mark"] = {"kind": "icon", "icon": "check_circle"}
    original = deepcopy(page)
    reply["answer"] = {"changes": [{"op": "remove", "id": by_type[destination]["id"]}]}
    if current:
        changed = edit(page, "연결된 목록을 삭제해줘")["spec"]
    else:
        changed = to_spec(apply(to_page(page), reply["answer"]["changes"]))
    assert page == original
    assert destination not in {block["type"] for block in changed["blocks"]}
    kept = next(block for block in changed["blocks"] if block["id"] == source["id"])
    assert kept["type"] == kind
    if kind == "ToolCards":
        cards = kept["props"]["cards"]
        assert "button" not in cards[0] and cards[0]["visual"] == {"kind": "graphic", "graphic": "practice"}
        assert cards[1]["button"]["target"] == "open-apply" and "button" not in cards[2]
    else:
        tiles = kept["props"]["tiles"]
        assert tiles[0]["target"] == "none" and all(tile["mark"] == {"kind": "none"} for tile in tiles)


@components
@pytest.mark.parametrize("invented", ["최고", "3개월"])
def test_edit_saved_overview_requires_original_fact(reply, invented):
    from workers.ai.sections.edit import edit

    from workers.ai.sections import parts

    page = _saved_sections("steps")
    if "OverviewBand" not in parts.catalog()["$defs"]:
        assert all(s["type"] != "OverviewBand" for s in page["blocks"])
        section = {"type": "OverviewBand", "props": {"stats": [{"value": invented}]}}
        issues = parts.errors({"sections": [section]}, "3회")
        assert len(issues) == 1 and "OverviewBand: 운영자가 준 글" in issues[0]
        assert not parts.errors({"sections": [section]}, invented)
        return
    overview = next(block for block in page["blocks"] if block["type"] == "OverviewBand")
    overview["props"]["stats"][0]["value"] = "3회"
    revised = deepcopy(overview)
    ident = revised.pop("id")
    revised["props"]["stats"][0]["value"] = invented
    reply["answer"] = {"changes": [{"op": "replace", "id": ident, "section": revised}]}
    with pytest.raises(ValueError, match="OverviewBand: 운영자가 준 글"):
        edit(page, "요약 수정해줘")
    revised["props"]["stats"][0]["value"] = "공식"
    changed = edit(page, "요약 수정해줘", prompt="공식")["spec"]
    saved = next(block for block in changed["blocks"] if block["id"] == ident)
    assert saved["props"]["stats"][0]["value"] == "공식"


@components
@pytest.mark.parametrize(("name", "kind"), [
    ("screen-hero", "ToolCards"), ("center-hero", "ServiceTiles"), ("steps", "OverviewBand"),
])
def test_retired_section_is_existing_only(name, kind):
    from workers.ai.sections import parts
    from workers.ai.sections.edit import apply, change_schema, usable
    from workers.ai.sections.generate import to_page

    page = to_page(_saved_sections(name))
    available = kind in parts.catalog()["$defs"]
    if available:
        legacy = deepcopy(next(block for block in page["sections"] if block["type"] == kind))
        ident = legacy.pop("id")
    else:
        assert not parts.LEGACY_SECTIONS.intersection(s["type"] for s in page["sections"])
        legacy = dict(type=kind, variant="basic", props={})
        with pytest.raises(ValueError, match="먼저 변환"):
            usable({"sections": [*page["sections"], dict(legacy, id="old")]}, "수정")
    other = page["sections"][0]["id"]
    assert kind not in parts.MENU and kind not in parts.RULES and parts.menu_label(kind)
    choices = usable(page, "섹션 하나 추가")
    assert (kind in choices) == available
    schema = change_schema(choices, {}, set(choices), [s["id"] for s in page["sections"]])
    changes = schema["properties"]["changes"]["items"]["anyOf"]
    add = next(item["properties"]["section"] for item in changes if item["properties"]["op"]["const"] == "add")
    if "$ref" in add:
        assert add["$ref"] == "#/$defs/Section"
        add = schema["$defs"]["Section"]
    assert add["anyOf"] and all(item["$ref"].rsplit("/", 1)[-1] not in parts.LEGACY_SECTIONS for item in add["anyOf"])
    assert not parts.LEGACY_SECTIONS.intersection(usable(to_page(_saved_sections("weekend-data")), "섹션 추가"))
    for change in ({"op": "add", "after": other}, {"op": "replace", "id": other}):
        with pytest.raises(ValueError, match="기존 자리"):
            apply(page, [dict(change, section=legacy)])
    if available:
        result = apply(page, [{"op": "replace", "id": ident, "section": legacy}])
        assert any(s["id"] == ident and s["type"] == kind for s in result["sections"])
    else:
        assert not parts.LEGACY_SECTIONS.intersection(schema["$defs"])


@components
def test_edit(reply):
    from workers.ai.sections.edit import edit

    blocks = reply["blocks"]
    page = {
        "schemaVersion": 2,
        "pageType": "landing",
        "siteName": "주말데이터",
        "theme": "clean-blue",
        "blocks": blocks,
    }
    header, hero, category, classes, banner, footer = blocks

    def run(*changes, reason=None, source=page, files=()):
        reply["answer"] = {"changes": changes, "reason": reason}
        return edit(deepcopy(source), "수업 수정", files=files)

    section = deepcopy(banner)
    ident = section.pop("id")
    section["props"]["title"] = "새 수업"
    changed = run({"op": "replace", "id": ident, "section": section})
    assert changed["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=ident), footer]
    )
    moved = run({"op": "move", "id": classes["id"], "after": hero["id"]})
    assert moved["spec"] == dict(
        page, blocks=[header, hero, classes, category, banner, footer]
    )
    branded = run({"op": "setBrand", "brandColor": "#123ABC"})
    assert branded["spec"] == dict(page, brandColor="#123ABC")
    styled = dict(page, fill="gradient", space="narrow")
    changed = run({"op": "setBrand", "fill": "solid", "space": "wide"}, source=styled)
    assert changed["spec"] == dict(page, fill="solid", space="wide")
    branded = run({"op": "setBrand", "brandColor": "#123ABC"}, source=styled)
    assert branded["spec"] == dict(styled, brandColor="#123ABC")
    full = deepcopy(page)
    full["blocks"].insert(2, reply["about"])
    full["blocks"][0]["props"]["menu"] = reply["menu"]
    removed = run({"op": "remove", "id": reply["about"]["id"]}, source=full)
    assert removed["spec"] == page
    source = dict(page, blocks=blocks[:4] + [footer])
    added = run(
        {"op": "add", "after": classes["id"], "section": section}, source=source
    )
    new = added["spec"]["blocks"][4]["id"]
    assert new not in {b["id"] for b in source["blocks"]}
    assert added["spec"] == dict(
        page, blocks=blocks[:4] + [dict(section, id=new), footer]
    )
    section["props"]["title"] = "모집 98765명"
    priced = {"op": "replace", "id": ident, "section": section}
    with pytest.raises(ValueError):
        run(priced)
    files = [("notes.txt", "모집 98765명")]
    assert run(priced, files=files)["spec"]["blocks"][4]["props"] == section["props"]
    assert reply["files"] == files
    with pytest.raises(ValueError):
        run({"op": "remove", "id": "unknown"})
    with pytest.raises(ValueError):
        run()
    assert run(reason="불가능") == {"spec": page, "reason": "불가능"}


@components
def test_copy_edit_preserves_direct_choices(reply):
    from workers.ai.sections.edit import edit

    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "주말데이터",
            "theme": "clean-blue", "brandColor": "#2468AC", "blocks": reply["blocks"]}
    banner = page["blocks"][4]
    replacement = deepcopy(banner)
    ident = replacement.pop("id")
    replacement["props"]["title"] = "새 소식"
    banner["background"] = "#ECE7FF"
    banner["props"]["image"] = "asset_upload_" + "a" * 32
    reply["answer"] = {"changes": [
        {"op": "setBrand", "brandColor": "#DEAD00"},
        {"op": "replace", "id": ident, "section": replacement},
    ]}
    edited = edit(page, "제목을 새 소식으로 바꿔줘")
    assert "대표 색은 유지" in edited["reason"]
    result = edited["spec"]
    assert result["brandColor"] == "#2468AC"
    assert result["blocks"][4] == {**banner, "props": {**banner["props"], "title": "새 소식"}}


@components
@pytest.mark.parametrize("prefix", [None, "일부 요청은 처리할 수 없어요."])
def test_copy_only_color_reply_explains_unchanged_page(reply, page, prefix):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["brandColor"] = "#101820"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": "#9B3A18"}], "reason": prefix}
    edited = edit(page, "제목을 ‘오렌지’로 바꿔줘")
    assert edited["spec"] == page
    assert "대표 색은 유지" in edited["reason"] and "대표 색을 오렌지로" in edited["reason"]
    if prefix:
        assert prefix in edited["reason"]


@pytest.mark.parametrize("prefix", ["asset_upload_", "asset_stock_"])
@pytest.mark.parametrize("order", ["AC", "CAB", "AXBC"])
def test_photo_matches_card_after_delete_reorder_or_insert(prefix, order):
    from workers.ai.sections.appearance import retain_photos

    old = [{"title": key, "image": prefix + key.lower() * 32} for key in "ABC"]
    new = [{"title": key, "image": "asset_new"} for key in order]
    retain_photos(old, new, {item["image"] for item in old})
    assert [(card["title"], card["image"]) for card in new] == [
        (key, "asset_new" if key == "X" else prefix + key.lower() * 32) for key in order
    ]


def test_photo_protection_does_not_guess_people_or_restore_withheld_photos():
    from workers.ai.sections.appearance import retain_photos

    before = [
        {"id": "a", "name": "A", "avatar": "asset_stock_a"},
        {"id": "b", "name": "B", "avatar": "asset_stock_b"},
        {"name": "C", "avatar": "asset_stock_c"},
        {"name": "C", "avatar": "asset_stock_d"},
        {"name": "D", "avatar": "asset_stock_e"},
    ]
    after = [
        {"id": "a", "name": "X", "avatar": "asset_new"},
        {"id": "b", "name": "B", "avatar": "asset_new"},
        {"name": "C", "avatar": "asset_new"},
        {"name": "D", "avatar": "asset_new"},
        {"name": "D", "avatar": "asset_new"},
    ]
    approved = {card["avatar"] for card in before} - {"asset_stock_b"}
    assert retain_photos(before, deepcopy(after), approved) == after
    strip = ["asset_stock_c", "asset_stock_a"]
    assert retain_photos(strip[::-1], strip.copy(), approved, "images") == strip


OWNED = ["asset_upload_" + key * 32 for key in "abcd"]


@pytest.fixture(params=[
    ("골목 카페", ["핸드드립", "라떼 아트", "원두 볶기"]),
    ("숲 요가", ["빈야사", "필라테스", "호흡 명상"]),
], ids=["cafe", "yoga"])
def owned(reply, request, monkeypatch):
    """run(request, change) edits the page and allows one rewrite, like provider.ask."""
    from test_photo_sets import full_photo_page

    from workers.ai.sections.edit import edit

    page = full_photo_page()
    page["siteName"], titles = request.param
    blocks = {b["type"]: b for b in page["blocks"]}
    for card, title, image in zip(blocks["ItemCards"]["props"]["cards"], titles, OWNED):
        card.update(title=title, visual={"kind": "photo", "image": image})
    blocks["ContactBand"]["props"]["image"] = OWNED[3]
    once = provider.ask

    def ask(*args):
        try:
            return once(*args)
        except ValueError as error:
            run.errors.append(str(error))
            return once(*args)

    monkeypatch.setattr(provider, "ask", ask)

    def run(prompt, change, reason=None):
        after = {b["type"]: b for b in deepcopy(page["blocks"])}
        change(after)
        reply["answer"] = {"changes": [
            {"op": "replace", "id": old["id"], "section": {k: v for k, v in new.items() if k != "id"}}
            for old, new in zip(page["blocks"], after.values()) if new != old
        ]}
        if reason is not None:
            reply["answer"]["reason"] = reason
        run.errors = []
        result = edit(deepcopy(page), prompt)
        return {b["type"]: b for b in result["spec"]["blocks"]}, result["reason"]

    run.page, run.blocks = page, blocks
    return run


def card_photos(blocks):
    return [card["visual"].get("image") for card in blocks["ItemCards"]["props"]["cards"]]


OTHER, NONE = {"kind": "photo", "image": "asset_banner-art"}, {"kind": "none"}


def rewrite(visual, band=None, title=None):
    def change(blocks):
        cards = blocks["ItemCards"]["props"]["cards"]
        card = cards[0]
        card["description"] = "편하게 배워요"
        for item in cards if visual == NONE else cards[:1]:  # cards must share one kind
            item["visual"] = visual
        if title:
            card["title"] = title
        if band:
            blocks["ContactBand"]["props"]["image"] = band
    return change


@components
@pytest.mark.parametrize(("prompt", "change"), [
    ("이 섹션을 더 친근하게 고쳐줘", rewrite(NONE)),
    ("이 섹션을 더 친근하게 고쳐줘", rewrite(OTHER)),
    ("후기를 하나 더 넣어줘", rewrite(NONE, "asset_avatar")),
    ("사진은 그대로 두고 문구만 바꿔줘", rewrite(OTHER, "asset_avatar")),
    ("카드 문구를 쉽게 바꿔줘", rewrite(NONE)),
])
def test_unrequested_photo_change_is_put_back(owned, prompt, change):
    blocks, reason = owned(prompt, change)
    assert card_photos(blocks) == OWNED[:3]
    assert blocks["ContactBand"]["props"]["image"] == OWNED[3]
    assert blocks["ItemCards"]["props"]["cards"][0]["description"] == "편하게 배워요"
    assert "사진을 유지" in reason and not owned.errors


@components
def test_photo_of_renamed_card_is_asked_back_once_then_reported(owned, monkeypatch):
    prompt, change = "첫 번째 카드 문구를 쉽게 바꿔줘", rewrite(OTHER, title="처음 만나는 시간")
    blocks, reason = owned(prompt, change)
    assert card_photos(blocks) == ["asset_banner-art", *OWNED[1:3]]
    assert len(owned.errors) == 1
    assert blocks["ItemCards"]["id"] in owned.errors[0] and OWNED[0] in owned.errors[0]
    assert "사진 1장" in reason

    # A broken rewrite must not cost the owner the first, otherwise valid, edit.
    retry = provider.ask

    def ask(rules, message, check, *args):
        def once(raw):
            try:
                return check(raw)
            except ValueError:
                raise provider.InvalidOutput("rewrite failed") from None
        return retry(rules, message, once, *args)

    monkeypatch.setattr(provider, "ask", ask)
    assert owned(prompt, change) == (blocks, reason)


@components
def test_layout_without_photo_room_is_reported_not_rejected(owned):
    def change(blocks):
        blocks["ContactBand"]["variant"] = "plain"
        del blocks["ContactBand"]["props"]["image"]

    blocks, reason = owned("이 섹션을 더 간단하게 고쳐줘", change)
    assert "image" not in blocks["ContactBand"]["props"]
    assert len(owned.errors) == 1 and "사진 1장" in reason


@components
@pytest.mark.parametrize("prompt", ["카드 사진을 바꿔줘", "배경은 그대로 두고 사진만 바꿔줘", "로고를 그대로 쓰지 말고 바꿔줘. 제목도 수정해줘"])
def test_requested_photo_change_is_kept(owned, prompt):
    blocks, reason = owned(prompt, rewrite(OTHER))
    assert card_photos(blocks) == ["asset_banner-art", *OWNED[1:3]]
    assert (reason, owned.errors) == (None, [])


@components
def test_deleted_card_takes_only_its_own_photo(owned):
    def change(blocks):
        cards = blocks["ItemCards"]["props"]["cards"]
        del cards[1]
        cards[1]["visual"] = OTHER

    blocks, reason = owned("두 번째 카드를 삭제해줘", change)
    assert card_photos(blocks) == [OWNED[0], OWNED[2]]
    assert "사진을 유지" in reason and not owned.errors


@components
def test_new_person_does_not_get_the_old_photo(owned):
    owned.blocks["ReviewCards"]["props"]["cards"][0].update(name="김하나", avatar="asset_upload_" + "e" * 32)

    def change(blocks):
        card = blocks["ReviewCards"]["props"]["cards"][0]
        card["name"] = "이두리"
        del card["avatar"]

    blocks, reason = owned("첫 후기를 이두리 님으로 고쳐줘", change)
    assert "avatar" not in blocks["ReviewCards"]["props"]["cards"][0]
    assert owned.errors == [] and "사진 1장" in reason  # asking for it back would put it on the new person

    def both(blocks):
        change(blocks)
        rewrite(OTHER, title="처음 만나는 시간")(blocks)

    _, reason = owned("첫 후기를 이두리 님으로 고쳐줘", both)
    assert OWNED[0] in owned.errors[0] and "e" * 32 not in owned.errors[0]
    assert "사진 2장" in reason


@components
@pytest.mark.parametrize("prompt", ["첫 번째 카드를 삭제해줘", "수업 문구를 쉽게 바꿔줘"])
def test_renumbered_course_keeps_its_own_photo(owned, reply, prompt):
    del owned.page["set"]  # a photo set has no class cards
    owned.page["blocks"] = reply["blocks"]
    classes = reply["blocks"][3]["props"]
    classes["cards"] = classes["cards"][:3]
    for i, card in enumerate(classes["cards"]):
        card.update(courseId=f"course_{i + 1:03}", photo=OWNED[i])

    def change(blocks):
        cards = blocks["ClassCards"]["props"]["cards"]
        del cards[0]
        for card in cards:
            del card["courseId"]  # the model never sees this server field as required

    blocks, reason = owned(prompt, change)
    assert [card["photo"] for card in blocks["ClassCards"]["props"]["cards"]] == OWNED[1:3]
    assert (reason, owned.errors) == (None, [])


@components
def test_photos_swapped_between_cards_are_asked_back(owned):
    owned.blocks["ItemCards"]["props"]["cards"][1]["visual"]["image"] = "asset_banner-art"

    def change(blocks):
        cards = blocks["ItemCards"]["props"]["cards"]
        cards[0]["visual"], cards[1]["visual"] = cards[1]["visual"], cards[0]["visual"]

    _, reason = owned("이 섹션을 더 친근하게 고쳐줘", change)
    assert len(owned.errors) == 1 and OWNED[0] in owned.errors[0] and "사진 1장" in reason


@components
@pytest.mark.parametrize("example", ["brand-hero", "plans"])
def test_replaced_hero_outside_new_pages_has_no_notice(owned, example):
    from test_photo_sets import catalog_example

    del owned.page["set"]
    owned.page["blocks"] = catalog_example(example)["blocks"]
    hero = next(b for b in owned.page["blocks"] if b["type"] in ("HeroBrand", "SlideHero"))
    visual = hero["props"]["visual"] if example == "brand-hero" else hero["props"]["slides"][0]["media"]
    visual.clear()
    visual.update(kind="photo", image=OWNED[0])
    center = catalog_example("center-hero")["blocks"][0]
    blocks, reason = owned("첫 화면을 바꿔줘", lambda blocks: blocks.update({hero["type"]: {**center, "id": hero["id"]}}))
    assert "HeroCenter" in blocks and (reason, owned.errors) == (None, [])


@components
def test_plural_photo_request_removes_photos(owned):
    blocks, reason = owned("Update the title and remove the photos from the cards", rewrite(NONE))
    assert card_photos(blocks) == [None] * 3
    assert (reason, owned.errors) == (None, [])


@components
def test_replaced_section_photos(owned, reply):
    from test_photo_sets import catalog_example

    center, band = catalog_example("center-hero")["blocks"][0], deepcopy(owned.blocks["ContactBand"])
    del owned.page["set"]  # a photo set allows one hero only
    owned.page["blocks"] = reply["blocks"]
    _, hero, _, _, banner, _ = reply["blocks"]
    hero["props"]["backgroundImage"], banner["props"]["image"] = OWNED[:2]
    band["variant"] = "plain"
    del band["props"]["image"]

    def swap(kind, new):
        return lambda blocks: blocks.update({kind: {**new, "id": blocks[kind]["id"]}})

    blocks, reason = owned("첫 화면을 바꿔줘", swap("HeroFull", center))
    assert center["type"] in blocks and (reason, owned.errors) == (None, [])
    blocks, reason = owned("마지막 안내를 더 짧게 고쳐줘", swap("CtaBanner", band))
    assert "ContactBand" in blocks and owned.errors == [] and "사진 1장" in reason


@components
def test_withheld_photo_is_not_put_back(owned):
    owned.blocks["ItemCards"]["props"]["cards"][0]["visual"]["image"] = "asset_stock_withheld"
    blocks, reason = owned("이 섹션을 더 친근하게 고쳐줘", rewrite(OTHER))
    assert card_photos(blocks) == ["asset_banner-art", *OWNED[1:3]]
    assert (reason, owned.errors) == (None, [])


def test_lost_photos_of_items_without_a_title():
    from workers.ai.sections.appearance import lost_photos

    logos = [{"image": image} for image in OWNED[:3]]
    assert not list(lost_photos(logos, logos[1:]))  # one was deleted
    assert list(lost_photos(logos, [*logos[1:], {"image": "asset_new"}])) == [(OWNED[0], False)]
    assert list(lost_photos(OWNED[:3], OWNED[1:3])) == [(OWNED[0], False)]  # a bare photo list has no items to delete
    covers = [{"card": "quote", "image": OWNED[0]}, {"card": "accent", "image": OWNED[1]}]
    swapped = [{"card": "quote", "image": OWNED[1]}, {"card": "accent", "image": OWNED[0]}]
    assert len(list(lost_photos(covers, swapped))) == 2


def test_photo_returns_with_its_alt_text():
    from workers.ai.sections.appearance import retain_photos

    old = [{"title": "A", "image": OWNED[0], "alt": "before"}, {"title": "B", "image": OWNED[1], "alt": "before"}]
    new = [{"title": "A", "alt": "after", "image": "asset_new"}, {"title": "B", "image": OWNED[1], "alt": "after"}]
    assert retain_photos(old, new, OWNED) == [old[0], new[1]]
    assert new[0]["alt"] == "before" and new[1]["alt"] == "after"


@pytest.mark.parametrize(("prompt", "asks"), [
    ("로고를 유지하지 말고 바꿔줘. 제목도 수정해줘", True),
    ("로고를 그대로 유지하지 말고 바꿔줘. 제목도 수정해줘", True),
    ("로고를 그대로 쓰지 말고 바꿔줘", True), ("사진만 바꾸지 말고 제목도 바꿔줘", True),
    ("사진만 바꾸지 말고 두세요", False),
    ("사진을 바꿔줘", True), ("로고 바꿔줘", True), ("Change the photos", True), ("photo를 바꿔줘", True), ("카드를 아이콘으로 바꿔줘", True),
    ("배경은 그대로 두고 사진만 바꿔줘", True), ("사진을 그대로 두지 말고 바꿔줘", True),
    ("이 섹션을 더 친근하게 고쳐줘", False), ("제목을 ‘사진 수업’으로 바꿔줘", False),
    ("사진은 그대로 두고 문구만 바꿔줘", False), ("배경은 유지하고 더 친근하게", False),
    ("사진 바꾸지 말고 친근하게", False), ("배경 사진과 로고는 그대로 두고 친근하게", False),
    ("Keep the photo and make it friendlier", False),
    ("Don't change the layout, remove the photo, and don't touch the button.", True),
])
def test_asks_about_photos(prompt, asks):
    from workers.ai.sections.appearance import asks_about_photos

    assert asks_about_photos(prompt) is asks


@pytest.mark.parametrize("prompt", [
    "초록으로 바꿔줘", "전체 톤을 파랗게 해줘", "더 따뜻한 느낌으로", "한 단계 밝게 해줘",
    "첫 화면 배경을 바꿔줘", "그림 바꿔줘", "제목과 배경을 함께 바꿔줘", "제목을 고치고 사진도 바꿔줘",
    "두 번째 카드를 삭제해줘", "두 카드 순서를 바꿔줘", "문구와 색상을 바꿔줘",
    "문구는 그대로 두고 보라로 바꿔줘", "텍스트는 유지하고 바꿔줘", "제목 건드리지 말고 고쳐줘",
    "Keep the copy and use violet", "Make the title blue", "Make the title gold", "문구를 orange로",
    "제목을 오렌지로", "제목 골드로", "문구 연두로", "제목 카키로", "제목을 라벤더로",
    "제목과 테마를 바꿔줘", "제목을 더 진하게 해줘", "제목은 연하게", "제목과 배경을 화사하게",
])
def test_visual_request_can_change_appearance(prompt):
    from workers.ai.sections.appearance import copy_only

    assert not copy_only(prompt)


@pytest.mark.parametrize("prompt", ["제목을 새 소식으로 바꿔줘", "문구를 ‘그림 전시’로 변경",
                                    "제목을 ‘보라’로 바꿔줘", "제목을 ‘오렌지’로 바꿔줘", "오타 수정", "Fix the title"])
def test_copy_request_preserves_appearance(prompt):
    from workers.ai.sections.appearance import copy_only

    assert copy_only(prompt)


@components
@pytest.mark.parametrize(("prompt", "color"), [
    ("초록으로 바꿔줘", "#13623C"),
    ("전체 톤을 파랗게 해줘", "#204E9C"),
    ("더 따뜻한 느낌으로", "#9B3A18"),
    ("더 밝게 해줘", "#407154"),
    ("문구는 그대로 두고 보라로 바꿔줘", "#591180"),
    ("제목을 유지하고 분홍으로 바꿔줘", "#A01356"),
    ("문구를 핑크로 해줘", "#961549"),
    ("텍스트 주황으로 바꿔줘", "#9B3A18"),
    ("제목 검정으로 해줘", "#101010"),
    ("설명을 파랑으로 바꿔줘", "#204E9C"),
    ("제목 빨강으로 바꿔줘", "#9F1212"),
    ("문구를 노랑으로 바꿔줘", "#705800"),
    ("제목을 오렌지로 바꿔줘", "#9B3A18"),
    ("제목 골드로 바꿔줘", "#886300"),
    ("문구를 연두로 바꿔줘", "#497600"),
    ("제목을 카키로 바꿔줘", "#576236"),
    ("Make the title gold", "#886300"),
])
def test_brand_change_without_color_keyword(reply, page, prompt, color):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["brandColor"] = "#101820"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": color}]}
    answer = edit(page, prompt)
    assert not answer["reason"]
    edited = answer["spec"]
    assert edited["brandColor"] == color and edited["blocks"] == page["blocks"]


@components
@pytest.mark.parametrize("prompt", ["첫 화면 배경을 바꿔줘", "그림 바꿔줘"])
def test_photo_change_without_photo_keyword(reply, page, prompt):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    hero = page["blocks"][1]
    replacement = deepcopy(hero)
    ident = replacement.pop("id")
    hero["props"]["backgroundImage"] = "asset_upload_" + "b" * 32
    reply["answer"] = {"changes": [{"op": "replace", "id": ident, "section": replacement}]}
    assert edit(page, prompt)["spec"]["blocks"][1]["props"] == replacement["props"]


@components
def test_edit_scope(reply, page):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    hero = deepcopy(page["blocks"][1])
    ident = hero.pop("id")
    hero["props"]["title"]["line1"] = "함께 배우는"
    title = {"op": "replace", "id": ident, "section": hero}
    style = {"op": "setBrand", "brandColor": "#123ABC", "font": "jua"}
    reply["answer"] = {"changes": [title]}
    result = edit(page, "제목을 바꿔줘")["spec"]
    assert result["blocks"][1] == dict(hero, id=ident)
    assert result["blocks"][2:] == page["blocks"][2:]
    with pytest.raises(ValueError, match="다른 모양"):
        edit(page, "Hero를 바꿔줘")
    extra = deepcopy(title)
    extra["section"]["props"]["description"] = "함께 시작해요."
    reply["answer"] = {"changes": [extra]}
    with pytest.raises(ValueError, match="title"):
        edit(page, "첫 화면 제목을 바꿔줘")
    reply["answer"] = {"changes": [style]}
    assert edit(page, "전체적인 분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua")
    reply["answer"] = {"changes": [dict(style, tone="hapnida")]}
    assert edit(page, "분위기를 바꿔줘")["spec"] == dict(page, brandColor="#123ABC", font="jua", tone="hapnida")
    with pytest.raises(ValueError, match="디자인"):
        edit(page, "디자인을 바꿔줘")
    reason = "지원하지 않는 변경이에요."
    reply["answer"] = {"changes": [], "reason": reason}
    for request in ("제목을 바꿔줘", "디자인을 바꿔줘", "첫 화면 바꿔줘"):
        assert edit(page, request) == {"spec": page, "reason": reason}
    reply["answer"] = {"changes": [style, title]}
    for request in ("제목을 바꿔줘", "전체적인 분위기를 바꿔줘"):
        with pytest.raises(ValueError):
            edit(page, request)
    reply["answer"] = {"changes": [], "reason": "정확한 강좌명을 알려주세요."}
    with pytest.raises(ValueError, match="강좌명"):
        edit(page, "직장인을 위한 강의로 수정")


@components
@pytest.mark.parametrize("prompt", [
    "대표 색만 바꿔줘",
    "페이지 전체 색을 바꿔줘",
    "메인 색상을 파란색으로 바꿔줘",
    "메인 컬러 변경해줘",
    "첫 화면은 그대로 두고 대표 색만 바꿔줘",
])
def test_brand_preserves_hand_edited_footer(reply, page, prompt):
    from workers.ai.sections.edit import edit

    page["blocks"] = reply["blocks"]
    page["blocks"][-1]["props"]["copyright"] = "© 공방"
    reply["answer"] = {"changes": [{"op": "setBrand", "brandColor": "#123ABC"}]}
    page["form"] = {"title": "신청"}  # the model never sees it, and it stays
    result = edit(deepcopy(page), prompt)
    assert result["spec"] == dict(page, brandColor="#123ABC")


@components
@pytest.mark.parametrize("request_, pick", [("첫 화면을 다른 걸로 바꿔줘", False), ("이거 다른 섹션으로 바꿔줘", True)])
@pytest.mark.parametrize("kind, header", [("HeroFull", "SiteHeaderCta"), ("HeroStats", "SiteHeaderCta"), ("HeroScreen", "SiteHeaderPill")])
def test_edit_swaps_hero(reply, page, request_, pick, kind, header, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old, button = page["blocks"][1], {"label": "자세히 보기", "action": "open-apply"}
    text = {"title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.", "primaryButton": button}
    props = {
        "HeroFull": {**text, "backgroundImage": "asset_banner-art"},
        "HeroScreen": {**text, "backgroundImage": "asset_banner-art", "image": "asset_hero-bg"},
        "HeroStats": {"title": "주말 데이터 수업", "accent": "", "description": "직접 해 봐요.", "button": button, "visual": {"kind": "color"}, "stats": []},
    }[kind]
    variant = {"HeroFull": "background", "HeroScreen": "screen", "HeroStats": "stats"}[kind]
    section = {"type": kind, "variant": variant, "props": props}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    blocks = edit(deepcopy(page), request_, old["id"] if pick else None)["spec"]["blocks"]
    assert [b["type"] for b in blocks[:2]] == [header, kind]
    assert [b["id"] for b in blocks] == [b["id"] for b in page["blocks"]]
    assert blocks[2:] == page["blocks"][2:]
    guide = reply["message"].split("</섹션안내>")[0]
    assert all(f"- {name}: " in guide for name in ("HeroFull", "HeroStats", "HeroCenter", "HeroScreen"))

def center(hero):
    return {"id": hero["id"], "type": "HeroCenter", "variant": "plain", "props": {
        "title": "주말 데이터 수업", "description": "직접 해 봐요.",
        "button": {"label": "자세히 보기", "action": "open-apply"},
    }}


@components
def test_selected_hero_limits(reply, page, monkeypatch):
    from workers.ai.sections.edit import edit
    monkeypatch.setattr("workers.ai.sections.photos.find", lambda _: {
        "asset_hero-bg": "제품 화면 캡처",
        "asset_banner-art": "배경",
    })

    page["blocks"] = reply["blocks"]
    old = page["blocks"][1] = center(page["blocks"][1])
    request_ = "이거 다른 섹션으로 바꿔줘"
    section = {"type": "HeroScreen", "props": {
        "title": {"line1": "주말에 배우는", "line2": "데이터 수업"}, "description": "직접 해 봐요.",
        "primaryButton": old["props"]["button"], "backgroundImage": "asset_banner-art", "image": "asset_hero-bg",
    }}
    reply["answer"] = {"changes": [{"op": "replace", "id": old["id"], "section": section}]}
    for invalid in ("photo", "background-photo"):
        section["variant"] = invalid
        with pytest.raises(ValueError, match="첫 화면 후보"):
            edit(deepcopy(page), request_, old["id"])
    section["variant"] = "screen"
    changes = reply["answer"]["changes"]
    changes.append({"op": "setBrand", "brandColor": "#123ABC"})
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), "대표 색은 그대로 두고 첫 화면만 교체해줘")
    with pytest.raises(ValueError, match="대표 색상만"):
        edit(deepcopy(page), "첫 화면은 그대로 두고 대표 색만 바꿔줘")
    both = edit(deepcopy(page), "메인 색상을 바꾸고 첫 화면도 교체해줘")["spec"]
    assert both["brandColor"] == "#123ABC" and both["blocks"][1]["type"] == "HeroScreen"
    changes[-1] = {"op": "remove", "id": page["blocks"][2]["id"]}
    with pytest.raises(ValueError, match="첫 화면만"):
        edit(deepcopy(page), request_, old["id"])
    changes.pop()

    menu = [{"label": "과정", "target": "CategoryCards", "children": [
        {"label": "교육과정", "target": "CategoryCards"},
        {"label": "수업안내", "target": "ClassCards"},
    ]}, {"label": "수업", "target": "ClassCards", "children": []}]
    page["blocks"][0].update(type="SiteHeaderMenu", variant="dropdown", props={"menu": deepcopy(menu)})
    changed = edit(deepcopy(page), request_, old["id"])["spec"]["blocks"]
    assert changed[0]["variant"] == "dropdown"
    assert changed[0]["props"]["menu"] == menu
    assert "HeroFull" not in reply["message"].split("</섹션안내>")[0]


@components
def test_hero_requires_enough_menu_targets(reply, page):
    from workers.ai.sections.edit import edit, usable

    header, hero, category, _, _, footer = reply["blocks"]
    header.update(type="SiteHeader", variant="menu", props={"menu": [{"label": "과정", "target": "CategoryCards"}]})
    page["blocks"] = [header, center(hero), category, footer]
    choices = usable({"sections": page["blocks"]}, "첫 화면 교체", {"a": "사진", "b": "사진"})
    assert not {"HeroFull", "HeroScreen"} & choices.keys()
    result = edit(page, "첫 화면을 배경 사진으로 바꿔줘")
    assert result["spec"] == page and "메뉴" in result["reason"]


@components
def test_edit_keeps_current_hero_variant():
    from workers.ai.sections.edit import usable

    photos = {"a": "예비 사진", "b": "예비 사진"}
    current = {"sections": [{"type": "HeroScreen", "variant": "background-photo"}]}
    assert set(usable(current, "제목을 바꿔줘", photos)["HeroScreen"]) == {"background-photo"}
    current["sections"][0]["variant"] = "photo"
    assert usable(current, "첫 화면 바꿔줘", photos)["HeroScreen"] == ["photo"]
    assert "HeroStats" not in usable(current, "후기를 넣어줘", photos)
    assert "AboutSection" in usable(current, "아래에 섹션을 추가해줘", photos, "HeroScreen")
    assert "AboutSection" not in usable(current, "다른 섹션으로 바꿔줘", photos, "HeroScreen")


def test_extra_page_undo_after_main_changed(page, tmp_path, monkeypatch):
    from packages.local import db, put
    from sites import AdditionalPage, checked_pages, store_pages

    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    site = "founder-a"
    with db() as conn:
        def save(spec):
            item = AdditionalPage(path="about", title="About", spec=spec)
            store_pages(conn, site, checked_pages(conn, site, [item]))

        put(conn, site, "draft", "current", {"spec": page})
        save(page)
        put(conn, site, "draft", "current", {"spec": A["spec"]})
        shortened = deepcopy(page)
        del shortened["blocks"][3]
        save(shortened)
        save(page)

def test_renamed_survivor_does_not_resurrect_deleted_card_photo():
    from workers.ai.sections.appearance import lost_photos

    old = [{"title": title, "image": photo} for title, photo in zip("ABC", OWNED)]
    new = [dict(old[0], title="A prime", description="New description"), old[2]]
    assert list(lost_photos(old, new)) == []
    # No identity evidence for the renamed card if its photo is gone, too.
    assert (OWNED[0], False) in list(lost_photos(old, [dict(new[0], image="asset_other"), new[1]]))


@components
def test_implicit_photo_only_edit_reports_retention_without_retry(owned):
    def change(blocks):
        blocks["ItemCards"]["props"]["cards"][0]["visual"] = OTHER

    blocks, reason = owned("첫 번째 카드를 커피 내리는 장면으로 바꿔줘", change)
    assert card_photos(blocks) == OWNED[:3]
    assert "사진을 유지" in reason and not owned.errors


@components
def test_delete_and_rename_card_preserves_other_photos_without_retry(owned):
    def change(blocks):
        cards = blocks["ItemCards"]["props"]["cards"]
        del cards[1]
        cards[0]["title"] = "처음 만나는 시간"
        cards[0]["description"] = "편하게 배워요"

    blocks, reason = owned("두 번째 카드를 삭제하고 첫 번째 카드 제목과 설명을 바꿔줘", change)
    assert card_photos(blocks) == [OWNED[0], OWNED[2]]
    assert (reason, owned.errors) == (None, [])

@pytest.mark.parametrize(("prompt", "wording"), [
    ("로고 문구만 바꿔줘", True), ("프로필 설명만 바꿔줘", True),
    ("아이콘 제목만 바꿔줘", True), ("로고와 제목을 바꿔줘", False),
    ("로고를 유지하지 말고 바꿔줘. 제목도 수정해줘", False),
    ("로고를 그대로 유지하지 말고 바꿔줘. 제목도 수정해줘", False),
    ("로고를 그대로 쓰지 말고 바꿔줘. 제목도 수정해줘", False),
    ("프로필을 그대로 두지 말고 교체해줘. 설명도 수정해줘", False),
    ("로고는 그대로 쓰고 제목만 수정해줘", True),
    ("로고를 바꿔줘 제목도 바꿔줘", False), ("Change the logo and title", False),
])
def test_photo_noun_does_not_override_copy_only(prompt, wording):
    from workers.ai.sections.appearance import copy_only
    assert copy_only(prompt) is wording


@components
@pytest.mark.parametrize("prompt", ["로고 문구만 바꿔줘", "이 섹션을 더 친근하게 고쳐줘"])
def test_photo_retention_notice_corrects_model_explanation(owned, prompt):
    blocks, reason = owned(prompt, rewrite(OTHER), reason="문구와 사진을 바꿨어요.")
    assert card_photos(blocks) == OWNED[:3]
    assert reason.startswith("문구와 사진을 바꿨어요.")
    assert "최종 결과에서는" in reason and "사진을 유지" in reason
    assert not owned.errors

@pytest.mark.parametrize(("prompt", "change_photo"), [
    ("사진을 그대로 두지 마세요. 다른 걸로 바꿔줘", True),
    ("사진을 유지하지 않고 바꿔줘", True),
    ("사진을 그대로 두지 말아 주세요. 제목도 수정해줘", True),
    ("로고를 다른 걸로 교체해줘. 제목도 수정해줘", True),
    ("Replace my logo and update the title", True),
    ("Replace all the icons and update the title", True),
    ("사진을 삭제하지 마세요. 제목만 수정해줘", False),
    ("사진은 그대로 두세요. 제목만 수정해줘", False),
    ("Don't change my logo and update the title", False),
    ("사진은 삭제하지 말고 더 친근하게 고쳐줘", False),
    ("사진은 제거하지 말고 더 친근하게 고쳐줘", False),
    ("사진은 유지하지만 제목은 쉽게 바꿔줘", False),
    ("Make it friendlier without changing the photos", False),
    ("Make the title shorter without removing the photos", False),
    ("로고는 수정 없이 제목만 바꿔줘", False),
    ("로고는 교체 없이 제목만 바꿔줘", False),
    ("사진만 바꾸지 말고 제목도 쉽게 바꿔줘", True),
    ("사진을 그대로 놔두지 말고 바꿔줘", True),
    ("사진을 지우지 말고 다른 걸로 바꿔줘", True),
    ("사진을 빼지 말고 다른 걸로 바꿔줘", True),
    ("사진은 그대로 말고 다른 걸로 바꿔줘", True),
    ("로고는 교체하지 말고 제목만 바꿔줘", False),
    ("아이콘은 변경 없이 제목만 바꿔줘", False),
    ("사진 말고 제목만 바꿔줘", False),
    ("사진은 절대 바꾸지 말고 제목만 바꿔줘", False),
    ("사진을 그냥 놔두지 말고 바꿔줘", True),
    ("로고를 그냥 놔두지 말고 바꿔줘. 제목도 수정해줘", True),
    ("로고는 그냥 놔두고 제목만 바꿔줘", False),
    ("로고는 교체하지 말고 사진을 바꿔줘", True),
])
def test_explicit_photo_preservation_precedence(prompt, change_photo):
    from workers.ai.sections.appearance import asks_about_photos, copy_only

    assert asks_about_photos(prompt) is change_photo
    assert (not copy_only(prompt) and asks_about_photos(prompt)) is change_photo

def test_deleted_and_edited_card_photo_match_preserves_person_identity():
    from workers.ai.sections.appearance import lost_photos

    old = [{"title": title, "description": "before", "name": title, "image": photo}
           for title, photo in zip("ABC", OWNED)]
    updated = dict(old[0], title="New title", description="New description")
    assert not list(lost_photos(old, [updated, old[2]]))
    # Same photo alone is not enough to match the changed person.
    assert list(lost_photos(old, [dict(updated, name="Different"), old[2]])) == [(OWNED[1], True)]


@components
@pytest.mark.parametrize("failure", [
    provider.ProviderCallFailed("provider call failed"),
    provider.Stopped("stopped"),
    RuntimeError("job execution stopped"),
])
def test_photo_retry_only_recovers_provider_call_failure(owned, monkeypatch, failure):
    request, change = "첫 번째 카드 문구를 쉽게 바꿔줘", rewrite(OTHER, title="처음 만나는 시간")
    original_ask = provider.ask

    def ask(rules, message, check, *args):
        def fail_retry(raw):
            try:
                return check(raw)
            except ValueError:
                raise failure from None
        return original_ask(rules, message, fail_retry, *args)

    monkeypatch.setattr(provider, "ask", ask)
    if isinstance(failure, provider.ProviderCallFailed):
        blocks, reason = owned(request, change)
        assert card_photos(blocks) == ["asset_banner-art", *OWNED[1:3]]
        assert "사진 1장" in reason
    else:
        with pytest.raises(type(failure), match=str(failure)):
            owned(request, change)

@pytest.mark.parametrize("prompt", [
    "사진은 유지하지만 제목은 쉽게 바꿔줘", "로고는 수정 없이 제목만 바꿔줘",
    "로고는 교체 없이 제목만 바꿔줘", "Make the title shorter without removing the photos",
    "로고는 바꾸지 말고 프로필 설명만 고쳐줘",
])
def test_explicit_photo_keep_is_still_copy_only(prompt):
    from workers.ai.sections.appearance import copy_only
    assert copy_only(prompt)


def test_repeated_photo_expression_not_exponential():
    from workers.ai.sections.appearance import asks_about_photos
    assert asks_about_photos("사진 " * 80 + "바꿔줘")
    assert not asks_about_photos("사진 " * 80 + "유지하고 제목만 바꿔줘")


@components
def test_unfulfilled_copy_edit_with_restored_photo_retries(owned):
    def change(blocks):
        blocks["ItemCards"]["props"]["cards"][0]["visual"] = OTHER

    with pytest.raises(ValueError, match="바뀐 내용이 없다"):
        owned("제목을 쉽게 바꿔줘", change)
    assert len(owned.errors) == 1


@components
def test_unrequested_hero_swap_reports_photo_loss(owned):
    from test_photo_sets import catalog_example
    del owned.page["set"]
    owned.page["blocks"] = catalog_example("brand-hero")["blocks"]
    hero = next(b for b in owned.page["blocks"] if b["type"] == "HeroBrand")
    hero["props"]["visual"].clear()
    hero["props"]["visual"].update(kind="photo", image=OWNED[0])
    center = catalog_example("center-hero")["blocks"][0]
    blocks, reason = owned("첫 화면을 더 친근하게 고쳐줘", lambda blocks: blocks.update({hero["type"]: {**center, "id": hero["id"]}}))
    assert "HeroCenter" in blocks and "사진 1장" in reason

def test_renumbered_renamed_course_photo_identity():
    from workers.ai.sections.appearance import lost_photos

    old = [{"title": title, "description": "before", "courseId": f"course_{i:03}", "photo": photo}
           for i, (title, photo) in enumerate(zip("ABC", OWNED), 1)]
    updated = dict(old[1], title="New title", description="New description", courseId="course_001")
    last = dict(old[2], courseId="course_002")
    assert not list(lost_photos(old, [updated, last]))
    # An ambiguous photo, changed ID, or changed person still cannot identify a survivor.
    duplicate = [dict(old[0], photo=OWNED[1]), old[1], old[2]]
    assert list(lost_photos(duplicate, [updated, last]))
    old_with_ids = [dict(item, id=title) for item, title in zip(old, "ABC")]
    assert list(lost_photos(old_with_ids, [dict(updated, id="different"), dict(last, id="C")]))
    old_with_people = [dict(item, who=title) for item, title in zip(old, "ABC")]
    assert list(lost_photos(old_with_people, [dict(updated, who="different"), dict(last, who="C")]))


@components
def test_delete_first_course_and_rename_surviving_course(owned, reply):
    del owned.page["set"]
    owned.page["blocks"] = reply["blocks"]
    classes = reply["blocks"][3]["props"]
    classes["cards"] = classes["cards"][:3]
    for i, card in enumerate(classes["cards"]):
        card.update(courseId=f"course_{i + 1:03}", photo=OWNED[i])

    def change(blocks):
        cards = blocks["ClassCards"]["props"]["cards"]
        del cards[0]
        cards[0]["title"] = "처음 만나는 시간"
        for card in cards:
            del card["courseId"]

    blocks, reason = owned("첫 번째 수업을 삭제하고 두 번째 수업 제목을 바꿔줘", change)
    assert [card["photo"] for card in blocks["ClassCards"]["props"]["cards"]] == OWNED[1:3]
    assert (reason, owned.errors) == (None, [])


@pytest.mark.parametrize(("request_text", "photo", "wording"), [
    ("사진 말고 단색으로 바꿔줘", True, False),
    ("사진을 바꾸지 말고 삭제해줘", True, False),
    ("사진 말고 제목만 바꿔줘", False, True),
    ("Change the logo text", False, True),
    ("제목과 로고 문구를 바꿔줘", False, True),
    ("제목과 프로필 설명을 쉽게 바꿔줘", False, True),
    ("Replace my logo and update the title", True, False),
    ("로고 문구와 사진을 교체해줘", True, False),
])
def test_visual_target_vs_modifier(request_text, photo, wording):
    from workers.ai.sections.appearance import asks_about_photos, copy_only
    assert asks_about_photos(request_text) is photo
    assert copy_only(request_text) is wording


def test_renamed_survivor_with_new_button_copy_only():
    from workers.ai.sections.appearance import lost_photos
    old = [{"title": title, "photo": photo, "button": {"label": "자세히", "action": "open-apply"}}
           for title, photo in zip("AB", OWNED)]
    updated = dict(old[1], title="새 수업", button=dict(old[1]["button"], label="신청하기"))
    assert not list(lost_photos(old, [updated]))
    for field in ("role", "id", "name", "who", "key", "opaque"):
        assert list(lost_photos(old, [dict(updated, **{field: "changed"})]))
    assert list(lost_photos(old, [dict(updated, button=dict(updated["button"], action="other"))]))
    assert list(lost_photos([dict(old[0], photo=old[1]["photo"]), old[1]], [updated]))
