# Compare NCI's three config-read interfaces into tests/cache/.
#
# OPTION show, GET_CONFIG_PARAM and CORE_OPTION show overlap in coverage but
# answer with different value shapes (on/off vs true/false) and fail differently
# (OPTION ERROR <reason>, a ValueError from the client's reply parser, an
# `unsupported` refusal, or no core running). Every key OPTION lists, every key
# CORE_OPTION lists, and the five startup-time retroarch.cfg keys neither
# exposes is read through all three paths. The outcome lands in three groups:
# identical values, differing values, and keys fewer than two paths could read
# — where a single reader leaves nothing to compare, its value is recorded
# beside the other paths' failure text. Time-varying keys (frame_count,
# loading, active_replay) can land in "different" simply because the reads
# happen at different moments.
#
# The running core's options additionally get their own cache
# (core_options.json): each option's value, description and the values it
# takes — the comparison only carries a single value per path.

import asyncio
import json
from pathlib import Path
from typing import Awaitable, Callable

from mcp_retroarch.client.retroarch import CoreOption, RetroArchClient

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "option_vs_config_params.json"
CORE_CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "core_options.json"

# Startup-time retroarch.cfg keys outside OPTION's list, probed anyway so
# the cache records their failure shape alongside the OPTION-listed keys.
EXTRA_KEYS = (
    "mcp_server_enable",
    "network_cmd_enable",
    "network_remote_enable",
    "pause_nonactive",
    "pause_on_disconnect",
)


async def read_config(ra: RetroArchClient, key: str) -> str:
    """One `GET_CONFIG_PARAM <key>` read. Empty-value replies lack the trailing space
    the client's parser expects, and `unsupported` is RetroArch's refusal rather than
    a value — both raise and get recorded as the failure text.
    """
    value = await ra.get_config_param(key)
    if value == "unsupported":
        raise RuntimeError("GET_CONFIG_PARAM unsupported")
    return value


async def read_option(ra: RetroArchClient, key: str) -> str:
    """One `OPTION show <key>` read — a listed key with an empty value is still a value."""
    values = await ra.option_show(key)
    if key not in values:
        raise KeyError(f"{key} not listed by OPTION show")
    return values[key]


async def read_core_option(ra: RetroArchClient, key: str) -> str:
    """One `CORE_OPTION show <key>` read — only reachable while content runs."""
    options = await ra.core_option_show(key)
    if key not in options:
        raise KeyError(f"{key} not listed by CORE_OPTION show")
    return options[key].value


READERS: tuple[tuple[str, Callable[[RetroArchClient, str], Awaitable[str]]], ...] = (
    ("GET_CONFIG_PARAM", read_config),
    ("OPTION", read_option),
    ("CORE_OPTION", read_core_option),
)


async def dump_option_vs_config_params() -> None:
    ra = RetroArchClient()
    await ra.connect()
    try:
        option_keys = list(await ra.option_show())
        try:
            core_listing = await ra.core_option_show()
        except Exception as e:  # noqa: BLE001 — no core running means no CORE_OPTION list
            core_listing = {}
            core_error = f"{type(e).__name__}: {e}"
        else:
            core_error = None
        # The listing carries no `values`; asking each option by key does, so its
        # allowed values (and its current one) come from that row instead.
        core_options: dict[str, CoreOption] = {}
        for key in core_listing:
            core_options[key] = (await ra.core_option_show(key)).get(key) or core_listing[key]
        core_keys = list(core_options)

        keys = list(dict.fromkeys([*option_keys, *core_keys, *EXTRA_KEYS]))

        same: dict[str, str] = {}
        different: dict[str, dict[str, str]] = {}
        unavailable: dict[str, dict[str, str]] = {}
        for key in keys:
            outcomes: dict[str, str] = {}
            readable: dict[str, str] = {}
            for name, read in READERS:
                try:
                    value = await read(ra, key)
                except Exception as e:  # noqa: BLE001 — the failure text is the record
                    outcomes[name] = f"{type(e).__name__}: {e}"
                else:
                    outcomes[name] = value
                    readable[name] = value
            # Two or more readers can be compared; one reader alone cannot say
            # whether the paths agree, so it lands in unavailable with its value.
            if len(readable) >= 2:
                if len(set(readable.values())) == 1:
                    same[key] = next(iter(readable.values()))
                else:
                    different[key] = outcomes
            else:
                unavailable[key] = outcomes
    finally:
        ra.disconnect()

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps({"same": same, "different": different, "unavailable": unavailable}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(same)} same, {len(different)} different, {len(unavailable)} unavailable to {CACHE_PATH}")

    core_payload: dict[str, object] = {
        "options": {
            key: {"value": option.value, "description": option.description, "values": list(option.values)}
            for key, option in core_options.items()
        }
    }
    if core_error is not None:
        # An empty listing alone would read as "this core has no options";
        # the reason keeps "no core running" distinguishable.
        core_payload["error"] = core_error
    CORE_CACHE_PATH.write_text(json.dumps(core_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(core_options)} core options to {CORE_CACHE_PATH}")


if __name__ == "__main__":
    asyncio.run(dump_option_vs_config_params())
