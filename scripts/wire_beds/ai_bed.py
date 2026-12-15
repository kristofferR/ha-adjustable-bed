"""AI Bed 5.7.9 (128) and MPE Smart Bedding 5.8.0 (129), direct BLE only.

AI Bed's 305, HJ001, QRRM and Limos tables, December 5 V2 corrections and
December 7 adaptive addendum. MPE's repaired P1–P4 tables and December 5
adaptive, L201, settings and heating corrections. Both reports are partial.
The AI Bed guide supplies MPE's Limos Deep gesture and, with the literals
in test_ai_bed_audio.py, bed audio controls omitted by the original reports.

Synthetic values include initial settings, height changes per delivered tick,
pressure samples, firmware, reply triggers, timing and loss during a press.
BB 23 01 heights stay raw. Adaptive monitors are unsolicited samples, never
acknowledgements. No inferred movement reports on MPE, Limos or HJ routes.
"""

from __future__ import annotations

from datetime import datetime
from functools import reduce
from operator import xor
from struct import pack, unpack

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts.wire_calls import Description, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("ai_bed", "mpe_v2")
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_MAIN = ("0000ffe0-0000-1000-8000-00805f9b34fb", _FFE1, _FFE1)
_HJ = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
_ADAPTIVE = (
    "8653000a-43e6-47b7-9cb0-5fc21d4ae340",
    "8653000c-43e6-47b7-9cb0-5fc21d4ae340",
    "8653000b-43e6-47b7-9cb0-5fc21d4ae340",
)
# Only the names and screens exercised here, independently checked in each app.
_NAMES = {
    "ai_bed": {"305": "MpeV3B-5-M2", "201": "MpeV2B-3", "209": "MpeV2B-9-M1"},
    "mpe_v2": {"201": "MpeV2B-3", "202": "MpeV2B-2", "203": "MpeV2L-3", "305": "MpeV3B-5E"},
}
_OTHER = {"hj001": "MPE_HJ001", "qrrm": "QRRM", "limos": "limos", "h122": "H122", "m62bs": "M62BS"}


class Receiver:
    def __init__(self, route: Route, roles: tuple[str, str, str]) -> None:
        self.service, self.writer, self.notifier = roles
        self.ai = route.bed_type == "ai_bed"
        self.model = route.variant
        self.subscribed = False
        self.clock = self.ai and self.model in ("201", "305")
        self.primary = self.ai and self.model == "305"
        comfort = self.model in ("202", "209", "305")
        self.light = self.primary or comfort and route.entry_data.get("has_light") is True
        self.massage = self.primary or comfort and route.entry_data.get("has_massage") is True

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.service:
            raise ValueError("wrong bed service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
            self.start(notify)
        elif action == "write" and uuid == self.writer and self.subscribed:
            self.write(data, notify)
        elif action == "before":
            self.boundary(lost=False)
        elif action == "disconnect":
            self.subscribed = False
            self.boundary(lost=True)
        else:
            raise ValueError("unexpected bed GATT operation")
        return b""

    def start(self, notify: Notify) -> None:
        """Optional initial sample on this link."""

    def boundary(self, *, lost: bool) -> None:
        """Check release or cancel the old link."""

    def write(self, data: bytes, notify: Notify) -> None:
        raise NotImplementedError

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ValueError":
            if (
                name in ("lights_on", "lights_off")
                and not self.light
                and detail == "This control is not supported by the selected AI Bed route"
            ):
                return "No under-bed light control on this screen and selected equipment."
            if (
                name == "sync_clock"
                and not self.clock
                and detail == "Clock sync is unavailable for this AI Bed route"
            ):
                return "This app profile has no standalone clock control."
        return None


# Literal HJ001 keys. Only the first seven reach AI Bed's separate QRRM screen.
_HJ_KEYS = (
    "6e01002493",
    "6e01002594",
    "6e01002695",
    "6e01002796",
    "6e01002998",
    "6e01002a99",
    "6e010031a0",
    "6e01002e9d",
    "6e010045b4",
    "6e010046b5",
    "6e01002f9e",
    "6e0100309f",
    "6e01002b9a",
    "6e010066d5",
    "6e010069d8",
    "6e01002c9b",
    "6e01002d9c",
)
# Limos vectors independently tabulate the same blocks with different trailers.
# AI Bed sums DD and the transformed block. MPE sums the plaintext.
_LIMOS = {
    "dd86655c88f60bb734": ("98", "7a"),
    "dda4c8643981475fab": ("b8", "7c"),
    "dd78a1aa601f825818": ("11", "9a"),
    "dde7738f1bacf3b3a0": ("d3", "9c"),
    "dd1f05263a25cab1ec": ("ed", "f6"),
    "dd286dd2e942a64daa": ("0c", "f8"),
    "dddba60a8fb9dd02b1": ("40", "58"),
    "dd4ac24a6b81229fec": ("cc", "5e"),
    "dd49f740ef79427f97": ("1d", "5c"),
    "dd568df00f9cf14308": ("97", "5a"),
}


class Keypad(Receiver):
    """Repeating the key sustains a hold. Neither screen sends a release frame."""

    def __init__(self, route: Route, roles: tuple[str, str, str]) -> None:
        super().__init__(route, roles)
        self.key = ""
        self.programming = False

    def boundary(self, *, lost: bool) -> None:
        if self.programming and not lost:
            raise ValueError("Limos deep program missing its recall stream")
        self.key = ""
        self.programming = False

    def write(self, data: bytes, notify: Notify) -> None:
        key = data.hex()
        if self.model == "limos":
            block = key[:-2]
            if block not in _LIMOS or key[-2:] != _LIMOS[block][0 if self.ai else 1]:
                raise ValueError("invalid Limos frame for this app")
            if self.programming:
                if block != "dd49f740ef79427f97":
                    raise ValueError("expected a Limos deep recall after programming")
                self.key = ""
                self.programming = False
            elif block == "dd568df00f9cf14308" and not self.key:
                self.programming = True
        elif key not in (_HJ_KEYS[:7] if self.ai and self.model == "qrrm" else _HJ_KEYS):
            raise ValueError("invalid HJ key for this screen")
        if self.key and self.key != key:
            raise ValueError("changed key during press")
        self.key = key


def _bb(op: int, *body: int) -> bytes:
    frame = bytes((0xBB, len(body) + 4, op, *body))
    return frame + bytes([reduce(xor, frame)])


def _time_fields(body: bytes) -> bool:
    return body[0] < 24 and body[1] < 60 and body[2] < 128


class Numbered(Receiver):
    def __init__(self, route: Route) -> None:
        super().__init__(route, _MAIN)
        self.speaker = self.ai and self.model in ("209", "305")
        self.esp = not self.ai and self.model == "305"
        self.drop = route.receiver_options.get("silent_audio_after_loss", False)
        self.silent = False
        self.direction: tuple[int, int] | None = None
        self.releasing = False
        self.heights = [35, 22]
        self.wake = (8, 0, 1)
        self.inflation = (7, 30, 0)
        self.voice = 4
        self.play, self.repeat, self.track, self.volume = 1, 1, 5, 20
        self.bone_sides = (0, 1)
        self.presence_reported = self.caps_reported = self.voice_reported = False
        self.heat = self.lamp = self.shock = 0
        self.mode = self.timer = 1
        self.strengths = [(2, 3), (4, 5), (6, 7)]
        self.sleep_music = (0, 1, 0, 2)
        self.gears = (0, 0, 0)

    def start(self, notify: Notify) -> None:
        if self.esp:
            # MPE's December 5 heating correction. No request for package 08.
            notify(_FFE1, bytes.fromhex("bb0e23081632252403041e0014b6"))

    def boundary(self, *, lost: bool) -> None:
        if lost:
            self.silent = self.drop and self.direction is not None
            self.presence_reported = self.caps_reported = self.voice_reported = False
            self.releasing = False
            self.direction = None
        elif self.direction is not None:
            raise ValueError("movement ended without both releases")

    def _status(self, notify: Notify) -> None:
        comfort = (self.heat, self.shock, self.mode, self.timer, 12, 15, self.lamp)
        notify(_FFE1, _bb(0x23, 1, 0, *self.heights, 0, 0, *comfort, 0, 0))

    def _motion(self, body: bytes, notify: Notify) -> None:
        if len(body) != 4 or body[1::2] != b"\0\0":
            raise ValueError("invalid motor fields")
        direction = (body[0], body[2])
        if direction == (0, 0):
            if self.direction is None:
                raise ValueError("release outside a held move")
            if self.releasing:
                self.direction = None
            self.releasing = not self.releasing
            return
        if self.releasing or self.direction not in (None, direction):
            raise ValueError("new motion before both releases")
        if direction not in ((1, 0), (2, 0), (0, 1), (0, 2), (1, 1), (2, 2)):
            raise ValueError("invalid motor direction")
        self.direction = direction
        if self.ai:
            for i, part in enumerate(direction):
                self.heights[i] = min(255, max(0, self.heights[i] + (0, 1, -1)[part]))
            self._status(notify)

    def _query(self, packages: bool, notify: Notify) -> None:
        if self.silent:
            return
        if self.ai and not packages:
            self._status(notify)
        self.voice_reported = self.speaker or self.esp
        notify(
            _FFE1,
            _bb(0x23, 2, *self.inflation, *self.wake, self.voice if self.voice_reported else 0),
        )
        if not self.ai:
            notify(_FFE1, _bb(0x23, 5, *self.wake, 1, 0, 2, 6, 8, 1, 10, 0, 22, 30, 0, 1))
        if packages:
            notify(
                _FFE1,
                _bb(0x23, 4, self.play, self.repeat, self.track, self.volume, 0, 0, 0, 1, 0, 12),
            )
            head, foot, minutes = self.gears
            notify(_FFE1, _bb(0x23, 7, 0, 0, 0, head, foot, *self.sleep_music, minutes))
            if self.primary:
                heads, feet = zip(*self.strengths, strict=True)
                notify(_FFE1, _bb(0xA2, 2, 0, 0, 0, *heads, *feet))

    def write(self, data: bytes, notify: Notify) -> None:
        if len(data) < 4 or data[:2] != bytes((0xAA, len(data))) or reduce(xor, data):
            raise ValueError("invalid AA length, header or XOR")
        op, body = data[2], data[3:-1]
        if op == 8:
            self._motion(body, notify)
            return
        if data.hex() == "aa07c900000064":
            return
        if op == 0x22 and not body and (self.ai or self.model in ("202", "305")):
            self._query(False, notify)
            return
        if self.speaker and op == 0x41 and body == b"\x02\x04\x07":
            self._query(True, notify)
            return
        if self.clock and op == 4 and len(body) == 13 and body[7:] == bytes.fromhex("f1044f701aa0"):
            when = datetime(2000 + body[1], body[2], body[3], body[4], body[5], body[6])
            if when.isoweekday() != body[0]:
                raise ValueError("MCU weekday mismatch")
            notify(_FFE1, _bb(5, *bytes(13)))
            return
        if self.direction is not None:
            raise ValueError("command before both releases")
        if op == 0x14 and len(body) == 2 and not body[1]:
            if body[0] in (2, 3, 4, 5, 6, 7, 8, 14, 15):
                return
            if (self.model == "305" and body[0] == 12) or (
                self.model != "305" and body[0] in (16, 17)
            ):
                return
        if (self.primary or self.esp) and op == 0xA3 and not body:
            self.caps_reported = True
            notify(_FFE1, _bb(0xA4, 3, 1, 4 if self.esp else 2))
            return
        if self.ai and op == 0x20 and len(body) == 4 and body[-1] == 20 and _time_fields(body):
            self.wake = (body[0], body[1], body[2])
            return
        if self.primary:
            if op == 0xA5 and not body:
                notify(_FFE1, _bb(0xA6, 3, 1, 2, 3))
                return
            if op == 0xA7 and not body:
                for i, chunk in enumerate((b"BED-", b"M2")):
                    notify(_FFE1, _bb(0xA8, 3, i, 2, len(chunk), *chunk))
                return
            if op == 0x1E and len(body) == 3 and _time_fields(body):
                self.inflation = (body[0], body[1], body[2])
                return
            if op == 0x12 and body in (b"\0", b"\2", b"\3", b"\4"):
                self.heat = body[0]
                return
            if op == 0x10 and len(body) == 2 and all(v in range(0, 101, 5) for v in body):
                return  # Pump settings do not establish measured pressure.
            if op == 0x26 and not body:
                return
            if op == 0xA1 and len(body) == 5 and body[0] == 2 and body[1] < 3 and body[4] < 2:
                if 1 <= body[2] <= 15 and 1 <= body[3] <= 15:
                    self.strengths[body[1]] = (body[2], body[3])
                    return
        if self.light and op == 0x1C and body in (b"\0", b"\1"):
            self.lamp = body[0]
            return
        if self.massage and len(body) == 1:
            if op == 0x18 and body[0] <= 2:
                self.mode = body[0] + 1
                return
            if op == 0x1A and 1 <= body[0] <= 3:
                self.timer = body[0]
                return
        if self.massage and op == 0x16 and len(body) == 2:
            if body in (b"\1\0", b"\2\0", b"\0\1", b"\0\2") or (
                self.primary and body in (b"\1\1", b"\2\2")
            ):
                for i, value in enumerate(body):
                    if value:
                        self.shock = (self.shock & ~(1 << i)) | ((value == 1) << i)
                return
        if self.model in ("202", "209", "305") and self._audio(op, body, notify):
            return
        raise ValueError(f"unrecognized AA operation on {self.model}: {op:02x}")

    def _audio(self, op: int, body: bytes, notify: Notify) -> bool:
        if self.esp and op == 0xA9:
            if body == b"\xff\xff":
                if not self.silent:
                    self.presence_reported = True
                    notify(_FFE1, _bb(0xA9, 1, *self.bone_sides))
                return True
            if self.presence_reported and self.caps_reported and len(body) == 2 and max(body) <= 1:
                self.bone_sides = (body[0], body[1])
                return True
        if len(body) == 1:
            value = body[0]
            if op == 0x60 and value <= 31:
                self.volume = value
                return True
            if op == 0x63 and 1 <= value <= (12 if self.speaker else 6):
                self.track = value
                return True
            if value not in (1, 2):
                return False
            if op == 0x59:
                self.play = value
            elif op == 0x58:
                self.repeat = value
            elif op == 0x62:
                self.track = (self.track - 1 + (-1 if value == 1 else 1)) % 12 + 1
            elif op == 0x61 and not self.speaker:
                return True
            elif op == 0x3E and self.voice_reported:
                self.voice = max(1, min(10, self.voice + (1 if value == 1 else -1)))
                self.voice_reported = False
            else:
                return False
            return True
        if (
            self.speaker
            and op == 0x61
            and len(body) == 5
            and (
                body in (bytes.fromhex("0200000001"), bytes.fromhex("0200001301"))
                or (
                    body[0] == body[2] == 1
                    and 1 <= body[1] <= 60
                    and body[3] <= 30
                    and 1 <= body[4] <= 12
                )
            )
        ):
            self.sleep_music = (body[3], body[4], body[1], body[0])
            return True
        if (
            self.speaker
            and op == 0x39
            and len(body) == 6
            and body[:3] == b"\x0f\x01\x01"
            and max(body[3:5]) <= 10
            and body[5] <= 60
        ):
            self.gears = (body[3], body[4], body[5])
            return True
        return False

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and self.silent:
            if (
                (self.speaker or self.esp)
                and name in ("unanswered:voice=1", "unanswered:voice=10")
                and error == "HomeAssistantError"
                and detail
                == "The bed did not report its voice prompt volume. Wake the bed and try again."
            ):
                return "This reconnected receiver ignores the voice query. No volume step is safe."
            if (
                self.esp
                and name
                in {
                    f"unanswered:{side}={edge}"
                    for side in ("left", "right")
                    for edge in ("on", "off")
                }
                and error == "ServiceValidationError"
                and detail == "The bed has not reported a connected bone conduction speaker."
            ):
                return "This link has no speaker presence reply. Neither side can be changed."
        return super().intended(name, error, detail, declared=declared)


# Fixed command transform documented separately by both adaptive corrections.
_CIPHER = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB())
_ZONES = ("shoulder", "back", "leg", "waist", "lumbar", "hip")


def _crc(frame: bytes) -> int:
    value = 0xFFFF
    for byte in frame:
        index = (value ^ byte) & 255
        word = index
        for _ in range(8):
            word = (word >> 1) ^ (0xA001 if word & 1 else 0)
        # Both apps ship 7F instead of 80 in the low table at index 6.
        value = (value >> 8) ^ (0x027F if index == 6 else word)
    return value


def _decode(frame: bytes) -> bytes:
    if frame[:3] not in (b"\xaa\x10\x15", b"\xaa\x10\x25"):
        raise ValueError("invalid adaptive prefix")
    body = frame[: frame[2] - 2]
    crc = _crc(body)
    if 0x10 <= crc <= 0xFF:
        raise ValueError("unencodable three-digit CRC")
    if len(body) != frame[2] - 2 or frame[len(body) :] != crc.to_bytes(
        1 if crc < 16 else 2, "little"
    ):
        raise ValueError("invalid adaptive checksum or length")
    plain = _CIPHER.decryptor().update(body[3:])
    pad = plain[-1]
    if not 1 <= pad <= 16 or plain[-pad:] != bytes([pad]) * pad:
        raise ValueError("invalid adaptive padding")
    return plain[:-pad]


class Adaptive(Receiver):
    def __init__(self, route: Route) -> None:
        super().__init__(route, _ADAPTIVE)
        self.h122 = self.model == "h122"
        self.modes = [[1, 0, 0], [0, 2, 0]]
        self.values = [0xFFFF, *range(25, 80, 5)]

    def start(self, notify: Notify) -> None:
        self._monitor(notify, initial=True)

    def _monitor(self, notify: Notify, *, initial: bool = False) -> None:
        left, right = self.modes
        plain = bytes([0x68, *left, 0, 0, 0, 0, 0x69, *right, 0, 0, 0, 0])
        plain += bytes.fromhex("6c00003c00007800")
        if self.ai and initial:
            # December 7's synthetic monitor includes the ignored setting tag,
            # H122 manual values and secondary chart before the current sample.
            plain += bytes.fromhex("7501ff00001a62") + pack(">12H", *range(15, 75, 5))
            plain += b"\x63" + pack(">12H", 301, *self.values[1:])
        plain += b"\x8c" + pack(">12H", *self.values)
        padding = 16 - len(plain) % 16
        cipher = _CIPHER.encryptor().update(plain + bytes([padding]) * padding)
        body = bytes([0xAA, 0x10, len(cipher) + 5]) + cipher
        # Monitor assembly strips both trailer bytes without validating them.
        frame = body + _crc(body).to_bytes(2, "little")
        for offset in range(0, len(frame), 20):
            notify(self.notifier, frame[offset : offset + 20])

    def write(self, data: bytes, notify: Notify) -> None:
        plain = _decode(data)
        if plain == bytes.fromhex("031b00"):
            self._monitor(notify)
        elif len(plain) == 27 and plain[:3] == bytes.fromhex("1b1a62" if self.h122 else "31308b"):
            values = unpack(">12H", plain[3:])
            targets = [i for i, v in enumerate(values) if v != 0xFFFF]
            if (
                not targets
                or targets[0] // 6 != targets[-1] // 6
                or any(values[i] not in range(15, 101, 5) for i in targets)
            ):
                raise ValueError("invalid adaptive zone values")
            for i in targets:
                self.values[i] = values[i]
            if len(targets) == 6:
                self._monitor(notify)
        elif len(plain) == 11 and plain[:2] == b"\x0b\x05" and plain[6:8] == b"\x05\x69":
            fields = [(i, plain[i]) for i in (3, 4, 5, 8, 9, 10) if plain[i] != 255]
            if len(fields) != 1:
                raise ValueError("ambiguous adaptive mode")
            index, value = fields[0]
            side, slot = divmod(index - 3, 5)
            if (
                slot > 1
                or value > slot + 1
                or (side and self.ai and not self.h122)
                or plain[2] != (0x69 if side and value else 0x68)
            ):
                raise ValueError("unsupported adaptive mode or side")
            self.modes[side][slot] = value
        elif (
            len(plain) == 5
            and plain[:3] == bytes.fromhex("050475")
            and plain[3] < 3
            and plain[4] == 255
        ):
            return  # The 75 token has no applied receive field.
        elif (
            len(plain) == 11
            and plain[:3] == bytes.fromhex("0b0a58")
            and plain[7:] == b"\xff" * 4
            and max(plain[3], plain[5]) < 24
            and max(plain[4], plain[6]) < 60
        ):
            return  # Sleep end precedes start. No schedule readback.
        else:
            raise ValueError("unsupported adaptive command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and not self.h122
            and name == "number:mpe_right_shoulder_firmness=100"
            and error == "ServiceValidationError"
            and detail
            == "The mattress protocol cannot encode these settings. Choose a different firmness level or time."
        ):
            return (
                "M62BS p7=100 alone has CRC 008E. Both app formatters produce the odd-length 08E."
            )
        return super().intended(name, error, detail, declared=declared)


def _adaptive_recipe(bed: Adaptive) -> Recipe:
    extra: dict[str, Description] = {}
    for side, label in enumerate(("left", "right")):
        if bed.ai:
            for zone in _ZONES:
                extra[f"manual:{label}:{zone}"] = set_value(
                    "number", f"mpe_{label}_{zone}_firmness", 25
                )
        if not bed.h122 and side:
            extra["manual:right:95"] = set_value("number", "mpe_right_shoulder_firmness", 95)
        memory = {zone: 15 + (i * 5 if bed.ai else 0) for i, zone in enumerate(_ZONES)}
        extra[f"memory:{label}"] = {
            # The controller publishes in input order. Match the sorted JSON map on replay.
            **method("set_firmness", side, dict(sorted(memory.items()))),
            "before": {"wait_ms": 250},  # Separate monitor updates beyond the 200 ms gate.
        }
    start = {"local_time": [22, 30]}
    extra["sleep:app_example"] = method(
        "set_sleep_schedule", start, {"local_time": [7, 15 if bed.ai else 0]}
    )
    extra["sleep:schedule"] = method("set_sleep_schedule", start, {"local_time": [6, 15]})
    return Recipe(
        bed,
        startup=({"wait_ms": 1},),  # Deliver the initial monitor during setup.
        # Cancel a mode press in the two-second gap before its duplicate.
        finite=FiniteProbe(set_value("switch", "mpe_left_auto", True), 1750, 800, cancel_only=True),
        extra=extra,
        observe_after={"memory:right": ("adaptive_firmness",)},
    )


def _alarm(*days: int) -> Description:
    enabled = bool(days)
    request = {
        "alarm": {
            "reference_time": "local_start",
            "record_identity": None,
            "enabled": enabled,
            "hour": 6 if enabled else 0,
            "minute": 30 if enabled else 0,
            "weekdays": list(days),
        }
    }
    return steps(method("check_alarm", request), method("configure_alarm", request))


def _request(action: str, **settings: object) -> Description:
    return {"service": "ai_bed.request", "data": {"action": action, **settings}}


def _numbered_recipe(bed: Numbered) -> Recipe:
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    if bed.ai:
        extra["alarm:enable"] = _alarm(*range(7))
        extra["alarm:weekdays"] = _alarm(0, 2, 5)
        if bed.primary:
            extra["alarm:readback"] = press("ai_bed_status")
        elif bed.clock:
            extra["alarm:readback"] = method("sync_clock")
        else:
            extra["alarm:readback"] = _request("settings_query")
        extra["alarm:disable"] = _alarm()
    elif bed.model in ("202", "305"):
        fields = ("inflation_and_wake", "wake_and_sleep_timer")
        observe["button:mpe_read_settings"] = (
            (*fields, "heating", "capabilities") if bed.esp else fields
        )
    if bed.primary:
        extra["waist:repeat"] = steps(
            set_value("number", "ai_bed_waist_right", 50),
            set_value("number", "ai_bed_waist_right", 50),
        )
        extra["inflation:enable"] = _request(
            "inflation", hour=6, minute=30, weekdays=list(range(7))
        )
        extra["inflation:disable"] = _request("inflation", enabled=False)
        extra["vibration:preview"] = _request(
            "vibration_preview", mode=1, head=5, foot=15, seconds=3
        )
        extra["vibration:apply"] = _request("vibration_apply", mode=1, head=5, foot=15)
    if bed.speaker:
        extra["sleep_aid:timed"] = _request(
            "sleep_aid",
            head=2,
            foot=3,
            duration=15,
            music_stop=True,
            music_track=4,
            music_volume=19,
            music_minutes=30,
        )
        extra["music:track_12"] = set_value("select", "ai_bed_music_track", "12")
        for action in ("play", "next", "previous", "set_volume", "pause"):
            extra[f"speaker:{action}"] = {
                "entity": "media_player",
                "key": "speaker",
                "action": action,
                **({"value": 5} if action == "set_volume" else {}),
            }
    if bed.drop:
        extra["fault:link_loss"] = method("hold_control", "foot_down", 1000)
        extra["after_reconnect:motion"] = method("hold_control", "foot_down", 1000)
        if bed.primary:
            # Finish the new link's asynchronous clock exchange before starting a fresh press.
            extra["after_reconnect:motion"]["before"] = {"wait_ms": 1600}
        if bed.esp:
            for side in ("left", "right"):
                for edge in ("on", "off"):
                    extra[f"unanswered:{side}={edge}"] = set_value(
                        "switch", f"ai_bed_bone_conduction_{side}", edge == "on"
                    )
        for target in (1, 10):
            extra[f"unanswered:voice={target}"] = set_value("number", "ai_bed_voice_volume", target)
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=650 if bed.drop else None,
        observe_after=observe,
    )


def build(route: Route) -> Recipe | None:
    model = route.variant
    if route.bed_type not in BED_TYPES or not model:
        return None
    name = _NAMES[route.bed_type].get(model, _OTHER.get(model))
    if not name or name != route.entry_data.get("ble_device_name"):
        return None
    if model in ("h122", "m62bs"):
        roles = _ADAPTIVE
    elif model in ("hj001", "qrrm"):
        roles = _HJ
    else:
        roles = _MAIN
    service, writer, notifier = roles
    chars = route.layout.get("services", {}).get(service, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify", "indicate"))
    if (
        chars.count(writer) != 1
        or chars.count(notifier) != 1
        or not {"write", "write-without-response"}.intersection(props.get(writer, default))
        or not {"notify", "indicate"}.intersection(props.get(notifier, default))
    ):
        return None
    if roles == _ADAPTIVE:
        return _adaptive_recipe(Adaptive(route))
    if roles == _HJ or model == "limos":
        return Recipe(
            Keypad(route, roles),
            lease_control="head_rise" if roles == _HJ else "head_up",
            renew=(1200, 800),
        )
    return _numbered_recipe(Numbered(route))
