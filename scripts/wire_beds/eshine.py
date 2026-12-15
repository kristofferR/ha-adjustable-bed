"""Eshine E6000 from com.richmat.eshinesleep-1.0.1-2026-11-03-bulk101-188-001.

Source: report and accepted work/report-continuation-001, audit/round002.
E-GATT/E-SESSION/E-WRITE define T0 (compact) and T1 (framed) endpoints,
ExitLimit, and the WRITE/WWR distinction. E-COMMAND/E-GESTURE define opcodes,
refresh and STOP. GATT decoys and virtual timing are synthetic. The report's
generic parser vectors do not establish when an E6000 emits a notification or
how its motor numbers map to physical axes. The injected disconnect retires
the synthetic gesture without establishing physical STOP behavior.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_TRANSPORTS = {
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e": ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", True),
    "0000fee9-0000-1000-8000-00805f9b34fb": ("d44bc439-abfd-45a2-b575-925416129600", False),
}
_MOTION = frozenset(bytes.fromhex("24 25 26 27 3f 40 41 42"))
_STOP = 0x6E
_TAPS = frozenset(bytes.fromhex("31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69"))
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
    loss_deadline_ms = 107  # The second 100 ms refresh fails at write completion.
    loss_write_count = 2

    def __init__(self, writer: str | None, notifier: str, *, compact: bool) -> None:
        self.writer = writer
        self.notifier = notifier
        self.refusal = (
            {"error": "ValueError", "detail": _REFUSAL_DETAIL} if writer is None else None
        )
        self.subscribed = False
        self.ready = False
        self.motion: tuple[int, int] | None = None
        self.lost_moving = False
        self.frames: dict[bytes, int] = {}
        for code in _MOTION | _TAPS | {_STOP, 0}:
            if compact:
                frame = bytes([code])
            else:
                body = bytes([0x6E, 1, 0, code]) if code else bytes.fromhex("6e020100")
                frame = body + bytes([sum(body) & 0xFF])
            self.frames[frame] = code

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.refusal:
            if action != "before":
                raise ValueError("Eshine WWR-only setup must have no GATT traffic")
            return b""
        if action == "before":
            if not self.ready:
                raise ValueError("Eshine requires ExitLimit after subscription")
            if self.motion is not None:
                raise ValueError("Eshine movement crossed a command boundary without STOP")
        elif action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.ready = self.subscribed = False
            self.lost_moving = self.motion is not None and self.motion[0] == 0x24
            self.motion = None
        elif action == "write" and uuid == self.writer and self.subscribed:
            if data not in self.frames:
                raise ValueError(f"unknown Eshine frame {data.hex()}")
            self._accept(self.frames[data], now_ms)
        else:
            raise ValueError("unexpected Eshine GATT operation")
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
        elif code == 0:
            raise ValueError("Eshine sent ExitLimit twice")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_moving
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during head-up refresh. Cleanup could not send STOP."
        if self.refusal is None:
            return None
        if name == "connect" and error == "ValueError" and detail == _REFUSAL_DETAIL:
            return "Eshine 1.0.1 requires WRITE (0x08) to select the command characteristic"
        if (
            name in _ACTIONS
            and error == "ConnectionError"
            and detail == "Eshine write endpoint is not resolved"
        ):
            return "No command characteristic was selected on the WWR-only route"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "eshine" or route.variant is not None:
        return None
    services = route.layout.get("services", {})
    if len(services) != 1:
        return None
    service, chars = next(iter(services.items()))
    transport = _TRANSPORTS.get(service)
    if transport is None:
        return None
    writer, compact = transport
    properties = route.layout.get("properties", {})
    notifier = next((uuid for uuid in chars if "notify" in properties.get(uuid, ())), None)
    writer_properties = properties.get(writer, ())
    if (
        notifier is None
        or writer not in chars
        or not {"write", "write-without-response"}.intersection(writer_properties)
    ):
        return None
    selected_writer = writer if "write" in writer_properties else None
    bed = EshineBed(selected_writer, notifier, compact=compact)
    if route.receiver_options.get("link_loss") is True:
        return Recipe(
            bed,
            renew=(1200, 800),
            loss_after_ms=103,
            extra={
                "fault:link_loss": method("hold_control", "head_up", 1000),
                "after_reconnect:head_down": method("hold_control", "head_down", 250),
            },
        )
    return Recipe(bed, renew=(1200, 800))
