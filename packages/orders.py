"""The orders module: signed-in visitors order catalog items, and the server holds the stock for a while.

Nothing takes payment yet (#187), so every order ends cancelled or expired. Names and phone numbers
stay here: never send them to logs, visits or AI.
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from os import getenv
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator

from packages import catalog, customers, forms, modules
from packages.booking import CONTACT
from packages.forms import stamp
from packages.local import get
from packages.sitespec import Strict
from packages.visits import live_page

MODULE = "orders"  # also its settings key and, in capitals, its GRIGO_ setting
PAGE_SIZE = 50
HOLD = timedelta(minutes=30)
MAX_STOCK = 1_000_000
# What takes stock. The stock left is counted from these orders, never stored,
# so cancelling and expiring cannot give it back twice. #187 must add its paid states here.
HELD = "o.status='waiting' AND o.expires>?"


class Line(Strict):
    itemId: catalog.ItemID
    quantity: int = Field(strict=True, ge=1, le=99)
    # As the visitor saw it. Only compared, so a changed price is never ordered unnoticed.
    price: int = Field(strict=True, ge=0, le=catalog.MAX_PRICE)


class OrderInput(Strict):
    items: list[Line] = Field(min_length=1, max_length=20)
    answers: dict[str, str]
    consent: bool

    @model_validator(mode="after")
    def validate_items(self):
        if len({line.itemId for line in self.items}) < len(self.items):
            raise ValueError("each item can appear once")
        return self


class StockInput(Strict):
    left: int = Field(strict=True, ge=0, le=MAX_STOCK)
    # What the founder saw. An order in between must not be overwritten.
    was: int | None = Field(strict=True)


def enabled():
    return modules.enabled(MODULE)


def accepting(conn, site):
    return modules.accepting(conn, MODULE, site) and customers.accepting(conn, site)


def set_open(conn, site, on):
    if on and not customers.accepting(conn, site):
        raise HTTPException(409, "LOGIN_CLOSED")
    modules.set_open(conn, MODULE, site, on)


@contextmanager
def order_store(scope="control"):
    with modules.store(scope) as conn:
        create_tables(conn)
        yield conn


def create_tables(conn):
    if getenv("GRIGO_STORAGE") == "rds":
        return
    # infra/postgres/web_orders.sql has the same tables with their permissions.
    # stock: what is left plus what orders hold. An item without a row is not for sale.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS order_stock (site TEXT, item_id TEXT, stock INTEGER, PRIMARY KEY(site, item_id))"
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS orders (
            site TEXT, id TEXT, request_key TEXT, digest TEXT, created TEXT, expires TEXT,
            member_id TEXT, total INTEGER, answers TEXT, status TEXT, cancelled TEXT,
            PRIMARY KEY(site, id), UNIQUE(site, request_key)
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS orders_held ON orders (site, status, expires)")
    # name and price keep what they were at that moment.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS order_items (
            site TEXT, order_id TEXT, position INTEGER, item_id TEXT, name TEXT, price INTEGER, quantity INTEGER,
            PRIMARY KEY(site, order_id, position)
        )"""
    )
    # The orders a founder cancelled. A new column would break the INSERT of the release before this one.
    conn.execute("CREATE TABLE IF NOT EXISTS order_founder_cancels (site TEXT, id TEXT, PRIMARY KEY(site, id))")


def now():
    return stamp(datetime.now(UTC))


def held(conn, site):
    """How many of each item the live orders hold."""
    return dict(conn.execute(
        "SELECT i.item_id, SUM(i.quantity) FROM orders o JOIN order_items i ON i.site=o.site AND i.order_id=o.id "
        f"WHERE o.site=? AND {HELD} GROUP BY i.item_id", (site, now())
    ).fetchall())


def left(conn, site):
    """{item: how many can still be ordered} of the items for sale."""
    taken = held(conn, site)
    rows = conn.execute("SELECT item_id, stock FROM order_stock WHERE site=?", (site,)).fetchall()
    return {item: stock - taken.get(item, 0) for item, stock in rows}


def stock(conn, site):
    """Every catalog item, hidden ones too. left is None until the founder puts it on sale."""
    remaining = left(conn, site)
    return [{"itemId": i["itemId"], "left": remaining.get(i["itemId"])} for i in catalog.items(conn, site)]


def set_stock(conn, site, item, body):
    if not get(conn, site, catalog.KIND, item):
        raise HTTPException(404, "unknown item")
    taken = held(conn, site).get(item, 0)
    row = conn.execute("SELECT stock FROM order_stock WHERE site=? AND item_id=?", (site, item)).fetchone()
    if (row[0] - taken if row else None) != body.was:
        raise HTTPException(409, "STOCK_CHANGED")
    conn.execute(
        "INSERT INTO order_stock VALUES (?,?,?) ON CONFLICT (site, item_id) DO UPDATE SET stock=excluded.stock",
        (site, item, body.left + taken),
    )
    return {"itemId": item, "left": body.left}


def offered(conn, site):
    """The shown items a visitor can order now, with what is left of each."""
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    if not accepting(conn, site):
        return {"open": False, "items": []}
    # SQLite creates module tables on the first write, not on a visitor's read.
    if isinstance(conn, sqlite3.Connection) and not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_items'"
    ).fetchone():
        return {"open": True, "items": []}
    remaining = left(conn, site)
    return {"open": True, "items": [
        {"itemId": i["itemId"], "left": remaining[i["itemId"]]}
        for i in catalog.items(conn, site, shown=True) if i["itemId"] in remaining
    ]}


def place(conn, site, member, key, body):
    """Hold the stock of every line or of none. The store's write lock makes counting and taking a single step."""
    digest = modules.digest_of(body)
    key = f"{member}:{key}"  # another member's key must not reveal or reuse this order
    # A retry gets its first order, even after it expired or ordering closed.
    if old := modules.earlier(conn, "orders", site, key, digest):
        return mine(conn, site, member, old[0])
    if not live_page(conn, site):
        raise HTTPException(404, "no public page")
    if not accepting(conn, site):
        raise HTTPException(403, "ordering is closed")
    remaining, lines = left(conn, site), []
    for line in body.items:
        item = catalog.shown_item(conn, site, line.itemId)
        if not item or line.itemId not in remaining:
            raise HTTPException(409, "ITEM_UNAVAILABLE")
        if line.price != item["price"]:
            raise HTTPException(409, "PRICE_CHANGED")
        if line.quantity > remaining[line.itemId]:
            raise HTTPException(409, "OUT_OF_STOCK")
        lines.append((line.itemId, item["name"], item["price"], line.quantity))
    answers = forms.checked(CONTACT, body)
    modules.limit(MODULE, site, member)
    order, at = uuid4().hex, datetime.now(UTC)
    conn.execute(
        "INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (site, order, key, digest, stamp(at), stamp(at + HOLD), member,
         sum(price * quantity for _, _, price, quantity in lines),
         json.dumps(answers, ensure_ascii=False), "waiting", None),
    )
    for position, line in enumerate(lines):
        conn.execute("INSERT INTO order_items VALUES (?,?,?,?,?,?,?)", (site, order, position, *line))
    return mine(conn, site, member, order)


def listing(conn, site, member, before=None, only=None, status=None):
    """The newest orders of a member, or of the site when member is None: only for the founder.

    before continues after that order.
    """
    at = now()
    where, values = "site=?", [site]
    for column, value in (("member_id", member), ("id", only)):
        if value is not None:
            where += f" AND {column}=?"
            values.append(value)
    if before:
        last = conn.execute(f"SELECT created, id FROM orders WHERE {where} AND id=?", (*values, before)).fetchone()
        if not last:
            raise HTTPException(404, "unknown order")
        where += " AND (created, id) < (?, ?)"
        values += last
    if status == "cancelled":
        where += " AND status='cancelled'"
    elif status:
        where += f" AND status='waiting' AND expires{'>' if status == 'waiting' else '<='}?"
        values.append(at)
    rows = conn.execute(
        "SELECT id, created, expires, total, answers, status, cancelled, EXISTS(SELECT 1 FROM "
        "order_founder_cancels f WHERE f.site=orders.site AND f.id=orders.id) "
        f"FROM orders WHERE {where} "
        "ORDER BY created DESC, id DESC LIMIT ?", (*values, PAGE_SIZE + 1)
    ).fetchall()
    rows, more = rows[:PAGE_SIZE], len(rows) > PAGE_SIZE
    lines = {row[0]: [] for row in rows}
    for order, *line in conn.execute(
        "SELECT order_id, item_id, name, price, quantity FROM order_items "
        f"WHERE site=? AND order_id IN ({','.join('?' * len(rows)) or 'NULL'}) ORDER BY position", (site, *lines)
    ).fetchall():
        lines[order].append(dict(zip(("itemId", "name", "price", "quantity"), line, strict=True)))
    found = []
    for order, created, expires, total, answers, state, cancelled, founder in rows:
        found.append({
            "orderId": order, "orderedAt": created, "expiresAt": expires, "cancelledAt": cancelled,
            "cancelledBy": ("founder" if founder else "member") if cancelled else None,
            # Nobody has to write that an order expired: the clock decides, here and in HELD.
            "status": "expired" if state == "waiting" and expires <= at else state,
            "items": lines[order], "total": total, **json.loads(answers),
        })
    return {"items": found, "next": found[-1]["orderId"] if more else None}


def mine(conn, site, member, order):
    """One order of this member, or of anyone when member is None: only for the founder."""
    found = listing(conn, site, member, only=order)["items"]
    if not found:
        raise HTTPException(404, "unknown order")
    return found[0]


def cancel(conn, site, member, order):
    """Give the stock back. Works after ordering or the page closed. Ended orders stay as they are.

    The founder (member None) may cancel any waiting order. When both cancel, the first one stays.
    """
    at = now()
    mine(conn, site, member, order)
    done = conn.execute(
        "UPDATE orders SET status='cancelled', cancelled=? WHERE site=? AND id=? AND status='waiting' AND expires>?",
        (at, site, order, at),
    )
    if member is None and done.rowcount:
        conn.execute("INSERT INTO order_founder_cancels VALUES (?,?)", (site, order))
    return mine(conn, site, member, order)


def needs_login(conn, site):
    """Whether visitors still have to sign in to order, or to see or cancel a waiting order."""
    create_tables(conn)
    return modules.accepting(conn, MODULE, site) or bool(held(conn, site))
