# Network RetroPad player indexing
# ────────────────────────────────
# The accepted player range for Network RetroPad sends is 0 through 20;
# a call's omitted player index resolves to the minimum.

from typing import Any

PLAYER_INDEX_MIN = 0
PLAYER_INDEX_MAX = 20


def player_index_from(arguments: dict[str, Any]) -> int:
    """The call's player index — the schema's minimum when the caller omitted it."""
    return int(arguments.get("player", PLAYER_INDEX_MIN))
