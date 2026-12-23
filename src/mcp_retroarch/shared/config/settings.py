# Deployment settings for RetroArch's endpoints
# ──────────────────────────────────────────────
# Defaults for the three RetroArch endpoints (NCI, Network RetroPad,
# built-in MCP), plus environment readers so a deployment can override
# any endpoint or toggle at startup.

import os

DEFAULT_RETROARCH_HOST = "127.0.0.1"
DEFAULT_NCI_PORT = 55355
DEFAULT_RETROPAD_BASE_PORT = 55400
DEFAULT_NATIVE_MCP_PORT = 55357
DEFAULT_CLIENT_TIMEOUT_SECONDS = 5.0

# Tokens env_flag treats as enabled; anything else — including an unset
# name — reads as disabled.
ENV_FLAG_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def env_str(name: str, default: str) -> str:
    """Environment string; an unset name falls back to default."""
    return os.environ.get(name, default)


def env_int(name: str, default: int) -> int:
    """Environment integer; an unset name falls back to default."""
    return int(os.environ.get(name, default))


def env_int_or_none(name: str) -> int | None:
    """Optional environment integer: blank or unset means None rather than a parse failure."""
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else None


def env_flag(name: str) -> bool:
    """Whether the environment flag is truthy (1/true/yes/on, case-insensitive, whitespace-trimmed)."""
    return os.environ.get(name, "").strip().lower() in ENV_FLAG_TRUE_VALUES
