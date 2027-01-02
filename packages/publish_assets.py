"""Stage verified files and commit a site's host pointers in one CloudFront KVS batch."""

import base64
import json
import mimetypes
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from functools import lru_cache, wraps
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse, urlsplit

from packages import section_images
from packages.hidden import public_spec

reservation = ContextVar("publication_reservation", default=None)


class PublishError(RuntimeError):
    """Leave the prior release live when a prerequisite cannot be proved."""


def _guard(operation):
    @wraps(operation)
    def guarded(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except PublishError:
            raise
        except Exception as exc:
            # Keep provider responses, account identifiers and local paths out of API errors.
            raise PublishError(
                "Publication operation failed: " + operation.__name__
            ) from exc

    return guarded


class _Shell(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = set()
        self.sources = set()

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        props = dict(attrs)
        if tag in ("script", "img") and props.get("src"):
            self.sources.add(props["src"])
        if tag == "link" and props.get("rel") in (
            "stylesheet",
            "preload",
            "modulepreload",
        ):
            self.sources.add(props.get("href", ""))


def _files(directory, specs):
    root = Path(directory).resolve(strict=True)
    shell = _Shell()
    html = (root / "index.html").read_text(encoding="utf-8")
    shell.feed(html)
    if not {"html", "body", "script"} <= shell.tags or "</html>" not in html:
        raise PublishError("Incomplete runtime HTML")
    files = {"index.html": root / "index.html"}
    for prefix in ("_next/static", "sections"):
        for path in (root / prefix).rglob("*"):
            if path.is_file() and path.suffix.lower() in {
                ".js",
                ".css",
                ".woff",
                ".woff2",
                ".webp",
                ".svg",
                ".jpg",
                ".jpeg",
                ".png",
                ".avif",
                ".gif",
                ".ico",
                ".ttf",
                ".json",
                ".otf",
            }:
                name = path.relative_to(root).as_posix()
                if not path.resolve().is_relative_to(root) or not re.fullmatch(
                    r"[\w.@/+-]+", name, re.ASCII
                ):
                    raise PublishError("Unsupported static path")
                # Per-site images never belong to the shared web bundle.
                if not name.lower().startswith("sections/photos/upload_"):
                    files[name] = path
    required = {urlsplit(src).path.lstrip("/") for src in shell.sources}
    if not any(
        src.startswith("_next/static/") and src.endswith(".js") for src in required
    ):
        raise PublishError("No runtime bundle in HTML")
    for spec in specs:
        if spec["schemaVersion"] == 2:
            required.update(
                {
                    "sections/site.css",
                    "sections/page.js",
                    "sections/page-parts.js",
                    "sections/start.js",
                    "sections/lengths.js",
                    "sections/review/render.js",
                }
            )
            for asset in re.findall(r'"assets/([\w-]+)\.svg"', json.dumps(spec)):
                required.add(
                    f"sections/photos/{asset}.webp"
                    if asset.startswith("stock_")
                    else f"sections/assets/{asset}.svg"
                )
    for asset in section_images.photo_slots(*specs):
        if section_images.STOCK.fullmatch(asset):
            required.add("sections/photos/" + asset.removeprefix("asset_") + ".webp")
    missing = required - files.keys()
    if missing:
        raise PublishError("Missing required runtime asset: " + min(missing))
    return files


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _digest(data):
    return sha256(data).hexdigest()


def _verify_or_upload(s3, bucket, key, data):
    from botocore.exceptions import ClientError

    if not data:
        raise PublishError("Empty runtime file")
    checksum = base64.b64encode(sha256(data).digest()).decode()
    def matches():
        try:
            meta = s3.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
        except ClientError as error:
            if error.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        if meta.get("ChecksumSHA256") != checksum or meta["ContentLength"] != len(data):
            raise PublishError("Stored runtime asset differs from local artifact")
        return True

    if matches():
        return
    try:
        mime = {
            ".js": "application/javascript",
            ".css": "text/css",
            ".webp": "image/webp",
        }
        content_type = (
            mime.get(Path(key).suffix)
            or mimetypes.guess_type(key)[0]
            or "application/octet-stream"
        )
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            IfNoneMatch="*",
            CacheControl=(
                "public,max-age=31536000,immutable" if "/_next/static/" in key else "no-store"
            ),
            ContentType=content_type,
            ChecksumSHA256=checksum,
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "PreconditionFailed":
            raise
    if not matches():
        raise PublishError("Stored runtime asset differs from local artifact")


@lru_cache(maxsize=2)
def _plane(stack, account):
    import boto3

    session = boto3.Session(region_name="us-east-1")
    if not account or session.client("sts").get_caller_identity()["Account"] != account:
        raise PublishError("Publishing AWS account mismatch")
    description = session.client("cloudformation").describe_stacks(StackName=stack)[
        "Stacks"
    ][0]
    if description["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise PublishError("Publishing stack is not ready")
    config = {item["OutputKey"]: item["OutputValue"] for item in description["Outputs"]}
    dns = session.client("route53")
    zone = dns.get_hosted_zone(Id=config["Zone"])["HostedZone"]
    if zone["Name"] != "grigo.site." or zone["Config"]["PrivateZone"]:
        raise PublishError("Expected public grigo.site zone")
    return config, dns, session.client("s3")


def _aws():
    return _plane(
        os.environ["GRIGO_PUBLISH_STACK"], os.environ["GRIGO_PUBLISH_ACCOUNT"]
    )


def _store(action, **params):
    # AWS CLI v2 supplies SigV4A without adding an optional native CRT to the API.
    config, _, _ = _aws()
    payload = {"KvsARN": config["Store"], **params}
    result = subprocess.run(
        [
            "aws",
            "cloudfront-keyvaluestore",
            action,
            "--region",
            "us-east-1",
            "--output",
            "json",
            "--no-cli-pager",
            "--cli-input-json",
            json.dumps(payload),
        ],
        capture_output=True,
        check=False,
        timeout=25,
    )
    if result.returncode:
        if action == "get-key" and b"ResourceNotFoundException" in result.stderr:
            return None
        raise PublishError("Unable to " + action + " in publication store")
    return json.loads(result.stdout)


def _records(slug):
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", slug):
        raise PublishError("Invalid publication label")
    config, dns, _ = _aws()
    host = slug + ".grigo.site."
    rows = dns.list_resource_record_sets(
        HostedZoneId=config["Zone"], StartRecordName=host, MaxItems="3"
    )
    return [r for r in rows["ResourceRecordSets"] if r["Name"] == host]


def _aliases(slug):
    config, _, _ = _aws()
    return [
        {
            "Name": slug + ".grigo.site.",
            "Type": kind,
            "AliasTarget": {
                "DNSName": config["Domain"].rstrip(".") + ".",
                "HostedZoneId": "Z2FDTNDATAQYW2",
                "EvaluateTargetHealth": False,
            },
        }
        for kind in ("A", "AAAA")
    ]


def _owner(site_id):
    return _digest(site_id.encode())


def _pointer(slug):
    state = _store("get-key", Key=slug)
    return state["Value"] if state is not None else None


def _can_claim(site_id, pointer):
    return pointer is None or json.loads(pointer)["owner"] == _owner(site_id)


@_guard
def available(site_id, slug):
    if not os.getenv("GRIGO_PUBLISH_STACK"):
        return True
    current = _records(slug)
    if current and current != _aliases(slug):
        return False
    return _can_claim(site_id, _pointer(slug))


def _plan(site_id, slugs, version):
    config, dns, _ = _aws()
    etag = _store("describe-key-value-store")["ETag"]
    create = []
    puts = []
    value = _json({"owner": _owner(site_id), **version}).decode()
    originals = {}
    for slug in slugs:
        records = _records(slug)
        if records and records != _aliases(slug):
            raise PublishError("Address already assigned")
        originals[slug] = _pointer(slug)
        if not _can_claim(site_id, originals[slug]):
            raise PublishError("Address already assigned")
        if version and not records:
            create.extend(
                {"Action": "CREATE", "ResourceRecordSet": r} for r in _aliases(slug)
            )
        puts.append({"Key": slug, "Value": value})
    if create:
        dns.change_resource_record_sets(
            HostedZoneId=config["Zone"], ChangeBatch={"Changes": create}
        )
    return etag, puts, originals


@_guard
def switch(site_id, slugs, payload):
    if payload is None:
        if slugs and os.getenv("GRIGO_PUBLISH_STACK"):
            raise PublishError("Missing staged snapshot")
        return
    etag, puts, originals = payload
    if [row["Key"] for row in puts] != list(slugs):
        raise PublishError("Address changed during upload")
    value = puts[0]["Value"]
    if json.loads(value)["owner"] != _owner(site_id):
        raise PublishError("Owner changed during upload")
    # Journal the previous pointers before sending the conditional batch.
    from packages.local import get, publication_db, put

    with publication_db(journal=True) as conn:
        marker = get(conn, site_id, "edge-switch", "current")
        if reservation.get() and (not marker or marker.get("nonce") != reservation.get()):
            raise PublishError("No active publication reservation")
        if marker:
            if marker["slugs"] != list(slugs) or marker["stack"] != os.getenv("GRIGO_PUBLISH_STACK"):
                raise PublishError("Reservation changed")
            marker.update(originals=originals, target=value)
            put(conn, site_id, "edge-switch", "current", marker)
    # The ETag belongs to the whole store. Retry an unrelated site's write
    # only after checking every target against the original snapshot. Read
    # ETag first so any later mutation also invalidates the conditional batch.
    for attempt in range(3):
        try:
            _store("update-keys", IfMatch=etag, Puts=puts)
            return
        except (PublishError, subprocess.TimeoutExpired) as error:
            latest = _store("describe-key-value-store")["ETag"]
            current = {slug: _pointer(slug) for slug in slugs}
            if all(pointer == value for pointer in current.values()):
                return  # The batch succeeded but the response was lost.
            if current != originals:
                raise PublishError("Address ownership or release changed during upload")
            if isinstance(error, subprocess.TimeoutExpired):
                raise
            if latest == etag or attempt == 2:
                if marker:
                    # The CLI rejected the batch and every pointer is unchanged.
                    with publication_db(journal=True) as conn:
                        marker.pop("originals")
                        put(conn, site_id, "edge-switch", "current", marker)
                raise
            etag = latest


def _stage(directory, specs, site):
    files = _files(directory, specs)
    digests = {name: _digest(path.read_bytes()) for name, path in files.items()}
    build = _digest(_json(digests))
    # A single immutable set identifies exactly the selected photos across
    # every page. A stale filename must never resolve through an older set.
    photos = {}
    selected = section_images.visible(*specs)
    if selected:
        from packages.local import db

        with db(read_only=True) as conn:
            saved = section_images.pinned(conn, site)
        for asset in selected:
            if asset not in saved:
                raise PublishError("Missing or changed site image")
            path = section_images.photo_path(site, asset)
            data = path.read_bytes()
            digest = saved[asset]["digest"]
            if (
                data[:4] != b"RIFF"
                or data[8:12] != b"WEBP"
                or _digest(data) != digest
            ):
                raise PublishError("Missing or changed site image")
            photos[asset.removeprefix("asset_") + ".webp"] = (path, digest)
    manifest = {name: digest for name, (_, digest) in photos.items()}
    photo_set = _digest(_json(manifest)) if photos else ""
    if not os.getenv("GRIGO_PUBLISH_STACK"):
        if any(path.stat().st_size == 0 for path in files.values()):
            raise PublishError("Empty local runtime asset")
        return build, photo_set
    if not any(
        b"/__published.json" in path.read_bytes()
        for name, path in files.items()
        if name.startswith("_next/") and name.endswith(".js")
    ):
        raise PublishError("Build the runtime with NEXT_PUBLIC_STATIC_PUBLISH=1")
    config, _, s3 = _aws()
    if photos and config.get("PhotoLayout") != "site-set-v1":
        raise PublishError("Update the publication router before publishing photos")
    objects = {
        f"build/{build}/{name}": (path, digests[name]) for name, path in files.items()
    }
    if photos:
        prefix = f"public/{_owner(site)}/photos/{photo_set}/"
        objects.update({prefix + name: source for name, source in photos.items()})

    def store(key):
        path, digest = objects[key]
        data = path.read_bytes()
        if _digest(data) != digest:
            raise PublishError("Build changed while publishing")
        _verify_or_upload(s3, config["Bucket"], key, data)

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(store, objects))
    return build, photo_set


def _forms_api(explicit=None):
    raw = (explicit if explicit is not None else os.getenv("GRIGO_FORMS_API_ORIGIN", "")).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise PublishError("Invalid GRIGO_FORMS_API_ORIGIN")
    return f"{parsed.scheme}://{parsed.netloc}"


@_guard
def stage(site_id, release_id, spec, pages, slugs, *, form_version=None, forms_api=None):
    """No AWS side effects for legacy sites or isolated development."""
    if not slugs:
        return
    directory = os.getenv("GRIGO_PUBLISH_DIR")
    if not directory:
        if os.getenv("GRIGO_PUBLISH_STACK") or os.getenv(
            "GRIGO_CONTROL_ORIGIN", ""
        ).startswith("https://"):
            raise PublishError("Static runtime directory required")
        return
    from packages.page_links import visible_items, visible_pages

    items = visible_items(pages)
    pages = visible_pages(spec, pages)
    build, photos = _stage(directory, [spec, *(p["spec"] for p in pages)], site_id)
    if not os.getenv("GRIGO_PUBLISH_STACK"):
        if os.getenv("GRIGO_PUBLISH_LOCAL") != "1":
            raise PublishError("CloudFront target not configured")
        return
    config, _, s3 = _aws()
    snapshot = {
        "siteId": site_id,
        "releaseId": release_id,
        "spec": public_spec(spec),
        "pages": [{**p, "spec": public_spec(p["spec"])} for p in pages],
        "collect": False,
    }
    if items:
        snapshot["items"] = items
    if form_version:
        endpoint = _forms_api(forms_api)
        if not endpoint:
            raise PublishError("GRIGO_FORMS_API_ORIGIN required to publish open forms")
        snapshot["formVersion"] = form_version
        snapshot["formsApi"] = endpoint
    data = _json(snapshot)
    digest = _digest(data)
    _verify_or_upload(
        s3, config["Bucket"], f"public/{_owner(site_id)}/{digest}.json", data
    )
    return _plan(site_id, slugs, {"build": build, "data": digest, "photos": photos})


def prepare(site_id, release_id, spec, pages, slugs, *, form_version=None, forms_api=None):
    switch(
        site_id,
        slugs,
        stage(
            site_id,
            release_id,
            spec,
            pages,
            slugs,
            form_version=form_version,
            forms_api=forms_api,
        ),
    )


@_guard
def withdraw(site_id, slugs):
    if slugs and not os.getenv("GRIGO_PUBLISH_STACK") and (
        os.getenv("GRIGO_CONTROL_ORIGIN", "").startswith("https://")
        or (os.getenv("GRIGO_PUBLISH_DIR") and os.getenv("GRIGO_PUBLISH_LOCAL") != "1")
    ):
        raise PublishError("CloudFront target not configured")
    if slugs and os.getenv("GRIGO_PUBLISH_STACK"):
        switch(site_id, slugs, _plan(site_id, slugs, {}))
