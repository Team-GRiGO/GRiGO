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
