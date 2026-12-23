# Channel status probe for RetroArch's three command interfaces
# ─────────────────────────────────────────────────────────────
# RetroArch exposes three independent network channels, and each one can
# fail in a structurally different way — so a single "up/down" boolean
# would lose the distinctions a caller actually needs:
#
#   * NCI (UDP 55355) is request/response: the VERSION query's reply
#     proves the whole path works; a timeout means nothing answered.
#   * Network Gamepad (UDP 55400 + player) is fire-and-forget — the
#     receiver never replies — so the probe asks the OS rather than the
#     protocol: a connected UDP socket surfaces an ICMP port-unreachable
#     as ConnectionResetError, while a quiet timeout means the port
#     accepted the datagram.
#   * The built-in MCP server (HTTP 55357) answers with a status code:
#     HTTP 401 means the port IS open but the bearer token was rejected,
#     which is a different story from a refused connection or a timeout.
#
# ChannelStatus names those semantic levels; probe_all() runs all three
# probes concurrently and returns one ChannelProbe per channel.

import asyncio
import socket
from dataclasses import dataclass
from enum import Enum
from mcp_retroarch.client.native_mcp import NativeMCPClient, NativeMCPHTTPError
from mcp_retroarch.client.retroarch import RetroArchClient
from mcp_retroarch.client.retropad import RetropadClient


class ChannelStatus(str, Enum):
    """Semantic status levels for a probed interface.

    The states separate the two questions the channels can actually
    answer: whether the port/interface is reachable, and — for the HTTP
    channel only, the sole channel with a credential — whether that
    credential was accepted. The UDP channels have no token, so they
    never report the unauthorized state.
    """

    # Reachable and healthy: the UDP query got a reply, or the HTTP
    # request got its 2xx.
    OPEN = "open"
    # Reachable but the bearer token was rejected (HTTP 401) — the port
    # is open; only the credential failed.
    OPEN_UNAUTHORIZED = "open_unauthorized"
    # Reachable but the server answered with another non-2xx status.
    OPEN_ERROR = "open_error"
    # Not reachable: connection refused, timed out, or nothing listening.
    CLOSED = "closed"


@dataclass(frozen=True)
class ChannelProbe:
    """One channel's probe verdict: which channel, where, and the outcome."""

    channel: str
    target: str
    status: ChannelStatus
    detail: str


def _udp_port_reachable(host: str, port: int, timeout: float = 0.5) -> bool:
    """Best-effort UDP port check via the OS rather than the protocol.

    A connected UDP socket surfaces a pending ICMP port-unreachable as
    ConnectionResetError on the next operation; a quiet recv timeout means
    the port accepted the datagram. The probe payload is deliberately
    undersized (1 byte), which per the Network Gamepad receiver's
    documented behavior zeroes the player's input state — a no-op when
    nothing is latched.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.connect((host, port))
        try:
            sock.send(b"\x00")
        except ConnectionResetError:
            # A pending ICMP port-unreachable from the send itself.
            return False
        try:
            sock.recv(64)
        except TimeoutError:
            # No error surfaced within the timeout — the port is open.
            return True
        except ConnectionResetError:
            return False
        return True
    finally:
        sock.close()


async def probe_nci(ra: RetroArchClient) -> ChannelProbe:
    """Probe the NCI channel: its own VERSION query is the liveness
    command, so a reply proves the full UDP request/response path works."""
    try:
        version = await ra.get_version()
    except (TimeoutError, OSError) as err:
        return ChannelProbe(
            channel="NCI UDP",
            target=ra.describe_target(),
            status=ChannelStatus.CLOSED,
            detail=f"{err} — enable `network_cmd_enable = true` in RetroArch (Settings → Network)",
        )
    return ChannelProbe(
        channel="NCI UDP",
        target=ra.describe_target(),
        status=ChannelStatus.OPEN,
        detail=f"VERSION: RetroArch {version}",
    )


async def probe_network_gamepad(pad: RetropadClient, player: int = 0) -> ChannelProbe:
    """Probe the Network Gamepad receiver port for the given player.

    The channel is fire-and-forget (no reply path), so reachability comes
    from the OS's ICMP reporting via _udp_port_reachable, not from a
    protocol-level response.
    """
    target = f"udp {pad.host}:{pad.base_port + player}"
    remediation = (
        "enable `network_remote_enable = true` and "
        f"`network_remote_enable_user_p{player + 1} = true` in RetroArch (Settings → Network)"
    )
    try:
        reachable = await asyncio.to_thread(_udp_port_reachable, pad.host, pad.base_port + player)
    except OSError as err:
        return ChannelProbe(
            channel="Network Gamepad UDP",
            target=target,
            status=ChannelStatus.CLOSED,
            detail=f"{err} — {remediation}",
        )
    if not reachable:
        return ChannelProbe(
            channel="Network Gamepad UDP",
            target=target,
            status=ChannelStatus.CLOSED,
            detail=f"the OS reported ICMP port-unreachable — nothing is listening on the receiver port; {remediation}",
        )
    return ChannelProbe(
        channel="Network Gamepad UDP",
        target=target,
        status=ChannelStatus.OPEN,
        detail="the port accepted the probe datagram",
    )


async def probe_native_mcp(native: NativeMCPClient) -> ChannelProbe:
    """Probe the built-in MCP server over its Streamable HTTP transport.

    A read-only tools/list request exercises the whole path at once: HTTP
    reachability, bearer-token validity, and JSON-RPC framing.
    """
    target = native.describe_target()
    try:
        await native.list_tools()
        status = ChannelStatus.OPEN
        detail = "HTTP 200 — bearer token accepted"
    except NativeMCPHTTPError as err:
        # The 401 shape is the documented missing/bogus-token answer: the
        # port is open, only the credential failed — distinct from an
        # unreachable port, so it gets its own status level.
        if err.code == 401:
            status = ChannelStatus.OPEN_UNAUTHORIZED
            detail = f"{err} — `RETROARCH_MCP_TOKEN` is missing or does not match RetroArch's expected token"
        else:
            status = ChannelStatus.OPEN_ERROR
            detail = str(err)
    except (TimeoutError, OSError) as err:
        status = ChannelStatus.CLOSED
        detail = f"{err} — enable the built-in MCP server in RetroArch (`mcp_server_enable = true`; nightly builds only)"
    except ValueError as err:
        # The transport reached the server (a 200 arrived) but the
        # JSON-RPC payload did not match the expected tools/list shape.
        status = ChannelStatus.OPEN
        detail = f"the server answered but the reply shape was unexpected: {err}"
    return ChannelProbe(channel="Built-in MCP HTTP", target=target, status=status, detail=detail)


async def probe_all(
    ra: RetroArchClient,
    pad: RetropadClient,
    native: NativeMCPClient,
    player: int = 0,
) -> list[ChannelProbe]:
    """Probe all three RetroArch interfaces concurrently.

    The channels are independent (the NCI client serializes its own
    queries; the HTTP client needs no lock; the gamepad probe uses a
    throwaway socket), so gathering them costs the slowest channel, not
    the sum.
    """
    return list(
        await asyncio.gather(
            probe_nci(ra),
            probe_network_gamepad(pad, player),
            probe_native_mcp(native),
        )
    )


def format_probe_report(probes: list[ChannelProbe]) -> str:
    """Render probe verdicts as the tool's text reply: the open-channel count
    leads so the caller reads the overall verdict at a glance, then one
    labelled entry per channel with its detail on an indented line."""
    open_count = sum(1 for p in probes if p.status is ChannelStatus.OPEN)
    lines = [f"  [{p.status.value}] {p.channel} — {p.target}\n      {p.detail}" for p in probes]
    return f"RetroArch channel probe — {open_count}/{len(probes)} open:\n" + "\n".join(lines)