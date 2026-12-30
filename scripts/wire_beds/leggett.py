"""Leggett receivers. None of these routes reports actuator positions.

Sources: LP Control 2.9.0 and 2.13.0 (com.leggett.android.universal), LP Comfort 1.16.0
(com.leggett.patterns, December 3 corrections and December 5 addendum), Prodigy
CE 1.2.0 (August 27 final), Prodigy 2L 1.2, and L&P Adjustable Base 2.2.1
and 2.3.25 (August 27, 6BRM and MlRM respectively). The Leggett, Okin N-frame
and Richmat guides and literal fixtures supplement the reports for CU170
receipts, Gen2 status, Bed Info and enhanced record fields.

The LP Control report's Gen2 release example has three colons. This records
the two-colon release in the integration's guide and literal vectors.
The Okin path follows the documented CU170 cadence and key policy in HA.

Identities, initial settings, timing of reports, remote actions between
commands, the first stale lock response and the dropped link are synthetic.
The older 6BRM app discovers its writer at runtime. LP Comfort binds by
characteristic independent of enclosing service. Both use synthetic layouts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from scripts.wire_calls import Description, cover, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = (
    "leggett_gen2",
    "leggett_platt",
    "lp_comfort",
    "leggett_okin",
    "leggett_lp_legacy",
    "leggett_wilinke",
)

_GEN2 = "45e25100-3171-4cfc-ae89-1d83cf8d8071"
_TX = "45e25101-3171-4cfc-ae89-1d83cf8d8071"
_ACK = "45e25102-3171-4cfc-ae89-1d83cf8d8071"
_STATE = "45e25103-3171-4cfc-ae89-1d83cf8d8071"
_OKIN = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_KEY = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_REVISION = "00001721-0000-1000-8000-00805f9b34fb"
_CSS = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_SETTINGS = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_SETTINGS_RX = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_WRITER = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"

_LOST = "The bed is not connected. Check that it is powered on and in range, then try again."
_DIRECTION = re.compile(rb"M (?:([0-3])::|:([0-3]):)")
_COLOR = re.compile(rb"RGBSET 0:([0-9A-F]{8})")


class Gen2:
    """LP Control's Gen2 route. The .103 status has the light, massage and lock."""

    def __init__(self, *, early_status: bool = False, split_head: bool = False) -> None:
        self.subscribed = False
        self.replies = False
        self.early_status = early_status
        self.split_head = split_head
        self.pending = False
        self.motion = b""
        self.light = True
        self.rgba = bytes.fromhex("ffffffff")
        self.levels = [0, 0]  # head, foot
        self.mode = self.speed = 0
        self.locked = False
        self.reported_lock = False

    def _report(self, notify: Notify, *, motion: int | None = None) -> None:
        zones = bytes(0xC0 | level - 1 if level else 0x40 for level in self.levels)
        self.reported_lock |= self.locked
        notify(
            _STATE,
            bytes((self.speed << 4 | self.mode, 0)) + zones + bytes(2)
            + bytes((1 if self.light else 4,)) + self.rgba + bytes((0, 0x80 * self.locked))
            + (b"" if motion is None else bytes((0, motion))),
        )
        self.pending = False

    def _massage(self, data: bytes) -> bool:
        """Apply a massage or lock command. The bed reports the result."""
        if match := re.fullmatch(rb"MVI ([01]):([0-3])", data):
            self.levels[int(match[1])] = int(match[2])
        elif match := re.fullmatch(rb"VII (?::(0|1|0123)|(0|1|0123)::)", data):
            step = 1 if match[1] else -1
            for zone in (0, 1):
                if str(zone).encode() in (match[1] or match[2]):
                    self.levels[zone] = min(3, max(0, self.levels[zone] + step))
        elif match := re.fullmatch(rb"(MMODE|WSP) 0:([0-2])", data):
            if match[1] == b"WSP":
                self.speed = int(match[2])
            else:
                self.mode = int(match[2])
        elif match := re.fullmatch(rb"LOCK (ON|OFF)", data):
            self.locked = match[1] == b"ON"
        else:
            return False
        self.pending = True
        return True

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _STATE:
            self.subscribed = True
        elif action == "subscribe" and uuid == _ACK:
            self.replies = True
        elif action == "unsubscribe" and uuid == _ACK:
            self.replies = False
        elif action == "before":
            if self.motion:
                raise ValueError("Gen2 motion missing its axis release")
            if self.pending:
                self._report(notify)
        elif action == "disconnect":
            self.pending = self.subscribed = False
            self.motion = b""
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("expected Gen2 command after state subscription")
        elif data == b"GET STATE":
            self._report(notify)
        elif self.replies and data in (b"STM VER", b"ESP VER"):
            notify(_ACK, b"0.3.2" if data == b"STM VER" else b"1.4")
        elif _DIRECTION.fullmatch(data) or data in (b"M :4:", b"M 4::"):
            if self.locked or (b"4" in data and not self.split_head):
                raise ValueError("unexpected Gen2 direction")
            if self.motion and self.motion != data:
                raise ValueError("Gen2 changed direction before release")
            if not self.motion:
                self._report(notify, motion=0x80)
            self.motion = data
        elif re.fullmatch(rb"M ::[0-4]", data):
            if data == b"M ::4" and not self.split_head:
                raise ValueError("unexpected Gen2 second-head release")
            if self.motion and data[-1:] not in self.motion:
                raise ValueError("Gen2 released the wrong motor")
            if self.motion:
                self._report(notify, motion=0)
            self.motion = b""
        elif data == b"STOP":
            self.motion = b""
        elif data == b"UBL TOGGLE":
            self.light = not self.light
            self.pending = True
            if self.early_status:
                self._report(notify)
        elif match := _COLOR.fullmatch(data):
            self.rgba = bytes.fromhex(match[1].decode())
            self.light = True
            self._report(notify)
        elif data.startswith(b"RGD 0,"):
            if data != b"RGD 0," + str(int.from_bytes(self.rgba, "big")).encode():
                raise ValueError("Gen2 saved a different light default")
        elif re.fullmatch(rb"MEM [0-4]", data):
            self._report(notify, motion=0xC0 | int(data[-1:]))
        elif not self._massage(data) and not re.fullmatch(rb"SMEM [1-4]|SNR|WVE TOGGLE|MVI [23]:[02]|PAIR ENABLE", data):
            raise ValueError(f"unknown Gen2 command {data!r}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name == "preset_zero_g"
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support the Zero G preset."
        ):
            return "LP Control's Gen2 saved positions do not include Zero G"
        if (
            declared and self.split_head and self.reported_lock and name == "locked:second_head_up"
            and error == "ServiceValidationError"
            and detail == "Turn off Control lock and wait for the bed to report it is off before using the bed controls."
        ):
            return "Gen2 blocks second-head movement while the receiver reports Control lock"
        return None


@dataclass(frozen=True)
class _Catalog:
    axes: str  # 0 back, 1 legs, 2 pillow, 3 lumbar
    slots: int
    snore: bool
    zones: str  # 0 head, 1 foot
    modes: str  # 0 Wave, 1 Pulse
    light: str


# LP Comfort December 5, Q1. Flat and Snore are separate from numbered memories.
_FOUR = _Catalog("0123", 4, True, "01", "0", "palette")
_THREE = _Catalog("012", 4, True, "01", "0", "palette")
_TWO = _Catalog("01", 4, True, "01", "0", "palette")
_COMFORT = {
    5: _FOUR,
    7: _FOUR,
    8: _TWO,
    9: _THREE,
    10000: _TWO,
    10002: _THREE,
    10010: _FOUR,
    10011: _Catalog("0", 1, False, "", "", ""),
    10012: _Catalog("01", 3, True, "0", "1", "toggle"),
    10013: _Catalog("012", 2, False, "", "", ""),
    10014: _Catalog("", 0, False, "01", "01", "palette"),
    10015: _Catalog("23", 0, False, "01", "1", "single"),
    10016: _Catalog("3", 2, False, "0", "", "single"),
    10017: _Catalog("013", 0, False, "1", "0", ""),
    10018: _Catalog("0123", 4, True, "", "", ""),
    10019: _Catalog("0", 1, False, "", "", "single"),
}
_AXES = {
    "head": ("back", "0"),
    "back": ("back", "0"),
    "legs": ("legs", "1"),
    "feet": ("legs", "1"),
    "pillow": ("pillow", "2"),
    "lumbar": ("lumbar", "3"),
}
_UNSUPPORTED = {
    f"{axis}_{direction}"
    for axis in ("neck", "tilt", "hip", "bed_height")
    for direction in ("up", "down", "stop")
} | {"lights_toggle", "massage_toggle", "preset_tv", "preset_zero_g"}


class Comfort:
    """LP Comfort. The heartbeat opens a session and motion ACKs permit refresh."""

    loss_deadline_ms = 500  # The second movement tick observes the disconnect.

    def __init__(self, product: int, route: Route) -> None:
        self.product = product
        self.catalog = _COMFORT[product]
        self.esp = route.receiver_options.get("esp", "1.3.0").encode()
        self.advanced = product in (7, 10010) and self.esp == b"1.3.0"
        self.secondary = route.receiver_options.get("secondary")
        self.stale_first_lock = route.receiver_options.get("stale_first_lock", False)
        self.stale_seen = False
        self.resume_wave = route.receiver_options.get("resume_wave", False)
        self.subscriptions: list[str] = []
        self.heartbeat = False
        self.started = False
        self.motion = b""
        self.locked = False
        self.reported_lock = False
        self.on = False
        self.color = bytes.fromhex("112233")
        self.level = 0x40
        self.default = 4279312947
        self.timeout = 15
        self.levels = [0, 0]
        self.mode = 2
        self.speed = 2

    def _state(self) -> bytes:
        # The complete nibble-4 path still publishes the RGB at bytes 7–9.
        return (
            bytes((self.speed << 4 | self.mode, 0, *self.levels, 0, 0, 0xA3 if self.on else 0xA4))
            + self.color
            + bytes((self.level, 0x80 if self.secondary else 0, 0x80 if self.locked else 0, 0))
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.motion = b""
            self.subscriptions.clear()
            self.heartbeat = self.started = False
        elif action == "before":
            if self.motion:
                raise ValueError("LP Comfort movement ended without release")
            # Refresh each independent probe from the current receiver state.
            if self.started:
                notify(_STATE, self._state())
        elif action == "subscribe":
            if self.subscriptions + [uuid] not in ([_ACK], [_ACK, _STATE]):
                raise ValueError("LP Comfort needs .102 before .103")
            self.subscriptions.append(uuid)
        elif action != "write" or uuid != _TX or self.subscriptions != [_ACK, _STATE]:
            raise ValueError("expected LP Comfort write on subscribed link")
        elif data == b"HBEAT":
            self.heartbeat = True
            notify(_ACK, b"HBEAT ACK")
        elif self.heartbeat and data == b"GET STATE":
            self.started = True
            self.reported_lock |= self.locked
            notify(_STATE, self._state())
        elif not self.started:
            raise ValueError("LP Comfort missing heartbeat or state request")
        elif data in (b"LOCK ON", b"LOCK OFF"):
            if data == b"LOCK ON" and self.stale_first_lock and not self.stale_seen:
                self.stale_seen = True
            else:
                self.locked = data == b"LOCK ON"
            notify(_ACK, b"LOCK ACK")  # The following GET STATE supplies the actual value.
        elif data in (b"M ::0123", b"STOP"):
            self.motion = b""
        elif self.locked:
            raise ValueError("LP Comfort command while controls are locked")
        elif match := _DIRECTION.fullmatch(data):
            motor = (match[1] or match[2]).decode()
            if motor not in self.catalog.axes or self.motion not in (b"", data):
                raise ValueError("wrong LP Comfort motor or missing neutral")
            self.motion = data
            notify(_ACK, b"M ACK")
        elif not self._information(data, notify) and not self._control(data, notify):
            raise ValueError(f"unexpected LP Comfort {self.product} command {data!r}")
        return b""

    def _information(self, data: bytes, notify: Notify) -> bool:
        replies = {
            b"ESP SERIAL": b"0123456789ABCDEF",
            b"ESP VER": self.esp,
            b"STM VER": b"0.3.0",
            b"FLOOKUP": b"FLOOKUP ACK",
            b"FGET": b"No Errors",
        }
        if self.secondary:
            replies.update(
                {
                    b"SYNC STATUS": b"SYNC STATUS ACK",
                    b"S ESP VER": b"1.3.0",
                    b"S STM VER": b"NACK" if self.secondary == "legacy" else b"0.3.0",
                    b"S ESP SERIAL": b"ABCD0123456789EF",
                    b"SYNC DATA": b"0123456789ABCDEF1042",
                }
            )
        if self.product in (7, 10010):
            replies[b"UTG 0"] = f"UTG 0,{self.timeout}".encode()
            replies[b"RGD 0"] = f"RGD 0,{self.default:010}".encode()
        if data not in replies:
            return False
        notify(_ACK, replies[data])
        return True

    def _control(self, data: bytes, notify: Notify) -> bool:
        cat = self.catalog
        if data == b"MEM 0":
            return self.product not in (10014, 10017)
        if data in (b"SNR", b"SNPOS 0"):
            return cat.snore
        if match := re.fullmatch(rb"(S?MEM) ([0-4])", data):
            first = 0 if self.product == 10012 and match[1] == b"SMEM" else 1
            return int(match[2]) in range(first, first + cat.slots)
        if match := re.fullmatch(rb"MVI ([01]):([0-3])", data):
            if match[1].decode() not in cat.zones:
                return False
            if self.resume_wave and not any(self.levels) and int(match[2]):
                # The massage-only fixture resumes Wave on the simulated remote.
                self.mode = 0
            level = int(match[2])
            self.levels[int(match[1])] = 0x80 + level - 1 if level else 0
            notify(_ACK, b"MVI ACK")
        elif match := re.fullmatch(rb"MMODE 0:([012])", data):
            if not cat.modes or (match[1] != b"2" and match[1].decode() not in cat.modes):
                return False
            self.mode = int(match[1])
        elif match := re.fullmatch(rb"WSP 0:([012])", data):
            if str(self.mode) not in cat.modes or not any(self.levels):
                return False
            self.speed = int(match[1])
        elif data in (b"RGBENABLE 0:1", b"RGBENABLE 0:0") and cat.light:
            self.on = data.endswith(b"1")
        elif (match := _COLOR.fullmatch(data)) and cat.light == "palette":
            rgba = bytes.fromhex(match[1].decode())
            if self.product in (7, 10010) and rgba[3] != 0xFF:
                return False
            self.color, self.level = rgba[:3], rgba[3]
        elif (match := re.fullmatch(rb"RGBBRT 0:(40|80|BF|FF)", data)) and cat.light in (
            "palette",
            "single",
        ):
            if self.advanced or self.product == 10014:
                return False
            self.level = int(match[1], 16)
        elif (
            match := re.fullmatch(rb"RGBSAVE 0:([0-9A-F]{6}(?:[0-9A-F]{2})?)", data)
        ) and cat.light in ("palette", "single"):
            if len(match[1]) != (6 if self.advanced else 8):
                return False
            # Advanced saves omit brightness. Basic saves carry it in the last byte.
            self.default = int(match[1], 16)
            if self.advanced:
                self.default = (self.default << 8) | self.level
        elif (
            match := re.fullmatch(rb"(MTO 0,|UTO 0,|STO )([1-9][0-9]?)", data)
        ) and self.product == 10010:
            if int(match[2]) > 60:
                return False
            if match[1] == b"UTO 0,":
                self.timeout = int(match[2])
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.product == 10000
            and name == "locked:back_up"
            and self.reported_lock
            and error == "ServiceValidationError"
            and detail
            == "Turn off Control lock and wait for the bed to report it is off before using the bed controls."
        ):
            return "LP Comfort blocks movement while .103 reports Control lock"
        if (
            declared
            and self.product == 10010
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail == _LOST
        ):
            return "The original LP Comfort connection was dropped before the next refresh"
        if declared:
            return None
        if name in _UNSUPPORTED and error == "unsupported" and not detail:
            return "LP Comfort has no such axis, preset or toggle"
        if error != "ServiceValidationError":
            return None
        if (
            name == "set_remote_control_lock_on"
            and self.stale_seen
            and detail == "The bed did not report the requested Control lock setting."
        ):
            return "The first LOCK ACK still reads back unlocked. The switch retries successfully"
        cat = self.catalog
        axis, _, direction = name.rpartition("_")
        if axis in _AXES and direction in ("up", "down"):
            motor, code = _AXES[axis]
            if (
                code not in cat.axes
                and detail == f"Contract Test Bed does not support {motor} movement."
            ):
                return f"LP Comfort {self.product} has no {motor} motor"
        unavailable = {
            "preset_anti_snore": (not cat.snore, "anti-snore preset"),
            "preset_flat": (self.product in (10014, 10017), "flat preset"),
            "memory_recall_1": (not cat.slots, "memory preset 1"),
            "memory_program_1": (not cat.slots, "saving memory preset 1"),
            "lights_on": (not cat.light, "under-bed light"),
            "lights_off": (not cat.light, "under-bed light"),
            "light_color": (self.product != 10000 and not self.advanced, "light color"),
            "massage_off": (not cat.zones, "massage"),
        }
        absent, feature = unavailable.get(name, (False, ""))
        if absent and detail == f"Contract Test Bed does not support {feature}.":
            return f"LP Comfort {self.product} does not offer {feature} on this firmware"
        return None


# Shared Prodigy 2L and CE words. Pillow, CU170 stop and the setting
# chords are gated separately. Slot keys are recalls unless preceded by SET.
_FAVORITES = {0x1000, 0x2000, 0x4000, 0x8000}
_HELD = {
    1,
    2,
    4,
    8,
    0x40,
    0x80,
    0x100,
    0x400,
    0x800,
    0x10000,
    0x20000,
    0x800000,
    0x1000000,
    0x08000000,
    0x10000000,
}
_PROFILE_HELD = {
    "prodigy2l": {0x01800000, 0x08010000},
    "prodigy4": {0x10, 0x20, 0x01800000},
    "lp_control": {0x10, 0x20},
}


class Okin:
    """LP BED. Revision by characteristic, with a plain sleep-timer exception."""

    def __init__(self, profile: str, route: Route) -> None:
        self.profile = profile
        self.r1 = _REVISION in route.layout["services"][_OKIN]
        self.settings = {_SETTINGS, _SETTINGS_RX} <= set(route.layout["services"].get(_CSS, ()))
        self.withhold = route.receiver_options.get("withhold_light_status", False)
        self.subscriptions: list[str] = []
        self.ready = False
        self.last: int | None = None
        self.pressed = 0
        self.sleep = self.alarm = False
        self.light = True

    def _status(self, notify: Notify, target: str = _LED) -> None:
        if target == _SETTINGS_RX or self.profile == "prodigy2l" or self.withhold:
            mask = (int(self.sleep) << 15) | (int(self.alarm) << 14)
            notify(target, b"\x06\x00\x0b" + mask.to_bytes(3, "big") * 2)
        else:
            mask = (int(self.sleep) << 23) | (int(self.alarm) << 22) | (int(self.light) << 17)
            notify(_LED, b"\x09\x0b" + mask.to_bytes(4, "big") * 2 + b"\xff" + bytes(9))

    def _key(self, data: bytes) -> int:
        if data.startswith(b"\x04\x02") and len(data) == 6:
            if self.r1 or data[2] == 0xFF and data[3] != 0x20:
                return int.from_bytes(data[2:], "big")
        elif (
            not self.r1
            and len(data) == 8
            and data.startswith(b"\xe5\xfe\x16")
            and sum(data) & 255 == 255
            and not (data[3] == 0xFF and data[4] != 0x20)
        ):
            return int.from_bytes(data[3:7], "big")
        raise ValueError("bad LP BED revision, length or checksum")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.pressed:
                raise ValueError("LP BED missing release")
            self.last = None
        elif action == "disconnect":
            self.ready = False
            self.subscriptions.clear()
            self.last = None
            self.pressed = 0
        elif action == "subscribe":
            if self.subscriptions + [uuid] not in ([_LED], [_LED, _SETTINGS_RX]):
                raise ValueError("wrong LP BED subscription")
            self.subscriptions.append(uuid)
            self.ready = not self.settings
        elif action == "write" and uuid == _SETTINGS:
            if self.subscriptions != [_LED, _SETTINGS_RX] or data != b"\x01\x02" or self.ready:
                raise ValueError("unexpected Smart Remote setup")
            self.ready = True
            self._status(notify, _SETTINGS_RX)
        elif action == "write" and uuid == _KEY and self.ready:
            word = self._key(data)
            if word != self.last:
                self._press(word, notify)
            self.last = word
        else:
            raise ValueError("expected LP BED key after notification setup")
        return b""

    def _press(self, word: int, notify: Notify) -> None:
        cu170 = self.profile != "prodigy2l"
        lp = self.profile == "lp_control"
        if word == 0:
            if self.last is None and cu170 and not self.withhold:
                self._status(notify)
            self.pressed = 0
        elif word == 0x40000 and cu170:
            self.pressed = 0
        elif self.pressed == 0x10000 and word in _FAVORITES:
            if not lp and word == 0x4000:
                raise ValueError("Prodigy Snore is fixed")
            self.pressed = 0 if lp else word
        elif self.pressed:
            raise ValueError("LP BED changed a held key before release")
        elif lp and (word in (0x100, 0x080000, 0x100000, 0x200000) or word == 0x8000000):
            return
        elif word in _HELD or word in _PROFILE_HELD[self.profile]:
            self.pressed = word
            if word == 0x20000 and cu170 and not self.withhold:
                # CU170 reports the pre-command state before the effect.
                self._status(notify)
                self.light = not self.light
                self._status(notify)
        elif word not in _FAVORITES:
            minutes = word & 0xFFFF
            if word == 0xFD200000:
                self.alarm = False
            elif word >> 16 == (0xFD20 if lp else 0xFD00) and 1 <= minutes <= 1440:
                self.alarm = True
            elif word == 0xFF200000:
                self.sleep = False
            elif (
                word >> 16 in ((0xFF00, 0xFF01, 0xFF10) if lp else range(0xFF00, 0xFF04))
                and 1 <= minutes <= 1439
            ):
                self.sleep = True
            else:
                raise ValueError(f"unexpected {self.profile} key {word:#010x}")
            self._status(notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "HomeAssistantError" or self.profile != "prodigy4":
            return None
        if (
            not declared
            and self.withhold
            and name in ("lights_on", "lights_off")
            and detail
            == "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed reports it, then try again."
        ):
            return "Without CU170 status a blind toggle could invert the requested light state"
        if (
            declared
            and name == "set_control_mode_press_and_hold"
            and detail
            == "Changing the button mode is turned off on this bed, because the command can reset it and erase its presets."
        ):
            return "Prodigy CE blocks the SET + FLAT chord that can erase CU170 presets"
        return None


def _alarm(enabled: bool, *, enhanced: bool = False) -> Description:
    fields = {
        "enabled": enabled,
        "hour": 7 if enhanced else 3,
        "minute": 30 if enhanced else 0,
        "weekdays": [0, 4, 6] if enhanced else [],
        "reference_time": "local_start",
        "record_identity": None,
    }
    if enhanced:
        fields.update(slot=1, wake_action="zero_g")
    return method("configure_alarm", {"alarm": fields})


_MLRM_HOLD = bytes.fromhex("24 25 26 27 2e 2f 31 45 46 58 59 62 66 69")
_MLRM_TAP = bytes.fromhex("2b 2c 32 33 34 35 38 39 3c 47 4c 4d 4e 4f 5f 61 63")


class WriteOnly:
    """6BRM and MlRM each have their own key table and a neutral on release."""

    def __init__(self, writer: str, *, legacy: bool) -> None:
        self.writer = writer
        self.legacy = legacy
        self.pressed: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.pressed = None
        elif action == "before":
            if self.pressed is not None:
                raise ValueError("L&P key still held")
        elif action != "write" or uuid != self.writer:
            raise ValueError("wrong L&P writer")
        else:
            if self.legacy:
                if len(data) != 1 or data[0] not in bytes.fromhex("34 37 36 41 38 39 6e"):
                    raise ValueError("unexpected 6BRM token")
                key = data[0]
            else:
                if (
                    len(data) != 5
                    or data[:3] != b"\x6e\x01\x00"
                    or sum(data[:-1]) & 255 != data[-1]
                ):
                    raise ValueError("bad MlRM envelope")
                key = data[3]
                if key in _MLRM_TAP and self.pressed is None:
                    return b""
                if key not in _MLRM_HOLD and key != 0x6E:
                    raise ValueError("unexpected MlRM key")
            if key == 0x6E:
                self.pressed = None
            elif self.pressed in (None, key):
                self.pressed = key
            else:
                raise ValueError("L&P key changed without release")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


_PLAIN_KEYS = frozenset(bytes.fromhex("24 25 26 27 2b 2c 2d 2e 2f 30 31 32 33 39 3c 45 46 47 4c 4d 4e 4f 5f 61 63"))
_SLEEP_KEYS = {0x4500, 0x2E00, 0x4600}
_READS = {
    0x0200: (0x0201, 0x0202, 0x0204, 0x0205),
    0x0900: (0x0901,),
    0x0400: (0x0401, 0x0403),
    0x0600: (0x0602,),
    0x0B01: (0x0B01,),
    0x0B00: (0x0B04,),
    0x0B03: (0x0B03,),
}
_LEVELS = {
    0x0202: (1, 4, 5, 6),
    0x0204: (28, 40),
    0x0205: (0, 1, 2, 3),
    0x0206: (0, 1),
    0x0403: (0, 1),
    0x0602: (0, 1),
    0x0901: (0, 1),
    0x0902: (0, 1),
    0x0903: (0, 1),
    0x0905: (0, 1),
    0x0B01: (0, 1),
    0x0B04: (0, 1),
}


def _record(key: int, value: bytes, opcode: int = 2) -> bytes:
    body = bytes((0x6E, 0x20, 7 + len(value), key >> 8, key & 255, opcode)) + value
    return body + bytes((sum(body) & 255,))


class LpControl:
    """LP Control FEE9. Only a receiver with Device Information uses records."""

    loss_deadline_ms = 200

    def __init__(self, *, enhanced: bool, split_head: bool) -> None:
        self.enhanced = enhanced
        self.keys = _PLAIN_KEYS | ({0xD0, 0xD1} if split_head else {0x3F, 0x40})
        self.subscribed = self.identified = self.frame7 = False
        self.clock: datetime | None = None
        self.state = {
            0x0201: b"\x01\x03\x02\x01",
            0x0202: b"\x00\x05",
            0x0204: b"\x00\x28",
            0x0205: b"\x00\x02",
            0x0401: b"\x00\x10\x20\x30",
            0x0403: b"\x00\x01",
            0x0602: b"\x00\x01",
            0x0901: b"\x00\x01",
            0x0903: b"\x00\x00",
            0x0B01: b"\x00\x01",
            0x0B03: b"\x00\x01",
            0x0B04: b"\x00\x01",
        }
        self.alarms = {3: bytes.fromhex("03 00 07 1e 31 8b")}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.identified = self.subscribed = self.frame7 = False
        elif action == "before":
            # An alarm must set the local clock in the same action.
            self.clock = None
        elif action == "subscribe" and self.enhanced and uuid == _RX:
            self.subscribed = True
        elif action == "read" and self.subscribed and uuid == _MODEL:
            self.identified = True
            # Head, foot, second head, massage, speaker, RGB and occupancy.
            return b"MYBED-C7AC0\x00\x00"
        elif action != "write" or uuid != _WRITER or self.enhanced and not self.identified:
            raise ValueError("expected LP Control W1 write after discovery")
        elif len(data) < 5 or sum(data[:-1]) & 255 != data[-1]:
            raise ValueError("bad LP Control checksum")
        elif data[:2] == b"\x6e\x01" and len(data) == 5:
            key = int.from_bytes(data[2:4], "big")
            if key not in self.keys and not (self.frame7 and key in _SLEEP_KEYS):
                raise ValueError("LP Control key not in selected layout")
        elif data[:2] == b"\x6e\x20" and len(data) >= 8 and data[2] == len(data):
            key = int.from_bytes(data[3:5], "big")
            value = data[6:-1]
            if data[5] == 0 and value == b"\0":
                if key == 0x0501:
                    frames = [_record(key, alarm) for alarm in self.alarms.values()]
                elif key in _READS:
                    frames = [_record(k, self.state[k]) for k in _READS[key]]
                    if key == 0x0B03:
                        self.frame7 = self.state[key] == b"\x00\x01"
                else:
                    raise ValueError(f"unexpected LP Control read {key:04x}")
                if self.enhanced:
                    notify(_RX, b"".join(frames))
            elif self.enhanced and data[5] == 1:
                self._write(key, value, notify)
            else:
                raise ValueError("unexpected LP Control operation")
        else:
            raise ValueError("bad LP Control envelope")
        return b""

    def _write(self, key: int, value: bytes, notify: Notify) -> None:
        if key == 0x0803 and len(value) == 6:
            year, month, day, hour, minute, second = value
            self.clock = datetime(1970 + year, month, day, hour, minute, second)
            return
        if key == 0x0502 and len(value) == 1 and value[0] <= 7:
            self.alarms.pop(value[0], None)
            notify(_RX, _record(key, value, opcode=3))
            return
        if key == 0x0501 and len(value) == 6 and self.clock is not None:
            slot, reserved, hour, minute, action, days = value
            if not (
                slot <= 7
                and reserved == 0
                and hour < 24
                and minute < 60
                and action in (0x45, 0x2E, 0x46)
                and days & 1
            ):
                raise ValueError("invalid Frame7 alarm")
            self.alarms[slot] = value
        elif key == 0x0201 and len(value) == 2 and value[0] in (1, 2) and value[1] <= 3:
            levels = bytearray(self.state[key])
            levels[2 * value[0] - 1] = value[1]
            self.state[key] = bytes(levels)
        elif key == 0x0401 and len(value) == 4 and not value[0]:
            self.state[key] = value
        elif (
            key in _LEVELS
            and len(value) == 2
            and value[0] == (1 if key == 0x0902 else 0)
            and value[1] in _LEVELS[key]
        ):
            if key not in self.state:
                return  # Speaker keys and massage power have no corresponding state record.
            self.state[key] = value
        else:
            raise ValueError(f"bad LP Control write {key:04x}:{value.hex()}")
        notify(_RX, _record(key, value, opcode=3))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.enhanced
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail == _LOST
        ):
            return "LP Control lost its enhanced receiver between movement refreshes"
        if declared or error != "ServiceValidationError":
            return None
        for motor in ("pillow", "lumbar"):
            if name in (f"{motor}_up", f"{motor}_down") and detail == f"Contract Test Bed does not support {motor} movement.":
                return "The selected LP Control model has no matching actuator"
        if self.enhanced:
            for zone in ("head", "foot"):
                if name == f"massage_{zone}_toggle" and detail == f"Contract Test Bed does not support toggling {zone} massage.":
                    return "A model-present receiver sets the selected massage level"
            return None
        if name == "sync_clock" and detail == "Contract Test Bed has no clock to set.":
            return "The five-byte LP Control route has no calendar record"
        if name == "light_color" and detail == "Contract Test Bed does not support light colour.":
            return "The five-byte LP Control route only has a light toggle"
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout["services"]
    props = route.layout.get("properties", {})
    if route.bed_type in ("leggett_gen2", "leggett_platt") and {_TX, _STATE} <= set(
        services.get(_GEN2, ())
    ):
        if route.receiver_options.get("split_head"):
            return Recipe(
                Gen2(split_head=True),
                lease_motor="second_head",
                renew=(1200, 800),
                extra={
                    "lock_second_head": method("set_remote_control_lock", True),
                    "locked:second_head_up": cover("second_head", "open"),
                    "locked:second_head_release": cover("second_head", "stop"),
                    "locked:global_stop": method("stop_all"),
                    "unlock_second_head": method("set_remote_control_lock", False),
                    "unlocked:second_head_down": cover("second_head", "close"),
                },
            )
        return Recipe(
            Gen2(early_status=route.receiver_options.get("early_status", False)), renew=(1200, 800)
        )
    if route.bed_type == "lp_comfort" and {_TX, _ACK, _STATE} <= set(props):
        product = route.entry_data.get("product_type")
        if product == "bed" or product is None:
            product = 10000
        if product not in _COMFORT:
            return None
        bed = Comfort(product, route)
        if product == 10014:
            return Recipe(bed, finite=FiniteProbe(method("massage_off"), 125, 50))
        if product == 10016:
            return Recipe(
                bed,
                renew=(1200, 800),
                extra={
                    "half_brightness": method("set_light_level", 2),
                    "save_blue": press("save_light_default"),
                },
            )
        if product == 10000:
            return Recipe(
                bed,
                renew=(1200, 800),
                extra={
                    "half_brightness": method("set_light_level", 2),
                    "half_crimson": set_value("select", "light_color_preset", "crimson"),
                    "lock": set_value("switch", "control_lock", True),
                    "locked:back_up": cover("back", "open"),
                    "locked:stop": method("stop_all"),
                    "unlock": set_value("switch", "control_lock", False),
                    "unlocked:back_up": cover("back", "open"),
                },
            )
        if product == 10010:
            return Recipe(
                bed,
                renew=(1200, 800),
                loss_after_ms=350,
                extra={
                    "snore_timer_15": method("set_snore_timer", 15),
                    "preview_rgb": method("set_light_color", {"tuple": [17, 34, 51]}),
                    "save_rgb": press("save_light_default"),
                    "fault:link_loss": cover("back", "open"),
                    "after_reconnect:back_up": cover("back", "open"),
                },
            )
        return Recipe(bed, renew=(1200, 800))
    if route.bed_type == "leggett_okin" and {_LED, _KEY} <= set(services.get(_OKIN, ())):
        profile = route.entry_data.get("leggett_app_profile", "prodigy4")
        if profile not in _PROFILE_HELD:
            return None
        # The CE vectors distinguish each favorite index, including fixed Snore.
        timers = {
            "sleep_timer_90": method("set_sleep_timer", 90, 0 if profile == "lp_control" else 3)
        }
        if profile == "prodigy2l":
            timers["sleep_timer_30:3"] = method("set_sleep_timer", 30, 3)
        else:
            for slot in (1, 2) if profile == "lp_control" else (1, 2, 4):
                timers[f"sleep_timer_90:{slot}"] = method("set_sleep_timer", 90, slot)
        return Recipe(
            Okin(profile, route),
            renew=(1200, 800),
            lease_control="flat",
            extra={
                **timers,
                "alarm_timer_90": method("set_alarm_timer", 90),
                "alarm:local": _alarm(True),
                "alarm:disable": _alarm(False),
            },
        )
    if route.bed_type == "leggett_lp_legacy":
        writer = route.entry_data.get("lp_legacy_write_uuid")
        if (
            isinstance(writer, str)
            and "write" in props.get(writer, ())
            and route.entry_data.get("lp_legacy_model") == "6BRM"
            and route.entry_data.get("lp_legacy_mode") == "legacy"
        ):
            return Recipe(WriteOnly(writer, legacy=True), renew=(1200, 800))
    if (
        route.bed_type == "leggett_wilinke"
        and _WRITER in services.get(_FEE9, ())
        and not route.variant
    ):
        return Recipe(
            WriteOnly(_WRITER, legacy=False),
            renew=(1200, 800),
            extra={"massage_wave": method("massage_wave_toggle")},
        )
    if (
        route.bed_type == "leggett_wilinke"
        and _WRITER in services.get(_FEE9, ())
        and route.variant == "lp_control"
    ):
        enhanced = _MODEL in services.get(_DIS, ())
        motors = route.entry_data.get("product_type")
        if motors not in ("head1_head2_feet", "pillow_head_feet", "auto"):
            return None
        extra = (
            {
                "alarm:local": _alarm(True, enhanced=True),
                "fault:link_loss": cover("back", "open"),
                "after_reconnect:back_up": cover("back", "open"),
                "alarm:delete": _alarm(False, enhanced=True),
            }
            if enhanced
            else {}
        )
        extra["stop:after_preset"] = steps(method("preset_zero_g"), method("stop_all"))
        return Recipe(
            LpControl(enhanced=enhanced, split_head=motors == "head1_head2_feet"),
            renew=(1200, 800),
            extra=extra,
            loss_after_ms=100 if enhanced else None,
        )
    return None
