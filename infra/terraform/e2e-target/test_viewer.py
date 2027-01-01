import base64
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import issue_viewer as viewer
import pytest
from botocore.exceptions import ClientError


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
            "Id": "selected",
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


def signer():
    node = Mock(returncode=0)
    node.communicate.return_value = (base64.b64encode(b"a" * 256).decode(), None)
    return node


def test_retry_preflight_and_unconfirmed_write_without_resigning(monkeypatch, capsys):
    outputs, config = setup()
    aws = provider("key", config, [])
    client = aws.client("cloudfront")
    deployed = client.get_distribution()
    client.get_distribution = Mock(side_effect=[
        {"Distribution": {"Status": "InProgress"}}, deployed, deployed, deployed,
    ])
    client.get_key_group = Mock(side_effect=[
        {"KeyGroup": {"KeyGroupConfig": {"Items": ["previous"]}}},
        client.get_key_group(), client.get_key_group(),
    ])
    secret = "DO-NOT-LOG-ME"
    client.put_parameter = Mock(side_effect=[
        ClientError({"Error": {"Code": "ThrottlingException", "Message": secret}}, "PutParameter"),
        {"Version": 1},
    ])
    sessions = Mock(side_effect=[RuntimeError(secret), *([aws] * 5)])
    monkeypatch.setattr(viewer, "checked_session", sessions)
    raw = SimpleNamespace(stdout=json.dumps(outputs))
    monkeypatch.setattr(viewer.subprocess, "run", Mock(side_effect=[
        subprocess.TimeoutExpired("terraform", 30, output=secret), raw, raw, raw, raw,
    ]))
    monkeypatch.setattr("builtins.input", Mock(side_effect=["ISSUE"] * 6))
    node = signer()
    viewer.prompt("000000000000", node, "key")
    assert sessions.call_count == 6
    assert client.get_distribution.call_count == 4
    assert node.communicate.call_count == 1
    first, second = client.put_parameter.call_args_list
    assert first == second and first.kwargs["Overwrite"] is False
    capture = capsys.readouterr()
    assert "AWS account check failed" in capture.out and "Terraform outputs unavailable" in capture.out
    assert "Wait for CloudFront" in capture.out and "trusted key group" in capture.out
    assert "SSM write unconfirmed" in capture.out and "Stored one" in capture.out
    assert secret not in capture.out and not capture.err
    assert all(value not in capture.out for value in json.loads(first.kwargs["Value"]).values())


@pytest.mark.parametrize("changed", [
    "viewer_distribution_id", "viewer_key_id", "target_origin", "release_sha", "expires_at", "live-key", "clock",
])
def test_pending_signature_is_bound_to_its_verified_target_and_window(changed, monkeypatch):
    outputs, config = setup()
    aws = provider("key", config, [])
    client = aws.client("ssm")
    client.put_parameter = Mock(side_effect=TimeoutError("unconfirmed"))
    pending, node = viewer.Pending(), signer()
    with pytest.raises(viewer.ReviewError):
        viewer.issue(aws, node, "key", outputs, pending)
    if changed == "clock":
        expiry = datetime.fromisoformat(outputs["expires_at"]["value"]).timestamp()
        monkeypatch.setattr(viewer, "time", SimpleNamespace(time=lambda: expiry))
    elif changed == "live-key":
        client.get_public_key = provider("different", config, []).client("cloudfront").get_public_key
    else:
        outputs[changed]["value"] = "different"
    with pytest.raises(viewer.ReviewError):
        viewer.issue(aws, node, "key", outputs, pending)
    assert node.communicate.call_count == client.put_parameter.call_count == 1


def test_existing_parameter_is_not_overwritten_or_reported_as_success(monkeypatch, capsys):
    outputs, config = setup()
    aws = provider("key", config, [])
    client = aws.client("ssm")
    client.put_parameter = Mock(side_effect=ClientError(
        {"Error": {"Code": "ParameterAlreadyExists", "Message": "NEVER-PRINT"}}, "PutParameter",
    ))
    monkeypatch.setattr(viewer, "checked_session", lambda account: aws)
    monkeypatch.setattr(viewer.subprocess, "run", Mock(return_value=SimpleNamespace(stdout=json.dumps(outputs))))
    monkeypatch.setattr("builtins.input", Mock(side_effect=["ISSUE", "STOP"]))
    with pytest.raises(SystemExit, match="Stopped"):
        viewer.prompt("000000000000", signer(), "key")
    client.put_parameter.assert_called_once()
    assert client.put_parameter.call_args.kwargs["Overwrite"] is False
    capture = capsys.readouterr()
    assert "Parameter already exists" in capture.out and "Stored one" not in capture.out
    assert "NEVER-PRINT" not in capture.out and not capture.err


def test_refreshed_session_in_another_account_cannot_sign(monkeypatch, capsys):
    aws = Mock()
    aws.client.return_value.get_caller_identity.return_value = {"Account": "111111111111"}
    monkeypatch.setattr("boto3.Session", Mock(return_value=aws))
    monkeypatch.setattr("builtins.input", Mock(side_effect=["ISSUE", "STOP"]))
    node = signer()
    with pytest.raises(SystemExit, match="Stopped"):
        viewer.prompt("000000000000", node, "key")
    aws.client.assert_called_once_with("sts")
    node.communicate.assert_not_called()
    capture = capsys.readouterr()
    assert "account differs" in capture.out and "111111111111" not in capture.out


def test_expiry_is_checked_at_storage_even_after_successful_signing(monkeypatch):
    outputs, config = setup()
    expiry = datetime.fromisoformat(outputs["expires_at"]["value"]).timestamp()
    monkeypatch.setattr(viewer, "time", SimpleNamespace(time=Mock(side_effect=[expiry - 700, expiry])))
    saved, node = [], signer()
    with pytest.raises(viewer.ReviewError):
        viewer.issue(provider("key", config, saved), node, "key", outputs)
    node.communicate.assert_called_once()
    assert not saved


def test_existing_public_key_requires_explicit_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(viewer, "HERE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["issue_viewer.py", "--account", "000000000000"])
    monkeypatch.setattr(viewer, "checked_session", lambda _: None)
    monkeypatch.setattr("builtins.input", lambda _: "STOP")
    pem = tmp_path / ".review" / "viewer.pem"
    pem.parent.mkdir()
    pem.write_text("previous public key")
    with pytest.raises(SystemExit, match="preserved"):
        viewer.main()
    archive = pem.rename(pem.with_name("viewer.previous.pem"))
    with pytest.raises(SystemExit, match="Stopped"):
        viewer.main()
    assert archive.read_text() == "previous public key"
    assert pem.read_text().startswith("-----BEGIN PUBLIC KEY-----")
    assert set(pem.parent.iterdir()) == {pem, archive}


def test_rotation_keeps_the_group_dependent_on_the_replacement_key():
    # Mock plans check the two names. Lifecycle and dependency edges are
    # configuration metadata, not provider-visible attributes in a plan.
    source = (viewer.HERE / "main.tf").read_text(encoding="utf8")
    key = source.split('resource "aws_cloudfront_public_key" "viewer" {')[1].split("\n}")[0]
    group = source.split('resource "aws_cloudfront_key_group" "viewer" {')[1].split("\n}")[0]
    assert re.search(r"lifecycle\s*\{\s*create_before_destroy\s*=\s*true", key)
    assert re.search(r"items\s*=\s*\[aws_cloudfront_public_key\.viewer\.id\]", group)
    assert re.search(r"trusted_key_groups\s*=\s*\[aws_cloudfront_key_group\.viewer\.id\]", source)
