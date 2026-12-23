# Network RetroPad protocol — player indexing and button naming
# ────────────────────────────────
# The accepted player range for Network RetroPad sends is 0 through 20;
# a call's omitted player index resolves to the minimum. Button ids, analog
# stick indexes and the platform-prefixed alias table are the naming surface
# a caller's button name resolves through.

from typing import Any

PLAYER_INDEX_MIN = 0
PLAYER_INDEX_MAX = 20


def player_index_from(arguments: dict[str, Any]) -> int:
    """The call's player index — the schema's minimum when the caller omitted it."""
    return int(arguments.get("player", PLAYER_INDEX_MIN))


# libretro RetroPad button ids (RETRO_DEVICE_ID_JOYPAD_*)
BUTTON_IDS: dict[str, int] = {
    "b": 0, "y": 1, "select": 2, "start": 3,
    "up": 4, "down": 5, "left": 6, "right": 7,
    "a": 8, "x": 9, "l": 10, "r": 11,
    "l2": 12, "r2": 13, "l3": 14, "r3": 15,
}

ANALOG_INDEX: dict[str, int] = {"left": 0, "right": 1}

# Platform-prefixed button aliases ("prefix:alias" -> canonical RetroPad name),
# normalized to the `ns` standard output; _resolve_button_alias applies them.
BUTTON_ALIAS_PREFIXES: tuple[str, ...] = ("ps", "xbox", "rpad", "ns")
BUTTON_ALIASES: dict[str, str] = {
    "ps:x": "b", "ps:×": "b", "ps:cross": "b",
    "xbox:a": "b",
    "rpad:bottom": "b", "rpad:down": "b",
    "ns:b": "b",
    "ps:o": "a", "ps:○": "a", "ps:circle": "a",
    "xbox:b": "a",
    "rpad:right": "a",
    "ns:a": "a",
    "ps:△": "x", "ps:triangle": "x",
    "xbox:y": "x",
    "rpad:top": "x", "rpad:up": "x",
    "ns:x": "x",
    "ps:□": "y", "ps:square": "y",
    "xbox:x": "y",
    "rpad:left": "y",
    "ns:y": "y",
}


def _resolve_button_alias(name: str) -> str:
    """Standardize a user-supplied button name to its canonical RetroPad name.

    "prefix:alias" inputs resolve through BUTTON_ALIASES: prefixes are matched
    case-insensitively with surrounding whitespace ignored, and the alias maps
    to the `ns`-standard lowercase name (bottom->b, right->a, top->x, left->y).
    A plain name passes through untouched for the BUTTON_IDS lookup. An
    unrecognized prefix raises INVALID_PREFIX.
    """
    normalized = name.strip().lower()
    if ":" not in normalized:
        return normalized
    prefix, _, alias = normalized.partition(":")
    if prefix not in BUTTON_ALIAS_PREFIXES:
        valid = ", ".join(BUTTON_ALIAS_PREFIXES)
        raise ValueError(f'INVALID_PREFIX "{prefix}" — valid prefixes: {valid}')
    canonical = BUTTON_ALIASES.get(f"{prefix}:{alias.strip()}")
    if canonical is None:
        valid = ", ".join(key.partition(":")[2] for key in BUTTON_ALIASES if key.startswith(f"{prefix}:"))
        raise ValueError(f'unknown button "{name}" — valid {prefix} aliases: {valid}')
    return canonical


def canonical_button_name(name: str) -> str:
    """A caller's button name as its canonical RetroPad name.

    Aliases resolve through BUTTON_ALIASES; a name the RetroPad does not have
    raises at the caller, listing the valid names, before any wire is touched.
    """
    canonical = _resolve_button_alias(name)
    if canonical not in BUTTON_IDS:
        valid = ", ".join(BUTTON_IDS)
        raise ValueError(f'unknown button "{name}" — valid RetroPad names: {valid}')
    return canonical


def button_id_of(name: str) -> int:
    """The RetroPad id for a caller's button name — aliases resolved, unknown names rejected."""
    return BUTTON_IDS[canonical_button_name(name)]
