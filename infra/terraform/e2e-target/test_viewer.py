import base64
import json
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import issue_viewer as viewer
import pytest


def setup():
    now = datetime.now(UTC)
    origin = "https://dexampleonly1.cloudfront.net"
    release = "a" * 40
    expires = (now + timedelta(hours=2)).isoformat()
    outputs = {k: {"value": v} for k, v in {
        "viewer_distribution_id": "selected", "target_origin": origin, "viewer_key_id": "test-key",
        "release_sha": release, "expires_at": expires,
    }.items()}
    config = {
        "Enabled": True, "Aliases": {"Quantity": 0}, "CacheBehaviors": {"Quantity": 0},
        "DefaultCacheBehavior": {"TrustedKeyGroups": {"Enabled": True, "Quantity": 1, "Items": ["g"]}},
        "Origins": {"Quantity": 1, "Items": [{"OriginPath": "/studio/" + release}]},
    }
    return outputs, config


def provider(key, config, saved):
    fake = SimpleNamespace(
        get_distribution=lambda **_: {"Distribution": {
            "DomainName": "dexampleonly1.cloudfront.net", "Status": "Deployed", "DistributionConfig": config,
        }},
        get_key_group=lambda **_: {"KeyGroup": {"KeyGroupConfig": {"Items": ["test-key"]}}},
        get_public_key=lambda **_: {"PublicKey": {"PublicKeyConfig": {"EncodedKey": key}}},
        put_parameter=lambda **kw: saved.append(kw) or {"Version": 1},
    )
    return SimpleNamespace(client=lambda _: fake)


def test_target_only_no_private_outputs(capsys):
    outputs, config = setup()
    saved = []
    with subprocess.Popen(
        ["node", "-e", viewer.SIGNER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, encoding="utf8",
    ) as node:
        pem = json.loads(node.stdout.readline())
        assert pem.startswith("-----BEGIN PUBLIC KEY-----")
        viewer.issue(provider(pem, config, saved), node, pem, outputs)
    row, = saved
    assert row["Type"] == "SecureString" and row["Tier"] == "Standard" and not row["Overwrite"]
    assert row["Name"] == "/grigo/e2e/viewer/dexampleonly1"
    cookies = json.loads(row["Value"])
    assert cookies["CloudFront-Hash-Algorithm"] == "SHA256"
    reverse = str.maketrans("-~_", "+/=")
    statement, = json.loads(base64.b64decode(cookies["CloudFront-Policy"].translate(reverse)))["Statement"]
    assert statement["Resource"] == "https://dexampleonly1.cloudfront.net/*"
    assert 0 < statement["Condition"]["DateLessThan"]["AWS:EpochTime"] - datetime.now(UTC).timestamp() < 7200
    printed = capsys.readouterr().out
    assert all(value not in printed for value in cookies.values())
    assert "PRIVATE" not in row["Value"]


@pytest.mark.parametrize("wrong", ["host", "key", "window", "alias", "revision"])
def test_unexpected_target_never_receives_credentials(wrong):
    outputs, config = setup()
    saved = []
    if wrong == "host":
        outputs["target_origin"]["value"] = "https://other.invalid"
    if wrong == "window":
        outputs["expires_at"]["value"] = (datetime.now(UTC) + timedelta(days=8)).isoformat()
    if wrong == "alias":
        config["Aliases"]["Quantity"] = 1
    if wrong == "revision":
        outputs["release_sha"]["value"] = "b" * 40
    with pytest.raises(ValueError):
        viewer.issue(provider("key", config, saved), None, "other" if wrong == "key" else "key", outputs)
    assert not saved
