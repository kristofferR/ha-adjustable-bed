"""Vispring Remote 2.1 (19), de.dewertokin.vispring.remote, A106 E06–E12.

The report gives both key encodings, the setup queue and the LED and Range
parsers. The GATT properties, identity, indicator changes on accessory presses,
reply timing and link loss are synthetic. The indicators are diagnostics only.
The Vispring guide in docs/beds/okin-nframe.md specifies HA's release schedule.
"""

from __future__ import annotations

from collections import deque

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route

_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_KEY = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_SELECTOR = "00001721-0000-1000-8000-00805f9b34fb"
_CSS = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_INFO = {
    f"0000{short}-0000-1000-8000-00805f9b34fb": value
    for short, value in (
        ("2a29", b"Fixture"),
        ("2a24", b"Model A"),
        ("2a25", b"Example"),
        ("2a27", b"1"),
        ("2a26", b"2"),
        ("2a28", b"3"),
    )
}
# Snapshot with optional status, clear the socket indicator, then toggle the light bit.
_INDICATORS = {
    0x200: ("e9fe0b0402020004000200", "090b040202000400020083"),
    0x08000000: ("e5fe0700000200", "040700000200"),
    0x20000: ("e5fe0800020000", "040800020000"),
}
_NO_INFO = {
    "error": "BedNotConnectedError",
    "detail": "Home Assistant could not verify the selected Vispring receiver's Bluetooth "
    "control, notification and device information channels.",
}
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)
_METHODS = {
    f"{axis}_{action}"
    for axis in ("head", "back", "legs", "feet")
    for action in ("up", "down", "stop")
}
_CONTROLS = {
    "stop_all",
    "button:socket",
    "button:lock",
    "button:light",
    *(
        f"{prefix}{axis}_{action}"
        for axis in ("back", "legs", "combined")
        for prefix, actions in (
            ("cover:", ("open", "close", "stop")),
            ("stop:", ("open", "close")),
            ("hold_", ("up", "down")),
        )
        for action in actions
    ),
}
_PROBES = {
    "preset_flat": "Flat",
    "memory_recall_1": "Memory positions",
    "memory_program_1": "Memory programming",
}


class Vispring:
    loss_write_count = 2
    loss_deadline_ms = 180  # Next refresh after loss between the second and third writes.

    def __init__(self, plain: bool, css: bool, info: tuple[str, ...]) -> None:
        self.plain = plain
        self.css = css
        self.refusal = None if info else _NO_INFO
        self.interrupted = False
        self.start = [("subscribe", _RANGE), ("write", _QUERY)] if css else []
        self.start.append(("subscribe", _LED))
        # The first request leaves the DIS queue head in place for the callback.
        self.start.extend(("read", uuid) for uuid in (*info[:1], *info))
        self.pending = deque(self.start)
        self.held = 0
        self.zeros_due = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.refusal and action == "before":
            return b""
        if self.refusal:
            raise ValueError("unreadable Vispring information must fail before GATT activity")
        if action == "disconnect":
            self.interrupted = self.css and self.held == 1
            self.held = self.zeros_due = 0
            self.pending = deque(self.start)
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError(f"expected Vispring setup step {self.pending[0]}")
            if action == "write":
                if data != b"\x01\x02":
                    raise ValueError("invalid Vispring Range request")
                notify(_RANGE, bytes.fromhex("0103d8"))
            self.pending.popleft()
            if action == "read":
                return _INFO[uuid]
        elif action == "before":
            if self.zeros_due:
                raise ValueError("missing Vispring release before the next command")
        elif action == "write" and uuid == _KEY:
            self._key(data, notify)
        else:
            raise ValueError(f"unexpected Vispring {action} on {uuid}")
        return b""

    def _key(self, data: bytes, notify: Notify) -> None:
        if self.plain and len(data) == 6 and data[:2] == b"\x04\x02":
            mask = int.from_bytes(data[2:])
        elif (
            not self.plain
            and len(data) == 8
            and data[:3] == b"\xe5\xfe\x16"
            and sum(data) % 256 == 255
        ):
            mask = int.from_bytes(data[3:7])
        else:
            raise ValueError(f"invalid Vispring key frame {data.hex()}")
        if not mask:
            self.held = 0
            self.zeros_due = max(0, self.zeros_due - 1)
            return
        if mask not in {1, 2, 4, 5, 8, 0x55, 0xAA, *_INDICATORS}:
            raise ValueError(f"unknown Vispring key {mask:x}")
        # K0-11 and K1-11 combine Back up and Legs up within one gesture.
        if self.zeros_due and mask != self.held and {self.held, mask} not in ({1, 5}, {4, 5}):
            raise ValueError("Vispring key changed before release")
        if not self.held and mask in _INDICATORS:
            notify(_LED, bytes.fromhex(_INDICATORS[mask][self.plain]))
        self.held = mask
        self.zeros_due = 11

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal and error == "BedNotConnectedError":
            if name == "connect" and detail == _NO_INFO["detail"]:
                return "The Vispring setup queue requires a readable Device Information field."
            if detail == _DISCONNECTED and name in (_CONTROLS if declared else _METHODS):
                return "Without readable Device Information the key writer never opens."
            return None
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail == _DISCONNECTED
        ):
            return "The link dropped during Back up, before the next refresh and release."
        if (
            not declared
            and error == "ServiceValidationError"
            and name in _PROBES
            and detail == f"Contract Test Bed does not support {_PROBES[name]}."
        ):
            return "A106 has a held All down key and no Flat preset or memory slots."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    descriptors = route.layout.get("descriptors", {})

    def properties(uuid: str) -> set[str]:
        return set(
            props.get(
                uuid,
                props.get("*", ("read", "write", "write-without-response", "notify", "indicate")),
            )
        )

    def pair(service: str, writer: str, reader: str) -> bool:
        chars = services.get(service, ())
        return (
            chars.count(writer) == chars.count(reader) == 1
            and len(properties(writer) & {"write", "write-without-response"}) == 1
            and properties(reader) & {"notify", "indicate"} == {"notify"}
            and descriptors.get(reader, ()).count(_CCCD) == 1
        )

    control = services.get(_CONTROL, ())
    css = _CSS in services
    if (
        route.bed_type != "vispring"
        or not pair(_CONTROL, _KEY, _LED)
        or control.count(_SELECTOR) > 1
        or (css and not pair(_CSS, _QUERY, _RANGE))
    ):
        return None
    dis = services.get(_DIS, ())
    info = tuple(uuid for uuid in _INFO if uuid in dis)
    if not info or any(dis.count(uuid) != 1 for uuid in info):
        return None
    readable = tuple(uuid for uuid in info if "read" in properties(uuid))
    if readable and readable != info:
        return None
    bed = Vispring(_SELECTOR in control, css, readable)
    if bed.refusal:
        return Recipe(bed)

    # Range can arrive before the controller opens diagnostics at the end of DIS.
    observed: dict[str, tuple[str, ...]] = dict.fromkeys(
        ("button:socket", "button:lock", "button:light"), ("led_mask", "status_octet")
    )
    observed["head_up"] = ("frame_format", "css_range")
    extra = {}
    if css:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:light"] = press("light")
        observed["after_reconnect:light"] = ("led_mask", "status_octet", "css_range")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        renew=(1200, 800),
        observe_after=observed,
        extra=extra,
        loss_after_ms=150 if css else None,
    )
