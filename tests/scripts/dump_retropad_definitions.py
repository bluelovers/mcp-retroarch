# Mirror RetropadClient's static definition surface into tests/cache/.
#
# The Network Gamepad receiver has no query channel (fire-and-forget UDP),
# so there is no live surface to fetch — the definitions are the module's
# own constants: libretro device ids, RetroPad button ids and analog stick
# indexes. This script reflects them to JSON for offline inspection.

import json
from pathlib import Path

from mcp_retroarch.client.retropad import (
    ANALOG_INDEX,
    BUTTON_IDS,
    RETRO_DEVICE_ANALOG,
    RETRO_DEVICE_JOYPAD,
)

CACHE_PATH = Path(__file__).resolve().parents[1] / "cache" / "retropad_definitions.json"


def dump_retropad_definitions() -> None:
    definitions = {
        "devices": {
            "RETRO_DEVICE_JOYPAD": RETRO_DEVICE_JOYPAD,
            "RETRO_DEVICE_ANALOG": RETRO_DEVICE_ANALOG,
        },
        "button_ids": BUTTON_IDS,
        "analog_index": ANALOG_INDEX,
    }
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(definitions, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote retropad definitions to {CACHE_PATH}")


if __name__ == "__main__":
    dump_retropad_definitions()