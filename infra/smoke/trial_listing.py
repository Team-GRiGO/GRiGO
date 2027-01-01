"""Synthetic-only #105 policy exercise. No database, route, or publishing side effects."""

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class TrialApproval:
    owner: str
    release: str
    slug: str
    title: str  # Separately reviewed fixture text, never derived from a private workspace.
    opted_in: bool
    valid_from: datetime
    valid_until: datetime


@dataclass(frozen=True)
class TrialSite:
    owner: str
    exists: bool
    publication: str
    current_release: str


def preview_listing(
    approvals: Mapping[str, TrialApproval],
    *,
    sites: Mapping[str, TrialSite],
    active_owners: Collection[str],
    published_by_slug: Mapping[str, dict],
    now: datetime,
) -> list[dict[str, str]]:
    """Project an approved test set only. An active page alone is never consent."""
    result = []
    for site_id, approval in approvals.items():
        site = sites.get(site_id)
        if (
            approval.opted_in is not True
            or not approval.valid_from <= now < approval.valid_until
            or not site_id or not site or site.exists is not True
            or not approval.owner or approval.owner not in active_owners
            or site.owner != approval.owner or site.publication != "live"
            or not approval.release or site.current_release != approval.release
        ):
            continue
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", approval.slug):
            continue
        page = published_by_slug.get(approval.slug) or {}
        if page.get("siteId") != site_id or page.get("releaseId") != approval.release:
            continue
        spec = page.get("spec")
        if not isinstance(spec, dict) or not approval.title.strip() or spec.get("siteName") != approval.title:
            continue
        # Never copy unknown fields, raw URLs, site IDs, drafts, or visitor data.
        result.append({"title": approval.title, "url": f"https://{approval.slug}.example.test/"})
    return result
