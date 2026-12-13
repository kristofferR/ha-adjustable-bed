"""CheersSleep v2.7.0 (40), com.cheers.sleep, frozen report E-P1/E-P2/E-NOTIFY.

ANALYSIS.md, vectors.json and the call-site indexes establish command bytes,
selectors and parser fields. The reports below use synthetic initial state and
delivery timing. The app does not establish notification cadence, travel, empty
memory behavior, clock or alarm controls. Its direct speaker callers are in the
report's excluded-paths.json, from before bed audio became part of the project.
"""

from dataclasses import dataclass, field

from scripts import wire_calls
from scripts.wire_beds import Notify, Recipe, Route

_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"

# Model keys in the frozen app's capability matrix.
_LEGACY = {14, 16, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 57}
_STORAGE = {14, 16}
_MAC = {45, 53}
_SIMPLE = {45, 48, 53, 134, 137, 142, 175}
_WAIST = {48, 49, 50, 51, 52, 54, 57, 137, 138, 139, 140, 141, 154, 170, 171, 172, 173, 174, 177}
_SPLIT = {51, 52, 140, 141, 172}
_MASSAGE = {47, 50, 52, 54, 55, 136, 139, 141, 176, 177}
_AS = {153, 154, 169}
_SONIC = {145, 170, 171, 172, 173, 174, 179}
_RGB = (_AS | _SONIC) - {179}
_SHARED = _AS | _SONIC
_PRESETS = {46, 49, 51, 57, 135, 138, 140} | _SHARED

# STOP, up and down. The split foot is shared. Flat and all-down both use 0111.
_P1_GROUPS = (
    (0x0001, 0x0110, 0x0111),
    (0x0100, 0x0101, 0x0102),
    (0x0104, 0x0105, 0x0106),
    (0x0108, 0x0109, 0x010A),
    (0x6443, 0x6444, 0x6445),
    (0x6455, 0x6456, 0x6457),
    (0x6400, 0x6401, 0x6402),
    (0x6403, 0x6404, 0x6405),
    (0x640C, 0x640D, 0x640E),
    (0x6406, 0x6407, 0x6408),
    (0x6409, 0x640A, 0x640B),
)
_P1_STANDARD_MASSAGE = {
    0x0123,
    0x0124,
    *range(0x0200, 0x0207),
    *range(0x0220, 0x0223),
    *range(0x0228, 0x022B),
    0x0230,
    0x0231,
}
_P1_SPLIT_MASSAGE = {
    0x0133,
    0x0134,
    *range(0x0207, 0x020D),
    0x0233,
    0x0240,
    0x2401,
    0x0242,
    *range(0x0248, 0x024B),
    0x0250,
    0x0251,
    0x0253,
}
_P1_SPLIT_MEMORY = {
    base + index: (side, index + 1)
    for base, side in ((0x6530, 0xAA), (0x6538, 0xBB), (0x6540, 0xAA), (0x6548, 0xBB))
    for index in range(2)
}
_P2_MEMORY = {0x10000: 1, 0x40000: 2}
_P2_MASSAGE = {0x10000000: 0, 0x200000: 1, 0x400000: 2}
_P2_SONIC = {0x3C, 0xCC, 0x303, 0x30C, 0xC03, 0xC0C}
_LIGHT = 0x20000


@dataclass
class Panel:
    light: bool = True
    position_light: bool = False
    vibration: list[int] = field(default_factory=lambda: [2, 3, 2])
    mode: int = 1
    music_mode: bool = True
    sonic_keys: set[int] = field(default_factory=set)


@dataclass
class CheersSleep:
    model: int
    drop_first_query_after_resubscribe: bool = False
    panels: dict[int, Panel] = field(
        default_factory=lambda: {
            0: Panel(),
            0xAA: Panel(),
            0xBB: Panel(light=False, mode=2),
        }
    )
    rgb: bytes = bytes.fromhex("112233")
    brightness: int = 44
    sonic: int = 60
    volume: int = 50
    bass: int = 70
    playing: bool = False
    track: int = 0
    audio_channels: set[int] = field(default_factory=set)
    memory: set[tuple[int, int]] = field(default_factory=set)
    recalled: tuple[int, int] | None = None
    goal: tuple[int, int] | None = None
    motion: int | None = None
    press: bytes = b""
    legacy_frame: bytes = bytes(8)
    subscribed: bool = False
    drop_next_query: bool = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None or self.press:
                raise ValueError("CheersSleep press crossed a command boundary without release")
        elif action == "disconnect":
            self.motion, self.press, self.subscribed = None, b"", False
        elif action == "subscribe" and uuid == _NOTIFY:
            self.drop_next_query = self.subscribed and self.drop_first_query_after_resubscribe
            self.subscribed = True
            if self.model in _MAC:
                # ListActivity/ParseData can consume ongoing reports as well as the MAC.
                notify(_NOTIFY, bytes.fromhex("01870f481200000205"))
                notify(_NOTIFY, bytes.fromhex("028800fffe00000000"))
        elif action == "write" and uuid == _WRITE:
            if not self.subscribed:
                raise ValueError("CheersSleep write before notification subscription")
            if self.model in _LEGACY:
                self._legacy(data, notify)
            else:
                self._modern(data, notify)
        else:
            raise ValueError(f"Unexpected CheersSleep GATT operation {action} at {uuid}")
        return b""

    def _legacy(self, data: bytes, notify: Notify) -> None:
        if len(data) != 8:
            raise ValueError("Expected eight-byte P1 frame")
        serial, pid = data[:2]
        word = int.from_bytes(data[2:4], "little")
        delta = (serial - self.legacy_frame[0]) % 256
        # An undelivered write can consume a serial in the app. The MAC query
        # also increments after encoding, independently of the control cache.
        if (delta not in (1, 2) and data != self.legacy_frame) or data[4:] != bytes(4):
            raise ValueError(f"Unexpected P1 serial or parameter: {data.hex()}")
        self.legacy_frame = data
        if pid == 7 and not word and self.model in _MAC:
            notify(_NOTIFY, bytes.fromhex("0189020000000001"))
            return
        if pid != 1:
            raise ValueError(f"Unexpected P1 PID {pid}")

        if word in (1, self.motion):
            self.motion, self.goal = None, None
            return
        if word == 0x0111:
            self.goal = (0, word)
            return
        groups = (
            _P1_GROUPS[4:]
            if self.model in _SPLIT
            else _P1_GROUPS[:1]
            if self.model in _STORAGE
            else _P1_GROUPS[:4]
            if self.model in _WAIST
            else _P1_GROUPS[:3]
        )
        for release, up, down in groups:
            if word in (up, down):
                self.motion = release
                return
            if word == release:
                return
        if self.model not in _STORAGE | _SIMPLE:
            if word in (0x0500, 0x0501):
                self.panels[0].light = word == 0x0501
                return
            if self.model in _SPLIT and word in _P1_SPLIT_MEMORY:
                self._memory(_P1_SPLIT_MEMORY[word], save=word >= 0x6540)
                return
            if self.model not in _SPLIT and word in range(0x0310, 0x0314):
                self._memory((0, 1 + (word - 0x0310) // 2), save=not word % 2)
                return
        presets = (
            (0x6511, 0x6512, 0x6513, 0x6521, 0x6522, 0x6523)
            if self.model in _SPLIT
            else (
                0x0301,
                0x0302,
                0x0303,
            )
        )
        if self.model in _PRESETS and word in presets:
            self.goal = (0, word)
            return
        if self.model in _MASSAGE and (
            word in _P1_STANDARD_MASSAGE or self.model == 52 and word in _P1_SPLIT_MASSAGE
        ):
            return  # Old pages keep massage state locally.
        raise ValueError(f"Unsupported P1 command {word:04x} for model {self.model}")

    def _memory(self, slot: tuple[int, int], *, save: bool) -> None:
        if save:
            self.memory.add(slot)
        elif slot in self.memory:
            self.recalled = slot

    def _report(self, side: int, notify: Notify) -> None:
        panel = self.panels[side]
        if self.model not in _SHARED:
            vibration = panel.vibration if self.model in _MASSAGE else (0, 0, 0)
            notify(_NOTIFY, bytes((0xEE, 0xB0, 0, side, 0, 0, *vibration, panel.light)))
            return

        shared = self.panels[0]
        color = self.rgb + bytes((self.brightness,)) if self.model in _RGB else bytes(4)
        if self.model in _AS:
            status = bytes((shared.position_light, self.playing, 0, 0, 0))
        else:
            mode = (
                self.panels[0xAA].mode | self.panels[0xBB].mode << 4
                if self.model == 172
                else panel.mode
            )
            status = bytes((panel.music_mode, self.volume, self.bass, self.sonic, mode))
        notify(
            _NOTIFY, bytes((0xEE, 0xD0, 0, side)) + color + status + bytes((0, 0, 0, shared.light))
        )

    def _modern(self, data: bytes, notify: Notify) -> None:
        if len(data) not in (5, 9) or data[0] != 0xEE or data[-1] != 0xC0:
            raise ValueError(f"Invalid P2 frame: {data.hex()}")
        kind, length, side = data[1], data[2], data[-2]
        if side not in self.panels or side and self.model not in _SPLIT:
            raise ValueError(f"Invalid P2 selector {side:02x} for model {self.model}")
        if len(data) == 5 and length == 1:
            if self.model not in _SIMPLE and kind == (0xD0 if self.model in _SHARED else 0xB0):
                if not self.drop_next_query:
                    self._report(side, notify)
                self.drop_next_query = False
                return
        elif len(data) == 9 and length == 5:
            if kind == 1:
                word = int.from_bytes(data[3:7], "big")
                if not word or word == 0x40000000:
                    if not word and self.motion is not None and side:
                        raise ValueError("CheersSleep held motion requires an unscoped P2 release")
                    self.press, self.motion = b"", None
                    if word:
                        self.goal = None
                    return
                if self._normal(word, side, data != self.press, notify):
                    self.press = data
                    return
            if kind == 2 and self._setting(data, first=data != self.press):
                self.press = b"" if data[3] == 0xAA else data
                return
        raise ValueError(f"Unsupported P2 frame {data.hex()} for model {self.model}")

    def _normal(self, word: int, side: int, first: bool, notify: Notify) -> bool:
        motion = {1, 2, 4, 8}
        if self.model in _WAIST:
            motion |= {16, 32}
        if self.model not in (171, 174):
            motion.update((21, 42) if self.model in _WAIST else (5, 10))
        if self.model in (171, 173, 174):
            motion.update((64, 128))
        if self.model in (173, 174):
            motion.update((256, 512, 320, 640))
        if self.model == 174:
            motion.update((1024, 2048))
        if word in motion:
            if self.model in _SPLIT and not side:
                return False
            self.motion = word
        elif word == 0x08000000 or self.model in _PRESETS and word in (0x1000, 0x4000, 0x8000):
            self.goal = (side, word)
        elif word in _P2_MEMORY and self.model not in _SIMPLE:
            self._memory((side, _P2_MEMORY[word]), save=False)
        elif word == _LIGHT and self.model not in _SIMPLE:
            if first:
                panel = self.panels[side]
                if self.model in _RGB and side:
                    panel.position_light = not panel.position_light
                else:
                    panel.light = not panel.light
                self._report(side, notify)
        elif self.model in _MASSAGE and word in _P2_MASSAGE:
            if first:
                levels = self.panels[side].vibration
                index = _P2_MASSAGE[word]
                levels[index] = (1 + levels[index] % 3) if index == 0 else (levels[index] + 1) % 4
                self._report(side, notify)
        elif self.model in _SONIC and word in _P2_SONIC:
            if first:
                panel = self.panels[side]
                if word in (0xCC, 0x30C):
                    panel.mode = 1 if word == 0xCC else 2
                elif word == 0xC0C:
                    panel.music_mode = not panel.music_mode
                else:
                    panel.sonic_keys.symmetric_difference_update({word})
        elif self.model in _SONIC and word in (0x0F, 0x33, 0xC3) and not side:
            if first and word == 0xC3:
                self.playing = not self.playing
            elif first:
                self.track += 1 if word == 0x33 else -1
        else:
            return False
        return True

    def _setting(self, data: bytes, *, first: bool) -> bool:
        opcode, a, b, c, side = data[3:8]
        if opcode == 0xAA and not (a or b or c) and self.model not in _SIMPLE:
            return True
        if opcode == 6 and a in (5, 6) and not (b or c) and self.model not in _SIMPLE:
            self._memory((side, a - 4), save=True)
        elif opcode == 5 and not side and self.model in _RGB:
            self.rgb = data[4:7]
        elif opcode == 10 and a <= 100 and not (b or c or side) and self.model in _RGB:
            self.brightness = a
        elif (
            opcode == 11
            and not (c or side)
            and self.model in _SONIC
            and a in (1, 2, 3)
            and b <= 100
        ):
            if a == 1:
                self.volume = b
            elif a == 2:
                self.bass = b
            else:
                self.sonic = b
        elif opcode == 11 and not (c or side) and self.model in _AS:
            return self._relative_audio(a, b, first=first)
        else:
            return False
        return True

    def _relative_audio(self, channel: int, key: int, *, first: bool) -> bool:
        if channel == 0 and key in range(4):
            if first and key in (2, 3):
                self.playing = key == 2
            elif first:
                self.track += 1 if key else -1
        elif channel in (1, 2, 3) and key in (0, 1, 3):
            if key == 3 and first:
                self.audio_channels.symmetric_difference_update({channel})
            elif key != 3:
                step = 1 if key else -1
                if channel == 1:
                    self.volume = max(0, min(100, self.volume + step))
                elif channel == 2:
                    self.sonic = max(0, min(100, self.sonic + step))
                else:
                    self.bass = max(0, min(100, self.bass + step))
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.drop_first_query_after_resubscribe
            and declared
            and name == "light:missing_report"
            and error == "ServiceValidationError"
            and detail
            == "The light's state is not known yet. Use the bed's remote or Toggle light "
            "once so the bed reports it, then try again."
        ):
            return "The first query after resubscribing received no B0 notification."
        return None


def build(route: Route) -> Recipe | None:
    """Select by the catalog key used by setup, independent of the scenario label."""
    if route.bed_type != "cheerssleep":
        return None
    model = int(route.entry_data["product_type"])
    drop_report = route.receiver_options.get("drop_first_query_after_resubscribe", False)
    extra = {}
    if model in _RGB:
        extra["light:readback"] = wire_calls.method("refresh_state")
    if model in _AS:
        extra["speaker:play"] = wire_calls.method("set_playing", True)
        extra["speaker:pause"] = wire_calls.method("set_playing", False)
    if model in _SONIC:
        extra["speaker:volume"] = wire_calls.method("set_level", "volume", 37)
    if model == 135:
        extra["preset_flat:interrupted_burst"] = wire_calls.stop(
            wire_calls.method("preset_flat"),
            False,
            0.260,
        )
        extra["memory_recall_2:after_interruption"] = wire_calls.method("preset_memory", 2)
    if drop_report:
        extra["light:missing_report"] = wire_calls.steps(
            wire_calls.method("stop_notify"),
            wire_calls.method("start_notify"),
            wire_calls.method("lights_on"),
        )
        extra["light:recover_report"] = wire_calls.method("lights_on")
        extra["light:already_on"] = wire_calls.method("lights_on")
    return Recipe(CheersSleep(model, drop_report), extra=extra, renew=(1250, 750))
