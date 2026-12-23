# Screenshot file matching for NCI captures
# ──────────────────────────────────────────
# An NCI capture records only its moment — no path, no ack — so a PNG
# resolves by matching freshly-written files against that timestamp,
# nearest-first within the match window, polling until one appears or
# the caller's wait expires.

import asyncio
import os
import time

SCREENSHOT_MATCH_WINDOW_SECONDS = 3.0
SCREENSHOT_MATCH_MAX_IMAGES = 3
SCREENSHOT_POLL_INTERVAL_SECONDS = 0.25


def match_screenshot_files(candidates: list[str], capture_time: float) -> list[tuple[float, str]]:
    """PNG files whose modification time falls within ±3 seconds of the capture
    timestamp, nearest-first, capped at three."""
    matches: list[tuple[float, str]] = []
    for directory in candidates:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not name.lower().endswith(".png"):
                continue
            path = os.path.join(directory, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            # A zero-byte file means the PNG write is still in flight — a
            # written PNG is never empty, so skip it and let the poll loop
            # keep waiting rather than returning an empty image.
            if st.st_size == 0:
                continue
            if abs(st.st_mtime - capture_time) <= SCREENSHOT_MATCH_WINDOW_SECONDS:
                matches.append((st.st_mtime, path))
    matches.sort(key=lambda item: abs(item[0] - capture_time))
    return matches[:SCREENSHOT_MATCH_MAX_IMAGES]


async def poll_screenshot_matches(
    candidates: list[str],
    capture_time: float,
    wait_seconds: float,
) -> list[tuple[float, str]]:
    """Matched files, polling every SCREENSHOT_POLL_INTERVAL_SECONDS until one
    appears or wait_seconds elapses — an empty list means the window expired."""
    deadline = time.monotonic() + wait_seconds
    while True:
        matches = match_screenshot_files(candidates, capture_time)
        if matches or time.monotonic() >= deadline:
            return matches
        await asyncio.sleep(SCREENSHOT_POLL_INTERVAL_SECONDS)
