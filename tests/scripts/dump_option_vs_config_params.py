# Compare NCI's two config-query interfaces into tests/cache/.
#
# OPTION show and GET_CONFIG_PARAM overlap in coverage but answer with
# different value shapes (on/off vs true/false) and fail differently
# (OPTION ERROR <reason> vs a ValueError from the client's reply parser).
# This script reads every key OPTION lists — plus the five startup-time
# retroarch.cfg keys neither interface exposes — through both paths and
# records the outcome in three groups: identical values, differing
# values, and keys where at least one side could not produce a value.
# Time-varying keys (frame_count, loading, active_replay) can land in
# "different" simply because the two reads happen at different moments.

import asyncio
import json
from pathlib import Path

from mcp_retroarch.client.retroarch import RetroArchClient

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "option_vs_config_params.json"

# Startup-time retroarch.cfg keys outside OPTION's list, probed anyway so
# the cache records their failure shape alongside the OPTION-listed keys.
EXTRA_KEYS = (
    "mcp_server_enable",
    "network_cmd_enable",
    "network_remote_enable",
    "pause_nonactive",
    "pause_on_disconnect",
)


async def read_option(ra: RetroArchClient, key: str) -> tuple[str | None, str | None]:
    """One `OPTION show <key>` read: (value, None) on success, (None, reply) otherwise.

    The reply is tab-separated `key<TAB>value`; an empty value keeps its tab,
    so only the tabbed form counts as a value — `OPTION ERROR <reason>` and
    any unexpected shape fall through to the error side.
    """
    reply = (await ra.query(f"OPTION show {key}")).decode(errors="replace")
    parts = reply.split("\t")
    if len(parts) >= 2 and parts[0] == key:
        return parts[1].strip(), None
    return None, reply.strip()


async def read_config(ra: RetroArchClient, key: str) -> tuple[str | None, str | None]:
    """One `GET_CONFIG_PARAM <key>` read: (value, None) on success, (None, error) otherwise.

    Empty-value replies lack the trailing space the client's parser expects,
    so they surface here as a recorded failure rather than an empty string.
    """
    try:
        return await ra.get_config_param(key), None
    except Exception as e:  # noqa: BLE001 — the failure text is the record
        return None, f"{type(e).__name__}: {e}"


async def dump_option_vs_config_params() -> None:
    ra = RetroArchClient()
    await ra.connect()
    try:
        listing = (await ra.query("OPTION show")).decode(errors="replace")
        option_keys = [line.split("\t")[0] for line in listing.splitlines() if line.strip()]
        keys = list(dict.fromkeys([*option_keys, *EXTRA_KEYS]))

        same: dict[str, str] = {}
        different: dict[str, dict[str, str]] = {}
        unavailable: dict[str, dict[str, str]] = {}
        for key in keys:
            option_value, option_error = await read_option(ra, key)
            config_value, config_error = await read_config(ra, key)
            if option_error is None and config_error is None:
                if option_value == config_value:
                    same[key] = option_value
                else:
                    different[key] = {"OPTION": option_value, "GET_CONFIG_PARAM": config_value}
            else:
                # At least one side produced no value; record whichever side
                # did succeed (its value) beside the failing side's reason.
                unavailable[key] = {
                    "OPTION": option_error or option_value,
                    "GET_CONFIG_PARAM": config_error or config_value,
                }
    finally:
        ra.disconnect()

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(
        json.dumps({"same": same, "different": different, "unavailable": unavailable}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(same)} same, {len(different)} different, {len(unavailable)} unavailable to {CACHE_PATH}")


if __name__ == "__main__":
    asyncio.run(dump_option_vs_config_params())
