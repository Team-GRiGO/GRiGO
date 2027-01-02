"""#207. Visitors order catalog items. The server prices them and holds the stock until cancelled or expired."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from main import app
from runtime import app as public_app

from packages import catalog, modules, orders
from packages.local import db, put
from packages.login import digest, login_store
from packages.sitespec import A

control, public = TestClient(app), TestClient(public_app)
SITE = "founder-a"
GOOD = {"name": "홍길동", "phone": "010-0000-0000"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIGO_DATA", str(tmp_path))
    for name in ("GRIGO_SPLIT_DB_TEST", "GRIGO_ORDERS", "GRIGO_CUSTOMERS", "GRIGO_FORWARDED_HOPS"):
        monkeypatch.delenv(name, raising=False)
    modules.RECENT.clear()
    with db() as c:
        for site in (SITE, "founder-b"):
            put(c, site, "active", "current", {"siteId": site, "releaseId": "r1", "spec": A["spec"]})
            put(c, site, "customers", "open", True)
            put(c, site, "orders", "open", True)


def manage(path, body=None, site="a", owner=None):
    headers = {"Authorization": f"Bearer dev-{owner or site}"}
    url = f"/v1/sites/founder-{site}/{path}"
    return control.get(url, headers=headers) if body is None else control.post(url, headers=headers, json=body)


def sell(name="도자기 컵", price=22000, left=1, site=SITE):
    with orders.order_store() as c:
        item = catalog.save(c, site, catalog.ItemInput(name=name, price=price))
        orders.set_stock(c, site, item["itemId"], orders.StockInput(left=left, was=None))
    return item


def change(item, **values):
    with db() as c:
        catalog.save(c, SITE, catalog.ItemInput(**{"name": item["name"], "price": item["price"]} | values), item["itemId"])


def signed(member, site=SITE):
    """The cookie of a member, as login would leave it."""
    with login_store("runtime") as c:
        c.execute("INSERT OR REPLACE INTO logins VALUES (?,'session',?,'google',?,?)",
                  (site, digest("mock:" + member), member, int(time.time()) + 600))
    return {"Cookie": f"grigo_student_{site}={member}"}


def line(item, quantity=1, **more):
    return {"itemId": item["itemId"], "quantity": quantity, "price": item["price"]} | more


def order(*lines, member="m1", key="k1", site=SITE, **more):
    headers = {"Idempotency-Key": key} | (signed(member, site) if member else {})
    return public.post(f"/sites/{site}/orders", headers=headers,
                       json={"items": list(lines), "answers": GOOD, "consent": True} | more)


def cancel(placed, member="m1", site=SITE):
    return public.post(f"/sites/{site}/orders/{placed['orderId']}/cancel", headers=signed(member, site))


def own(member="m1", site=SITE):
    return public.get(f"/sites/{site}/orders", headers=signed(member, site)).json()["items"]


def left(item):
    found = public.get(f"/sites/{SITE}/ordering").json()["items"]
    return next((i["left"] for i in found if i["itemId"] == item["itemId"]), None)


def later(monkeypatch, minutes):
    monkeypatch.setattr(orders, "now", lambda: orders.stamp(datetime.now(UTC) + timedelta(minutes=minutes)))


def test_server_prices_the_order_and_keeps_what_was_sold():
    # Two different kinds of business share one structure.
    cup, haircut = sell(left=5), sell("Haircut", 25000, left=3)
    reply = order(line(cup, 2), line(haircut))
    assert reply.status_code == 201, reply.text
    placed = reply.json()
    assert (placed["total"], placed["status"], placed["name"]) == (69000, "waiting", "홍길동")
    assert [(i["name"], i["price"], i["quantity"]) for i in placed["items"]] == [
        ("도자기 컵", 22000, 2), ("Haircut", 25000, 1)]
    assert (left(cup), left(haircut)) == (3, 2)
    change(cup, name="새 컵", price=1)
    with db() as c:
        catalog.remove(c, SITE, haircut["itemId"])
    assert own() == [placed]


def test_last_one_goes_to_one_of_many_at_once():
    item = sell(left=1)
    for n in range(8):
        signed(f"m{n}")
    with ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(pool.map(lambda n: order(line(item), member=f"m{n}"), range(8)))
    assert sorted(r.status_code for r in replies) == [201] + [409] * 7
    assert {r.json()["detail"] for r in replies if r.status_code == 409} == {"OUT_OF_STOCK"}
    assert left(item) == 0


def test_sending_it_again_orders_once(monkeypatch):
    item = sell(left=5)
    first = order(line(item, 2)).json()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(r.json() == first for r in pool.map(lambda _: order(line(item, 2)), range(4)))
    assert left(item) == 3 and len(own()) == 1
    assert order(line(item, 1)).json()["detail"] == "key reused"
    # The same key of someone else is another order.
    assert order(line(item, 2), member="m2").json()["orderId"] != first["orderId"]
    manage("ordering", {"open": False})
    assert order(line(item, 2)).json() == first
    later(monkeypatch, 31)
    assert order(line(item, 2)).json() == first | {"status": "expired"}


def test_one_short_item_holds_nothing():
    plenty, few = sell(left=5), sell("Haircut", left=1)
    assert order(line(plenty), line(few, 2)).json()["detail"] == "OUT_OF_STOCK"
    assert (left(plenty), left(few), own()) == (5, 1, [])


def test_cancelling_gives_stock_back_once():
    item = sell(left=2)
    placed = order(line(item, 2)).json()
    assert left(item) == 0
    assert cancel(placed, member="m2").status_code == 404
    assert cancel(placed, site="founder-b").status_code == 404
    manage("ordering", {"open": False})
    done = cancel(placed).json()
    assert done["status"] == "cancelled" and done["cancelledAt"]
    assert cancel(placed).json() == done and own() == [done]
    manage("ordering", {"open": True})
    assert left(item) == 2


def test_expired_order_gives_stock_back_once(monkeypatch):
    item = sell(left=1)
    placed = order(line(item)).json()
    later(monkeypatch, 29)
    assert left(item) == 0
    later(monkeypatch, 31)
    assert left(item) == 1
    assert own()[0]["status"] == cancel(placed).json()["status"] == "expired"
    assert order(line(item), member="m2").status_code == 201
    assert cancel(placed).json()["cancelledAt"] is None
    assert manage("ordering/stock").json() == [{"itemId": item["itemId"], "left": 1}]  # m2's has expired too


def test_what_cannot_be_ordered():
    item, other = sell(left=5), sell(site="founder-b")
    hidden = sell("숨긴 상품")
    change(hidden, visible=False)
    with db() as c:
        unsold = catalog.save(c, SITE, catalog.ItemInput(name="전시품", price=1))
    for wrong in (other, hidden, unsold):
        assert order(line(wrong)).json()["detail"] == "ITEM_UNAVAILABLE"
        assert left(wrong) is None
    assert order(line(item, price=1)).json()["detail"] == "PRICE_CHANGED"
    for body in ([], [line(item), line(item)], [line(item, 0)], [line(item, 100)], [line(item, 1.5)]):
        assert order(*body).status_code == 422
    assert set(order(line(item), answers={"name": "", "phone": "x"}).json()["detail"]["fields"]) == {"name", "phone"}
    assert order(line(item), consent=False).status_code == 422
    assert order(line(item), member=None).status_code == 401
    assert left(item) == 5


def test_founder_sets_what_is_left():
    item = sell(left=5)
    path = "ordering/stock/" + item["itemId"]
    order(line(item, 2))
    assert manage("ordering/stock").json() == [{"itemId": item["itemId"], "left": 3}]
    # The founder still saw 5.
    assert manage(path, {"left": 10, "was": 5}).json()["detail"] == "STOCK_CHANGED"
    # An order that happens to leave the wanted number is still a change: cancelling it would raise it again.
    assert manage(path, {"left": 3, "was": 5}).json()["detail"] == "STOCK_CHANGED"
    assert manage(path, {"left": 10, "was": 3}).json() == {"itemId": item["itemId"], "left": 10}
    assert manage(path, {"left": 10, "was": "10"}).status_code == 422
    cancel(own()[0])
    assert left(item) == 12
    assert manage(path, {"left": -1, "was": 12}).status_code == 422
    assert manage(path, {"left": 0, "was": 12}).status_code == 200
    assert order(line(item), key="k2").json()["detail"] == "OUT_OF_STOCK"
    # 0 is not a stop: what a waiting order held goes back on sale. Hiding the item stops it.
    assert manage(path, {"left": 2, "was": 0}).status_code == 200
    held = order(line(item, 2), key="k3").json()
    assert manage(path, {"left": 0, "was": 0}).status_code == 200
    cancel(held)
    assert left(item) == 2
    change(item, visible=False)
    assert order(line(item), key="k4").json()["detail"] == "ITEM_UNAVAILABLE"
    assert manage("ordering/stock", owner="b").status_code == 403
    assert manage(path, {"left": 1, "was": None}, site="b").status_code == 404


def test_switch_needs_login_and_the_operator(monkeypatch):
    item = sell()
    assert manage("customers", {"open": False}).json()["detail"] == "ORDERS_NEED_LOGIN"
    assert manage("ordering", {"open": False}).json() == {"open": False}
    assert public.get(f"/sites/{SITE}/ordering").json() == {"open": False, "items": []}
    assert order(line(item)).status_code == 403
    with db() as c:
        put(c, SITE, "orders", "open", True)
    placed = order(line(item)).json()
    manage("ordering", {"open": False})
    assert manage("customers", {"open": False}).json()["detail"] == "ORDERS_NEED_LOGIN"
    cancel(placed)
    assert manage("customers", {"open": False}).status_code == 200
    assert manage("ordering", {"open": True}).json()["detail"] == "LOGIN_CLOSED"
    monkeypatch.setattr(modules, "real_login", lambda *_: True)
    assert manage("ordering", {"open": True}).status_code == 503


def test_reading_before_the_first_order_creates_no_tables():
    assert public.get(f"/sites/{SITE}/ordering").json() == {"open": True, "items": []}
    with db(read_only=True) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='orders'").fetchone()


def test_orders_page_by_50():
    item = sell(left=100)
    with orders.order_store("runtime") as c:
        for n in range(51):
            modules.RECENT.clear()
            orders.place(c, SITE, "m1", str(n), orders.OrderInput(items=[line(item)], answers=GOOD, consent=True))
    url = f"/sites/{SITE}/orders"
    first = public.get(url, headers=signed("m1")).json()
    rest = public.get(url, params={"before": first["next"]}, headers=signed("m1")).json()
    assert (len(first["items"]), len(rest["items"]), rest["next"]) == (50, 1, None)
    assert all(len(o["items"]) == 1 for o in first["items"])
    assert public.get(url, params={"before": first["next"]}, headers=signed("m2")).status_code == 404


def test_members_and_sites_see_only_their_own():
    placed = order(line(sell())).json()
    assert own() == [placed]
    assert own("m2") == [] and own(site="founder-b") == []
    assert public.get("/sites/founder-b/orders", headers=signed("m1")).status_code == 401


def test_a_member_is_limited_but_can_retry():
    item = sell(left=9)
    first = order(line(item), key="0").json()
    assert order(line(item, 99), key="short").status_code == 409  # refused orders do not count
    assert [order(line(item), key=str(n)).status_code for n in range(1, 6)] == [201] * 4 + [429]
    assert order(line(item), key="0").json() == first
    assert left(item) == 4


def test_closed_page_takes_no_orders_but_cancels():
    item = sell(left=2)
    placed = order(line(item)).json()
    with db() as c:
        put(c, SITE, "publication", "reopenUntil", 4102444800)
    assert public.get(f"/sites/{SITE}/ordering").status_code == 404
    assert order(line(item), key="k2").status_code == 404
    assert order(line(item)).json() == placed
    assert cancel(placed).json()["status"] == "cancelled"


def test_a_failure_while_saving_keeps_nothing_and_can_be_retried():
    cup, haircut = sell(left=2), sell("Haircut", 25000, left=2)
    with orders.order_store() as c:
        c.execute("CREATE TRIGGER broken BEFORE INSERT ON order_items WHEN NEW.position=1 "
                  "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END")
    with pytest.raises(sqlite3.IntegrityError, match="disk trouble"):
        order(line(cup), line(haircut))
    assert (own(), left(cup), left(haircut)) == ([], 2, 2)
    with orders.order_store() as c:
        c.execute("DROP TRIGGER broken")
    assert order(line(cup), line(haircut)).status_code == 201
    assert (len(own()), left(cup), left(haircut)) == (1, 1, 1)


def test_founder_sees_what_was_ordered_and_only_their_own_site():
    cup, haircut = sell(left=5), sell("Haircut", 25000, left=3)
    placed = order(line(cup, 2), line(haircut)).json()
    other = order(line(haircut), member="m2").json()
    change(cup, name="새 컵", price=1)
    found = manage("orders").json()
    assert found == {"items": [other | {"canCancel": True}, placed | {"canCancel": True}], "next": None}
    path = "orders/" + placed["orderId"]
    assert manage(path).json() == placed | {"canCancel": True}
    manage("ordering", {"open": False})
    assert manage("orders").json() == found
    assert manage("orders", site="b").json()["items"] == []
    for url, body in (("orders", None), (path, None), (path + "/cancel", {})):
        assert manage(url, body, owner="b").status_code == 403
        assert url == "orders" or manage(url, body, site="b").status_code == 404
    assert public.get(f"/v1/sites/{SITE}/orders").status_code == 404
    assert control.get(f"/v1/sites/{SITE}/orders").status_code == 401
    assert left(cup) is None and own() == [placed]


def test_founder_cancels_once_and_the_first_cancel_stays(monkeypatch):
    item = sell(left=3)
    mine, theirs, old = (order(line(item), member=m).json() for m in ("m1", "m2", "m3"))
    path = "orders/{}/cancel".format
    cancel(theirs, member="m2")
    assert manage(path(theirs["orderId"]), {}).json()["cancelledBy"] == "member"
    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = [r.json() for r in pool.map(
            lambda n: manage(path(mine["orderId"]), {}) if n % 2 else cancel(mine), range(6))]
    assert len({(r["status"], r["cancelledBy"], r["cancelledAt"]) for r in replies}) == 1
    assert replies[0]["status"] == "cancelled" and left(item) == 2
    late = order(line(item), member="m4").json()
    done = manage(path(late["orderId"]), {}).json()
    assert (done["cancelledBy"], done["canCancel"]) == ("founder", False)
    assert own("m4") == [{k: v for k, v in done.items() if k != "canCancel"}] and left(item) == 2
    # An expired order stays expired.
    later(monkeypatch, 31)
    ended = manage(path(old["orderId"]), {}).json()
    assert (ended["status"], ended["cancelledAt"], ended["cancelledBy"], ended["canCancel"]) == (
        "expired", None, None, False)
    assert manage("orders?status=waiting").json()["items"] == [] and left(item) == 3


def test_founder_filters_and_pages_even_when_an_order_ends_in_between(monkeypatch):
    monkeypatch.setattr(orders, "PAGE_SIZE", 2)
    item = sell(left=9)
    made = [order(line(item), member=f"m{n}").json()["orderId"] for n in range(5)]
    read = lambda query="": manage("orders" + query).json()
    first = read("?status=waiting")
    assert [o["orderId"] for o in first["items"]] == made[:2:-1] and first["next"] == made[3]
    # The last order of the page is cancelled before the founder asks for more.
    manage(f"orders/{made[3]}/cancel", {})
    second = read(f"?status=waiting&before={first['next']}")
    assert [o["orderId"] for o in second["items"]] == [made[2], made[1]]
    assert [o["orderId"] for o in read("?status=cancelled")["items"]] == [made[3]]
    assert read("?status=expired") == {"items": [], "next": None}
    later(monkeypatch, 31)
    assert [o["orderId"] for o in read("?status=expired")["items"]] == [made[4], made[2]]
    assert manage("orders?status=paid").status_code == 422
    assert manage("orders?before=nobody").status_code == 404


def test_orders_saved_before_founder_cancels_still_work():
    item = sell(left=2)
    placed = order(line(item)).json()
    with db() as c:  # what #361 left behind
        c.execute("DROP TABLE order_founder_cancels")
    assert own() == [placed]
    assert manage(f"orders/{placed['orderId']}/cancel", {}).json()["cancelledBy"] == "founder"
