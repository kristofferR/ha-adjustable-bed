"""P1 receiver for six ORE comfort-bed apps. Only the iPhone Dynasty Bases app listens to it.

The com.ore reports for okincomfortbed 1.1.6, americanstar 1.0, AvantiBases
1.0.5, sfmc2bedsence 1.1, Dynasty 1.0.2 and maxcoil 1.1.0 (repair 002)
independently establish the same words and timing per selected screen.
Each looks up the last FFE9 and FFE4 across services. The containing
services, ATT modes and link loss in the fixtures are synthetic.

The Android apps enable notifications locally only and discard the bits they
extract from byte 7 of a nine-byte FFE4 value. Dynasty Bases 1.0.1 for iPhone
(com.ore.Dynasty-release) subscribes, needs no FFE4 for its keys, and stops
repeating a held key when byte 7 is 6, 7 or 10. What makes a bed send that is
unknown, so the trigger here is synthetic. No ACK or state report
is reconstructed. We track requests without predicting physical travel,
watchdog behavior or whether firmware applied a command.
"""

from __future__ import annotations

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("keeson",)
_VARIANTS = {
    "okin_comfort_bed",
    "americanstar",
    "avanti_bases",
    "bedsense_bases",
    "dynasty_bases",
    "maxcoil_una",
}
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_AXES = {
    2: ("back", "foot", "combined"),
    3: ("back", "foot", "head"),
    4: ("back", "foot", "waist", "lumbar"),
}
_PRESETS = {1: "zero_g", 2: "flat", 8: "a", 9: "b"}
_LEVELS = {0x10000020: "wave", 0x10000010: "head", 0x11000010: "foot"}
_TIMERS = {0x10000030: 10, 0x10000031: 20, 0x10000032: 30}
_DELAY_MS = 100
# A timer word in the same recorded command picks how the bed ends the hold after it.
_ENDS = {10: 0x0A, 20: 0x07, 30: 0x06}


def _reply(value: int, length: int = 9) -> bytes:
    return bytes(7) + bytes((value,)) + bytes(length - 8)


class OreComfortBed:
    # Two 107 ms ticks and the 100 ms wait before attempting the release.
    loss_deadline_ms = 314

    def __init__(self, app: str, motors: int, writer_service: str, listener: str = "") -> None:
        self.app = app
        self.writer_service = writer_service
        self.listener = listener
        self.ends_with: int | None = None
        self.refreshes = 0
        self.ended = False
        self.motions = {
            1 << (2 * index + direction): (axis, way)
            for index, axis in enumerate(_AXES[motors])
            for direction, way in enumerate(("up", "down"))
        }
        self.motion: tuple[str, str] | None = None
        self.interrupted: tuple[str, str] | None = None
        self.preset: str | None = None
        self.saved: set[str] = set()
        self.light: bool | None = None
        self.levels: dict[str, int] = {}
        self.timer_minutes: int | None = None
        self._since_ms = 0

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if action == "subscribe" and self.listener == service_uuid and uuid == _RX:
            return b""
        if service_uuid != self.writer_service:
            raise ValueError("ORE requires the last FFE9 in discovery order")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None:
                raise ValueError("movement left running at the next command")
            self._since_ms = now_ms
            self.ends_with = None
        elif action == "disconnect":
            self.interrupted = self.motion
            self.motion = self.preset = None
        elif action == "write":
            if uuid != _TX or len(data) != 8 or data[:3] != b"\xe5\xfe\x16":
                raise ValueError("expected an eight-byte E5 FE 16 frame on FFE9")
            if sum(data) % 256 != 255:
                raise ValueError("invalid ORE checksum")
            word = int.from_bytes(data[3:7], "big")
            if self.motion is not None and word and self.motions.get(word) != self.motion:
                raise ValueError("expected the active ORE key or zero release")
            if (self.motion is not None or word not in self.motions) and (
                now_ms - self._since_ms < _DELAY_MS
            ):
                raise ValueError("ORE refresh or single write arrived before 100 ms")
            if self.ended and word:
                raise ValueError("ORE key repeated after the bed ended its hold")
            self._apply(word)
            self._answer_hold(notify)
            self._since_ms = now_ms
        else:
            raise ValueError(f"unexpected ORE operation {action} on {uuid}")
        return b""

    def _answer_hold(self, notify: Notify) -> None:
        self.refreshes = self.refreshes + 1 if self.motion is not None else 0
        self.ended = False
        if self.listener and self.ends_with is not None and self.refreshes == 2:
            for ignored in (_reply(5), _reply(6, 8), _reply(6, 10)):
                notify(_RX, ignored)
        elif self.listener and self.ends_with is not None and self.refreshes == 3:
            notify(_RX, _reply(self.ends_with))
            self.ends_with = None
            self.ended = True

    def _apply(self, word: int) -> None:
        family, value = word >> 24, word & 0x00FFFFFF
        if word == 0:
            self.motion = self.preset = None
        elif word in self.motions:
            self.motion = self.motions[word]
            self.preset = None
        elif family == 0x01 and value in _PRESETS:
            self.motion, self.preset = None, _PRESETS[value]
        elif family == 0x20 and value in _PRESETS:
            self.saved.add(_PRESETS[value])
        elif family == 0x31 and value in (0, 1):
            self.light = bool(value)
        elif word in _TIMERS:
            self.timer_minutes = _TIMERS[word]
            self.ends_with = _ENDS[self.timer_minutes]
        elif (zone := _LEVELS.get(word & ~3)) is not None:
            self.levels[zone] = word & 3
        else:
            raise ValueError(f"unrecognized command word {word:08x} for the selected screen")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.app == "okin_comfort_bed"
            and self.interrupted == ("lumbar", "up")
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic link loss interrupts the 4M lumbar hold before its next refresh."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "keeson" or route.variant is None or route.variant not in _VARIANTS:
        return None
    services = route.layout.get("services", {})
    writers = [service for service, chars in services.items() if _TX in chars]
    listeners = [service for service, chars in services.items() if _RX in chars]
    dynasty = route.variant == "dynasty_bases"
    if not writers or not (listeners or dynasty):
        return None
    if len(writers) > 1 and not route.layout.get("service_scoped"):
        raise ValueError("repeated ORE write UUID requires service-scoped GATT")
    motors = route.entry_data.get("motor_count", 2)
    if motors not in _AXES:
        return None

    extra = {
        f"number:ore_comfort_massage_{zone}={level}": set_value(
            "number", f"ore_comfort_massage_{zone}", level
        )
        for zone in ("head", "foot", "wave")
        for level in (1, 2)
    }
    # Press Start after Stop with three distinct slider levels. MaxCoil's
    # corrected START-2 and START-3 explicitly cover zero-valued preferences.
    maxcoil = route.variant == "maxcoil_una"
    wave, head, foot = (3, 0, 2) if maxcoil else (3, 2, 1)
    extra["massage:stop_then_start"] = steps(
        method("set_massage_level", "wave", wave),
        method("set_massage_level", "head", head),
        method("set_massage_level", "foot", foot),
        method("massage_off"),
        press("ore_comfort_massage_start"),
    )
    if maxcoil:
        extra["massage:zero_wave"] = steps(
            method("set_massage_level", "wave", 0),
            method("set_massage_level", "head", 3),
            method("set_massage_level", "foot", 0),
            press("ore_comfort_massage_start"),
        )

    if dynasty and listeners:
        extra["hold:bed_ends"] = steps(
            *(
                call
                for minutes, move in ((10, "back_up"), (20, "back_down"), (30, "feet_up"))
                for call in (method("set_massage_timer", minutes), method(f"move_{move}"))
            )
        )

    diagnostics = ("app_package", "layout")
    observe = {"read_positions": diagnostics}
    fault = route.variant == "okin_comfort_bed" and motors == 4
    if fault:
        extra["fault:link_loss"] = method("move_lumbar_up")
        extra["after_reconnect:lumbar_up"] = method("move_lumbar_up")
        observe["after_reconnect:lumbar_up"] = diagnostics
    return Recipe(
        OreComfortBed(
            route.variant, motors, writers[-1], listeners[-1] if dynasty and listeners else ""
        ),
        extra=extra,
        observe_after=observe,
        renew=(1200, 800),
        loss_after_ms=155 if fault else None,
    )
