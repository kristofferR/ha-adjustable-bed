"""Older ORE remote, the acknowledged A5 5A route.

No app report covers this entry. See v4.4.2 docs/CONFIGURATION.md and
tests/test_okin_ore.py, the okin_ore rows in the v5.0.0b5/b6 snapshots and
tests/test_okin_ore_vectors.py for the frame format. Glideaway Motion is separate.
The key latch checks the observed HA press/release order. Deadlines and
loss during release are synthetic. There is no feedback or position model.
"""

from scripts.wire_calls import cover, method, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "00001000-0000-1000-8000-00805f9b34fb"
_WRITE = "00001001-0000-1000-8000-00805f9b34fb"
_TAPS = {0x20, 0x21, 0x30, 0x31, 0x70, 0x71, 0x80, 0x81, 0x82, 0x96, 0x97}


class Ore:
    # The default tap submits its STOP as soon as the first write completes.
    loss_write_count = 2
    loss_deadline_ms = 14

    def __init__(self) -> None:
        self.held: int | None = None
        self.interrupted: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("ORE command ended without STOP")
        elif action == "disconnect":
            self.interrupted, self.held = self.held, None
        elif action == "write" and uuid == _WRITE:
            if len(data) != 7 or data[:2] != b"\xa5\x5a" or data[3:6] != b"\0\0\x20":
                raise ValueError("invalid ORE envelope")
            if sum(data[2:]) & 0xFF != 0xFF:
                raise ValueError("invalid ORE checksum")
            key = data[6]
            if key == 0:
                self.held = None
            elif self.held is not None and key != self.held:
                raise ValueError("ORE key changed before STOP")
            elif 1 <= key <= 8 or 0x60 <= key <= 0x66:
                self.held = key
            elif key not in _TAPS:
                raise ValueError(f"unknown ORE key {key:02x}")
        else:
            raise ValueError(f"unexpected ORE {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in {"memory_program_1", "memory_program_2"}
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support saving memory presets."
        ):
            return "The legacy ORE profile supports recall for slots 1 and 2 but no save command."
        if (
            declared
            and name == "fault:link_loss"
            and self.interrupted == 0x05
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The synthetic disconnect interrupts STOP after the back-up tap was delivered."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_ore"
        or route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or "write" not in props.get(_WRITE, props.get("*", ("write",)))
    ):
        return None
    tap = cover("back", "open")
    return Recipe(
        Ore(),
        finite=FiniteProbe(tap, expire_ms=5, stop_ms=3),
        loss_after_ms=10,
        extra={
            "fault:link_loss": tap,
            "after_reconnect:back_up": tap,
            "probe:head_massage_toggle": steps(
                method("massage_head_up"), method("massage_head_up"), method("massage_head_toggle")
            ),
        },
    )
