"""Visitors must see only the pages of the version bound to this address."""

from fastapi.testclient import TestClient
from runtime import app

from packages import domains
from packages.local import db, put


def test_host_isolation_and_visibility(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    public = TestClient(app)
    with db() as conn:
        for slug, title in [("market", "우리 상점"), ("studio42", "사진 촬영")]:
            site = "site-" + slug
            domains.bind(conn, site, [slug])
            spec = {
                "schemaVersion": 1,
                "pageType": "landing",
                "blocks": [{"id": "title", "type": "heading", "text": title}],
            }
            put(conn, site, "active", "current", {
                "siteId": site, "releaseId": "first", "spec": spec,
            })
            extra = {"path": "about", "title": "소개", "spec": {**spec, "siteName": title}}
            put(conn, site, "published-pages", "current", [extra])
            put(conn, site, "page-drafts", "current", [{**extra, "path": "private"}])

    assert public.get("/hosts/missing").status_code == 404
    assert public.get("/hosts/market/private").status_code == 404
    for slug, title in [("market", "우리 상점"), ("studio42", "사진 촬영")]:
        home = public.get("/hosts/" + slug)
        assert home.json()["pages"] == [{"path": "about", "title": "소개"}]
        assert "no-store" in home.headers["cache-control"]
        assert public.get(f"/hosts/{slug}/about").json()["spec"]["siteName"] == title

    with db() as conn:
        put(conn, "site-market", "publication", "reopenUntil", "pending")
    assert public.get("/hosts/market/about").status_code == 503
    assert public.get("/hosts/studio42/about").status_code == 200

