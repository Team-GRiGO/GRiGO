"""Verify staging and pointer selection without using AWS or account credentials."""

import json
from unittest.mock import Mock

import pytest

from packages import publish_assets as assets


def shell(root):
    script = root / "_next/static/page.js"
    script.parent.mkdir(parents=True)
    script.write_text('fetch("/__published.json")')
    (root / "index.html").write_text(
        '<html><body><script src="/_next/static/page.js"></script></body></html>'
    )
    return script


def test_missing_required_assets_keep_previous_release(tmp_path, monkeypatch):
    script = shell(tmp_path)
    monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path))
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    provider = Mock(side_effect=AssertionError("Should not access AWS"))
    monkeypatch.setattr(assets, "_aws", provider)
    with pytest.raises(assets.PublishError, match="Missing required"):
        assets.prepare("site", "v2", {"schemaVersion": 2}, [], ["studio-one"])
    script.unlink()
    with pytest.raises(assets.PublishError, match="Missing required"):
        assets.prepare("site", "v2", {"schemaVersion": 1}, [], ["studio-one"])
    provider.assert_not_called()


def test_change_all_aliases_at_once(tmp_path, monkeypatch):
    shell(tmp_path)
    monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path))
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    config = dict(Bucket="bucket", Domain="isolated.cloudfront.net", Zone="zone")
    dns = Mock()
    dns.list_resource_record_sets.return_value = {"ResourceRecordSets": []}
    s3 = Mock()
    monkeypatch.setattr(assets, "_aws", lambda: (config, dns, s3))
    uploads = {}
    monkeypatch.setattr(
        assets,
        "_verify_or_upload",
        lambda client, bucket, key, data: uploads.update({key: data}),
    )
    pointers = {}
    writes = []

    def store(action, **args):
        if action == "describe-key-value-store":
            return {"ETag": "expected"}
        if action == "get-key":
            return pointers.get(args["Key"])
        assert action == "update-keys"
        assert args["IfMatch"] == "expected"
        writes.append(args["Puts"])
        pointers.update({item["Key"]: item for item in args["Puts"]})

    monkeypatch.setattr(assets, "_store", store)
    aliases = ["my-store", "my-school"]
    page = dict(path="more", title="More", spec={"schemaVersion": 1})
    stage = assets.stage("site", "v2", page["spec"], [page], aliases)
    assert not writes
    assert {
        r["Action"]
        for r in dns.change_resource_record_sets.call_args.kwargs["ChangeBatch"][
            "Changes"
        ]
    } == {"CREATE"}
    assets.switch("site", aliases, stage)
    assert len(writes) == 1 and len(writes[0]) == 2
    mapping = json.loads(pointers[aliases[0]]["Value"])
    assert pointers[aliases[0]]["Value"] == pointers[aliases[1]]["Value"]
    assert json.loads(uploads[f"public/{mapping['owner']}/{mapping['data']}.json"])[
        "pages"
    ] == [page]
    assert not assets.available("another-site", aliases[0])
    assets.withdraw("site", aliases)
    assert all("data" not in json.loads(item["Value"]) for item in writes[-1])
    assert not assets.available("another-site", aliases[1])


def test_reject_existing_dns_record(monkeypatch):
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setattr(assets, "_records", lambda slug: [{"Type": "CNAME"}])
    monkeypatch.setattr(assets, "_aliases", lambda slug: [{"Type": "A"}])
    assert not assets.available("site", "claimed")


@pytest.mark.parametrize(
    "conflict", ["unrelated", "owner", "version", "lost", "persistent"]
)
def test_store_wide_etag_retries_only_unchanged_targets(monkeypatch, conflict):
    dns = Mock()
    monkeypatch.setattr(assets, "_aws", lambda: ({"Zone": "test"}, dns, None))
    monkeypatch.setattr(assets, "_records", lambda slug: [{"Type": "A"}])
    monkeypatch.setattr(assets, "_aliases", lambda slug: [{"Type": "A"}])
    aliases = ["branch-one", "branch-two"]
    previous = json.dumps({"owner": assets._owner("site"), "data": "v1"})
    pointers = dict.fromkeys(aliases, previous)
    batches = []

    def store(action, **args):
        if action == "describe-key-value-store":
            return {"ETag": str(len(batches))}
        if action == "get-key":
            return {"Value": pointers[args["Key"]]}
        assert action == "update-keys"
        assert args["IfMatch"] == str(len(batches))
        assert [row["Key"] for row in args["Puts"]] == aliases
        batches.append(args["Puts"])
        if conflict == "owner":
            pointers[aliases[1]] = json.dumps({"owner": assets._owner("other")})
        elif conflict == "version":
            pointers[aliases[1]] = json.dumps(
                {"owner": assets._owner("site"), "data": "newer"}
            )
        elif conflict == "lost" or (conflict == "unrelated" and len(batches) == 2):
            pointers.update({row["Key"]: row["Value"] for row in args["Puts"]})
            if conflict == "unrelated":
                return
        raise assets.PublishError("Conditional write rejected")

    monkeypatch.setattr(assets, "_store", store)
    plan = assets._plan("site", aliases, {"data": "v2"})
    if conflict in ("unrelated", "lost"):
        assets.switch("site", aliases, plan)
        assert len(batches) == (2 if conflict == "unrelated" else 1)
        assert all(json.loads(value)["data"] == "v2" for value in pointers.values())
    else:
        with pytest.raises(assets.PublishError):
            assets.switch("site", aliases, plan)
        assert len(batches) == (3 if conflict == "persistent" else 1)
        assert pointers[aliases[0]] == previous


def test_reuse_existing_asset_without_upload():
    import base64
    from hashlib import sha256

    client = Mock()
    data = b"asset"
    client.head_object.return_value = {
        "ChecksumSHA256": base64.b64encode(sha256(data).digest()).decode(),
        "ContentLength": len(data),
    }
    assets._verify_or_upload(client, "bucket", "page.js", data)
    client.put_object.assert_not_called()
    with pytest.raises(assets.PublishError):
        assets._verify_or_upload(client, "bucket", "page.js", b"other")
    client.put_object.assert_not_called()


def test_missing_publication_target_cannot_report_withdrawal(monkeypatch):
    monkeypatch.delenv("GRIGO_PUBLISH_STACK", raising=False)
    monkeypatch.setenv("GRIGO_CONTROL_ORIGIN", "https://example.test")
    with pytest.raises(assets.PublishError):
        assets.withdraw("site", ["slug"])


def test_stage_includes_form_version_and_validates_forms_api(tmp_path, monkeypatch):
    shell(tmp_path)
    monkeypatch.setenv("GRIGO_PUBLISH_DIR", str(tmp_path))
    monkeypatch.setenv("GRIGO_PUBLISH_STACK", "isolated")
    monkeypatch.setenv("GRIGO_FORMS_API_ORIGIN", "https://forms.grigo.site/")
    config = dict(Bucket="bucket", Domain="isolated.cloudfront.net", Zone="zone")
    dns = Mock()
    dns.list_resource_record_sets.return_value = {"ResourceRecordSets": []}
    s3 = Mock()
    monkeypatch.setattr(assets, "_aws", lambda: (config, dns, s3))
    uploads = {}
    monkeypatch.setattr(
        assets,
        "_verify_or_upload",
        lambda client, bucket, key, data: uploads.update({key: data}),
    )
    monkeypatch.setattr(
        assets,
        "_store",
        lambda action, **args: {"ETag": "e1"} if action == "describe-key-value-store" else None,
    )
    spec = {"schemaVersion": 1}

    _, puts_open, _ = assets.stage("site", "v2", spec, [], ["my-shop"], form_version="fv1234567890abcd")
    open_data = json.loads(
        uploads[f"public/{assets._owner('site')}/{json.loads(puts_open[0]['Value'])['data']}.json"]
    )
    assert open_data["formVersion"] == "fv1234567890abcd"
    assert open_data["formsApi"] == "https://forms.grigo.site"

    _, puts_closed, _ = assets.stage("site", "v2", spec, [], ["my-shop"], form_version=None)
    closed_data = json.loads(
        uploads[f"public/{assets._owner('site')}/{json.loads(puts_closed[0]['Value'])['data']}.json"]
    )
    assert "formVersion" not in closed_data
    assert "formsApi" not in closed_data

    for bad_origin in (
        "",
        "http://forms.grigo.site",
        "https://forms.grigo.site/sub",
        "https://user:pass@forms.grigo.site",
        "https://forms.grigo.site?x=1",
    ):
        monkeypatch.setenv("GRIGO_FORMS_API_ORIGIN", bad_origin)
        with pytest.raises(assets.PublishError, match="GRIGO_FORMS_API_ORIGIN"):
            assets.stage("site", "v2", spec, [], ["my-shop"], form_version="fv1234567890abcd")
