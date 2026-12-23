# Compare NCI's two config-read interfaces into tests/cache/.
#
# OPTION show and GET_CONFIG_PARAM overlap in coverage but answer with
# different value shapes (on/off vs true/false) and fail differently
# (OPTION ERROR <reason>, a ValueError from the client's parser, or an
# `unsupported` refusal). Every key OPTION lists plus the five startup-time
# retroarch.cfg keys neither exposes is read through both paths. The outcome
# lands in three groups: identical values, differing values, and keys fewer
# than two paths could read — where a single reader leaves nothing to
# compare, its value is recorded beside the other path's failure text.
# Time-varying keys (frame_count, loading, active_replay) can land in
# "different" simply because the reads happen at different moments.
#
# The running core's options are not compared here: they live in their own
# cache (core_options.json), one group per core prefix — the namespace the
# option keys share, `snes9x_` for snes9x — holding each option's value,
# description and the values it takes. A run merges its group into what is
# already there, so switching to another core adds a group instead of
# clearing the last one.

import asyncio
import json
from pathlib import Path
from typing import Awaitable, Callable, Iterable

from mcp_retroarch.client.retroarch import CoreOption, RetroArchClient

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "option_vs_config_params.json"
CORE_CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "core_options.json"

# prefix -> {"options": {key -> {value, description, values}}}
CoreGroups = dict[str, dict[str, dict[str, dict[str, object]]]]

# Startup-time retroarch.cfg keys outside OPTION's list, probed anyway so
# the cache records their failure shape alongside the OPTION-listed keys.
EXTRA_KEYS = (
    "mcp_server_enable",
    "network_cmd_enable",
    "network_remote_enable",
    "pause_nonactive",
    "pause_on_disconnect",
)


def core_prefix(keys: Iterable[str]) -> str:
    """Namespace the core's option keys share, cut back to a `_` boundary.

    `snes9x_region` and `snes9x_layer_1` share `snes9x_`; stopping at the last
    underscore keeps a common prefix that overruns the namespace — or one with
    no underscore at all — from grouping unrelated keys.
    """
    key_list = list(keys)
    if not key_list:
        return ""
    common = key_list[0]
    for key in key_list[1:]:
        while common and not key.startswith(common):
            common = common[:-1]
        if not common:
            return ""
    cut = common.rfind("_")
    return common[: cut + 1] if cut >= 0 else ""


def load_core_groups() -> CoreGroups:
    """Per-prefix groups already in the cache, so a run adds to them instead of replacing them.

    The earlier flat `{"options": ...}` layout is folded under the prefix its
    keys share: every prefix ends in `_`, so a top-level `options` can only be
    that older layout, and its options belong to whichever core wrote them.
    """
    if not CORE_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(CORE_CACHE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    groups: CoreGroups = {name: group for name, group in data.items() if name != "options"}
    flat = data.get("options")
    if isinstance(flat, dict) and flat:
        group = groups.setdefault(core_prefix(flat), {"options": {}})
        group["options"] = {**flat, **group["options"]}
    return groups


def serialize_core_options(options: dict[str, CoreOption]) -> dict[str, dict[str, object]]:
    """Shape one core's options for the cache: value, description and allowed values."""
    return {
        key: {"value": option.value, "description": option.description, "values": list(option.values)}
        for key, option in options.items()
    }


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


READERS: tuple[tuple[str, Callable[[RetroArchClient, str], Awaitable[str]]], ...] = (
    ("GET_CONFIG_PARAM", read_config),
    ("OPTION", read_option),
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

        keys = list(dict.fromkeys([*option_keys, *EXTRA_KEYS]))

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

    if core_error is not None or not core_options:
        print(f"{core_error or 'CORE_OPTION listed no options'} — left {CORE_CACHE_PATH} untouched")
    else:
        groups = load_core_groups()
        groups[core_prefix(core_options)] = {"options": serialize_core_options(core_options)}
        # The fresh read covers every option the running core lists, so its own
        # group is current; the merge is what keeps other cores' groups intact.
        CORE_CACHE_PATH.write_text(
            json.dumps(groups, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"merged {len(core_options)} options under {core_prefix(core_options)!r} into {CORE_CACHE_PATH} ({len(groups)} core group(s))")


if __name__ == "__main__":
    asyncio.run(dump_option_vs_config_params())
