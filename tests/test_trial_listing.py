"""The proposed listing is a synthetic fixture, never a customer-facing endpoint."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from main import app as control
from runtime import app as runtime

from infra.smoke.trial_listing import TrialApproval, TrialSite, preview_listing

NOW = datetime(2027, 1, 1, tzinfo=UTC)
APPROVAL = TrialApproval("owner-1", "v1", "atelier", "작업실", True, NOW, NOW + timedelta(days=1))
SITE = TrialSite("owner-1", True, "live", "v1")
PAGE = {
    "siteId": "one", "releaseId": "v1", "spec": {"siteName": "작업실", "blocks": ["private fixture"]},
    "draft": {"siteName": "미리보기"}, "ownerId": "owner-1", "email": "owner@example.test",
    "url": "https://other.example.test/?token=private", "dailyVisitors": [7], "collect": False,
}


def preview(approval=APPROVAL, site=SITE, page=PAGE, owners=("owner-1",), now=NOW):
    return preview_listing(
        {"one": approval}, sites={"one": site}, active_owners=owners,
        published_by_slug={"atelier": page}, now=now,
    )


def test_projection_is_an_explicit_allowlist_even_when_a_second_site_is_live():
    rows = preview_listing(
        {"one": APPROVAL},
        sites={"one": SITE, "two": TrialSite("owner-2", True, "live", "v2")},
        active_owners={"owner-1", "owner-2"},
        published_by_slug={"atelier": PAGE, "other": PAGE | {"siteId": "two", "releaseId": "v2"}},
        now=NOW,
    )
    assert rows == [{"title": "작업실", "url": "https://atelier.example.test/"}]
    # Analytics consent is independent from inclusion in a public directory.
    assert preview(page=PAGE | {"collect": True}) == rows
    assert preview(approval=replace(APPROVAL, opted_in=False), page=PAGE | {"collect": True}) == []
    print(f"trial_only=true entries={len(rows)} fields={','.join(rows[0])} preview={rows[0]['url']}")


@pytest.mark.parametrize("change", [
    {"approval": replace(APPROVAL, opted_in=False)},
    {"now": NOW - timedelta(seconds=1)},
    {"now": APPROVAL.valid_until},
    {"owners": ()},  # withdrawn account, even if the page still exists
    {"site": replace(SITE, exists=False)},
    {"site": replace(SITE, owner="owner-2"), "owners": ("owner-1", "owner-2")},
    {"site": replace(SITE, publication="unpublished")},
    {"site": replace(SITE, publication="never")},
    {"site": replace(SITE, current_release="v2")},
    {"page": PAGE | {"releaseId": "v2"}},
    {"page": PAGE | {"siteId": "different"}},
    {"page": {"siteId": "one", "releaseId": "v1", "draft": PAGE["spec"]}},
    {"page": PAGE | {"spec": {"siteName": "owner@example.test"}}},
    {"page": {}},
])
def test_stale_private_or_unauthorized_site_is_omitted(change):
    assert preview(**change) == []


def test_visitor_session_cannot_open_owner_list_or_a_public_index(monkeypatch):
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.setenv("GRIGO_SPLIT_DB_TEST", "0")
    public = TestClient(runtime, follow_redirects=False)
    start = public.get("/auth/google/start?site=founder-b")
    assert start.status_code == 307
    assert public.get(start.headers["location"]).status_code == 307
    assert public.get("/auth/me?site=founder-b").json()["siteId"] == "founder-b"
    assert public.get("/sites/founder-b").status_code == 200
    for path in ("/sites", "/hosts", "/v1/sites"):
        assert public.get(path).status_code == 404
    visitor = TestClient(control)
    visitor.cookies.update(public.cookies)
    assert visitor.get("/v1/sites").status_code == 401
    assert visitor.get("/v1/sites?public=true").status_code == 401
