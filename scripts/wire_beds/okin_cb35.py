"""CB.35.22.01, the legacy Sealy Posturematic 1.1.1 receiver.

Use the CB35 section of docs/beds/okin-5a.md, v4.4.2 docs/beds/okin-cb35.md
and the pre-v5 okin_cb35 literals in tests/okin_5a_vectors.py. The 1.1.3
app report covers a separate route. The triple release and motor interrupt
follow the Element observations. The latch checks HA's 45 s policy, without
simulating travel. Fault timing and the trigger and opaque body of the A5 0B
massage sample are synthetic. This route parses no state or angles.
"""

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_WAKE = bytes.fromhex("5a0b00a5")
_MOTORS = {0x00, 0x01, 0x02, 0x03, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B}
_PRESETS = {0x10, 0x11, 0x13, 0x16, 0x17, 0x18, 0x1A, 0x1B}
_MASSAGE = {0x52, 0x59, 0x5A, 0x60, 0x61, 0x62, 0x63, 0x6F}
_LIGHTS = {0x70, 0x71, 0x73, 0x74, 0x80, 0x81}


class CB35:
    loss_write_count = 2
    loss_deadline_ms = 614

    def __init__(self) -> None:
        self.subscribed = False
        self.ready_ms: int | None = None
        self.held: int | None = None
        self.stops = 0
        self.preset_until = 0
        self.interrupted: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None or self.stops:
                raise ValueError("CB35 command ended without three STOPs")
        elif action == "disconnect":
            self.subscribed = False
            self.ready_ms = None
            self.interrupted, self.held = self.held, None
            self.stops = 0
        elif action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "write" and uuid == _WRITE:
            if self.ready_ms is None:
                if data != _WAKE:
                    raise ValueError("missing CB35 wake")
                self.ready_ms = now_ms + 100
            elif now_ms < self.ready_ms:
                raise ValueError("missing CB35 wake delay")
            else:
                self._press(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected CB35 {action} on {uuid}")
        return b""

    def _press(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if len(data) != 7 or data[:5] != b"\x5a\x01\x03\x10\x30" or data[-1] != 0xA5:
            raise ValueError("invalid CB35 frame")
        key = data[5]
        if key == 0x0F:
            if self.held is None and now_ms < self.preset_until:
                raise ValueError("CB35 needs a motor tap to interrupt a running preset")
            self.stops += 1
            if self.stops == 3:
                self.stops = 0
                self.held = None
        elif self.stops or (self.held is not None and self.held != key):
            raise ValueError("CB35 key changed before three STOPs")
        elif key in _MOTORS or key in _PRESETS:
            self.held = key
            self.preset_until = now_ms + 45_000 if key in _PRESETS else 0
        elif key in _MASSAGE:
            if self.subscribed and key in {0x52, 0x5A, 0x6F}:
                notify(_NOTIFY, bytes.fromhex("a50b000000000000"))
        elif key not in _LIGHTS:
            raise ValueError(f"unknown CB35 key {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.interrupted == 0x09
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic disconnect interrupts the hips-down tap before its third pulse."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    if (
        route.bed_type != "okin_cb35"
        or route.variant not in (None, "auto")
        or not {_WRITE, _NOTIFY} <= set(route.layout.get("services", {}).get(_SERVICE, ()))
        or "write-without-response" not in props.get(_WRITE, default)
        or "notify" not in props.get(_NOTIFY, default)
    ):
        return None
    hips = cover("tilt", "close")
    return Recipe(
        CB35(),
        finite=FiniteProbe(cover("head", "open"), expire_ms=500, stop_ms=150),
        loss_after_ms=450,
        extra={
            "probe:flat": method("preset_flat"),
            "probe:interrupt_preset": method("stop_all"),
            "probe:second_stop": method("stop_all"),
            "probe:light_color": method("light_color_change"),
            "probe:brighter": method("light_brightness_up"),
            "probe:dimmer": method("light_brightness_down"),
            "fault:link_loss": hips,
            "after_reconnect:hips_down": hips,
            "probe:massage_on": method("massage_on"),
        },
    )
