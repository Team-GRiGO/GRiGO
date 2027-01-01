"""Interactive one-shot CloudFront cookie issuer. No private key or cookie files."""

import argparse
import base64
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

HERE = Path(__file__).resolve().parent
REGION = "ap-northeast-2"
SETUP_ERRORS = (
    BotoCoreError, ClientError, LookupError, OSError, OverflowError,
    RuntimeError, TypeError, ValueError, subprocess.SubprocessError,
)
SIGNER = """
const {generateKeyPairSync, sign} = require("node:crypto");
const {publicKey, privateKey} = generateKeyPairSync("rsa", {modulusLength: 2048});
console.log(JSON.stringify(publicKey.export({type: "spki", format: "pem"})));
let bytes = "";
process.stdin.on("data", chunk => { bytes += chunk; });
process.stdin.on("end", () => {
  if (bytes) process.stdout.write(sign("RSA-SHA256", Buffer.from(bytes), privateKey).toString("base64"));
});
"""


class ReviewError(ValueError):
    """Only fixed, local instructions. Never include provider or Terraform text."""

    def __init__(self, notice):
        super().__init__("Viewer setup interrupted")
        self.notice = notice


class Pending:
    """Retain one signed cookie set in memory until the write is confirmed."""

    def __init__(self):
        self.target = None
        self.value = None


def encoded(value):
    return value.translate(str.maketrans("+/=", "-~_"))


def policy(origin, expires, now):
    if not re.fullmatch(r"https://d[a-z0-9]{8,30}\.cloudfront\.net", origin):
        raise ReviewError("Expected the exact default distribution origin.")
    instant = datetime.fromisoformat(expires)
    if instant.tzinfo is None:
        raise ReviewError("Check the target expiry time zone.")
    seconds = int(instant.timestamp())
    if not 600 < seconds - now <= 7 * 86400:
        raise ReviewError("Target is expired, expiring or outside the seven-day window.")
    return json.dumps({"Statement": [{
        "Resource": origin + "/*", "Condition": {"DateLessThan": {"AWS:EpochTime": seconds - 60}},
    }]}, separators=(",", ":"))


def verified_target(cf, outputs, public_key):
    """Bind the one allowed policy to this account's deployed key group."""
    origin = outputs["target_origin"]["value"]
    key = outputs["viewer_key_id"]["value"]
    version = outputs["release_sha"]["value"]
    if not re.fullmatch("[a-f0-9]{40}", version):
        raise ReviewError("Publish the approved build first.")
    selected = outputs["viewer_distribution_id"]["value"]
    distribution = cf.get_distribution(Id=selected)["Distribution"]
    if distribution["Status"] != "Deployed":
        raise ReviewError("Wait for CloudFront deployment to finish.")
    config = distribution["DistributionConfig"]
    groups = config["DefaultCacheBehavior"]["TrustedKeyGroups"]
    if (distribution["Id"] != selected or origin != "https://" + distribution["DomainName"]
            or not config["Enabled"] or config["Aliases"]["Quantity"] or config["CacheBehaviors"]["Quantity"]
            or config["Origins"]["Quantity"] != 1
            or config["Origins"]["Items"][0]["OriginPath"] != "/studio/" + version
            or not groups["Enabled"] or groups["Quantity"] != 1):
        raise ReviewError("Check the isolated distribution, origin and approved release.")
    keys = cf.get_key_group(Id=groups["Items"][0])["KeyGroup"]["KeyGroupConfig"]["Items"]
    if keys != [key]:
        raise ReviewError("Check the trusted key group and wait for propagation.")
    saved = cf.get_public_key(Id=key)["PublicKey"]["PublicKeyConfig"]["EncodedKey"]
    if saved.strip() != public_key.strip():
        raise ReviewError("Check the deployed public key against this terminal's PEM.")
    return origin, key


def sign(signer, payload, key):
    signature, _ = signer.communicate(input=payload, timeout=15)
    if signer.returncode != 0 or len(base64.b64decode(signature, validate=True)) != 256:
        raise RuntimeError("Viewer signing failed")
    cookies = {
        "CloudFront-Policy": encoded(base64.b64encode(payload.encode()).decode("ascii")),
        "CloudFront-Signature": encoded(signature),
        "CloudFront-Key-Pair-Id": key,
        "CloudFront-Hash-Algorithm": "SHA256",
    }
    return json.dumps(cookies, separators=(",", ":"))


def issue(aws, signer, public_key, outputs, pending=None):
    if pending is None:
        pending = Pending()
    target = tuple(outputs[name]["value"] for name in (
        "viewer_distribution_id", "target_origin", "viewer_key_id", "release_sha", "expires_at",
    ))
    if pending.target is not None and target != pending.target:
        raise ReviewError("The signed target changed. Restore the original reviewed outputs.")
    origin, key = verified_target(aws.client("cloudfront"), outputs, public_key)
    expires = outputs["expires_at"]["value"]
    payload = policy(origin, expires, int(time.time()))
    if pending.value is None:
        # Closing stdin consumes this signer. Only the identical signed value
        # can be retried, and only after checking the target and expiry again.
        try:
            pending.value = sign(signer, payload, key)
        except SETUP_ERRORS:
            raise SystemExit("Signing failed. Follow the public key recovery procedure.") from None
        pending.target = target

    host_id = origin.removeprefix("https://").split(".")[0]
    ssm = aws.client("ssm")
    policy(origin, expires, int(time.time()))
    try:
        result = ssm.put_parameter(
            Name="/grigo/e2e/viewer/" + host_id, Type="SecureString", Tier="Standard",
            Value=pending.value, Overwrite=False,
            Description="Private Studio smoke. Remove after review. Expires " + expires,
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ParameterAlreadyExists":
            raise ReviewError("Parameter already exists. Verify its metadata. No overwrite attempted.") from None
        raise ReviewError("SSM write unconfirmed. Check parameter metadata and AWS access.") from None
    except SETUP_ERRORS:
        raise ReviewError("SSM write unconfirmed. Check parameter metadata and AWS access.") from None
    if result["Version"] != 1:
        raise SystemExit("Unexpected parameter version. Stop and verify its metadata.")
    print("Stored one short-lived SecureString for the selected distribution.")


def checked_session(account):
    import boto3

    aws = boto3.Session(region_name=REGION)
    if aws.client("sts").get_caller_identity()["Account"] != account:
        raise ReviewError("Check the AWS profile. The account differs.")
    return aws


def prompt(account, signer, public_key):
    pending = Pending()
    while True:
        if input("Type ISSUE after both reviewed applies, or STOP to exit: ") != "ISSUE":
            raise SystemExit("Stopped. Verify any unconfirmed write before restarting.")
        try:
            # A fresh session can pick up an SSO renewal in another terminal.
            phase = "AWS account check failed. Refresh the approved profile."
            aws = checked_session(account)
            phase = "Terraform outputs unavailable. Check the approved state and retry."
            raw = subprocess.run(
                ["terraform", "output", "-json"], cwd=HERE, capture_output=True, timeout=30, check=True,
            )
            outputs = json.loads(raw.stdout)
            phase = "Check the target outputs, deployment status and AWS access."
            issue(aws, signer, public_key, outputs, pending)
            return
        except ReviewError as error:
            print(error.notice)
        except SETUP_ERRORS:
            print(phase)
        print("Keep this terminal open and retry after resolving the issue.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    args = parser.parse_args()
    checked_session(args.account)
    review = HERE / ".review"
    review.mkdir(exist_ok=True)
    with subprocess.Popen(
        ["node", "-e", SIGNER], env={key: os.environ[key] for key in ("PATH", "SystemRoot") if key in os.environ},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf8",
    ) as signer:
        try:
            public_key = json.loads(signer.stdout.readline())
            try:
                with (review / "viewer.pem").open("x", encoding="ascii", newline="\n") as output:
                    output.write(public_key)
            except FileExistsError:
                raise SystemExit("Existing .review/viewer.pem preserved. Follow the README recovery steps.") from None
            print("Public key ready at .review/viewer.pem. Keep this terminal open.", flush=True)
            prompt(args.account, signer, public_key)
        finally:
            if signer.poll() is None:
                signer.kill()


if __name__ == "__main__":
    try:
        main()
    except ReviewError as error:
        raise SystemExit(error.notice) from None
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Stopped. Verify any unconfirmed write before restarting.") from None
    except Exception:  # noqa: BLE001 - never display unforeseen SDK or subprocess details
        raise SystemExit("Viewer setup failed. Check AWS access and the local review folder.") from None
