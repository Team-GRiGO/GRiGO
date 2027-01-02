"""Parts the founder took off a section. packages/renderer/section-parts.js removes them from the page."""

import re

from packages.sitespec import PHOTO_WORDS

# The page adds these up, so they stay.
MONEY = {"amount", "original", "price"}
# Values that code reads, like "open-apply" or "asset_photo". The rest can hold what someone wrote.
CODE = re.compile(r"[A-Za-z][\w-]*", re.ASCII)
# Parts named by what the page draws, not by their value. Without this their words would stay readable.
# Section type, the part's key without its card and number: the values drawn inside it.
DRAWN = {
    ("FeaturedNews", "@time"): ["main.date", "date"],
    ("ScheduleList", "@site-schedule__date"): ["period"],
    ("NoticeList", "@site-notice__date"): ["date"],
    ("QuoteBubbles", "title"): ["stat.value"],
    ("HeroScreen", "@site-hero-screen__title"): ["title"],
    ("FeatureCards", "@site-section-title"): ["heading.title"],
    ("AboutSection", "@site-statement"): ["segments"],
    ("AboutSection", "@site-stat__quote"): ["stats.quote.quote"],
    ("AboutSection", "@div"): ["stats.quote.quote"],
}


def gone(hidden, path):
    """Whether the value at path, or something around it, was taken off."""
    return any(".".join(path[:n]) in hidden for n in range(1, len(path) + 1))


class _Mask:
    """Replaces words with others of the same shape, so that dates and prices still draw before they are removed.

    The page finds its parts by their words, so two different texts never turn into the same one."""

    def __init__(self):
        self.made, self.used = {}, set()

    def text(self, value):
        plain = "".join(value.split())
        for n in range(len(self.made), len(self.made) + 1000):
            if plain in self.made:
                n = self.made[plain]
            out, letters, digits = "", n, 0 if any(c.isalpha() for c in value) else n
            for c in value:
                if c.isalpha():
                    letters, at = divmod(letters, 11172)
                    c = chr(ord("가") + at)
                elif c.isdigit():
                    digits, at = divmod(digits, 10)
                    c = str((at + 1) % 10)
                out += c
            if plain in self.made or "".join(out.split()) not in self.used | {plain}:
                break
        self.made.setdefault(plain, n)
        self.used.add("".join(out.split()))
        return out

    def all(self, value, key):
        if isinstance(value, dict):
            return self.joined(value, {k: self.all(v, k) for k, v in value.items()})
        if isinstance(value, list):
            return [self.all(v, key) for v in value]
        if not isinstance(value, str) or key in MONEY or value.startswith("asset_") or (key not in PHOTO_WORDS and CODE.fullmatch(value)):
            return value
        if value.startswith(("http://", "https://")):
            return "https://example.com"
        return self.text(value)

    def joined(self, old, new):
        """The accent is a piece of its title, which finds it by its words."""
        title, accent = old.get("title"), old.get("accent")
        if isinstance(title, str) and accent and isinstance(accent, str) and accent in title and new["accent"] != accent:
            at = title.index(accent)
            new["title"] = new["title"][:at] + new["accent"] + new["title"][at + len(accent):]
        return new

    def hide(self, value, hidden, path, key=""):
        if path and ".".join(path) in hidden:
            return self.all(value, key)
        if isinstance(value, dict):
            out = {k: self.hide(v, hidden, [*path, k], k) for k, v in value.items()}
            if ".".join([*path, "title"]) in hidden and isinstance(value.get("accent"), str):
                out["accent"] = self.all(value["accent"], "accent")
            # A picture is hidden by the path of its asset; its description sits beside it.
            if isinstance(value.get("alt"), str) and any(
                isinstance(v, str) and v.startswith("asset_") and ".".join([*path, k]) in hidden for k, v in value.items()
            ):
                out["alt"] = self.all(value["alt"], "alt")
            return self.joined(value, out)
        if isinstance(value, list):
            return [self.hide(v, hidden, [*path, str(i)], key) for i, v in enumerate(value)]
        return value


def _covered(block):
    """The hidden keys, and the values that went away with them."""
    out = set(block["hidden"])
    for key in block["hidden"]:
        card, mark, name = key.partition("@")
        part = mark + name.rsplit(".", 1)[0] if mark else key
        at = card + "." if mark and card else ""
        out.update(at + field for field in DRAWN.get((block.get("type"), part), []))
    if block.get("type") == "PriceCards":  # The tab goes away with the last card of its group.
        for i, group in enumerate(block["props"].get("groups") or []):
            if all(f"groups.{i}.items.{n}" in out for n in range(len(group.get("items") or []))):
                out.add(f"groups.{i}")
    if any(key.startswith("@site-statement__muted.") for key in block["hidden"]):
        out.update(f"segments.{i}" for i, s in enumerate(block["props"].get("segments") or []) if s.get("muted"))
    return out


def _uploads(value, hidden, path=()):
    """Each uploaded photo with whether it was taken off."""
    if isinstance(value, (dict, list)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _uploads(item, hidden, [*path, str(key)])
    elif isinstance(value, str) and value.startswith("asset_upload_"):
        yield value, gone(hidden, path)


def _renamed(value, names):
    if isinstance(value, dict):
        return {k: _renamed(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_renamed(v, names) for v in value]
    return names.get(value, value) if isinstance(value, str) else value


def _props(block):
    hidden = _covered(block)
    props = _Mask().hide(block["props"], hidden, [])
    # A photo's ID opens the file. One still shown elsewhere in the section keeps it.
    found = list(_uploads(block["props"], hidden))
    shown = {photo for photo, off in found if not off}
    off = list(dict.fromkeys(photo for photo, _ in found if photo not in shown))
    return _renamed(props, {photo: f"asset_upload_{i:032x}" for i, photo in enumerate(off)})


def leaves(block):
    """(path, text, whether visitors cannot read it) for each text in a section."""
    hidden = set(block.get("hidden") or [])
    public, hidden = (_props(block), _covered(block)) if hidden else (block["props"], hidden)

    def walk(value, seen, path):
        if isinstance(value, (dict, list)):
            for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                yield from walk(item, seen[key], [*path, str(key)])
        elif isinstance(value, str) and value.strip():
            yield path, value, value != seen or gone(hidden, path)

    return list(walk(block["props"], public, []))


def bare(block):
    """Whether no words or pictures are left to see. Parts that only the page draws are not counted."""
    def key(path):
        return next((k for k in reversed(path) if not k.isdigit()), "")

    return not any(not off and (key(path) in PHOTO_WORDS | {"icon"} or text.startswith("asset_")) for path, text, off in leaves(block))


def public_spec(spec):
    """The page as visitors may read it: words and photo IDs of hidden parts are replaced. The stored page keeps them."""
    if not any(b.get("hidden") for b in spec.get("blocks", [])):
        return spec
    return {
        **spec,
        "blocks": [
            {**b, "props": _props(b)} if b.get("hidden") else b
            for b in spec["blocks"]
        ],
    }
