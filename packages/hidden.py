"""Parts the founder took off a section. packages/renderer/section-parts.js removes them from the page."""

import re

from packages.sitespec import PHOTO_WORDS

# The page adds these up, so they stay.
MONEY = {"amount", "original", "price"}
# Values that code reads, like "open-apply" or "asset_photo". The rest can hold what someone wrote.
CODE = re.compile(r"[A-Za-z][\w-]*", re.ASCII)


def gone(hidden, path):
    """Whether the value at path, or something around it, was taken off."""
    return any(".".join(path[:n]) in hidden for n in range(1, len(path) + 1))


def _masked(value, key):
    if isinstance(value, dict):
        return {k: _masked(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(v, key) for v in value]
    if not isinstance(value, str) or key in MONEY or value.startswith("asset_") or (key not in PHOTO_WORDS and CODE.fullmatch(value)):
        return value
    if value.startswith(("http://", "https://")):
        return "https://example.com"
    # Same shape, so that dates and prices still draw before they are removed.
    return "".join("1" if c.isdigit() else "가" if c.isalpha() else c for c in value)


def _public(value, hidden, path, key=""):
    if path and ".".join(path) in hidden:
        return _masked(value, key)
    if isinstance(value, dict):
        out = {k: _public(v, hidden, [*path, k], k) for k, v in value.items()}
        # The accent is a piece of its title, which finds it by its words.
        if ".".join([*path, "title"]) in hidden and isinstance(value.get("accent"), str):
            out["accent"] = _masked(value["accent"], "accent")
        # A picture is hidden by the path of its asset; its description sits beside it.
        if isinstance(value.get("alt"), str) and any(
            isinstance(v, str) and v.startswith("asset_") and ".".join([*path, k]) in hidden for k, v in value.items()
        ):
            out["alt"] = _masked(value["alt"], "alt")
        if value.get("accent") and out["accent"] != value["accent"] and isinstance(out.get("title"), str):
            out["title"] = out["title"].replace(value["accent"], out["accent"])
        return out
    if isinstance(value, list):
        return [_public(v, hidden, [*path, str(i)], key) for i, v in enumerate(value)]
    return value


def public_spec(spec):
    """The page as visitors may read it: words of hidden parts are replaced. The stored page keeps them."""
    if not any(b.get("hidden") for b in spec.get("blocks", [])):
        return spec
    return {
        **spec,
        "blocks": [
            {**b, "props": _public(b["props"], set(b["hidden"]), [])} if b.get("hidden") else b
            for b in spec["blocks"]
        ],
    }
