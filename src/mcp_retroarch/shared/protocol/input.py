# INPUT channel — held controls and the named button/controller operations
# ─────────────────────────────────────────────────────────────────────────
# Both transports answer `INPUT` with the same facts — what a player's own
# controller holds — so the held-control model and the operations composed
# from the channel's `show`/`set`/`release` live here; each client keeps
# only its transport for those three.

from dataclasses import dataclass

from mcp_retroarch.shared.protocol.retropad import canonical_button_name

# One stick as the channel names it: its two axis controls, X then Y.
STICK_AXIS_CONTROLS: dict[str, tuple[str, str]] = {
    "left": ("left_x", "left_y"),
    "right": ("right_x", "right_y"),
}


@dataclass
class InputHeld:
    """One `INPUT` row: what a player's controller holds right now.

    `buttons` are the controls held; `axes` keep the wire's `name=value`
    tokens. Both fields read `none` on the wire and arrive empty here.
    """

    player: str
    buttons: tuple[str, ...]
    axes: tuple[str, ...]


class InputControlMixin:
    """Named button and controller operations over the INPUT channel, shared by
    both clients: button names go through the shared RetroPad naming surface,
    sticks through the channel's axis controls.

    Each client implements `input_show`/`input_set`/`input_release` over its own
    transport; everything here composes those three.
    """

    async def input_show(self, player: int | None = None) -> InputHeld:
        """The transport's read of what a player holds — contract for the operations below."""
        raise NotImplementedError

    async def input_set(self, player: int, control: str, value: int) -> InputHeld:
        """The transport's hold/let-go of one control or `+`-joined controls."""
        raise NotImplementedError

    async def input_release(self, player: int | None = None) -> InputHeld:
        """The transport's let-go of everything held."""
        raise NotImplementedError

    async def button_press(self, buttons: list[str], player: int) -> InputHeld:
        """Hold each named button for the player — aliases like `ps:x` resolve to
        their RetroPad name, and several names ride one `+`-joined control.
        """
        return await self.input_set(player, _button_control(buttons), 1)

    async def button_release(self, buttons: list[str], player: int) -> InputHeld:
        """Let go of each named button the player holds."""
        return await self.input_set(player, _button_control(buttons), 0)

    async def controller_set_analog(self, stick: str, x: int, y: int, player: int) -> InputHeld:
        """Put one stick's two axes at (x, y), each -32768..32767; 0, 0 centers it."""
        axes = STICK_AXIS_CONTROLS.get(stick)
        if axes is None:
            valid = ", ".join(STICK_AXIS_CONTROLS)
            raise ValueError(f'unknown stick "{stick}" — expected one of: {valid}')
        await self.input_set(player, axes[0], x)
        return await self.input_set(player, axes[1], y)


def _button_control(buttons: list[str]) -> str:
    """The channel's `control` string for the named buttons — resolved, rejected
    on an unknown name, and joined the way the channel takes several controls.
    """
    if not buttons:
        raise ValueError("no buttons given")
    return "+".join(canonical_button_name(name) for name in buttons)
