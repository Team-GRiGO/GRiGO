import json
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def fake_origin(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("apps/runtime-api").resolve()))
    monkeypatch.syspath_prepend(str(Path("apps/control-api").resolve()))
    from infra.ec2 import gateway

    origin = "https://grigo.site"
    monkeypatch.setattr(gateway, "ORIGIN", origin)
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_OPENAI_SECRET_ARN", "test")
    monkeypatch.setenv("GRIGO_OAUTH_SECRET_ARN", "test")
    for key in ("GRIGO_FOUNDER_AUTH_MODE", "GRIGO_AUTH_MODE", "GRIGO_DAILY_JOB_LIMIT",
                "GRIGO_AI_MODE", "GRIGO_ROLE", "GRIGO_ENABLE_NAVER",
                "GRIGO_CONTROL_ORIGIN", "GRIGO_RUNTIME_ORIGIN", "GRIGO_PUBLIC_ORIGIN",
                "GRIGO_STUDIO_ORIGIN", "GRIGO_STAGE_SHA", "GRIGO_FORMS_API_ORIGIN",
                "GRIGO_SECTIONS", "GRIGO_PUBLISH_STACK"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    # Set first, so that the value the gateway writes is undone after the test.
    monkeypatch.setenv("GRIGO_TEAM_USER_IDS", "")
    monkeypatch.delenv("GRIGO_TEAM_USER_IDS")
    fixture = {}
    for provider in ("KAKAO", "GOOGLE"):
        for suffix in ("CLIENT_ID", "CLIENT_SECRET"):
            name = f"{provider}_{suffix}"
            monkeypatch.delenv(name, raising=False)
            fixture[name] = "synthetic"

    class Secrets:
        def get_secret_value(self, SecretId):
            return {"SecretString": json.dumps(fixture)}

    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: Secrets())
    for frontend in ("studio", "runtime-web"):
        folder = tmp_path / "apps" / frontend / "out"
        folder.mkdir(parents=True)
        (folder / "index.html").write_text(frontend)
    (tmp_path / "apps/studio/out/admin.html").write_text("studio admin")
    for page in ("privacy", "terms"):
        (tmp_path / f"apps/studio/out/{page}.html").write_text("studio " + page)
    monkeypatch.setattr(gateway, "ROOT", tmp_path)
    from packages import usage

    started = []
    monkeypatch.setattr(usage, "start", lambda: started.append(1))
    return gateway, started


def test_pending_release_blocks_site_changes_but_not_probes(fake_origin, monkeypatch):
    from packages import cutover

    gateway, _ = fake_origin
    marker = gateway.ROOT / ".deploy-pending"
    marker.touch()
    monkeypatch.setattr(cutover, "DEPLOY_PENDING", marker)
    (gateway.ROOT / "apps/studio/out/release.txt").write_text("candidate 8011")
    headers = {"Origin": gateway.ORIGIN}
    with TestClient(gateway.create_app(), base_url=gateway.ORIGIN, follow_redirects=False) as client:
        for path in ("/v1/sites", "/v1/sites/founder-a/releases/request", "/v1/admin/incidents"):
            assert client.get(path).status_code == 503
        for path in ("/v1/auth/site", "/v1/sites", "/v1/admin/incidents/id/restore",
                     "/v1/sites/founder-a/files?name=note.txt", "/v1/sites/founder-a/generations",
                     "/v1/sites/founder-a/releases", "/v1/sites/founder-a/pages"):
            reply = client.post(path, headers=headers)
            assert reply.status_code == 503 and reply.json()["detail"] == "DEPLOYMENT_IN_PROGRESS"
            assert reply.headers["retry-after"] == "5" and "no-store" in reply.headers["cache-control"]
        assert client.post("/v1/sites/founder-a/draft", headers={"Origin": "https://other.example"}).status_code == 403
        assert client.get("/release.txt").text == "candidate 8011"
        assert client.get("/admin").status_code == 200
        assert client.get("/v1/auth/google/start").status_code == 307
        assert client.get("/sites/founder-b").status_code == 200
        assert client.get("/v1/admin/controls").status_code == 401
    # Replacing the process during rollback must not reopen the candidate.
    with TestClient(gateway.create_app(), base_url=gateway.ORIGIN) as client:
        assert client.get("/v1/sites").status_code == 503


def test_pending_release_preserves_draft_until_activation(fake_origin, monkeypatch):
    from packages import cutover
    from packages.local import db, get, owner, put

    gateway, _ = fake_origin
    marker = gateway.ROOT / ".deploy-pending"
    marker.touch()
    monkeypatch.setattr(cutover, "DEPLOY_PENDING", marker)
    site = "founder-a"
    path = f"/v1/sites/{site}/draft"
    block = {"id": "intro", "type": "CategoryCards", "variant": "basic", "props": {"title": "소개"}}
    page = {"schemaVersion": 2, "pageType": "landing", "siteName": "Demo", "theme": "clean-blue", "blocks": [block]}
    draft = {"jobId": "demo", "version": 1, "savedAt": "2027-01-01T00:00:00Z", "spec": page}
    with db() as conn:
        put(conn, site, "job", "demo", {"jobId": "demo", "status": "succeeded", "revision": 1, "spec": page})
        put(conn, site, "draft", "current", draft)
    body = {"jobId": "demo", "version": 1, "revision": 1,
            "spec": {**page, "blocks": [{**block, "background": "tint"}]}}
    app = gateway.create_app()
    app.dependency_overrides[owner] = lambda: None
    with TestClient(app, base_url=gateway.ORIGIN, headers={"Origin": gateway.ORIGIN}) as client:
        assert client.post(path, json=body).status_code == 503
        with db() as conn:
            assert get(conn, site, "draft", "current") == draft
        marker.unlink()
        saved = client.post(path, json=body)
        assert saved.status_code == 200 and saved.json()["version"] == 2
        assert client.get(path).json()["spec"] == body["spec"]


def test_gateway_revalidates_only_published_images(fake_origin):
    from hashlib import sha256

    from PIL import Image
    from packages.local import db, put
    from packages.section_images import folder

    gateway, _ = fake_origin
    site = "founder-a"
    name = "a" * 32
    asset = "asset_upload_" + name
    folder(site).mkdir(parents=True)
    path = folder(site) / name
    Image.new("RGB", (12, 12), "green").save(path, "WEBP")
    digest = sha256(path.read_bytes()).hexdigest()
    spec = {"schemaVersion": 2, "blocks": [{"props": {"image": asset}}]}
    with db() as conn:
        put(conn, site, "files", "editor", {asset: {"label": "demo", "digest": digest}})
        put(conn, site, "active", "current", {"spec": spec})
    url = f"/sites/{site}/images/{asset}"
    with TestClient(gateway.create_app(), base_url=gateway.ORIGIN) as client:
        first = client.get(url)
        assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"
        matching = {"If-None-Match": first.headers["etag"]}
        cached = client.get(url, headers=matching)
        assert cached.status_code == 304 and cached.headers["cache-control"] == "private, no-cache"
        with db() as conn:
            put(conn, site, "publication", "reopenUntil", "pending")
        hidden = client.get(url, headers=matching)
        assert hidden.status_code == 404 and hidden.headers["cache-control"] == "private, no-store"
        assert "etag" not in hidden.headers


def test_https_launch(fake_origin, monkeypatch):
    gateway, started = fake_origin
    origin = gateway.ORIGIN
    with TestClient(gateway.create_app(), base_url=origin, follow_redirects=False) as c:
        assert started == [1]
        legacy = c.get("https://api.grigo.site/?site=founder-b")
        assert legacy.status_code == 307
        assert legacy.headers["location"] == origin + "/?site=founder-b"
        assert c.get("/v1/auth/me").json() == {}
        assert c.get("/").text == "studio"
        for path in ("/admin", "/admin?login=failed", "/admin?login=denied"):
            assert c.get(path).text == "studio admin"
        assert c.head("/admin").status_code == 200
        for page in ("privacy", "terms"):
            view = c.get(f"/{page}?site=founder-b")
            assert view.status_code == 200 and view.text == "studio " + page
            assert view.headers["content-type"].startswith("text/html")
            assert "set-cookie" not in view.headers
            assert c.head(f"/{page}").status_code == 200
        assert c.get("/?site=founder-b").text == "runtime-web"
        assert c.get("/docs").status_code == 404
        # Reject an unreferenced image in the API, never fall through to the Studio mount.
        image = c.get("/sites/founder-b/images/asset_upload_" + "0" * 32)
        assert image.status_code == 404 and image.headers["content-type"].startswith("application/json")
        assert image.request.url.path in {
            route.path.replace("{siteId}", "founder-b").replace("{assetId}", "asset_upload_" + "0" * 32)
            for route in c.app.routes if getattr(route, "name", "") == "published_image"
        }
        for prefix in ("/v1/auth", "/auth"):
            for provider in ("google", "kakao"):
                path = f"{prefix}/{provider}"
                for host in ("https://api.grigo.site", "https://origin.grigo.site", origin):
                    first = c.get(host + path + "/start")
                    assert first.status_code == 307
                    assert "set-cookie" not in first.headers
                    assert first.headers["location"] == origin + path + "/start?_root=1"
                result = c.get(first.headers["location"])
                assert result.status_code == 307
                assert parse_qs(urlsplit(result.headers["location"]).query)["redirect_uri"] == [
                    origin + path + "/callback"
                ]
                assert "Secure" in result.headers["set-cookie"]
                assert "no-store" in result.headers["cache-control"]
                from packages import oauth
                monkeypatch.setattr(oauth, "exchange", lambda *args: ("fixture", "Test", None))
                query = parse_qs(urlsplit(result.headers["location"]).query)
                callback = c.get(origin + path + "/callback", params={"code": "test", "state": query["state"][0]})
                assert callback.headers["location"].startswith(origin + "/")
                assert "loginError" not in callback.headers["location"]
                assert c.get(prefix + "/me").json()["provider"] == provider
                if prefix == "/v1/auth":  # nobody is approved until the setting names them
                    assert c.post("/v1/auth/site", headers={"Origin": origin}).status_code == 403
                assert c.post(prefix + "/logout", headers={"Origin": origin}).status_code == 200
                assert c.get(prefix + "/me").json() == {}
        assert c.get("/v1/sites/founder-a/report", headers={"Authorization": "Bearer dev-a"}).status_code in (401, 403)
        assert c.get("/v1/sites/founder-a/draft").status_code == 401
        assert c.get("/v1/admin/overview").status_code == 401
        # The gateway lists its routers itself, apart from main.py.
        ask = c.post("/v1/support/chat", json={"message": "로그인이 안 돼요"}, headers={"Origin": origin})
        assert ask.status_code == 200
        assert c.post("/v1/sites/founder-a/generations", headers={"Origin":"https://bad.example"}).status_code == 403
        assert c.get("/sites/founder-b").status_code == 200
        event = {"eventId": "e1", "visitorId": "v1", "releaseId": "v1", "type": "visit"}
        assert c.post("/sites/founder-b/events", json=event, headers={"Origin": origin}).status_code == 204
        assert c.post("/sites/founder-b/events", json=event, headers={"Origin": "https://bad.example"}).status_code == 403
        assert c.get("/v1/sites/founder-a/collect").status_code == 401
        assert c.get("/v1/sites/founder-a/submissions").status_code == 401
        assert c.get("/v1/sites/founder-a/customers").status_code == 401
        assert c.get("/v1/sites/founder-a/bookings").status_code == 401
        assert c.get("/sites/founder-b/booking").json() == {"open": False, "sessions": []}
        assert c.get("/sites/founder-b/bookings").status_code == 401
        moved = c.get(origin + "/auth/google/start?site=founder-a")
        assert parse_qs(urlsplit(moved.headers["location"]).query)["site"] == ["founder-a"]
        moved = c.get(origin + "/v1/auth/google/start?entry=landing")
        assert parse_qs(urlsplit(moved.headers["location"]).query) == {"entry": ["landing"], "_root": ["1"]}
        apply = {"formVersion": "x", "answers": {}, "consent": True}
        sent = c.post("/sites/founder-b/submissions", json=apply, headers={"Origin": origin, "Idempotency-Key": "k"})
        assert (sent.status_code, sent.json()["detail"]) == (404, "no public form")
        from packages import domains
        from packages.local import db
        with db() as conn:
            domains.bind(conn, "founder-b", ["demo-shop"])
        static_origin = "https://demo-shop.grigo.site"
        pre = c.options(
            "/sites/founder-b/submissions",
            headers={"Origin": static_origin, "Access-Control-Request-Method": "POST"},
        )
        assert pre.status_code == 204
        assert pre.headers["access-control-allow-origin"] == static_origin
        assert "access-control-allow-credentials" not in pre.headers
        cross = c.post(
            "/sites/founder-b/submissions",
            json=apply,
            headers={"Origin": static_origin, "Idempotency-Key": "k-static"},
        )
        assert (cross.status_code, cross.json()["detail"]) == (404, "no public form")
        assert cross.headers["access-control-allow-origin"] == static_origin
        assert c.post(
            "/sites/founder-b/submissions",
            json=apply,
            headers={"Origin": "https://other-shop.grigo.site", "Idempotency-Key": "k-other"},
        ).status_code == 403
        assert c.post(
            "/sites/founder-b/events",
            json=event,
            headers={"Origin": static_origin},
        ).status_code == 403
        assert "GRIGO_DAILY_JOB_LIMIT" not in gateway.os.environ
        from jobs import consume_generation
        with db() as conn:
            for _ in range(6):
                consume_generation(conn, "founder-a")
            assert conn.execute("SELECT count(*) FROM records WHERE kind='daily-job-count'").fetchone()[0] == 0


@pytest.mark.parametrize("stage", [False, True])
@pytest.mark.parametrize("provider", ["google", "kakao"])
def test_same_origin_two_sessions(fake_origin, monkeypatch, stage, provider):
    from packages import oauth

    gateway, _ = fake_origin
    staging = gateway.staging
    sha = "b" * 40
    if stage:
        monkeypatch.setattr(gateway, "ORIGIN", staging.ORIGIN)
        monkeypatch.setattr(staging, "source_revision", lambda root: sha)
        for app in ("studio", "runtime-web"):
            path = gateway.ROOT / "apps" / app / "out/index.html"
            path.write_text(f'<a data-grigo-stage="{sha}">{app}</a>', encoding="utf8")
        staging.check_exports(gateway.ROOT, seal=True)
    origin = gateway.ORIGIN
    monkeypatch.setenv("GRIGO_ENABLE_NAVER", "1")  # stale deployment environment
    monkeypatch.setattr(oauth, "exchange", lambda *args: ("fixture", "Test", None))
    with TestClient(gateway.create_app(), base_url=origin, follow_redirects=False) as client:
        for path in ("/", "/?site=founder-b", "/class/", "/v1/auth/me", "/auth/me"):
            response = client.get(path)
            assert response.status_code == 200
            assert "no-store" in response.headers["cache-control"]
            if stage:
                assert response.headers["x-grigo-revision"] == sha
                assert response.headers["x-grigo-environment"] == "staging"
                assert "noindex" in response.headers["x-robots-tag"]
            else:
                assert "x-grigo-revision" not in response.headers
        if stage:
            assert client.get("/release.txt").text.strip() == sha + " staging"
            assert client.get("/class/release.txt").text.strip() == sha + " staging"
            assert client.get("https://grigo.site/auth/google/start").status_code == 421

        for prefix in ("/v1/auth", "/auth"):
            assert client.get(prefix + "/naver/start").status_code == 404
            assert client.get(prefix + "/naver/callback?state=test").status_code == 404
            path = f"{prefix}/{provider}"
            suffix = "" if prefix == "/v1/auth" else "?site=founder-b"
            start = path + "/start" + suffix
            if not stage:
                # A legacy bookmark must move to the canonical host before any state cookie.
                moved = client.get("https://api.grigo.site" + start)
                assert moved.status_code == 307 and "set-cookie" not in moved.headers
                start = moved.headers["location"]
                assert start.startswith(origin + path + "/start?")
            redirect = client.get(start, headers={"X-Forwarded-Host": "untrusted.invalid"})
            assert redirect.status_code == 307
            destination = parse_qs(urlsplit(redirect.headers["location"]).query)
            assert destination["redirect_uri"] == [origin + path + "/callback"]
            callback = client.get(path + "/callback", params={"code": "fake", "state": destination["state"][0]})
            assert callback.headers["location"] == origin + "/" + suffix
            for reply in (redirect, callback):
                for cookie in reply.headers.get_list("set-cookie"):
                    value = cookie.lower()
                    assert "secure" in value and "httponly" in value and "samesite=lax" in value
                    assert "domain=" not in value
            assert client.get(callback.headers["location"]).status_code == 200
            assert client.get(prefix + "/me" + suffix).json()["provider"] == provider

        other = "https://grigo.site" if stage else staging.ORIGIN
        for prefix in ("/v1/auth", "/auth"):
            endpoint = prefix + "/logout"
            preflight = client.options(endpoint, headers={"Origin": other, "Access-Control-Request-Method": "POST"})
            assert "access-control-allow-origin" not in preflight.headers
            assert client.post(endpoint, headers={"Origin": other}).status_code == 403
            assert client.post(endpoint).status_code == 403
            assert client.get(prefix + "/me").json()["provider"] == provider
        assert client.post("/v1/auth/logout", headers={"Origin": origin}).status_code == 200
        assert client.get("/v1/auth/me").json() == {}
        assert client.get("/auth/me?site=founder-b").json()["provider"] == provider
        assert client.post("/auth/logout?site=founder-b", headers={"Origin": origin}).status_code == 200
        assert client.get("/auth/me?site=founder-b").json() == {}


def test_stage_requires_same_clean_checkout_and_both_exports(tmp_path, monkeypatch):
    from infra.ec2 import staging

    def git(*args):
        return subprocess.check_output([
            "git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
            "-c", "commit.gpgsign=false", *args,
        ], cwd=tmp_path).decode().strip()

    git("init", "-q")
    (tmp_path / ".gitignore").write_text("out/\n", encoding="ascii")
    git("add", ".gitignore")
    git("commit", "-qm", "test")
    sha = git("rev-parse", "HEAD")
    monkeypatch.setenv("GRIGO_STAGE_SHA", sha)
    monkeypatch.delenv("GRIGO_FORMS_API_ORIGIN", raising=False)
    for app in ("studio", "runtime-web"):
        out = tmp_path / "apps" / app / "out"
        out.mkdir(parents=True)
        (out / "index.html").write_text(f'<a data-grigo-stage="{sha}">', encoding="ascii")
    staging.check_exports(tmp_path, seal=True)
    assert staging.revision(tmp_path, staging.ORIGIN) == sha
    with pytest.raises(RuntimeError, match="staging origin"):
        staging.revision(tmp_path, "https://grigo.site")
    monkeypatch.delenv("GRIGO_STAGE_SHA")
    with pytest.raises(RuntimeError, match="full approved revision"):
        staging.revision(tmp_path, staging.ORIGIN)
    with pytest.raises(RuntimeError, match="staging origin"):
        staging.revision(tmp_path, "https://Staging.grigo.site:443")
    monkeypatch.setenv("GRIGO_STAGE_SHA", sha)
    monkeypatch.setenv("GRIGO_FORMS_API_ORIGIN", "https://grigo.site")
    with pytest.raises(RuntimeError, match="same-origin"):
        staging.revision(tmp_path, staging.ORIGIN)
    monkeypatch.delenv("GRIGO_FORMS_API_ORIGIN")
    monkeypatch.setenv("GRIGO_STAGE_SHA", "a" * 40)
    with pytest.raises(RuntimeError, match="checkout differs"):
        staging.check_exports(tmp_path)
    monkeypatch.setenv("GRIGO_STAGE_SHA", sha)
    (out / "release.txt").write_text("old staging", encoding="ascii")
    with pytest.raises(RuntimeError, match="release marker"):
        staging.check_exports(tmp_path)
    (out / "index.html").write_text("old", encoding="ascii")
    with pytest.raises(RuntimeError, match="application revision"):
        staging.check_exports(tmp_path, seal=True)
    (tmp_path / "extra.py").write_text("# changed", encoding="ascii")
    with pytest.raises(RuntimeError, match="checkout differs"):
        staging.source_revision(tmp_path)
