import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import boto3
from fastapi.testclient import TestClient


def test_https_launch(tmp_path, monkeypatch):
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
                "GRIGO_STUDIO_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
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
    monkeypatch.setattr(gateway, "ROOT", tmp_path)
    from packages import usage

    started = []
    monkeypatch.setattr(usage, "start", lambda: started.append(1))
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
        event = dict(eventId="e1", visitorId="v1", releaseId="v1", type="visit")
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
        apply = dict(formVersion="x", answers={}, consent=True)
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
