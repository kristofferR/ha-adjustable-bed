"""FFE1 receiver from the frozen HomeKobo 1.4, Sweet Night 1.0.6, SealyMotionFlex
1.0.3, Sophie 1.0.6 (including A124-001), Sleep Sophie 4.0 and FlexiRest 1.0.4 reports.

The fixtures use synthetic initial state and callback timing. Replies use the
reported parser prefixes and fields only, with no inferred suffix or checksum.
Sophie/FlexiRest saved-setting echoes use the complete literals from their
parser tables. Sleep Sophie consumes the local Android-style write echo in
the controller already. None of the six apps reports measured motor position.
"""

from __future__ import annotations

from datetime import datetime

from scripts import wire_calls

from . import FiniteProbe, Notify, Recipe, Route

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_HEADER = b"\xff" * 4
_BG_TAP = bytes.fromhex("ffffffff0500000000d814")
_PRESETS = {5, 9, 10, 11, 15}
_SHORTCUTS = {
    3: {0x18: 5, 0x20: 9, 0x28: 10, 0x30: 11, 0x38: 15},
    9: {0x16: 5, 0x1F: 9, 0x28: 10, 0x31: 11, 0x3A: 15},
}
_SLEEP_QUERIES = {
    "A": (0x916, 0x91F, 0x928, 0x931, 0x93A),
    "B": (0x314, 0x31C, 0x324, 0x32C, 0x93A),
    "C": (0x318, 0x320, 0x328, 0x330, 0x338),
    "D": (0x318, 0x320, 0x328, 0x330, 0x93A),
    "E": (0x976, 0x97F, 0x964, 0x96D, 0x93A),
    "F": (0x964, 0x96D, 0x964, 0x97F, 0x93A),
    "G": (0x964, 0x96D, 0x976, 0x97F, 0x93A),
}
_SLEEP_MEM1_CONTEXT = {0x928, 0x324, 0x328}
_MOVE_CODES = {1, 2, 3, 4, 6, 7, 13, 14, 33, 34, 40, 41}
_MASSAGE_LEVELS = ((0, 0x1E, 0x1F, 0x20), (0, 0x21, 0x22, 0x23), (0x24, 0x25, 0x26, 0x27))
_BRIGHTNESS_PROBES = {"lights_on", "lights_off", *(f"light_level_{level}" for level in range(11))}
_UNSAVED = "Save this memory position before recalling it"
_NAMED_Q2 = ("QMS-MQ", "QMS2", "QMS3", "S3-2")


def _crc(data: bytes) -> bytes:
    # HomeKobo and Sweet Night independently verified the literal CRC.
    remainder = 0xFFFF
    for byte in data:
        for shift in range(8):
            bit = (remainder ^ (byte >> shift)) & 1
            remainder >>= 1
            if bit:
                remainder ^= 0xA001
    return remainder.to_bytes(2, "little")


def _decimal(value: int) -> int:
    digits = f"{value:02x}"
    if not digits.isdecimal():
        raise ValueError(f"invalid decimal pair {digits}")
    return int(digits)


class Solace:
    def __init__(
        self, profile: str, name: str, *, accessories: bool, audio: bool, group: str
    ) -> None:
        self.profile, self.name = profile, name
        self.accessories, self.audio = accessories, audio
        self.saved = (
            {10, 11}
            if profile in {"flexirest", "sophie", "home_k1", "home_k2", "common"}
            else set()
        )
        if profile == "sleep_sophie" and group in "ABCD":
            self.saved.add(10)
        if profile == "sophie" and not accessories:
            self.saved.clear()
        self.query_group = group
        self.held: int | None = None
        self.preset: tuple[int, int] | None = None
        self.light = 5
        self.synced = True
        self.massage = [0, 0, 0]
        self.massage_until = 0
        self.light_until = 0
        self.volume = 2
        self.track = 0
        self.clock: datetime | None = None
        # Preserve FlexiRest's persisted alarm readback and legacy reapply probe.
        status = 0x1F if audio else 0x0F
        self.alarm = bytes((status, 0x07, 0x30, 0, 0x8A, 1, 2, 1, 0))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("Solace movement ended without D700 release")
        elif action == "disconnect":
            self.held = None
        elif uuid != _FFE1:
            raise ValueError(f"unexpected Solace characteristic {uuid}")
        elif action == "subscribe":
            # Sophie N7 can arrive unsolicited. No query association is proven.
            if self.profile == "sophie" and self.accessories:
                notify(_FFE1, _HEADER + b"\x01\x00\x03\x0b\x00")
        elif action == "read" and self.profile == "sleep_sophie":
            # F1 exposes the result of a read, with no defined current value.
            return b""
        elif action == "write":
            self._write(data, now_ms, notify)
        elif action != "unsubscribe":
            raise ValueError(f"unexpected Solace operation {action}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.massage_until and now_ms >= self.massage_until:
            self.massage, self.massage_until = [0, 0, 0], 0
        if self.light_until and now_ms >= self.light_until:
            self.light, self.light_until = 0, 0

        if data == _BG_TAP and self.profile in {"sophie", "sleep_sophie"}:
            return  # Label and literal proven. Physical effect unspecified.
        if not data.startswith(_HEADER) or len(data) < 11 or data[5]:
            raise ValueError(f"invalid Solace frame {data.hex()}")
        if (
            data[4] == 1
            and data[7] == len(data)
            and data[-2:] == sum(data[:-2]).to_bytes(2, "little")
        ):
            self._settings(data[6], data[8:-2], notify)
        elif len(data) == 11 and data[-2:] == _crc(data[:-2]):
            if data[4] == 3 and data[7] == 0:
                self._query(data[6], data[8], notify)
            elif data[4] == 5:
                self._control(data, now_ms, notify)
            else:
                raise ValueError(f"unknown Solace packet type {data.hex()}")
        else:
            raise ValueError(f"invalid Solace trailer or length {data.hex()}")

    def _query(self, register: int, count: int, notify: Notify) -> None:
        if self.profile == "sleep_sophie":
            query = (count << 8) | register
            if query not in _SLEEP_QUERIES[self.query_group]:
                raise ValueError(f"unexpected Sleep Sophie query {query:03x}")
            # F2 only proves the token following these query echoes. It has no
            # complete reply envelope. E/F/G have different saved-slot queries.
            if query in _SLEEP_MEM1_CONTEXT and 10 in self.saved:
                notify(_FFE1, b"\x00\x0a")
            return
        if (register, count) == (0x5A, 2) and self.profile == "flexirest":
            notify(_FFE1, _HEADER + bytes.fromhex("030460090000"))
            return
        q1 = self.profile == "home_k1" or (
            self.profile in {"home_k2", "sophie"}
            and not any(token in self.name for token in _NAMED_Q2)
        )
        if count != (9 if q1 else 3) or (slot := _SHORTCUTS[count].get(register)) is None:
            raise ValueError(f"unknown Solace query register {register:02x}/{count}")
        if slot in self.saved:
            if count == 3:
                notify(_FFE1, _HEADER + bytes((3, 6, 0, slot)))
            else:
                # Base Solace currently ignores the HomeKobo 03 12 markers.
                tv = 0xA5 if self.profile == "home_k1" else 0xAB
                value = {5: tv, 9: 0xA9, 10: 0xAA, 11: 0xAB, 15: 0xAF}[slot]
                notify(_FFE1, _HEADER + bytes((3, 0x12, 0, value)))

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        group, arg, code = data[6:9]
        if group == 0 and arg == 0 and code == 0:
            self.held = None
        elif group == 0 and arg == 0 and code in _MOVE_CODES:
            if self.held is not None:
                raise ValueError("Solace movement restarted before release")
            self.held = code
        elif group == 0 and arg == 0 and code in {5, 8, 9, 15, 0x2A, 0x6A}:
            self.preset = (code, 0)
        elif (
            group == 0
            and code in _PRESETS
            and arg >> 4 == code
            and (branch := arg & 15) in {0, 1, 15}
        ):
            if branch == 1:
                if code in self.saved:
                    self.preset = (code, arg)
                return
            if branch == 0:
                self.saved.add(code)
            else:
                self.saved.discard(code)
            if self.profile not in {"sleep_sophie", "unverified"}:
                notify(_FFE1, data)
        elif group == 0 and arg == 0 and 0x10 <= code <= 0x15:
            zone = (code - 0x10) // 2
            delta = -1 if code & 1 else 1
            self.massage[zone] = max(0, min(3, self.massage[zone] + delta))
            if self.profile in {"sophie", "flexirest", "home_k1", "home_k2", "home_w4"}:
                body = _HEADER + bytes(
                    (5, 0, 0, zone + 1, _MASSAGE_LEVELS[zone][self.massage[zone]])
                )
                notify(_FFE1, body + _crc(body))
        elif group == 0 and arg == 0 and 0x16 <= code <= 0x18:
            self.massage_until = now_ms + (code - 0x15) * 600_000
        elif group == 0 and arg == 0 and code == 0x1C:
            self.massage, self.massage_until = [0, 0, 0], 0
        elif group == 0 and arg == 0 and 0x19 <= code <= 0x1B:
            self.light_until = now_ms + (600_000, 28_800_000, 36_000_000)[code - 0x19]
        elif group == 0 and (code == 0x23 and arg <= 10 or code == 0x4B and arg == 0):
            self.light = arg
            self.light_until = 0
        elif (group, arg, code) == (5, 255, 0x23):
            if self.accessories:
                notify(_FFE1, _HEADER + bytes((5, 0, 1, self.light)))
        elif group != 5 or arg != 0 or code not in range(0xE3, 0xE7):
            raise ValueError(f"unknown Solace control {data.hex()}")

    def _settings(self, opcode: int, values: bytes, notify: Notify) -> None:
        if opcode == 1 and len(values) == 7:
            hour, minute, second, weekday, year, month, day = map(_decimal, values)
            self.clock = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != self.clock.isoweekday():
                raise ValueError("Solace clock weekday differs from its date")
            if self.profile == "flexirest":
                notify(_FFE1, _HEADER + b"\x01\x00\x04\x13" + self.alarm)
        elif opcode == 2 and len(values) == 9:
            switch, hour, minute, second, days, repeat, mode, massage, sound = values
            if (
                switch not in (1, 0xA1)
                or _decimal(hour) > 23
                or _decimal(minute) > 59
                or second != 0
                or days & 1
                or repeat != bool(days)
                or mode not in range(1, 7)
                or massage not in (0, 1)
                or sound not in ((0, *range(0x11, 0x16)) if self.audio else (0, 1))
            ):
                raise ValueError("invalid Solace alarm fields")
            status = (
                (0x1F if self.audio else 0x0F) if switch == 1 else (0xA1 if self.audio else 0xAF)
            )
            self.alarm = bytes((status,)) + values[1:]
            if self.accessories:
                notify(_FFE1, _HEADER + b"\x01\x00\x04\x13" + self.alarm)
        elif (opcode, values) in {(9, b"\x00"), (9, b"\x01"), (10, b"\x0f")}:
            if opcode == 9:
                self.synced = bool(values[0])
            if self.accessories:
                notify(_FFE1, _HEADER + bytes((1, 0, opcode, 11, self.synced)))
        elif opcode == 0x13 and len(values) == 1 and values[0] in (0, 255, *range(1, 6)):
            self.track = values[0]
        elif opcode == 0x14 and len(values) == 1 and values[0] in range(1, 6):
            self.volume = values[0]
        elif opcode == 0x15 and values == b"\x00":
            if self.audio:
                notify(_FFE1, _HEADER + bytes((1, 0, 0x15, 11, self.volume)))
        else:
            raise ValueError(f"unknown Solace settings write {opcode:02x}/{values.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.profile == "flexirest"
            and not self.audio
            and not declared
            and name
            in {"solace_music_off", "solace_music_toggle", "solace_music_1", "solace_volume_5"}
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support music on a bed that reports no audio."
        ):
            return "The FlexiRest alarm status reports no bed audio"
        if error != "ValueError":
            return None
        if self.profile in {"sophie", "sleep_sophie", "flexirest"} and detail == _UNSAVED:
            if name == "memory_recall_1" and (
                self.profile == "sophie"
                and not self.accessories
                or self.profile == "sleep_sophie"
                and self.query_group in "EFG"
            ):
                return "No saved record has been reported for Memory 1"
            if (
                name == "memory_recall_2"
                and self.profile in {"sophie", "flexirest"}
                and self.accessories
            ):
                return "The preceding programming action cleared the reported Memory 2"
            if name == "recall_after_clear":
                return "The echoed clear removed Memory 1"
        if self.profile == "sophie" and not self.accessories:
            if name in _BRIGHTNESS_PROBES and detail == (
                "Sophie has not reported brightness support yet; try again in a moment"
            ):
                return "Sophie brightness requires an advertised level"
            if name in {"set_synchro_on", "set_synchro_off"} and detail == (
                "Sophie synchronization support has not been reported"
            ):
                return "Sophie synchronization requires its support response"
            if (
                name == "program_local_alarm"
                and detail == "Sophie alarm support has not been reported"
            ):
                return "Sophie alarm requires a compatible status report"
        if name == "program_qms2_alarm_massage" and detail == "QMS2 does not expose alarm massage":
            if self.profile in {"sophie", "flexirest"} and "QMS2" in self.name:
                return "QMS2 hides its alarm massage control"
        return None


def _alarm(wake: str, *, massage: bool, sound: str) -> wire_calls.Description:
    return wire_calls.method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": 6,
                "minute": 45,
                "weekdays": [0, 3, 6],
                "wake_action": wake,
                "massage": massage,
                "sound": sound,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    name = str(route.entry_data.get("ble_device_name", "")).upper()
    profile = route.variant or "auto"
    if profile in {"auto", "homekobo"}:
        if name.startswith("SEALYMF"):
            profile = "motion_flex"
        elif name.startswith(("QMS-IQ", "QMS-I06", "QMS-LQ", "QMS-L04", "QMS-NQ", "QMS3")):
            profile = "home_k1"
        elif name.startswith(("QMS-JQ-D", "QMS4")):
            profile = "home_k2"
        elif name.startswith(("QMS-MQ", "QMS2", "MY QMS2")):
            profile = "home_w4" if profile == "homekobo" else "common"
        else:
            profile = "unverified"
    if profile not in {
        "unverified",
        "home_k1",
        "home_k2",
        "home_w4",
        "common",
        "sophie",
        "sleep_sophie",
        "flexirest",
        "motion_flex",
    }:
        return None

    group = str(route.receiver_options.get("query_group", ""))
    if profile == "sleep_sophie" and group not in _SLEEP_QUERIES:
        raise ValueError("missing Sleep Sophie name group's query schedule")
    accessories = profile in {"sophie", "flexirest", "motion_flex"} and (
        route.receiver_options.get("advertise_accessories", True) is True
    )
    audio = profile == "motion_flex" or profile == "flexirest" and name == "QMS2"
    bed = Solace(profile, name, accessories=accessories, audio=audio, group=group)
    extra: dict[str, wire_calls.Description] = {}
    if profile in {"sophie", "flexirest", "sleep_sophie"}:
        if 10 not in bed.saved:
            extra["program_clear_memory_1"] = wire_calls.method("program_memory", 1)
        extra["recall_after_clear"] = wire_calls.method("preset_memory", 1)
        extra["program_memory_1_again"] = wire_calls.method("program_memory", 1)
        extra["recall_saved_memory_1"] = wire_calls.method("preset_memory", 1)
        extra["restore_memory_2"] = (
            wire_calls.steps(
                wire_calls.method("program_memory", 2),
                wire_calls.method("preset_memory", 2),
            )
            if profile != "sleep_sophie" and accessories
            else wire_calls.method("preset_memory", 2)
        )
    if profile in {"sophie", "flexirest", "motion_flex"}:
        wake = "zero_g_left" if "QMS-430" in name else "memory_1"
        sound = "music_3" if audio else "alarm"
        extra["program_local_alarm"] = _alarm(wake, massage="QMS2" not in name, sound=sound)
        if "QMS2" in name:
            extra["program_qms2_alarm_massage"] = _alarm(wake, massage=True, sound=sound)
    # The older name-selected base controller runs its queries as a detached task.
    startup: tuple[dict[str, int], ...] = (
        ({"wait_ms": 4000},) if profile in {"home_k1", "home_k2", "common", "motion_flex"} else ()
    )
    # The unnamed manual route does not advertise renewable execution.
    finite = (
        FiniteProbe(wire_calls.cover("back", "open"), 90, 40) if profile == "unverified" else None
    )
    return Recipe(
        bed,
        startup=startup,
        extra=extra,
        finite=finite,
        renew=None if finite else (1200, 800),
    )
