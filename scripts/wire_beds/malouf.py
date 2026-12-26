"""Malouf Base 2.4.3 and Lucid Base 1.3.3, including the September 30 amendments.

com.malouf.bedbase and com.lucid.bedbase number the two families oppositely.
Routing 002 supplies the app gates, selectors and timer paths. Write-mode 001
requires acknowledged writes. Dr Oz Base (com.oz.base 1.0.6, corrected audit)
has its own P1/P2/P3 commands, release sequences and P3 length gate. The two
receiver-only profiles use docs/beds/malouf.md and their pre-v5 frozen vectors.

Light toggles, initial timer buckets, timer cycling, malformed initial reports,
notification timing, retained state across the simulated link loss and GATT
handles are synthetic. Only the OKIN apps report light or massage time. No
motor position, clock readback or application acknowledgement is inferred.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import method, steps, stop

from . import Notify, Recipe, Route

BED_TYPES = ("malouf_app", "malouf_legacy_okin", "malouf_new_okin")

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_CUSTOM = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_WRITERS = {
    "richmat_single": (_UART, _TX),
    "richmat_framed": (_FEE9, "d44bc439-abfd-45a2-b575-925416129600"),
    "okin_legacy": (_FFE5, "0000ffe9-0000-1000-8000-00805f9b34fb"),
    "okin_custom": (_CUSTOM, "62741525-52f9-8864-b1ab-3b3a8d65950b"),
    "okin_new": (_UART, _TX),
}
_REPORTS = {
    "okin_legacy": ("0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe4-0000-1000-8000-00805f9b34fb"),
    "okin_custom": (_CUSTOM, "62741625-52f9-8864-b1ab-3b3a8d65950b"),
    "okin_new": (_UART, "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
}
_ROLE_KEYS = {0x24, 0x25, 0x31, 0x45, 0x46, 0x4C}
_LIGHT = 0x20000
_STATUS_KEYS = {_LIGHT, 0x200, 0x400, 0x800, 0x10000000}
_SETTINGS = (b"\x07\x04", b"\x07\x05", b"\xe7\x80", b"\xed\x80")
_QUERY = b"\x00\xb0"
_PREMIER = "GoodLifePremierBase"
# Only model the app/receiver combinations exercised here. In particular,
# Good Life's All button on Richmat has no matching OKIN dispatch.
_MODELED = {
    ("malouf", "L600"): "okin_new",
    ("malouf", "S750"): "okin_custom",
    ("malouf", "S755"): "richmat_framed",
    ("lucid", "Premium"): "okin_legacy",
    ("lucid", _PREMIER): "richmat_single",
}
_WWR_DETAIL = f"Transport okin_new requires write characteristic {_TX} in service {_UART}"
# Only these L600 probes reach the rejected writer. Unsupported axes, Dual
# and massage-off fail their own model checks before looking at GATT.
_WWR_PROBES = {
    "connect",
    "stop_all",
    "tilt_stop",
    "lumbar_stop",
    "memory_recall_1",
    "memory_program_1",
    "sync_clock",
    "lights_toggle",
    "lights_on",
    "lights_off",
    "massage_toggle",
    "massage_foot_toggle",
    "massage_head_toggle",
    "massage_mode_step",
    *(f"preset_{key}" for key in ("flat", "zero_g", "anti_snore", "tv", "lounge")),
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "feet", "legs")
        for action in ("up", "down", "stop")
    ),
    *(
        f"cover:{axis}_{action}"
        for axis in ("back", "legs")
        for action in ("open", "close", "stop")
    ),
    *(f"stop:{axis}_{action}" for axis in ("back", "legs") for action in ("open", "close")),
}


def _frame(transport: str, key: int, secondary: bool) -> bytes:
    if transport == "richmat_single":
        return bytes([key])
    if transport == "richmat_framed":
        side = int(secondary and key in _ROLE_KEYS)
        return bytes((0x6E, 1, side, key, (0x6F + side + key) & 255))
    if transport == "okin_legacy":
        body = b"\xe6\xfe\x16" + key.to_bytes(4, "little") + b"\x00"
        return body + bytes([~sum(body) & 255])
    word = key.to_bytes(4, "big")
    if transport == "okin_custom":
        return b"\x04\x02" + word + bytes(4)
    return b"\x05\x02" + word + bytes(2)


class MaloufBed:
    """One configured app, physical role and GATT layout per receiver."""

    # The first refresh sees the loss at 150 ms, followed by the release delay.
    loss_deadline_ms = 300

    def __init__(
        self,
        transport: str,
        app: str | None,
        model: str,
        *,
        secondary: bool,
        invalid_initial: bool,
        refused: bool,
    ) -> None:
        self.app = app
        self.model = model
        self.transport = transport
        self.writer = _WRITERS[transport][1]
        self.rx = _REPORTS[transport][1] if app and transport in _REPORTS else None
        self.refusal = {"error": "ValueError", "detail": _WWR_DETAIL} if refused else None
        self.subscribed = False
        self.invalid_initial = invalid_initial
        self.sent_invalid_status = False
        self.light = False
        self.timer = 2 if transport == "okin_legacy" else 1
        self.pending_query = False
        self.motion: tuple[int, int] | None = None
        self.lost_motion = False

        if transport.startswith("richmat"):
            self.stop = 0x6E
            self.moves = {0x24, 0x25, 0x26, 0x27, 0x3F, 0x40, 0x41, 0x42}
            buttons = {0x31, 0x3C, 0x45, 0x46, 0x47, 0x48, 0x4C, 0x4E, 0x58, 0x59, 0x5F, 0x61, 0x63}
            if app != "dr_oz":
                self.moves.update((0x29, 0x2A))
                # Lucid's stored Good Life model exposes only the slot-2 editor.
                buttons.update({0x2C} if model == _PREMIER else {0x2B, 0x2C, 0x2E, 0x2F})
        else:
            self.stop = 0
            self.moves = {1, 2, 4, 8}
            if model not in {"L600", "Premium"}:
                self.moves.update((0x10, 0x20, 0x40, 0x80))
            if model == "Premium":
                self.moves.update((5, 10))
            buttons = {0x1000, 0x2000, 0x4000, 0x8000, 0x8000000, _LIGHT, 0x400, 0x800}
            if app:
                buttons.add(0x10000000)  # Wave
            else:
                self.moves.update((0x50, 0xA0))
                buttons.update((0x800000, 0x1000000, 0x2000000))
            if app != "dr_oz":
                buttons.update((0x200, 0x10000))
                if model in {"S750", "Premium"}:
                    buttons.update((0x40000, 0x80040000))
        self.keys = {_frame(transport, k, secondary): k for k in self.moves | buttons | {self.stop}}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion or self.pending_query:
                raise ValueError("Missing release or status query before next command")
        elif self.refusal:
            raise ValueError("No traffic permitted on the unacknowledged-only endpoint")
        elif action == "disconnect":
            self.lost_motion = self.subscribed and self.motion is not None and self.motion[0] == 2
            self.motion = None
            self.pending_query = self.subscribed = False
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and (not self.rx or self.subscribed):
            self._write(data, now_ms, notify)
        else:
            raise ValueError("Unexpected GATT endpoint or missing subscription")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        key = self.keys.get(data)
        if self.motion and key != self.stop:
            if key != self.motion[0]:
                raise ValueError("Changed movement without STOP")
            if self.app and now_ms - self.motion[1] != 150:
                raise ValueError("Expected 150 ms manual refresh")
        if self.rx and self.transport == "okin_new" and data == _QUERY:
            self.pending_query = False
            self._report(notify)
            return
        if self.pending_query:
            raise ValueError("Expected 00 B0 after light or massage")
        if self.app in {"malouf", "lucid"} and self.rx and data.startswith(_SETTINGS):
            self._setting(data)
            return
        if key is None:
            raise ValueError(f"Invalid {self.transport} command or side: {data.hex()}")
        if key in self.moves:
            self.motion = key, now_ms
        elif key == self.stop:
            self.motion = None
        elif self.rx and key in _STATUS_KEYS:
            if key == _LIGHT:
                self.light = not self.light
            else:
                self.invalid_initial = False
                if key == 0x200:
                    self.timer = (self.timer + 1) % 4
            if self.transport == "okin_new":
                self.pending_query = True
            elif self.transport != "okin_custom" or key == 0x200:
                self._report(notify)

    def _report(self, notify: Notify) -> None:
        assert self.rx
        self.sent_invalid_status |= self.invalid_initial
        if self.transport == "okin_new":
            # PV08 differs from PV07 only at the byte-1 gate. Both light bits are set.
            if self.invalid_initial:
                data = bytes.fromhex("000a000003000000000100000001")
            else:
                bucket = max(0, 2 * self.timer - 1)
                data = bytes((0, 11, 0, 0, bucket, 0, 0, 0, 0, self.light, 0, 0, 0, self.light))
        elif self.transport == "okin_custom":
            data = bytes(10) + bytes([self.timer])
        elif self.app == "dr_oz" and not self.invalid_initial:
            # P3 accepts 16/20 bytes only. n20-20-on also exercises the low-nibble mask.
            data = bytes(18) + bytes((0x40 * self.light, 0x30 | self.timer))
        else:
            # Lucid accepts ten bytes. The same short form is ignored by Dr Oz.
            data = bytes(7) + bytes((0x40 * self.light, self.timer, 0))
        notify(self.rx, data)

    def _setting(self, data: bytes) -> None:
        if self.transport == "okin_new":
            # Both capture instants use 2026. The new format carries only its low byte.
            if len(data) == 9 and data[:3] == b"\x07\x04\xea":
                month, day, weekday, hour, minute, second = data[3:]
                date = datetime(2026, month, day, hour, minute, second)
                if date.isoweekday() % 7 == weekday:
                    return
            if len(data) == 9 and data[:2] == b"\x07\x05":
                days, preset, hour, minute = data[2:6]
                if data[6:] == bytes((0, bool(days), 0)) and days < 128:
                    if days and 1 <= preset <= 6 and hour < 24 and minute < 60:
                        return
                    if (days, preset, hour, minute) == (0, 0xF4, 0, 0):
                        return
        elif sum(data) & 255 == 255:
            if len(data) == 10 and data[:3] == b"\xe7\x80\x01":
                year, month, day, hour, minute, second = data[3:-1]
                datetime(1900 + year, month + 1, day, hour, minute, second)
                return
            if len(data) == 16 and data[:3] == b"\xed\x80\x03" and data[7:15] == bytes(8):
                hour, minute, repeats, preset = data[3:7]
                if (repeats and 13 <= preset <= 18 and hour < 24 and minute < 60) or not any(
                    data[3:7]
                ):
                    return
        raise ValueError("Invalid clock or alarm frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_motion
            and self.transport in {"okin_new", "okin_legacy"}
        ):
            expected = (
                (
                    "BedNotConnectedError",
                    "The bed is not connected. Check that it is powered on and in range, then try again.",
                )
                if self.app == "dr_oz"
                else (
                    "ConnectionError",
                    "Malouf/Lucid app transport requires discovered GATT services",
                )
            )
            if (error, detail) == expected:
                return "The link dropped after head down, before the first refresh and release."
        if not self.app or error != "ValueError":
            return None
        if self.refusal and name in _WWR_PROBES and detail == _WWR_DETAIL:
            return "The L600 writer lacks acknowledged writes (Android write type 2)."
        if declared:
            return None
        if self.model in {"L600", "Premium"} and name in {
            "tilt_up",
            "tilt_down",
            "lumbar_up",
            "lumbar_down",
        }:
            axis = name.split("_")[0]
            if detail == f"Model {self.model} has no {axis} control":
                return f"{self.model} has no {axis} motor."
        if (
            self.model == _PREMIER
            and name in {"memory_recall_1", "memory_program_1"}
            and detail == f"Model {_PREMIER} has no memory slot 1"
        ):
            return "Good Life Premier has no memory slot 1."
        if (
            name == "move_back_legs_up"
            and (self.app == "dr_oz" or self.model in {"L600", "S750"})
            and detail == "This model can combine only back and legs in the same direction"
        ):
            return (
                "Dr Oz All sends no movement."
                if self.app == "dr_oz"
                else "This model has no Dual control."
            )
        if (
            name in {"lights_on", "lights_off"}
            and detail == "Light state is unknown; use the native light toggle"
        ):
            if not self.rx or self.transport == "okin_custom":
                return "Only a light toggle is available without a light feedback channel."
            if self.sent_invalid_status:
                return "The initial malformed status cannot establish the light state."
        if (
            name == "massage_toggle"
            and (not self.rx or self.app == "dr_oz")
            and detail == "This model has no massage timer step control"
        ):
            return "The massage timer listener does not step on this route."
        if (
            name == "massage_off"
            and self.rx
            and detail == "This app profile has no reachable massage-off action"
        ):
            return "The OKIN app has no reachable massage-off command."
        if (
            name == "sync_clock"
            and (not self.rx or self.app == "dr_oz")
            and detail == "This bed has no clock"
        ):
            return "No app clock producer for this transport."
        if (
            name == "preset_lounge"
            and self.model == "Premium"
            and detail == "Lounge preset is unavailable on this model"
        ):
            return "Lucid Premium exposes Read instead of Lounge."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in {None, "auto"}:
        return None
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    entry = route.entry_data
    app = entry.get("malouf_app_profile") if route.bed_type == "malouf_app" else None
    model = entry.get("malouf_app_model", "") if app else ""
    if app == "dr_oz":
        if (
            model != _PREMIER
            or not entry.get("address")
            or entry.get("dr_oz_receiver") != entry["address"]
        ):
            return None
        transport = (
            "richmat_framed"
            if _FEE9 in services
            else "richmat_single"
            if _UART in services
            else "okin_legacy"
        )
    elif app in {"malouf", "lucid"}:
        transport = entry.get("malouf_app_transport", "auto")
        if transport == "auto":
            # The unlabelled receiver selects OKIN. Never combine roles across services.
            matches = [key for key in _REPORTS if _WRITERS[key][0] in services]
            if len(matches) != 1:
                return None
            transport = matches[0]
        if _MODELED.get((app, model)) != transport:
            return None
    elif route.bed_type != "malouf_app":
        transport = "okin_new" if route.bed_type == "malouf_new_okin" else "okin_legacy"
    else:
        return None
    if transport not in _WRITERS:
        return None
    service, writer = _WRITERS[transport]
    if services.get(service, []).count(writer) != 1:
        return None
    if app and transport in _REPORTS:
        service, rx = _REPORTS[transport]
        if services.get(service, []).count(rx) != 1 or "notify" not in properties.get(rx, ()):
            return None
    modes = properties.get(writer, properties.get("*", ()))
    refused = (app, model, transport) == ("malouf", "L600", "okin_new") and modes == [
        "write-without-response"
    ]
    if not refused and "write" not in modes:
        return None
    bed = MaloufBed(
        transport,
        app,
        model,
        secondary=app == "malouf" and entry.get("malouf_app_primary") is False,
        invalid_initial=route.receiver_options.get("invalid_initial_feedback", False),
        refused=refused,
    )
    if refused:
        return Recipe(bed)
    extra = {}
    if route.bed_type in {"malouf_new_okin", "malouf_legacy_okin"}:
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
        extra["cover_stop_after_flat"] = steps(method("preset_flat"), method("move_back_stop"))
        extra["stop_during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
    if model in {"S755", "Premium"} or (app == "lucid" and model == _PREMIER):
        extra["move_back_legs_down"] = method("move_simultaneously", "back", False, "legs", False)
    if app in {"malouf", "lucid"} and bed.rx:
        for key, hour, minute, weekdays in (
            ("sunday", 7, 30, [6]),
            ("next", 3, 0, []),
            ("clear", 0, 0, []),
        ):
            extra[f"alarm:{key}"] = method(
                "configure_clock_alarm",
                enabled=key != "clear",
                weekdays=weekdays,
                hour=hour,
                minute=minute,
                preset="zero_g",
            )
    loss_after_ms = None
    if bed.rx and transport != "okin_custom":
        extra["light:off"] = method("lights_off")
        extra["light:on"] = method("lights_on")
        extra["fault:link_loss"] = method("move_head_down")
        loss_after_ms = 50
        extra["light:reconnect"] = method(
            "lights_off" if transport == "okin_new" else "lights_toggle"
        )
        extra["light:on_again"] = method("lights_on")
    return Recipe(bed, renew=(1200, 800), stop_ms=1450, extra=extra, loss_after_ms=loss_after_ms)
