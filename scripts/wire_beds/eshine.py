"""Eshine E6000 (com.richmat.eshinesleep 1.0.1), compact T0.

The frozen E-GATT, E-SESSION and E-WRITE findings define endpoint selection
and ExitLimit. E-COMMAND and E-GESTURE define opcodes, refresh and STOP.
The modeled light state and timer deadline are synthetic. The report has
generic notification parser vectors but no E6000 exchange proving when it
emits those reports or how motor numbers map to physical axes.
"""

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MOTION = frozenset(bytes.fromhex("24 25 26 27 3f 40 41 42"))
_STOP = 0x6E
_TIMERS = {0x5F: 10, 0x63: 20, 0x61: 30}
_TAPS = frozenset(bytes.fromhex("31 45 46 48 4c 4e 66 69"))
_REFUSAL_DETAIL = "Eshine requires exactly one complete supported write/notify endpoint"
_ACTIONS = {
    "stop_all",
    "preset_flat",
    "preset_zero_g",
    "preset_anti_snore",
    "lights_toggle",
    "massage_off",
    "massage_mode_step",
    "massage_timer_10",
    "massage_timer_20",
    "massage_timer_30",
    "button:eshine_save_zero_g",
    "button:eshine_save_anti_snore",
    "button:eshine_massage_head_strength",
    "button:eshine_massage_foot_strength",
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "legs", "feet", "lumbar", "pillow")
        for action in ("up", "down", "stop")
    ),
    *(
        f"hold_{axis}_{action}"
        for axis in ("head", "feet", "lumbar", "pillow")
        for action in ("up", "down")
    ),
    *(
        f"cover:{axis}_{action}"
        for axis in ("head", "feet", "lumbar", "pillow")
        for action in ("open", "close", "stop")
    ),
    *(
        f"stop:{axis}_{action}"
        for axis in ("head", "feet", "lumbar", "pillow")
        for action in ("open", "close")
    ),
}


class EshineBed:
    def __init__(self, *, missing_write: bool) -> None:
        self.refusal = {"error": "ValueError", "detail": _REFUSAL_DETAIL} if missing_write else None
        self.subscribed = False
        self.ready = False
        self.motion: tuple[int, int] | None = None
        self.light_on = False
        self.massage_deadline_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.refusal:
            if action != "before":
                raise ValueError("Eshine WWR-only setup must have no GATT traffic")
            return b""
        if self.massage_deadline_ms is not None and now_ms >= self.massage_deadline_ms:
            self.massage_deadline_ms = None
        if action == "before":
            if not self.ready:
                raise ValueError("Eshine requires ExitLimit after subscription")
            if self.motion is not None:
                raise ValueError("Eshine movement crossed a command boundary without STOP")
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.ready = self.subscribed = False
            self.motion = None
        elif action == "write" and uuid == _WRITE and self.subscribed and len(data) == 1:
            self._accept(data[0], now_ms)
        else:
            raise ValueError("unexpected Eshine T0 GATT operation")
        return b""

    def _accept(self, code: int, now_ms: int) -> None:
        if not self.ready:
            if code != 0x00:
                raise ValueError("Eshine requires ExitLimit before controls")
            self.ready = True
        elif code == _STOP:
            self.motion = None
        elif code in _MOTION:
            if self.motion is not None and self.motion != (code, now_ms - 100):
                raise ValueError("Eshine requires 100 ms refreshes of the same motor until STOP")
            self.motion = (code, now_ms)
        elif self.motion is not None:
            raise ValueError("Eshine requires STOP before another control")
        elif code == 0x3C:
            self.light_on = not self.light_on
        elif code in _TIMERS:
            self.massage_deadline_ms = now_ms + _TIMERS[code] * 60_000
        elif code == 0x5E:
            self.massage_deadline_ms = None
        elif code not in _TAPS:
            raise ValueError(f"unknown Eshine T0 opcode {code:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal is None:
            return None
        if name == "connect" and error == "ValueError" and detail == _REFUSAL_DETAIL:
            return "Eshine 1.0.1 requires WRITE (0x08) to select the T0 writer"
        if (
            name in _ACTIONS
            and error == "ConnectionError"
            and detail == "Eshine write endpoint is not resolved"
        ):
            return "No T0 writer was selected on the WWR-only route"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "eshine" or route.variant is not None:
        return None
    if route.layout.get("services") != {_SERVICE: [_WRITE, _NOTIFY]}:
        return None
    properties = route.layout.get("properties", {})
    writer = properties.get(_WRITE, ())
    if "notify" not in properties.get(_NOTIFY, ()) or not {
        "write",
        "write-without-response",
    }.intersection(writer):
        return None
    return Recipe(EshineBed(missing_write="write" not in writer), renew=(1200, 800))
