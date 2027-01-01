"""Rollback support for saved sections removed from the approved catalog (#228)."""

MENU = {"ToolCards": "수업 도구", "ServiceTiles": "수업 종류", "OverviewBand": "한눈에"}
SECTIONS = frozenset(MENU)
VERBATIM = {"OverviewBand": ["stats.value"]}
SPARE = {"OverviewBand": "media"}


def needs_migration(blocks, definitions=None):
    """A rollback catalog can still edit its own old blocks, never create them."""
    old = SECTIONS.intersection(block["type"] for block in blocks)
    if not old:
        return False
    if definitions is None:
        try:
            from .parts import catalog

            definitions = catalog()["$defs"]
        except (ImportError, OSError, ValueError, TypeError, KeyError):
            # Public checkouts have no private catalog to prove compatibility.
            return True
    return not isinstance(definitions, dict) or not old.issubset(definitions)


def clean(section, destinations):
    """Only used for a saved block. Never offer these designs for generation."""
    props = section["props"]
    allowed = destinations | {"open-apply"}
    if section["type"] == "ToolCards":
        for card in props["cards"]:
            if card["visual"]["kind"] == "color":
                card["visual"] = {"kind": "graphic", "graphic": "practice"}
            target = card.get("button", {}).get("target")
            if target not in allowed:
                card.pop("button", None)
            if target == "open-apply":
                allowed.discard(target)
    if section["type"] == "ServiceTiles":
        tiles = props["tiles"]
        unmarked = section.get("variant") != "stagger" and any(t["mark"]["kind"] == "none" for t in tiles)
        for tile in tiles:
            if unmarked:
                tile["mark"] = {"kind": "none"}
            if tile["target"] not in allowed:
                tile["target"] = "none"
