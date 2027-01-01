import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import support_requests
from fastapi.testclient import TestClient
from main import app

from packages.admin_login import entry
from packages.login import Founder, digest, login_store

FOUNDER = "/v1/support/requests"
ADMIN = "/v1/admin/support/requests"
PASSWORD = "test-only password"
MESSAGE = "private customer message"
REPLY = "private operator reply"


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    monkeypatch.setenv("GRIGO_STORAGE", "sqlite")
    monkeypatch.delenv("GRIGO_SPLIT_DB_TEST", raising=False)
    monkeypatch.delenv("GRIGO_ADMIN_AUTH_MODE", raising=False)
    roles = [("ops", "admin"), ("eyes", "viewer"), ("other-ops", "admin")]
    monkeypatch.setenv("GRIGO_ADMIN_ACCOUNTS", ",".join(entry(*role, PASSWORD) for role in roles))
    anonymous = TestClient(app, raise_server_exceptions=False)
    founders = [TestClient(app, raise_server_exceptions=False) for _ in range(2)]
    with login_store() as conn:
        for index, client in enumerate(founders):
            cookie = f"founder-{index}"
            profile = Founder(userId=cookie, provider="google", name=None, profileImageUrl=None)
            conn.execute(
                "INSERT INTO logins VALUES ('studio', 'session', ?, 'google', ?, ?)",
                (digest("mock:" + cookie), profile.model_dump_json(), 4102444800),
            )
            client.cookies.set("grigo_founder", cookie)
    ops = [TestClient(app, raise_server_exceptions=False) for _ in roles]
    for client, (user, _) in zip(ops, roles):
        assert client.post("/v1/admin/login", json={"id": user, "password": PASSWORD}).status_code == 200
    return anonymous, *founders, *ops


def draft(message=MESSAGE):
    return {"message": message, "requestId": str(uuid4())}


def create(founder, body):
    result = founder.post(FOUNDER, json=body)
    assert result.status_code == 200, result.text
    assert result.headers["Cache-Control"] == "no-store"
    return result.json()


def test_receipt_is_atomic_and_scoped_to_founder(clients, monkeypatch):
    anonymous, founder, other, admin, _, _ = clients
    body = draft()
    assert anonymous.get(FOUNDER).status_code == 401
    assert anonymous.post(FOUNDER, json=body).status_code == 401
    assert admin.get(FOUNDER).status_code == 401
    assert founder.get(ADMIN).status_code == 401

    with ThreadPoolExecutor(2) as pool:
        receipts = list(pool.map(lambda _: create(founder, body), range(2)))
    assert receipts[0] == receipts[1]
    assert founder.get(FOUNDER).json() == receipts[:1]
    assert other.get(FOUNDER).json() == []
    assert founder.post(FOUNDER, json={**body, "message": "Different"}).status_code == 409
    assert create(other, body)["id"] != receipts[0]["id"]
    assert create(founder, draft())["id"] != receipts[0]["id"]

    monkeypatch.setattr(support_requests, "real_login", lambda _: True)
    monkeypatch.setattr(support_requests, "approved", lambda _: False)
    assert founder.get(FOUNDER).status_code == 403
    assert founder.post(FOUNDER, json=body).status_code == 403


def test_operating_support_hides_sensitive_fields_and_checks_roles(clients):
    anonymous, founder, _, admin, viewer, other_admin = clients
    first = create(founder, draft())
    recent = create(founder, draft())
    path = f"{ADMIN}/{recent['id']}"
    assert anonymous.get(ADMIN).status_code == 401
    assert anonymous.get(path).status_code == 401
    assert viewer.get(path).status_code == 403
    assert viewer.post(path, json={"version": 1, "action": "assign"}).status_code == 403
    assert admin.get(f"{ADMIN}/missing").status_code == 404

    def change(version, action, **fields):
        result = admin.post(path, json={"version": version, "action": action, **fields})
        assert result.status_code == 200, result.text
        return result.json()

    assert change(1, "assign")["assignee"] == "ops"
    assert change(2, "reply", reply=REPLY)["replies"] == [REPLY]
    assert change(3, "status", status="in_progress")["status"] == "in_progress"
    assert change(4, "unassign")["assignee"] is None
    detail = change(5, "status", status="resolved")
    assert admin.get(path).json() == detail
    assert detail["message"] == MESSAGE
    assert detail["version"] == 6
    assert [item["action"] for item in detail["history"]] == [
        "created", "assigned", "replied", "status", "unassigned", "status",
    ]
    assert [item["actor"] for item in detail["history"]] == [None] + ["ops"] * 5
    assert all(set(item) == {"action", "at", "actor", "status"} for item in detail["history"])
    assert MESSAGE not in json.dumps(detail["history"]) and REPLY not in json.dumps(detail["history"])
    summaries = viewer.get(ADMIN).json()
    assert [item["id"] for item in summaries] == [recent["id"], first["id"]]
    assert all(set(item) == {"id", "status", "assigned", "version", "createdAt", "updatedAt"} for item in summaries)
    assert summaries[0]["assigned"] is False
    assert founder.get(FOUNDER).json()[0] == {**recent, "replies": [REPLY], "status": "resolved"}


def test_another_admin_can_take_over_or_release_an_assignment(clients):
    _, founder, _, admin, viewer, other_admin = clients
    path = f"{ADMIN}/{create(founder, draft())['id']}"

    def change(client, version, action):
        return client.post(path, json={"version": version, "action": action})

    assert change(admin, 1, "unassign").status_code == 409
    assert change(admin, 1, "assign").json()["assignee"] == "ops"
    assert change(admin, 2, "assign").status_code == 409
    assert change(viewer, 2, "assign").status_code == 403
    assert change(other_admin, 1, "assign").status_code == 409
    taken = change(other_admin, 2, "assign").json()
    assert taken["assignee"] == "other-ops" and taken["assigned"] is True
    released = change(admin, 3, "unassign").json()
    assert released["assignee"] is None and released["assigned"] is False
    assert [(item["action"], item["actor"]) for item in released["history"]] == [
        ("created", None), ("assigned", "ops"), ("assigned", "other-ops"), ("unassigned", "ops"),
    ]


def test_daily_limit_counts_new_requests_per_founder(clients, monkeypatch):
    _, founder, other, admin, _, _ = clients
    monkeypatch.setattr(support_requests, "DAILY_LIMIT", 2)
    body = draft()
    first = create(founder, body)
    assert create(founder, body) == first
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda _: founder.post(FOUNDER, json=draft()), range(3)))
    assert sorted(result.status_code for result in results) == [200, 429, 429]
    assert create(founder, body) == first
    assert len(founder.get(FOUNDER).json()) == len(admin.get(ADMIN).json()) == 2
    create(other, draft())

    class Tomorrow(support_requests.datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + support_requests.timedelta(days=1)

    monkeypatch.setattr(support_requests, "datetime", Tomorrow)
    create(founder, draft())


def test_bad_payloads_are_private_and_do_not_mutate(clients):
    _, founder, _, admin, _, _ = clients
    assert founder.post(FOUNDER, json={**draft(), "requestId": "bad"}).status_code == 422
    assert founder.post(FOUNDER, json=draft("   ")).status_code == 422
    rejected = founder.post(FOUNDER, json={**draft(), "extra": MESSAGE})
    assert rejected.status_code == 422 and MESSAGE not in rejected.text
    ticket = create(founder, draft())
    path = f"{ADMIN}/{ticket['id']}"
    for payload in (
        {"version": "1", "action": "reply", "reply": REPLY},
        {"version": 1, "action": "reply", "reply": "   "},
        {"version": 1, "action": "assign", "reply": REPLY},
        {"version": 1, "action": "status"},
    ):
        result = admin.post(path, json=payload)
        assert result.status_code == 422 and REPLY not in result.text
    assert admin.get(path).json()["version"] == 1


def test_parallel_changes_conflict_and_failed_write_can_retry(clients, monkeypatch):
    _, founder, _, admin, _, _ = clients
    id = create(founder, draft())["id"]
    path = f"{ADMIN}/{id}"
    payload = {"version": 1, "action": "reply", "reply": REPLY}

    original_put = support_requests.put

    def failed_put(*args):
        original_put(*args)
        raise RuntimeError("simulated failure before commit")

    with monkeypatch.context() as patch:
        patch.setattr(support_requests, "put", failed_put)
        assert admin.post(path, json=payload).status_code == 500
    assert admin.get(path).json()["version"] == 1

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: admin.post(path, json=payload), range(2)))
    assert sorted(result.status_code for result in results) == [200, 409]
    assert admin.post(path, json=payload).status_code == 409
    assert admin.post(path, json={"version": 1, "action": "status", "status": "resolved"}).status_code == 409
    result = admin.get(path).json()
    assert result["version"] == 2
    assert result["replies"] == [REPLY]
    assert [item["action"] for item in result["history"]] == ["created", "replied"]
