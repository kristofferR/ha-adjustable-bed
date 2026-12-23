"""Flex Remote 2.1 (19) A104 and Aireloom Remote 2.1 (19) corrected A117.

Each report establishes both key formats, aggregate masks, LED feedback,
CSS Range and the DIS read order. The apps leave ATT write mode to Android.
The layouts, information strings, initial LEDs, changes on the first press,
status values, timing of replies and link loss are synthetic. A shared LED
is a movement-group indicator, not proof that a lock engaged. Neither app
reports motor position or acknowledges individual presses.
"""

from collections import deque

from scripts.wire_calls import method, set_value

from . import Notify, Recipe, Route

BED_TYPES = ("flex_remote", "aireloom_remote")
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_CSS = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE_RX = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_VALUES = {
    f"0000{short}-0000-1000-8000-00805f9b34fb": value
    for short, value in (
        ("2a29", b"Wire"),
        ("2a24", b"Bench"),
        ("2a25", b""),
        ("2a27", b"H1"),
        ("2a26", b"F2"),
        ("2a28", b"S3"),
    )
}
_SOCKET, _LIGHT, _LOCK = 0x200, 0x20000, 0x08000000
_GROUP = 0x04000000
_AXES = {1, 2, 4, 8, 5, 6, 9, 10}
_KEYS = _AXES | {0, 0x55, 0xAA, _SOCKET, _LIGHT, _LOCK}
_UNSUPPORTED = {
    **{f"head_{action}": "Head" for action in ("up", "down", "stop")},
    **{f"feet_{action}": "Feet" for action in ("up", "down", "stop")},
    "preset_flat": "Flat",
    "memory_recall_1": "Memory",
    "memory_program_1": "Memory",
}


class FlexRemote:
    loss_deadline_ms = 97  # First refresh follows the press, then the next tick is 90 ms later.

    def __init__(self, *, aireloom: bool, k1: bool, css: bool, reads: list[str]) -> None:
        self.aireloom, self.k1 = aireloom, k1
        self.held = 0
        self.lost_mask = 0
        self.indicators = _LIGHT if aireloom else 0
        self.setup = [("subscribe", _RANGE_RX), ("write", _RANGE)] if css else []
        self.setup.append(("subscribe", _LED))
        # Initial DIS read peeks at the first entry before the queue consumes it.
        self.setup.extend(("read", char) for char in reads[:1] + reads)
        self.pending = deque(self.setup)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_mask, self.held = self.held, 0
            self.pending = deque(self.setup)
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError(f"expected Flex setup operation {self.pending[0]}")
            if uuid == _RANGE:
                if data != b"\x01\x02":
                    raise ValueError("expected CSS Range request")
                notify(_RANGE_RX, b"\x01\x03\xf4" if self.aireloom else b"\x01\x03\xfe")
            elif uuid == _LED:
                if self.aireloom and self.indicators == _LIGHT:
                    self._led(notify, 11, bytes.fromhex("020000020000"))
                elif not self.aireloom and not self.indicators:
                    self._led(notify, 11, bytes.fromhex("02060406a5"))
                else:
                    self._snapshot(notify)
            self.pending.popleft()
            if action == "read":
                return _VALUES[uuid]
        elif action == "before":
            if self.held:
                raise ValueError("missing Flex zero release")
        elif action == "write" and uuid == _WRITE:
            self._press(self._mask(data), notify)
        else:
            raise ValueError(f"unexpected Flex {action} on {uuid}")
        return b""

    def _mask(self, data: bytes) -> int:
        if self.k1 and len(data) == 6 and data[:2] == b"\x04\x02":
            return int.from_bytes(data[2:], "big")
        if (
            not self.k1
            and len(data) == 8
            and data[:3] == b"\xe5\xfe\x16"
            and sum(data) & 0xFF == 0xFF
        ):
            return int.from_bytes(data[3:7], "big")
        raise ValueError("invalid Flex key format or checksum")

    def _led(self, notify: Notify, opcode: int, body: bytes) -> None:
        size = len(body)
        header = bytes((size, opcode)) if self.k1 else bytes((0xE1 + size, 0xFE, opcode))
        notify(_LED, header + body)

    def _snapshot(self, notify: Notify) -> None:
        word = self.indicators.to_bytes(4, "big")
        self._led(notify, 11, word + word + b"\x81")

    def _press(self, mask: int, notify: Notify) -> None:
        if mask not in _KEYS:
            raise ValueError("unknown Flex key mask")
        if self.held == mask:
            return
        # Each tick replaces the complete movement mask. A hold can reverse
        # direction without an idle tick, but accessories require a release.
        if self.held and mask and not (self.held in _AXES and mask in _AXES):
            raise ValueError("Flex key changed without release")
        self.held = mask
        if mask == _LOCK:
            self.indicators ^= _GROUP
            self._snapshot(notify)
        elif mask in (_LIGHT, _SOCKET):
            self.indicators ^= mask
            if mask == _LIGHT:
                opcode = 6 if self.indicators & _LIGHT else 7
            else:
                opcode = 8 if self.indicators & _SOCKET else 9
            self._led(notify, opcode, mask.to_bytes(3, "big"))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_mask == 1
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return (
                "The link dropped with Back up held. The next refresh cannot use this connection."
            )
        label = _UNSUPPORTED.get(name)
        if (
            not declared
            and label
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {label}."
        ):
            if label in ("Head", "Feet"):
                return "The screen has Back and Legs controls, without separate Head or Feet keys."
            return "Both layouts have held All down, with no automatic Flat or memory key."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    descriptors = route.layout.get("descriptors", {})
    default = properties.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    aireloom = route.bed_type == "aireloom_remote"

    def channel(service: str, tx: str, rx: str) -> bool:
        chars = services.get(service, ())
        modes = {"write", "write-without-response"}.intersection(properties.get(tx, default))
        return (
            chars.count(tx) == chars.count(rx) == 1
            and (bool(modes) if aireloom else len(modes) == 1)
            and {"notify", "indicate"}.intersection(properties.get(rx, default)) == {"notify"}
            and descriptors.get(rx, ()).count(_CCCD) == 1
        )

    if not channel(_SERVICE, _WRITE, _LED) or services[_SERVICE].count(_MARKER) > 1:
        return None
    css = channel(_CSS, _RANGE, _RANGE_RX)
    reads = [
        char
        for char in _VALUES
        if services.get(_DIS, ()).count(char) == 1 and "read" in properties.get(char, default)
    ]
    receiver = FlexRemote(aireloom=aireloom, k1=_MARKER in services[_SERVICE], css=css, reads=reads)
    brand = "aireloom" if aireloom else "flex"
    metadata = ["wire_mode", "app_indicators"]
    if css:
        metadata.append("css_range_raw")
    if any(_VALUES[char] for char in reads):
        metadata.append("device_information")
    observed = {
        "back_up": tuple(metadata),
        f"button:{brand}_outlet": ("app_indicators",),
        f"button:{brand}_lock": ("app_indicators", "key_status_raw"),
        f"button:{brand}_light": ("app_indicators",),
        "after_reconnect:legs_down": tuple(metadata),
    }
    extra = {}
    if aireloom:
        extra["light:already_on"] = method("lights_on")
        extra["outlet:already_off"] = set_value("switch", "aireloom_outlet", False)
        extra["outlet:on_after_off"] = set_value("switch", "aireloom_outlet", True)
    extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
    extra["after_reconnect:legs_down"] = method("move_legs_down")
    return Recipe(
        receiver, observe_after=observed, extra=extra, renew=(1200, 800), loss_after_ms=50
    )
