"""Interactive one-shot CloudFront cookie issuer. No private key or cookie files."""

import argparse
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGION = "ap-northeast-2"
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


def encoded(value):
    return value.translate(str.maketrans("+/=", "-~_"))


def policy(origin, expires, now):
    if not re.fullmatch(r"https://d[a-z0-9]{8,30}\.cloudfront\.net", origin):
        raise ValueError("Expected the exact default distribution origin")
    seconds = int(datetime.fromisoformat(expires).timestamp())
    if not 600 < seconds - now <= 7 * 86400:
        raise ValueError("Target is expired, expiring or outside the seven-day window")
    return json.dumps({"Statement": [{
        "Resource": origin + "/*", "Condition": {"DateLessThan": {"AWS:EpochTime": seconds - 60}},
    }]}, separators=(",", ":"))


def verified_target(cf, outputs, public_key):
    """Bind the one allowed policy to this account's deployed key group."""
    origin = outputs["target_origin"]["value"]
    key = outputs["viewer_key_id"]["value"]
    version = outputs["release_sha"]["value"]
    if not re.fullmatch("[a-f0-9]{40}", version):
        raise ValueError("Publish the approved build first")
    distribution = cf.get_distribution(Id=outputs["viewer_distribution_id"]["value"])["Distribution"]
    config = distribution["DistributionConfig"]
    groups = config["DefaultCacheBehavior"]["TrustedKeyGroups"]
    if (origin != "https://" + distribution["DomainName"] or distribution["Status"] != "Deployed"
            or not config["Enabled"] or config["Aliases"]["Quantity"] or config["CacheBehaviors"]["Quantity"]
            or config["Origins"]["Quantity"] != 1
            or config["Origins"]["Items"][0]["OriginPath"] != "/studio/" + version
            or not groups["Enabled"] or groups["Quantity"] != 1):
        raise ValueError("Distribution is not the isolated target")
    keys = cf.get_key_group(Id=groups["Items"][0])["KeyGroup"]["KeyGroupConfig"]["Items"]
    if keys != [key]:
        raise ValueError("Viewer key group differs")
    saved = cf.get_public_key(Id=key)["PublicKey"]["PublicKeyConfig"]["EncodedKey"]
    if saved.strip() != public_key.strip():
        raise ValueError("Viewer public key differs")
    return origin, key


def issue(aws, signer, public_key, outputs):
    import base64

    cf = aws.client("cloudfront")
    origin, key = verified_target(cf, outputs, public_key)
    payload = policy(origin, outputs["expires_at"]["value"], int(time.time()))
    signature, _ = signer.communicate(input=payload, timeout=15)
    if signer.returncode != 0 or len(base64.b64decode(signature, validate=True)) != 256:
        raise RuntimeError("Viewer signing failed")
    cookies = {
        "CloudFront-Policy": encoded(base64.b64encode(payload.encode()).decode("ascii")),
        "CloudFront-Signature": encoded(signature),
        "CloudFront-Key-Pair-Id": key,
        "CloudFront-Hash-Algorithm": "SHA256",
    }
    # Only this target's short-lived credentials reach SSM. No IAM key, private
    # signing key, credential value or signed URL enters stdout/argv/Terraform.
    host_id = origin.removeprefix("https://").split(".")[0]
    result = aws.client("ssm").put_parameter(
        Name="/grigo/e2e/viewer/" + host_id, Type="SecureString", Tier="Standard",
        Value=json.dumps(cookies, separators=(",", ":")), Overwrite=False,
        Description="Private Studio smoke. Remove after review. Expires " + outputs["expires_at"]["value"],
    )
    if result["Version"] != 1:
        raise RuntimeError("Confirm parameter version")
    print("Stored one short-lived SecureString for the selected distribution.")


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    args = parser.parse_args()
    aws = boto3.Session(region_name=REGION)
    if aws.client("sts").get_caller_identity()["Account"] != args.account:
        raise SystemExit("AWS account differs")
    review = HERE / ".review"
    review.mkdir(exist_ok=True)
    with subprocess.Popen(
        ["node", "-e", SIGNER], env={key: os.environ[key] for key in ("PATH", "SystemRoot") if key in os.environ},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf8",
    ) as signer:
        try:
            public_key = json.loads(signer.stdout.readline())
            with (review / "viewer.pem").open("x", encoding="ascii", newline="\n") as output:
                output.write(public_key)
            print("Public key ready at .review/viewer.pem. Keep this terminal open.", flush=True)
            if input("After both reviewed applies, type ISSUE to create one target-only SecureString: ") != "ISSUE":
                raise SystemExit("Cancelled before issuing cookies")
            raw = subprocess.run(
                ["terraform", "output", "-json"], cwd=HERE, capture_output=True, timeout=30, check=True,
            )
            issue(aws, signer, public_key, json.loads(raw.stdout))
        finally:
            if signer.poll() is None:
                signer.kill()


if __name__ == "__main__":
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        main()
    except ClientError as error:
        raise SystemExit("AWS operation failed: " + error.response["Error"]["Code"]) from None
    except (BotoCoreError, OSError, EOFError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit("Viewer setup failed: " + type(error).__name__) from None
