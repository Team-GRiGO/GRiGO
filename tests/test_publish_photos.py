"""Exercise the actual static publisher and its CloudFront function offline."""

import base64
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from PIL import Image

from packages import publish_assets as assets
from packages import section_images
from packages.local import db, put

A, B, C = ("asset_upload_" + char * 32 for char in "abc")
ALIASES = ["first", "first-alias"]


def spec(*photos):
    return {
        "schemaVersion": 2,
        "blocks": [{"props": {"image": image}} for image in photos],
    }


def pin(site, *photos):
    folder = section_images.folder(site)
    folder.mkdir(parents=True)
    saved = {}
    for number, asset in enumerate(photos, start=1):
        path = folder / asset[-32:]
        Image.new("RGB", (2, 2), (number * 50, 0, 0)).save(path, "WEBP", lossless=True)
        saved[asset] = {"digest": assets._digest(path.read_bytes()), "label": "photo"}
    with db() as conn:
        put(conn, site, "files", "editor", saved)


class Bucket(dict):
    def head_object(self, *, Key, **kwargs):
        if Key not in self:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {
            "ChecksumSHA256": base64.b64encode(sha256(self[Key]).digest()).decode(),
            "ContentLength": len(self[Key]),
        }

    def put_object(self, *, Key, Body, **kwargs):
        assert Key not in self and kwargs["IfNoneMatch"] == "*"
        if Key.endswith(".webp"):
            assert kwargs["CacheControl"] == "no-store"
            assert kwargs["ContentType"] == "image/webp"
        self[Key] = Body


@pytest.fixture
def plane(tmp_path, monkeypatch):
    for name in (
        "_next/static/page.js",
        "_next/static/font.woff2",
        "sections/site.css",
        "sections/page.js",
        "sections/page-parts.js",
        "sections/start.js",
        "sections/lengths.js",
        "sections/review/render.js",
        "sections/photos/stock_demo.webp",
        "sections/photos/upload_private.webp",
    ):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b'fetch("/__published.json")')
    (tmp_path / "index.html").write_text(
        '<html><body><script src="/_next/static/page.js"></script></body></html>'
    )
    monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path))
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    config = {
        "Bucket": "bucket",
        "Domain": "example.invalid",
        "PhotoLayout": "site-set-v1",
    }
    bucket, live = Bucket(), {}

    def store(action, **kw):
        if action == "describe-key-value-store":
            return {"ETag": "test"}
        if action == "get-key":
            key = kw["Key"]
            return {"Value": json.dumps(live[key])} if key in live else None
        assert action == "update-keys" and kw["IfMatch"] == "test"
        live.update({item["Key"]: json.loads(item["Value"]) for item in kw["Puts"]})

    monkeypatch.setattr(assets, "_aws", lambda: (config, None, bucket))
    monkeypatch.setattr(assets, "_records", assets._aliases)
    monkeypatch.setattr(assets, "_store", store)
    pin("shop", A, B, C)
    pin("school", C, A)
    return SimpleNamespace(config=config, bucket=bucket, live=live)


def routes(live, *cases):
    template = Path(__file__).parents[1] / "infra/publish/preview.yaml"
    function = template.read_text(encoding="utf8").split("FunctionCode: |\n")[1]
    code = dedent(function.split("\n  ArtifactCache:")[0]).replace(
        "import cf from 'cloudfront';",
        "const cf = {kvs: () => ({get: key => live[key]})};",
    )
    code += (
        "\nconst live = " + json.dumps(live) + ", cases = " + json.dumps(cases) + ";"
    )
    code += """
      Promise.all(cases.map(([slug, uri]) => handler({
        request: {headers: {host: {value: slug + '.grigo.site'}}, uri}
      }))).then(rows => console.log(JSON.stringify(rows.map(r => r.uri || r.statusCode))));
    """
    return json.loads(
        subprocess.run(
            ["node", "-"],
            input=code,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout
    )


def photo(asset):
    return "/sections/photos/" + asset.removeprefix("asset_") + ".webp"


def test_private_selection_changes_keep_one_build_and_isolate_live_objects(plane):
    bucket, live = plane.bucket, plane.live
    extra = [{"path": "more", "spec": spec(B)}]
    assets.prepare("shop", "v1", spec(A, "asset_stock_demo"), extra, ALIASES)
    first = live["first"]
    assert first == live["first-alias"]
    shared = {key for key in bucket if key.startswith("build/")}
    assert f"build/{first['build']}/sections/photos/stock_demo.webp" in shared
    assert not any("upload_" in key for key in shared)
    original = {
        key for key in bucket if key.startswith("public/") and "/photos/" in key
    }
    assert original == {
        f"public/{first['owner']}/photos/{first['photos']}/{Path(photo(p)).name}"
        for p in (A, B)
    }

    assets.prepare("shop", "v2", spec(C, A), [], ALIASES)
    assets.prepare("school", "v1", spec(A), [], ["second"])
    assert live["first"] == live["first-alias"]
    assert live["first"]["photos"] != first["photos"]
    assert {key for key in bucket if key.startswith("build/")} == shared
    old, shop, school, absent = routes(
        live,
        ("first", photo(B)),
        ("first-alias", photo(A)),
        ("second", photo(A)),
        ("second", photo(C)),
    )
    assert old[1:] not in bucket and absent[1:] not in bucket
    assert bucket[shop[1:]] != bucket[school[1:]]
    assert routes(live, ("second", shop), ("first", "/" + next(iter(original)))) == [
        404,
        404,
    ]

    before = set(bucket)
    assets.prepare("shop", "v3", spec(B, A), [], ALIASES)
    assert live["first"]["photos"] == first["photos"]
    assert len(set(bucket) - before) == 1  # snapshot only
    assert routes(live, ("first", photo(B)))[0][1:] in original
    assets.withdraw("shop", ALIASES)
    assert routes(live, ("first", photo(B)), ("first-alias", photo(A))) == [404, 404]
    assert routes(live, ("second", photo(A))) == [school]


def test_hidden_photos_are_not_published(plane):
    page = {"schemaVersion": 2, "blocks": [{"type": "Cards", "props": {"image": A, "cards": [{"image": B}]}, "hidden": ["cards.0.image"]}]}
    assets.prepare("shop", "v1", page, [{"path": "more", "spec": {**page, "blocks": [{**page["blocks"][0], "hidden": ["cards.0", "image"]}]}}], ALIASES)
    names = {Path(key).name for key in plane.bucket if "/photos/" in key and key.startswith("public/")}
    assert names == {Path(photo(A)).name}
    assert not any(B.encode() in data for data in plane.bucket.values())


def test_incomplete_photo_staging_preserves_the_previous_pointers(plane):
    assets.prepare("school", "v1", spec(A), [], ["second"])
    previous = plane.live.copy()
    with pytest.raises(assets.PublishError, match="Missing or changed"):
        assets.prepare("school", "v2", spec(A), [{"spec": spec(B)}], ["second"])
    section_images.photo_path("school", C).write_bytes(b"changed")
    with pytest.raises(assets.PublishError, match="Missing or changed"):
        assets.prepare("school", "v3", spec(C), [], ["second"])
    key = routes(plane.live, ("second", photo(A)))[0][1:]
    plane.bucket[key] = b"corrupt"
    with pytest.raises(assets.PublishError, match="differs"):
        assets.prepare("school", "v4", spec(A), [], ["second"])
    del plane.config["PhotoLayout"]
    with pytest.raises(assets.PublishError, match="publication router"):
        assets.prepare("school", "v5", spec(A), [], ["second"])
    assert plane.live == previous


def test_legacy_photo_routes_and_no_selection_are_distinct(plane):
    assets.prepare("shop", "v1", spec(A), [], ALIASES)
    assets.prepare("shop", "v2", spec(), [], ALIASES)
    assert plane.live["first"]["photos"] == ""
    build = "f" * 64
    legacy = {"owner": "a" * 64, "data": "b" * 64, "build": build}
    plane.live.update(legacy=legacy, malformed=dict(legacy, photos="unverified"))
    assert routes(
        plane.live,
        ("legacy", photo(A)),
        ("first", photo(A)),
        ("malformed", photo(A)),
        ("legacy", "/sections/photos/upload_../x.webp"),
        ("first", "/build/" + build + photo(A)),
        ("legacy", "/sections/photos/stock_demo.webp"),
    ) == [
        "/build/" + build + photo(A),
        404,
        404,
        404,
        404,
        "/build/" + build + "/sections/photos/stock_demo.webp",
    ]
