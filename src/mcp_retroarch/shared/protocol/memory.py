# NCI memory-command limits and wire formatting
# ──────────────────────────────────────────────
# RetroArch's NCI memory commands (READ/WRITE_CORE_MEMORY,
# READ/WRITE_CORE_RAM) accept at most 4096 bytes per operation and
# share one wire shape: `<command> 0x<addr-hex> <args...>` with
# space-separated hex bytes.

MEMORY_MAX_BYTES = 4096


def validate_memory_read_length(length: int) -> None:
    """Reject a read length outside what one NCI memory read can serve."""
    if length <= 0:
        raise ValueError("length must be positive")
    if length > MEMORY_MAX_BYTES:
        raise ValueError(f"length exceeds {MEMORY_MAX_BYTES} byte limit")


def validate_memory_write_size(count: int) -> None:
    """Reject a write payload outside what one NCI memory write can serve."""
    if count == 0:
        raise ValueError("at least one byte required")
    if count > MEMORY_MAX_BYTES:
        raise ValueError(f"byte count exceeds {MEMORY_MAX_BYTES} limit")


def format_memory_command(command: str, addr: int, *args: object) -> str:
    """One memory command in wire form: `<command> 0x<lowercase-hex-addr> <args...>`."""
    formatted_args = " ".join(str(arg) for arg in args)
    return f"{command} 0x{addr:x} {formatted_args}"


def format_memory_hex_bytes(data: bytes | list[int], *, uppercase: bool = False) -> str:
    """Space-separated hex bytes — lowercase for the wire, uppercase for the hex-dump reply."""
    fmt = "{:02X}" if uppercase else "{:02x}"
    return " ".join(fmt.format(b) for b in data)
