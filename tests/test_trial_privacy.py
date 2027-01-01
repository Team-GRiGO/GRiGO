"""A trial with no real subjects, policy, database or storage clients."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest

from infra.smoke.trial_privacy import Actor, Copy, Key, evidence, review, sample

SELF = Actor("self", 7, 1)
OWNER = Actor("owner", 8, 1)
OPERATOR = Actor("operator", 9, 1)


def test_restore_replays_the_current_register_without_altering_the_backup():
    archive, old, current, now = sample()
    original = tuple(replace(row) for row in archive)
    assert review(archive, old, current_revision=1, now=now, actor=OWNER)["visible"] == 2
    for trial in (archive, archive, archive[::-1]):
        result = review(trial, current, current_revision=2, now=now, actor=OWNER)
        assert result["state"] == "TRIAL_ONLY"
        assert result["visible"] == 1
        assert result["withheld"] == {"withdrawn": 3, "expired": 3, "erased": 3, "derived": 4, "session": 4}
    assert archive == original
    assert review(archive, current, current_revision=2, now=now, actor=replace(OWNER, site=2))["visible"] == 2


def test_missing_policy_or_stale_proof_holds_every_copy_even_with_a_known_owner():
    archive, old, current, now = sample()
    key = Key(1, "booking", 1)
    for decisions in (
        None, old, replace(current, approved=False), replace(current, consent={}),
        replace(current, rules={**current.rules, key: replace(current.rules[key], deadline=None)}),
        replace(current, rules={**current.rules, key: replace(current.rules[key], purpose="")}),
        replace(current, rules={**current.rules, key: replace(current.rules[key], consent_version=None)}),
        replace(current, rules={k: v for k, v in current.rules.items() if k != key}),
    ):
        result = review(archive, decisions, current_revision=2, now=now, actor=OWNER)
        assert result == {"state": "HOLD", "copies": len(archive), "visible": 0}
    unknown = Copy(key, 1, "unreviewed")
    assert review((*archive, unknown), current, current_revision=2, now=now)["state"] == "HOLD"


def test_expiry_includes_the_exact_instant_and_never_uses_the_server_timezone():
    archive, _, current, now = sample()
    visits = [row for row in archive if row.key == Key(1, "visit", 1)]
    for step, visible in [(-1, 1), (0, 0), (1, 0)]:
        instant = now + timedelta(microseconds=step)
        assert review(visits, current, current_revision=2, now=instant, actor=SELF)["visible"] == visible
    assert review(visits, current, current_revision=2, now=now.replace(tzinfo=None))["state"] == "HOLD"


@pytest.mark.parametrize("category,actors", [
    ("booking", (SELF, OWNER)), ("support", (SELF, OPERATOR)),
    ("submission", (OWNER,)), ("attachment", (SELF,)),
])
def test_anonymous_forms_never_inherit_an_account_and_roles_are_scoped(category, actors):
    archive, baseline, _, now = sample()
    rows = [row for row in archive if row.key == Key(1, category, 1)]
    for actor in (SELF, OWNER, OPERATOR, Actor("viewer", 9, 1), replace(SELF, number=1),
                  replace(OWNER, site=2), replace(OPERATOR, site=2), None):
        count = review(rows, baseline, current_revision=1, now=now, actor=actor)["visible"]
        assert count == int(actor in actors)


def test_new_consent_or_replacement_does_not_reactivate_an_older_copy():
    archive, old, _, now = sample()
    form = Key(1, "submission", 1)
    attachment = Key(1, "attachment", 1)
    later = replace(
        old, revision=3,
        consent={**old.consent, (form, old.rules[form].purpose): 2},
        rules={**old.rules, attachment: replace(old.rules[attachment], version=2)},
    )
    result = review(archive, later, current_revision=3, now=now, actor=OWNER)
    assert result["withheld"] == {"session": 4, "withdrawn": 3, "superseded": 3, "derived": 4}
    assert result["visible"] == 1


@pytest.mark.parametrize("source", [Key(1, "generation", 1), Key(2, "attachment", 1), Key(1, "missing", 1)])
def test_cycles_unlinked_and_cross_site_dependencies_are_quarantined(source):
    archive, old, _, now = sample()
    key = Key(1, "generation", 1)
    rule = replace(old.rules[key], sources=((source, 1),))
    broken = replace(old, rules={**old.rules, key: rule})
    assert review(archive, broken, current_revision=1, now=now, actor=SELF)["state"] == "HOLD"


def test_evidence_omits_subjects_ids_contact_data_and_permission_records():
    output = evidence()
    assert output["after_closure"]["visible"] == 0
    for result in output.values():
        assert set(result) <= {"state", "copies", "withheld", "visible"}
        assert all(type(n) is int for n in result.get("withheld", {}).values())
    assert "trial-" not in json.dumps(output)
