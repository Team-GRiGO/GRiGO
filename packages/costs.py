"""Estimated cost of one AI call, at list prices. Real bills differ: tax, card rates, other tiers."""
from datetime import datetime
from decimal import Decimal

from packages.visits import KST

# USD per 1M tokens, standard tier. The page names no start date, so the first row of a model
# also covers its earlier calls. Add a row for a new price; changing one rewrites past amounts.
PRICES = [{
    "model": "gpt-6.1-terra", "date": "2027-01-02",  # the day the page was checked
    "input": Decimal("1.00"), "cacheRead": Decimal("0.05"),
    "cacheWrite": Decimal("1.25"), "output": Decimal("5.00"),
    # Above this many input tokens the whole request costs this many times more.
    "longOver": 272_000, "longInput": 2, "longOutput": Decimal("1.5"),
    "source": "OpenAI 공식 단가", "url": "https://developers.openai.com/api/docs/pricing",
}]
# KRW per USD by announcement day. Add a row for a new rate; changing one rewrites past amounts.
RATES = [{
    "date": "2026-12-31", "krw": Decimal("1334.80"),
    "source": "서울외국환중개 매매기준율", "url": "http://www.smbs.biz/ExRate/StdExRate.jsp",
}]


def dated(rows, day):
    """The newest row on or before the day, or the first one for an earlier day."""
    rows = sorted(rows, key=lambda row: row["date"])
    return next((row for row in reversed(rows) if row["date"] <= day), rows[0])


def token_cost(total, read, write, output, *, fresh_rate, read_rate, write_rate, output_rate,
               input_multiplier=1, output_multiplier=1):
    """Rates per million tokens in the caller's currency. Total includes both cache counts."""
    fresh = total - read - write
    if min(fresh, read, write, output) < 0:
        return None
    spent = fresh * fresh_rate + read * read_rate + write * write_rate
    return (spent * input_multiplier + output * output_rate * output_multiplier) / 1_000_000


def cost(call):
    """Exact USD and KRW, or None when the price or a token count is not known."""
    prices = [row for row in PRICES if row["model"] == call["model"]]
    total, read, write, output = counts = [
        call[name] for name in ("input", "cacheRead", "cacheWrite", "output")
    ]
    if not prices or None in counts:
        return None
    day = datetime.fromisoformat(call["startedAt"]).astimezone(KST).date().isoformat()
    price = dated(prices, day)
    long = total > price["longOver"]
    usd = token_cost(
        total, read, write, output,
        fresh_rate=price["input"], read_rate=price["cacheRead"],
        write_rate=price["cacheWrite"], output_rate=price["output"],
        input_multiplier=price["longInput"] if long else 1,
        output_multiplier=price["longOutput"] if long else 1,
    )
    if usd is None:
        return None
    return {"usd": usd, "krw": usd * dated(RATES, day)["krw"]}
