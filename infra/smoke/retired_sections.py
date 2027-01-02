"""Read-only #228 inventory. Only the tests supply a synthetic conversion rule."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path

RETIRED = ("ToolCards", "ServiceTiles", "OverviewBand")
KINDS = (
    "draft", "active", "job", "proposal", "page-originals", "page-drafts",
    "published-pages", "release-history", "release-input",
)


@contextmanager
def readonly(path):
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        yield conn


def records(conn):
    marks = ",".join("?" for _ in KINDS)
    for site, kind, key, raw in conn.execute(
        f"SELECT site,kind,id,data FROM records WHERE kind IN ({marks})", KINDS
    ):
        yield site, kind, key, json.loads(raw)


def page_slots(kind, key, data):
    """Keep the wrapper that distinguishes stored bodies from complete pages."""
    if data is None or kind == "draft" and key != "current":
        return
    if kind == "page-originals":
        for spec in data.values():
            yield {"spec": spec}
    elif kind in ("page-drafts", "published-pages"):
        yield from data
    elif kind == "proposal":
        yield {"spec": data["current"]}
        yield {"spec": data["candidate"]}
    elif kind == "job":
        if data["status"] == "succeeded":
            yield {"spec": data["spec"]}
        if data.get("published") is not None:
            yield {"spec": data["published"]}
    else:
        yield {"spec": data["spec"]}
        if kind in ("release-history", "release-input"):
            yield from data.get("pages", [])


def links(value):
    if isinstance(value, list):
        for item in value:
            yield from links(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "target" and item in RETIRED:
                yield value
            else:
                yield from links(item)


def unsettled(conn):
    # The latest pointer survives successful and failed releases. Read the
    # result directly, never pending_request() which can time out a request.
    if conn.execute(
        "SELECT 1 FROM records WHERE kind IN ('job-input','edge-switch') "
        "AND data IS NOT NULL AND data != 'null' LIMIT 1"
    ).fetchone():
        return True
    for site, raw in conn.execute("SELECT site,data FROM records WHERE kind='release-pending'"):
        request = json.loads(raw)
        if request is not None:
            result = item(conn, site, "release", request)
            if not result or result["requestId"] != request or result["status"] not in ("live", "failed"):
                return True
    return any(json.loads(raw)["status"] not in ("live", "failed")
               for raw, in conn.execute("SELECT data FROM records WHERE kind='release'"))


def item(conn, site, kind, key="current"):
    row = conn.execute("SELECT data FROM records WHERE site=? AND kind=? AND id=?", (site, kind, key)).fetchone()
    return json.loads(row[0]) if row else None


def inventory(conn):
    """Counts describe stored occurrences, not distinct pages or owners."""
    affected, types, targets = Counter(), Counter(), Counter()
    total = running = 0
    for _, kind, key, data in records(conn):
        if kind == "job" and data and data["status"] not in ("failed", "succeeded"):
            running += 1
        for slot in page_slots(kind, key, data):
            page = slot["spec"]
            total += 1
            if page["schemaVersion"] == 1:
                continue
            if page["schemaVersion"] != 2 or not isinstance(page["blocks"], list):
                raise ValueError("Unsupported page")
            removed = [b["type"] for b in page["blocks"] if b["type"] in RETIRED]
            linked = [link["target"] for link in links(page["blocks"])]
            if removed or linked:
                affected[kind] += 1
                types.update(removed)
                targets.update(linked)
    return {
        "pages": total, "affectedPages": sum(affected.values()), "byKind": dict(affected),
        "sections": dict(types), "links": dict(targets), "inFlight": bool(running or unsettled(conn)),
    }


def verify(conn):
    """Reject unmatched snapshots instead of blessing corrupted content with new hashes."""
    from packages.sitespec import release_hash, spec_hash

    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or conn.execute(
        "PRAGMA foreign_key_check"
    ).fetchone():
        raise ValueError("Invalid copy")
    latest = {}
    for site, kind, key, data in records(conn):
        if data is None:
            continue
        if kind in ("release-history", "release-input"):
            if data["specHash"] != release_hash(data["spec"], data.get("pages")):
                raise ValueError("Release hash mismatch")
            if (kind == "release-history" and data.get("pages") or "mainSpecHash" in data) and (
                data.get("mainSpecHash") != spec_hash(data["spec"])
            ):
                raise ValueError("Main page hash mismatch")
            if kind == "release-history":
                generation = data["generation"]
                if type(generation) is not int or generation < 1 or str(generation) != key:
                    raise ValueError("Release generation mismatch")
                latest[site] = max(generation, latest.get(site, 0))
        elif kind == "proposal":
            digest = spec_hash(data["candidate"])
            if data["candidateHash"] != digest or (
                data["proposalId"].startswith("ai-") and data["proposalId"] != "ai-" + digest[:12]
            ):
                raise ValueError("Proposal hash mismatch")
        elif kind == "active":
            number = item(conn, site, "release-generation")
            entry = item(conn, site, "release-history", str(number))
            if (not entry or data["siteId"] != site or data["releaseId"] != entry["releaseId"]
                    or data["spec"] != entry["spec"]
                    or (item(conn, site, "published-pages") or []) != entry.get("pages", [])):
                raise ValueError("Active release needs reconciliation")
    if any(item(conn, site, "release-generation") != generation for site, generation in latest.items()):
        raise ValueError("Latest generation mismatch")


def validation_page(conn, site, kind, data, slot):
    """Expand only for validation. The stored body and its release hash stay compact."""
    from packages import page_links

    body = slot["spec"]
    if not slot.get("inheritsHome"):
        return body
    if kind == "published-pages":
        # verify() checks this pair against the active generation's immutable snapshot.
        data = item(conn, site, "active")
    elif kind not in ("release-history", "release-input"):
        raise ValueError("Unexpected shared frame")
    if not data or data["spec"].get("schemaVersion") != 2 or not slot.get("pageId"):
        raise ValueError("Missing home for shared frame")
    if any(key in body for key in page_links.APPEARANCE) or any(map(page_links.framing, body["blocks"])):
        raise ValueError("Duplicate shared frame")
    return page_links.expand(data["spec"], slot)["spec"]


@contextmanager
def trial_copy(backup, transform):
    """Only return an in-memory candidate. No path for cutover, apply, or export."""
    from packages.sitespec import PAGE, release_hash, spec_hash

    if not backup.execute("PRAGMA query_only").fetchone()[0]:
        raise ValueError("Read-only backup required")
    if inventory(backup)["inFlight"]:
        raise ValueError("Unsettled work")
    verify(backup)
    with closing(sqlite3.connect(":memory:")) as conn:
        backup.backup(conn)
        with conn:
            # Collect changed records before updating the same table. A failed
            # approval or target check must discard the whole candidate.
            changes = []
            for site, kind, key, data in records(conn):
                changed = False
                for slot in page_slots(kind, key, data):
                    page = slot["spec"]
                    if page["schemaVersion"] != 2:
                        continue
                    blocks = page["blocks"]
                    removed = [b for b in blocks if b["type"] in RETIRED]
                    if not removed and not any(links(blocks)):
                        continue
                    targets = {}
                    for block in removed:
                        old = block["type"]
                        replacement = transform(deepcopy(block))
                        if replacement["id"] != block["id"] or old in targets:
                            raise ValueError("Ambiguous replacement")
                        targets[old] = replacement["type"]
                        block.clear()
                        block.update(replacement)
                    if any(sum(b["type"] == target for b in blocks) != 1 for target in targets.values()):
                        raise ValueError("Ambiguous replacement")
                    for link in links(blocks):
                        target = targets.get(link["target"])
                        if not target:
                            raise ValueError("Unresolved section link")
                        link["target"] = target
                    PAGE.validate_python(validation_page(conn, site, kind, data, slot))
                    changed = True
                if not changed:
                    continue
                if kind in ("release-history", "release-input"):
                    data["specHash"] = release_hash(data["spec"], data.get("pages"))
                    if "mainSpecHash" in data:
                        data["mainSpecHash"] = spec_hash(data["spec"])
                elif kind == "proposal":
                    digest = data["candidateHash"] = spec_hash(data["candidate"])
                    if data["proposalId"].startswith("ai-"):
                        data["proposalId"] = "ai-" + digest[:12]
                # Never transfer a successful release-check or alter the
                # original request/approval, idempotency key or generation.
                changes.append((json.dumps(data, ensure_ascii=False), site, kind, key))
            conn.executemany("UPDATE records SET data=? WHERE site=? AND kind=? AND id=?", changes)
            verify(conn)
            if inventory(conn)["affectedPages"]:
                raise ValueError("Retired sections remain")
        conn.execute("PRAGMA query_only = ON")
        yield conn


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="Existing SQLite snapshot for count-only inspection")
    args = parser.parse_args()
    try:
        with readonly(args.backup) as conn:
            report = inventory(conn)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise SystemExit("Section inventory incomplete. Verify the offline backup and page schema.") from None
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
