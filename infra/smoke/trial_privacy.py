"""#195 tabletop exercise. Synthetic metadata only, no storage or service clients."""

import json
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Key:
    site: int
    category: str
    number: int


@dataclass(frozen=True)
class Actor:
    role: str
    number: int
    site: int


@dataclass(frozen=True)
class Copy:
    key: Key
    version: int
    location: str


@dataclass(frozen=True)
class Rule:
    version: int
    purpose: str
    deadline: datetime | None
    subject: int | None  # Anonymous form answers have no verified account link.
    readers: frozenset[Actor]
    consent_version: int | None
    sources: tuple[tuple[Key, int], ...] = ()


@dataclass(frozen=True)
class Decisions:
    """Hypothetical current decisions supplied independently of an old backup."""

    approved: bool
    revision: int
    rules: dict[Key, Rule]
    erased: frozenset[Key]
    closed_accounts: frozenset[tuple[int, int]]
    # A missing decision is unresolved. None records an explicit withdrawal.
    consent: dict[tuple[Key, str], int | None]


# A separate fixture for every storage surface under review. This list and the
# simulated readers below are examples, not production authorization rules.
LOCATIONS = {
    "account": ("primary", "session"),
    "member": ("primary", "session"),
    "submission": ("primary", "notice", "retry"),
    "booking": ("primary", "notice", "retry"),
    "attachment": ("primary", "object", "job-input"),
    "generation": ("primary", "draft", "release", "cache"),
    "support": ("primary", "reply", "history"),
    "visit": ("primary", "hour", "report"),
}
TRIAL_CONSENTS = {"submission", "booking", "visit"}


def can_read(actor, key, rule, decisions):
    """The role alone never grants access to a restored record."""
    if actor is None or actor.site != key.site or actor not in rule.readers:
        return False
    if (actor.site, actor.number) in decisions.closed_accounts:
        return False
    if actor.role == "self":
        return actor.number == rule.subject
    if actor.role == "operator":
        return key.category == "support"
    return actor.role == "owner"


def review(copies, decisions, *, current_revision, now, actor=None):
    """Return aggregate evidence only. Never return or modify a restored row."""
    held = {"state": "HOLD", "copies": len(copies), "visible": 0}
    if (not decisions or decisions.approved is not True or current_revision <= 0
            or current_revision != decisions.revision or now.utcoffset() is None):
        return held

    def reason(key, trail):
        if key in decisions.erased:
            return "erased"
        rule = decisions.rules.get(key)
        if (not rule or key.category not in LOCATIONS or key in trail or not rule.purpose.strip()
                or rule.deadline is None or rule.deadline.utcoffset() is None):
            return "unknown"
        if (key.site, rule.subject) in decisions.closed_accounts:
            return "closed"
        if now >= rule.deadline:
            return "expired"
        if key.category in TRIAL_CONSENTS and rule.consent_version is None:
            return "unknown"
        if rule.consent_version is not None:
            consent = (key, rule.purpose)
            if consent not in decisions.consent:
                return "unknown"
            if decisions.consent[consent] != rule.consent_version:
                return "withdrawn"
        for source, version in rule.sources:
            if source.site != key.site:
                return "unknown"
            cause = reason(source, trail | {key})
            if cause:
                return "unknown" if cause == "unknown" else "derived"
            if decisions.rules[source].version != version:
                return "derived"
        return None

    visible, withheld = 0, Counter()
    for copy in copies:
        if copy.location not in LOCATIONS.get(copy.key.category, ()):
            return held
        cause = reason(copy.key, set())
        if cause == "unknown":
            return held
        if cause:
            withheld[cause] += 1
            continue
        rule = decisions.rules[copy.key]
        if copy.location == "session":
            withheld["session"] += 1  # Rehearse without reviving any login.
        elif copy.version != rule.version:
            withheld["superseded"] += 1
        elif copy.location == "primary" and can_read(actor, copy.key, rule, decisions):
            visible += 1
    return {"state": "TRIAL_ONLY", "copies": len(copies), "withheld": dict(withheld), "visible": visible}


def sample():
    """Two sites deliberately reuse all local IDs. Dates only exercise boundaries."""
    now = datetime(2030, 1, 1, tzinfo=UTC)
    after = now + timedelta(microseconds=1)
    copies, rules, consent = [], {}, {}
    for site in (1, 2):
        for category, locations in LOCATIONS.items():
            key = Key(site, category, 1)
            copies.extend(Copy(key, 1, location) for location in locations)
            subject = None if category == "submission" else 7
            readers = {Actor("self", 7, site)} if subject else set()
            if category in ("submission", "booking"):
                readers.add(Actor("owner", 8, site))
            if category == "support":
                readers.add(Actor("operator", 9, site))
            purpose = "trial-" + category
            if category in TRIAL_CONSENTS:
                consent[key, purpose] = 1
            rules[key] = Rule(
                1, purpose, after, subject, frozenset(readers), consent.get((key, purpose)),
                ((Key(site, "attachment", 1), 1),) if category == "generation" else (),
            )
    baseline = Decisions(True, 1, rules, frozenset(), frozenset(), consent)
    # These changes occur after the backup and must survive repeated restores.
    submission = Key(1, "submission", 1)
    visit = Key(1, "visit", 1)
    current = replace(
        baseline, revision=2,
        rules={**rules, visit: replace(rules[visit], deadline=now)},
        erased=frozenset({Key(1, "attachment", 1)}),
        consent={**consent, (submission, rules[submission].purpose): None},
    )
    return tuple(copies), baseline, current, now


def evidence():
    copies, baseline, current, now = sample()
    owner = Actor("owner", 8, 1)
    results = {
        "policy_pending": review(copies, None, current_revision=2, now=now, actor=owner),
        "stale_register": review(copies, baseline, current_revision=2, now=now, actor=owner),
        "before": review(copies, baseline, current_revision=1, now=now, actor=owner),
        "restored": review(copies, current, current_revision=2, now=now, actor=owner),
        "other_site": review(copies, current, current_revision=2, now=now, actor=Actor("owner", 8, 2)),
    }
    closed = replace(current, revision=3, closed_accounts=frozenset({(1, 7)}))
    results["after_closure"] = review(copies, closed, current_revision=3, now=now, actor=Actor("self", 7, 1))
    return results


if __name__ == "__main__":
    print(json.dumps(evidence(), indent=2))
