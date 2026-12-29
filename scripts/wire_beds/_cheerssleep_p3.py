"""CheersSleep 2.9.0 P3 receiver built from N001–N113 and the status layouts.

Initial values and changes between queries are synthetic. The receiver does not
send a travel report because these models have no position feedback.
"""

from collections.abc import Mapping

from scripts import wire_calls
from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route, gatt_properties

SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
FALLBACK = (
    "00003587-0000-1000-8000-00805f9b34fb",
    "00003588-0000-1000-8000-00805f9b34fb",
    "00003589-0000-1000-8000-00805f9b34fb",
)

_MOTION = {
    288: {0x10, 0x20},
    289: {1, 2, 4, 8, 0x10, 0x20},
    290: {1, 2, 4, 8, 0x10, 0x20, 0x15, 0x2A},
    291: {1, 2, 4, 8, 0x10, 0x20, 0x15, 0x2A},
    292: {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80},
    293: {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80},
    294: {4, 8, 0x40, 0x80, 0x44, 0x88, *(0x40000000 | n for n in (1, 2, 0x40, 0x80, 0x41, 0x82))},
    295: {1, 2, 4, 8, 0x10, 0x20, 0x15, 0x2A},
    296: {1, 2, 4, 8, 5, 10},
    297: {1, 2, 4, 8, 5, 10},
}
_CYCLE = {291, 292, 294, 295, 296}
_RGB = {288, 289, 293}
_VIBRATION = {0x200000: 1, 0x400000: 2, 0x10000000: 0}
_SONIC = {0x303, 0xC03, 0x3C, 0xCC, 0x30C, 0xC0C}
_TRACK = {0x0F, 0x33, 0xC3}
_ZERO = bytes.fromhex("ee01050000000000c0")
_SETTINGS_STOP = bytes.fromhex("ee0205aa00000000c0")


class CheersSleepP3:
    def __init__(self, model: int, tx: str = TX, rx: str = RX) -> None:
        self.model = model
        self.tx, self.rx = tx, rx
        self.subscribed = False
        self.motor: int | None = None
        self.last_motion: int | None = None
        self.sonic_sent_at: int | None = None
        self.track_at: int | None = None
        self.track_pending = False
        self.burst_frame: bytes | None = None
        self.burst_count = self.releases = 0
        self.light = self.foot_light = True
        self.rgb = bytes.fromhex("112233")
        self.brightness = 50
        self.bt_session = False
        self.sonic_mode = 0
        self.vibration = [2, 3, 2]
        self.audio = [50, 70, 60]
        self.saved: set[tuple[int, int]] = set()
        self.recalled: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motor is not None:
                raise ValueError("P3 motor action ended without release")
            if self.burst_frame is not None:
                raise ValueError("P3 setting burst ended without three releases")
        elif action == "disconnect":
            if self.motor is not None or self.track_pending or self.sonic_sent_at is not None:
                raise ValueError("P3 disconnected with a held key")
            self.subscribed = False
        elif action == "subscribe" and uuid == self.rx:
            self.subscribed = True
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected P3 GATT operation {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        if data == _ZERO:
            if self.sonic_sent_at is not None and now >= self.sonic_sent_at + 120:
                self.sonic_sent_at = None
            elif self.track_pending and self.track_at is not None and now >= self.track_at + 120:
                self.track_pending = False
            else:
                self.motor, self.last_motion = None, None
            return
        if data == _SETTINGS_STOP:
            if self.burst_count != 3 or self.burst_frame is None:
                raise ValueError("P3 setting released before three submissions")
            self.releases += 1
            if self.releases == 3:
                self.burst_frame = None
                self.burst_count = self.releases = 0
            return
        if data == self.burst_frame and self.burst_count < 3:
            self.burst_count += 1
            return
        if self.burst_frame is not None:
            raise ValueError("P3 setting burst replaced before its release")
        if data == bytes.fromhex("eeb00100c0") and self.model not in (288, 293):
            if self.model == 289 or self.model in _CYCLE:
                notify(self.rx, bytes((0xEE, 0xB0, 0, 0, 0, 0, *self.vibration, self.foot_light)))
            return
        if data == bytes.fromhex("eed00100c0") and self.model in _RGB:
            self._status(notify)
            return
        if len(data) != 9 or data[0] != 0xEE or data[2] != 5 or data[7:] != b"\x00\xc0":
            raise ValueError(f"Invalid P3 frame {data.hex()}")
        if data[1] == 1:
            self._key(int.from_bytes(data[3:7], "little"), data, now)
        elif data[1] == 2:
            self._setting(*data[3:7], data=data)
        else:
            raise ValueError("Unknown P3 frame type")

    def _status(self, notify: Notify) -> None:
        levels = 0x22 if self.bt_session else 0x23
        flags = 1 | (0x10 if self.bt_session else 0)
        notify(
            self.rx,
            b"\xee\xd0\x00\x00"
            + self.rgb
            + bytes(
                (self.brightness, flags, *self.audio, self.sonic_mode, levels, 0, 0, self.light)
            ),
        )

    def _begin_burst(self, frame: bytes) -> None:
        self.burst_frame, self.burst_count = frame, 1

    def _key(self, word: int, data: bytes, now: int) -> None:
        if word in _MOTION[self.model]:
            if self.motor is not None and (
                self.motor != word or self.last_motion is not None and now < self.last_motion + 100
            ):
                raise ValueError("P3 motion replaced without release or refreshed too early")
            self.motor, self.last_motion = word, now
            return
        if self.model != 288 and word in (
            {0x08000000, 0x48000000} if self.model == 294 else {0x08000000}
        ):
            return
        bare = word & ~0x40000000 if self.model == 294 else word
        if self.model in _CYCLE and bare in _VIBRATION:
            i = _VIBRATION[bare]
            self.vibration[i] = (
                (self.vibration[i] % 3 + 1) if i == 0 else (self.vibration[i] + 1) % 4
            )
        elif self.model == 293 and word in _SONIC:
            self.sonic_sent_at = now
            if word == 0xC0C:
                self.bt_session = not self.bt_session
                self.sonic_mode = 0
            elif word in (0xCC, 0x30C):
                self.sonic_mode = 1 if word == 0xCC else 2
            elif word == 0x3C:
                self.sonic_mode = 0
        elif self.model == 293 and word in _TRACK:
            if self.track_at is not None and now < self.track_at + 400:
                raise ValueError("P3 track key sent inside the shared cooldown")
            self.track_at, self.track_pending = now, True
        elif self.model == 293 and word == 0x20000:
            self.light = not self.light
            self._begin_burst(data)
        elif self.model != 293 or word not in (0x8000, 0x4000, 0x1000):
            raise ValueError(f"Unsupported P3 key {word:08x} for model {self.model}")

    def _setting(self, op: int, a: int, b: int, c: int, *, data: bytes) -> None:
        slots = 1 if self.model == 289 else 2 if self.model in _CYCLE | {293} else 0
        if (
            op in (6, 8)
            and 1 <= a <= slots
            and b in (0, 1)
            and (not b or self.model == 294)
            and not c
        ):
            if op == 6:
                self.saved.add((b, a))
            else:
                self.recalled = (b, a) if (b, a) in self.saved else None
        elif op == 4 and not (b or c):
            if a == 1 and self.model in (288, 289):
                self.light = not self.light
            elif a == 2 and self.model == 289:
                self.foot_light = not self.foot_light
            elif not (a == 1 and self.model in _CYCLE or a in (1, 2) and self.model == 293):
                raise ValueError("Unsupported P3 light selector")
        elif op == 5 and self.model in _RGB and self.light:
            self.rgb = bytes((a, b, c))
            if self.model == 293:
                self._begin_burst(data)
        elif op == 10 and a <= 100 and not (b or c) and self.model in _RGB and self.light:
            self.brightness = a
            if self.model == 293:
                self._begin_burst(data)
        elif self.model == 293 and op == 11 and a in (1, 2, 3) and b <= 100 and not c:
            self.audio[a - 1] = b
            self._begin_burst(data)
        else:
            raise ValueError(f"Unsupported P3 setting {op:02x} for model {self.model}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    key = str(route.entry_data.get("product_type"))
    if (
        route.bed_type != "cheerssleep"
        or route.variant is not None
        or not key.isdecimal()
        or (model := int(key)) not in _MOTION
    ):
        return None
    assignments: Mapping[str, list[str]] = route.layout.get("services", {})
    service, tx, rx = FALLBACK if FALLBACK[0] in assignments else (SERVICE, TX, RX)
    if not {tx, rx}.issubset(assignments.get(service, ())):
        return None
    if "write" not in gatt_properties(route.layout, tx) or "notify" not in gatt_properties(
        route.layout, rx
    ):
        return None
    extra: dict[str, wire_calls.Description] = {}
    if model in _RGB:
        extra["light:color_while_lit"] = steps(
            method("lights_on"), method("set_light_color", (17, 34, 51))
        )
        extra["light:brightness_while_lit"] = method("set_light_level", 100)
        extra["light:minimum_while_lit"] = {
            "service": "cheerssleep.request",
            "data": {"operation": "light_brightness", "value": 0},
        }
        extra["light:readback"] = method("async_refresh_diagnostics")
    if model == 289:
        extra["light:foot_off"] = method("set_secondary_light", False)
        extra["light:foot_on"] = method("set_secondary_light", True)
    if model == 293:
        extra["speaker:volume"] = method("set_level", "volume", 37)
        extra["speaker:previous"] = method("music_action", "previous_track")
        extra["speaker:next"] = method("music_action", "next_track")
        extra["sonic:short_mode_press"] = method("hold_control", "sonic_switch", 250)
    if model == 294:

        def right(name: str, *args: object) -> wire_calls.Description:
            return {**method(name, *args), "side": "right"}

        for control in ("back", "legs", "all"):
            for direction in ("up", "down"):
                extra[f"right:{control}_{direction}"] = right(
                    "hold_control", f"{control}_{direction}", 350
                )
        extra["right:flat"] = right("preset_flat")
        for slot in (1, 2):
            extra[f"right:save_{slot}"] = right("program_memory_confirmed", slot)
            extra[f"right:recall_{slot}"] = right("preset_memory", slot)
        for action in ("head", "foot", "mode"):
            extra[f"right:massage_{action}"] = right("massage_action", action)
    return Recipe(
        CheersSleepP3(model, tx, rx),
        extra=extra,
        renew=(1250, 750),
        lease_control="storage_lift_up"
        if model in (288, 289)
        else "left_back_up"
        if model in (290, 291)
        else "back_up",
    )
