"""Scott Living 1.0.2 (25), com.keeson.scottlivingrelease, P1 layouts A/B/C.

The frozen command table, QUERY-1..5 and PARSER-1..4 cover one GATT link.
A click sends one key. A hold ends by ceasing 100 ms refreshes, with no
release packet. Names, GATT properties, timer cycling, sample timing and
link loss are synthetic. The graphic reports no angle or light state.
"""

from __future__ import annotations

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_TX = "0000ffe9" + _BT
_RX = "0000ffe4" + _BT
_MOTION = {1, 2, 4, 8, 16, 32}
_TIMER = 512
_A = {1, 2, 4, 8, 4096, 8192, 16384, 134217728}
_B = _A | {_TIMER, 1024, 2048, 32768, 131072}
_KEYS = {"A": _A, "B": _B, "C": _B | {16, 32, 65536, 1073741824}}
_REJECTIONS = {
    "stop_wake_routine": "This bed's alarm cannot be dismissed from Home Assistant",
    "sync_clock": "This bed has no clock",
    "rename_device": "This bed cannot be renamed",
}


def _query(name: str) -> bytes:
    # For the five ASCII examples the app's decimal round trip recovers the
    # original text. Apply its single underflow correction and Java hex width.
    suffix = name[-8:] if len(name) >= 8 else ""
    text = f"7D0E00{suffix}AB54"
    check = 255 - sum(bytes.fromhex(text))
    if check < 0:
        check += 256
    return f"{text}{check & 0xFFFFFFFF:x}".encode("ascii")


class ScottLiving:
    def __init__(self, layout: str, name: str, *, outliers: bool = False) -> None:
        self.layout = layout
        self.query = _query(name)
        self.outliers = outliers
        self.timer = 0
        self.subscribed_at: int | None = None
        self.queried = False
        self.gesture: tuple[int, int] | None = None

    def _report(self, notify: Notify) -> None:
        # The B/C parser maps 60/120/180 seconds to graphics labelled 10/20/30.
        raw = bytes(9) + (60000 * self.timer).to_bytes(4, "little") + bytes((0, self.timer == 1))
        notify(_RX, raw + bytes([~sum(raw) & 255]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.gesture = self.subscribed_at = None
            self.queried = False
        elif action == "subscribe" and uuid == _RX and self.subscribed_at is None:
            self.subscribed_at = now_ms
        elif action == "before":
            self.gesture = None
        elif action != "write" or uuid != _TX or self.subscribed_at is None:
            raise ValueError("Scott Living expects FFE4 subscription and FFE9 writes")
        elif not self.queried:
            if data != self.query or now_ms - self.subscribed_at < 100:
                raise ValueError("wrong or premature Scott Living startup query")
            self.queried = True
            self._report(notify)
        elif (
            len(data) != 9 or data[:3] != b"\xe6\xfe\x16" or data[7] != 1 or sum(data) % 256 != 255
        ):
            raise ValueError("invalid Scott Living P1 frame")
        else:
            key = int.from_bytes(data[3:7], "little")
            if key not in _KEYS[self.layout]:
                raise ValueError(f"no Scott Living {self.layout} key {key}")
            if self.gesture is not None:
                prev, last = self.gesture
                if prev in _MOTION and (key != prev or now_ms - last < 100):
                    raise ValueError("invalid Scott Living gesture refresh")
            self.gesture = key, now_ms
            if key == _TIMER:
                self.timer = (self.timer + 1) % 4
                self._report(notify)
                if self.outliers:
                    # PARSER-2 and -4 both leave the latest indicator unchanged.
                    notify(_RX, bytes.fromhex("000000000000000000c027090000000f"))
                    notify(_RX, bytes.fromhex("00000000000000000018fcffff00806d"))
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ValueError":
            return None
        if (
            self.layout in {"A", "B"}
            and name in {"tilt_up", "tilt_down"}
            and detail == f"This bed model has no '{name}' control"
        ):
            return "Only the 17-button C remote has head tilt."
        if _REJECTIONS.get(name) == detail:
            return "The three Scott Living remotes have no wake routine, clock or rename action."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    layout = route.entry_data.get("product_type", "A")
    name = route.entry_data.get("ble_device_name")
    if (
        route.bed_type != "scott_living"
        or route.variant is not None
        or layout not in _KEYS
        or not isinstance(name, str)
        or not name.startswith("base")
        or _TX not in services.get("0000ffe5" + _BT, ())
        or _RX not in services.get("0000ffe0" + _BT, ())
        or not {"write", "write-without-response"}.intersection(props.get(_TX, ()))
        or "notify" not in props.get(_RX, ())
    ):
        return None
    loss = route.receiver_options.get("link_loss", False)
    extra = {"stop:after_recall": steps(method("preset_flat"), method("stop_all"))}
    if layout == "B":
        for index in (20, 30, 0):
            extra[f"timer:{index}"] = press("massage_timer")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "tilt_up", 1000)
        extra["after_reconnect:timer"] = press("massage_timer")
    return Recipe(
        ScottLiving(layout, name, outliers=route.receiver_options.get("outliers", False)),
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=155 if loss else None,
    )
