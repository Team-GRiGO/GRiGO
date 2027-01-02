"""Shared objects are inert until a checked generation grants public access."""
import hashlib
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from split_fixtures import connections, isolated_databases, role_accounts, split_urls  # noqa: F401
from test_sections import (  # noqa: F401
    AUTH,
    SITE,
    control,
    manual_draft,
    page,
    post,
    save,
    select_photo,
    upload_image,
)
from test_split_operations import public, visibility

from packages import section_images
from packages.release_delivery import ReleaseEvent, apply, checksum
from packages.split_runtime import session
from workers.release.worker import run_once

FEATURES = ("images_public", "visibility_owner")
GRANTS = ("images-grants.sql", "visibility-grants.sql")
OWNER = "founder-a"


@pytest.fixture
def shared(connected, tmp_path, monkeypatch):
    root = tmp_path / "staged"
    root.mkdir()
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path / "private-control"))
    monkeypatch.setenv("GRIGO_TEST_IMAGE_DIR", str(root))
    monkeypatch.setenv("GRIGO_ROLE", "all")  # Use the section page provided by the mock generator.
    return root, connected


def test_target_checks_every_asset_before_switch_and_reopen(shared, manual_draft, monkeypatch):  # noqa: F811
    root, urls = shared
    image, unused = upload_image(), upload_image(key="private")
    select_photo(manual_draft, image)
    with monkeypatch.context() as local:
        local.delenv("GRIGO_TEST_IMAGE_DIR")
        assert save(manual_draft).status_code == 501
    assert save(manual_draft).status_code == 200
    source = section_images.photo_path(OWNER, image)
    expected = source.read_bytes()
    digest = hashlib.sha256(expected).hexdigest()
    address = "/sites/" + OWNER + "/images/" + image
    assert public.get(address).status_code == 404
    result = post("releases", manual_draft)
    assert result.status_code == 202
    status = SITE + "releases/" + result.json()["requestId"]
    assert control.get(status, headers=AUTH).json()["status"] == "pending"
    stored, = root.glob("*.webp")
    assert stored.read_bytes() == expected
    with psycopg.connect(urls["control"], autocommit=True) as worker:
        stored.write_bytes(b"invalid")
        assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (0, 1)
        assert public.get(address).status_code == 404
        assert public.get("/sites/" + OWNER).status_code == 404
        stored.write_bytes(expected)
        worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
        assert run_once(worker, lambda target: psycopg.connect(urls[target])) == (1, 0)
    # Receipt can be recorded even if the original control host is no longer available.
    source.rename(source.with_suffix(".offline"))
    assert control.get(status, headers=AUTH).json()["status"] == "live"
    first = public.get(address)
    assert first.status_code == 200 and first.content == expected
    assert first.headers["etag"] == f'"{digest}"'
    conditional = {"If-None-Match": "W/" + first.headers["etag"]}
    assert public.get(address, headers=conditional).status_code == 304
    assert public.get(address.replace(OWNER, "founder-b")).status_code == 404
    assert public.get(address.replace(image, unused)).status_code == 404
    with monkeypatch.context() as sandbox:
        sandbox.setenv("GRIGO_RUNTIME_TARGET", "sandbox")
        assert public.get(address).status_code == 404
    with session(OWNER, "images", owner=False) as raw:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
            raw.execute("UPDATE grigo_delivery.active SET images='{}'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), raw.transaction():
            raw.execute("SELECT spec FROM grigo_delivery.active")
    stored.write_bytes(b"damaged")
    assert public.get(address, headers=conditional).status_code == 404
    assert visibility("unpublish", "off").status_code == 200
    assert visibility("reopen", "on").status_code == 409
    stored.write_bytes(expected)
    assert public.get(address, headers=conditional).status_code == 404
    assert visibility("reopen", "on").status_code == 200
    assert public.get(address).content == expected


@pytest.mark.parametrize("interrupted", [False, True])
def test_failed_copy_ends_and_republish_repairs_it(shared, manual_draft, interrupted):  # noqa: F811
    root, urls = shared
    image = upload_image()
    select_photo(manual_draft, image)
    assert save(manual_draft).status_code == 200
    expected = section_images.photo_path(OWNER, image).read_bytes()
    first = post("releases", manual_draft)
    assert first.status_code == 202
    status = SITE + "releases/" + first.json()["requestId"]
    stored, = root.glob("*.webp")
    stored.write_bytes(b"damaged")

    def target(name):
        return psycopg.connect(urls[name])

    with psycopg.connect(urls["control"], autocommit=True) as worker:
        if interrupted:
            def disconnected(_):
                raise ConnectionError("test connection unavailable")

            # Neither failures before the first image check nor an interrupted
            # streak may consume checks of the current copy.
            for open_db in (disconnected, disconnected, target, disconnected):
                worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
                assert run_once(worker, open_db) == (0, 1)
                assert control.get(status, headers=AUTH).json()["status"] == "pending"
        for attempt in range(3):
            worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
            assert run_once(worker, target) == (0, 1)
            if attempt < 2:
                assert control.get(status, headers=AUTH).json()["status"] == "pending"
        failed = control.get(status, headers=AUTH).json()
        assert (failed["status"], failed["errorCode"]) == ("failed", "SITE_IMAGE_UNAVAILABLE")
        worker.execute("UPDATE grigo_delivery.outbox SET next_attempt_at=clock_timestamp()")
        assert run_once(worker, target) == (0, 0)
        assert public.get("/sites/" + OWNER).status_code == 404
        repair = control.post(SITE + "releases", headers=AUTH | {"Idempotency-Key": "repair"}, json=manual_draft)
        assert repair.status_code == 202
        assert stored.read_bytes() == expected
        assert run_once(worker, target) == (1, 0)
    assert control.get(status, headers=AUTH).json() == failed
    assert control.get(SITE + "releases/" + repair.json()["requestId"], headers=AUTH).json()["status"] == "live"
    assert public.get("/sites/" + OWNER + "/images/" + image).content == expected


def test_manifest_cannot_publish_other_assets(shared, page):  # noqa: F811
    _, urls = shared
    image = "asset_upload_" + uuid4().hex
    extra = "asset_upload_" + uuid4().hex
    selected = deepcopy(page)
    select_photo({"spec": selected}, image)
    with psycopg.connect(urls["live"], autocommit=True) as target:
        for manifest in (None, {extra: "0" * 64}, {extra: "0" * 64, image: "1" * 64}):
            event = ReleaseEvent(request_id=uuid4().hex, site_id=OWNER, target="live", spec=selected,
                                 expected_generation=0, generation=1, release_id="v1", images=manifest)
            with pytest.raises(ValueError, match="Release image list"):
                apply(target, event, checksum(event), target="live")
        assert target.execute("SELECT count(*) FROM grigo_delivery.active WHERE site_id=%s", (OWNER,)).fetchone() == (0,)
