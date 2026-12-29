"""FFE1 from HomeKobo 1.4, Sweet Night 1.0.6 and Sealy MotionFlex 1.0.5,
Sealy FlexiRest 1.0.4 (corrected K1), com.sddq.sophienew 1.0.6 (A124-001)
and com.sddq.sophie 4.0 (corrected A161). The manual fallback uses the
pre-v5 frames in tests/ff_frame_vectors.py and docs/beds/ff_frame.md.

The apps enumerate services. Hosting UUIDs, properties, initial selections,
link loss, callback timing and persistence are synthetic. Replies exercise
the reported parser fields, without guessing trailers or motor positions.
A callback echo is not evidence of a physical acknowledgment.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, cover, method, press, steps

from . import FiniteProbe, Notify, Recipe, Route

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_HEADER = b"\xff" * 4
_STOP = "0500000000d700"
_MOTORS = {"05000000039701", "0500000004d6c3", "05000000065702", "050000000796c2"}
_HEAD_HIP = {"050000000116c0", "050000000256c1", "050000000d16c5", "050000000e56c4"}
_PANELS = {"sophie", "sleep_sophie", "flexirest"}
_CLOCKS = {"sophie", "flexirest", "motion_flex"}
_MASSAGE_PANELS = _PANELS | {"motion_flex"}

# Literal tails following the four FF bytes. In particular the D814 header
# tap and the D700 motor release have identical bodies and different trailers.
_PRESETS = {
    "0500000008d6c6",
    "05000000051703",
    "05000000091706",
    "050000000f9704",
    "05000051052a93",
    "05000091097a96",
    "050000f10fd294",
    "050000a10a2e97",
    "050000b10be297",  # HA's distinct M2. Sweet Night itself repeats M1 here.
}
_PROGRAM = {
    "050000a00a2f07",
    "050000af0a2af7",
    "050000b00be307",
    "050000bf0be6f7",
    "05000050052b03",
    "0500005f052ef3",
    "05000090097b06",
    "0500009f097ef6",
    "050000f00fd304",
    "050000ff0fd6f4",
}
_LIGHT_LEVELS = {
    "050000002396d9",
    "05000001239749",
    "050000022397b9",
    "05000003239629",
    "05000004239419",
    "05000005239589",
    "05000006239579",
    "050000072394e9",
    "05000008239119",
    "05000009239089",
    "0500000a239079",
}
_LIGHT_TIMERS = {"050000001916ca", "050000001a56cb", "050000001b970b"}
_MASSAGE_TIMERS = {"050000001656ce", "0500000017970e", "0500000018d70a", "050000001cd6c9"}
_MASSAGE = {
    "0500000010d6cc",
    "0500000011170c",
    "0500000012570d",
    "050000001396cd",
    "0500000014d70f",
    "050000001516cf",
}
# Sophie N4 and FlexiRest N3. Sleep Sophie F3 recognizes only the two-byte tokens.
_LEVELS = (
    ("0100d690", "011e5698", "011f9758", "0120d748"),
    ("0200d660", "02211678", "02225679", "022397b9"),
    ("0324d7eb", "0325162b", "0326562a", "032797ea"),
)
_SYNC = {"0100090b001104", "0100090b011204", "01000a0b0f2104"}

# Historical direct HA probes can write even where the app exposes no
# corresponding control. Keep those exact bytes silent on such routes.
_PROBES = _HEAD_HIP | {
    "0500000028d71e",
    "050000002916de",
    "050000006a572f",
    "05000500e4c74a",
    "05000500e38688",
    "05000500e5068a",
    "05000500e6468b",
    "050000002396d9",
    "0500000a239079",
    "0100130b001b04",
    "0100130bff1a05",
    "0100130b011c04",
    "0100140b052104",
    "0100150b001d04",
}

# Saved-state queries in M1, M2, TV, Zero G, Anti-snore order.
_Q1 = ("2800091f0e", "310009cec9", "1600097ec2", "1f0009aec0", "3a0009bf0b")
_Q2 = ("2800039f09", "3000031f0e", "1800039f06", "2000031ecb", "3800039ecc")
_SLOTS = (10, 11, 5, 9, 15)
_SLEEP_SLOTS = {
    **dict(zip(_Q1, _SLOTS, strict=True)),
    **dict(zip(_Q2, _SLOTS, strict=True)),
    "1400035f05": 5,
    "1c0003dec7": 9,
    "2400035f0a": 10,
    "2c0003dec8": 11,
}
_NAMED = ("QMS-MQ", "QMS2", "S3-2", "QMS3")
_BRIGHTNESS = {"lights_on", "lights_off", *(f"light_level_{n}" for n in range(11))}
_NO_AUDIO = {"solace_music_off", "solace_music_toggle", "solace_music_1", "solace_volume_5"}


def _sleep_schedule(name: str) -> tuple[str, ...]:
    """A161's ordered TYPE selection and five writes, including group F's repeated 64."""
    if any(
        token in name
        for token in (
            "JQ",
            "NQ",
            "QMS-700",
            "QMS-923",
            "QMS-N03",
            "QMS-J04",
            "QMS-950",
            "QMS-914",
            "QMS-954",
            "IQ",
            "I06",
            "LQ",
            "L04",
        )
    ):
        return (*_Q1[2:4], *_Q1[:2], _Q1[4])
    if ("KQ" in name and "2" not in name) or "QMS-K01" in name or "H" in name:
        return ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", _Q1[4])
    if "420" in name or "443" in name or "720" in name:
        return ("7600097edc", "7f0009aede", "640009ded9", "6d00090edb", _Q1[4])
    if "U700" in name:
        return ("640009ded9", "6d00090edb", "640009ded9", "7f0009aede", _Q1[4])
    if any(token in name for token in ("430", "444", "730")):
        return ("640009ded9", "6d00090edb", "7600097edc", "7f0009aede", _Q1[4])
    if "KQ2" in name or "QMS-K12" in name:
        return (*_Q2[2:4], *_Q2[:2], _Q1[4])
    if any(
        token in name
        for token in (
            "540Q",
            "370Q",
            "MQ",
            "QMS-M02",
            "QMS-UPS",
            "QMS-442",
            "QMS-192",
            "QMS-542",
            "QMS-152",
        )
    ):
        return (*_Q2[2:4], *_Q2[:2], _Q2[4])
    return (*_Q1[2:4], *_Q1[:2], _Q1[4])


def _decimal(value: int) -> int:
    digits = f"{value:02x}"
    if not digits.isdecimal():
        raise ValueError("invalid packed decimal")
    return int(digits)


class Solace:
    def __init__(self, profile: str, name: str, route: Route) -> None:
        self.profile = profile
        self.reports = route.receiver_options.get("reports") is not False
        self.audio = (profile == "motion_flex" and route.receiver_options.get("audio") is not False) or (
            profile == "flexirest" and route.receiver_options.get("audio") is True
        )
        self.side_alarm = profile == "sophie" and any(
            token in name.upper() for token in ("QMS-430", "QMS-444", "QMS-DFQ")
        )
        self.no_alarm_massage = profile in {"sophie", "flexirest", "motion_flex"} and "QMS2" in name.upper()
        services = [s for s, chars in route.layout.get("services", {}).items() if _FFE1 in chars]
        self.writer = services[-1] if services else None
        if profile == "sleep_sophie":
            self.queries = _sleep_schedule(name)
        elif profile == "home_k1" or (
            profile in {"sophie", "home_k2"} and not any(token in name for token in _NAMED)
        ):
            self.queries = _Q1
        else:
            self.queries = _Q2
        self.query_index = 0
        self.silent_preset_query = False
        self.held = False
        # The fixture chooses which slots were already programmed on this bed.
        self.saved: set[int] = (
            set(route.receiver_options.get("saved_slots", (10,))) if self.reports else set()
        )
        self.cleared = False
        self.light = 5
        self.sync = True
        self.levels = [2, 0, 0] if profile == "sleep_sophie" else [0, 0, 0]
        self.volume = 2
        self.alarm = bytes.fromhex("0100030b00")
        if profile == "motion_flex" and self.audio:
            mode = int(route.receiver_options.get("retained_mode", 4))
            self.alarm = bytes.fromhex(f"010004131f0645008a01{mode:02x}0115")
        elif profile in {"flexirest", "motion_flex"}:
            status = "1f" if self.audio else "0f"
            self.alarm = bytes.fromhex(f"01000413{status}0730008a01020100")
        self.audio_reported = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.writer:
            if self.profile == "motion_flex" and action == "subscribe" and uuid == _FFE1:
                return b""
            if self.profile != "sleep_sophie" or action not in {"subscribe", "read"}:
                raise ValueError("expected the last FFE1 service")
            if uuid != _FFE1:
                raise ValueError("unexpected characteristic")
            return bytes.fromhex(_LEVELS[0][self.levels[0]][:4]) if action == "read" else b""
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.held = False
            return b""
        if self.held and (action != "write" or data != _HEADER + bytes.fromhex(_STOP)):
            raise ValueError("missing Solace D700 release")
        if action == "before":
            return b""
        if uuid != _FFE1:
            raise ValueError("unexpected characteristic")
        if action == "subscribe":
            self.query_index = 0
            if self.profile in {"sophie", "motion_flex"} and self.reports:
                # N7/N8 can arrive unsolicited. No alarm query is established.
                notify(uuid, _HEADER + self.alarm)
        elif action == "read" and self.profile == "sleep_sophie":
            # F1/F2: a successful read can carry the unconditional M1 marker.
            return b"\x00\xaa" if 10 in self.saved else b""
        elif action == "write":
            reply = self._write(data)
            if self.reports and reply:
                notify(uuid, reply)
        else:
            raise ValueError(f"unexpected Solace operation {action}")
        return b""

    def _query(self, tail: str) -> bytes | None:
        if self.profile == "motion_flex":
            if tail not in self.queries:
                raise ValueError(f"unexpected MotionFlex preset query {tail}")
        elif self.profile == "unverified" or tail != self.queries[self.query_index]:
            raise ValueError(f"unexpected Solace query {tail}")
        else:
            self.query_index = (self.query_index + 1) % len(self.queries)
        if self.profile == "sleep_sophie":
            # F2 uses the preceding local write echo as context. E/F/G's
            # other registers do not establish the visible memory slots.
            slot = _SLEEP_SLOTS.get(tail)
            return bytes((0, slot)) if slot is not None and slot in self.saved else None
        slot = _SLOTS[self.queries.index(tail)]
        self.silent_preset_query = slot not in self.saved
        if slot not in self.saved:
            return None
        if self.queries == _Q2:
            return _HEADER + bytes((3, 6, 0, slot))
        # Home K2 Q1 and Sophie's fallback both check AB twice.
        marker = 0xAB if slot == 5 and self.profile != "home_k1" else 0xA0 + slot
        return _HEADER + bytes((3, 0x12, 0, marker))

    def _write(self, data: bytes) -> bytes | None:
        if not data.startswith(_HEADER):
            raise ValueError("invalid Solace header")
        tail = data[4:].hex()
        profile = self.profile
        if tail == _STOP:
            self.held = False
        elif tail in _MOTORS or profile in {"home_k1", "home_k2"} and tail in _HEAD_HIP:
            self.held = True
        elif tail == "03005a0002fed2" and profile == "flexirest":
            return _HEADER + bytes.fromhex("030460090014")  # N9: back motor overload
        elif tail.startswith("0300"):
            return self._query(tail[4:])
        elif tail in _PROGRAM:
            if profile != "unverified":
                slot = data[8]
                if data[7] & 15:
                    self.saved.discard(slot)
                    self.cleared |= slot == 10
                else:
                    self.saved.add(slot)
                if profile != "sleep_sophie":  # Sleep Sophie already consumes a local echo.
                    return data
        elif tail in _MASSAGE:
            if profile in _MASSAGE_PANELS:
                zone, down = divmod(data[8] - 0x10, 2)
                self.levels[zone] = max(0, min(3, self.levels[zone] + (-1 if down else 1)))
                level = _LEVELS[zone][self.levels[zone]]
                if profile == "sleep_sophie":
                    return bytes.fromhex(level[:4])
                return _HEADER + bytes.fromhex("050000" + level)
        elif tail in _MASSAGE_TIMERS:
            if data[8] == 0x1C:
                self.levels = [0, 0, 0]
        elif tail == "0500000000d814" and profile in {"sophie", "sleep_sophie"}:
            return None
        elif tail in _LIGHT_LEVELS and profile in _CLOCKS:
            self.light = data[7]
        elif tail == "050000004b9737" and profile == "flexirest":
            self.light = 0
        elif tail == "050005ff23c728" and profile in _CLOCKS:
            return _HEADER + bytes((5, 0, 1, self.light))
        elif tail in _SYNC and profile in {"sophie", "flexirest"}:
            if data[6] == 9:
                self.sync = bool(data[8])
            return data[:8] + bytes((self.sync,))
        elif data[4:8] in (b"\x01\x00\x01\x11", b"\x01\x00\x02\x13") and profile in _CLOCKS:
            return self._time(data)
        elif self.audio and data[4:7] in (b"\x01\x00\x13", b"\x01\x00\x14", b"\x01\x00\x15"):
            if (
                len(data) != 11
                or data[7] != 11
                or sum(data[:9]) != int.from_bytes(data[9:], "little")
            ):
                raise ValueError("invalid Solace audio frame")
            opcode, value = data[6], data[8]
            if opcode == 0x15 and value == 0:
                return data[:8] + bytes((self.volume,))
            if opcode == 0x14 and 1 <= value <= 5:
                self.volume = value
            elif opcode != 0x13 or value not in (
                (0, 1, 2, 3, 4, 5, 0x81, 0x82, 0x83, 0x84, 0x85, 255)
                if profile == "motion_flex" else (0, 1, 2, 3, 4, 5, 255)
            ):
                raise ValueError("invalid Solace audio selection")
        elif tail in _PRESETS:
            if profile in _PANELS and data[7] and data[8] not in self.saved:
                raise ValueError("Solace recall without a saved position")
        elif tail in _LIGHT_TIMERS or (
            profile != "sleep_sophie"
            and tail in _PROBES
            and not (profile == "flexirest" and tail.startswith("01"))
        ):
            return None
        else:
            raise ValueError(f"unexpected Solace frame {data.hex()}")
        return None

    def _time(self, data: bytes) -> bytes | None:
        if len(data) != data[7] or sum(data[:-2]) != int.from_bytes(data[-2:], "little"):
            raise ValueError("invalid Solace time frame")
        if data[6] == 1:
            hour, minute, second, weekday, year, month, day = map(_decimal, data[8:-2])
            local = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != local.isoweekday():
                raise ValueError("Solace weekday disagrees with date")
            if self.profile == "flexirest":  # C063 initializes alarm/audio state.
                self.audio_reported = True
                return _HEADER + self.alarm
            return None

        # FlexiRest C064 with an empty weekday list (not D4's nonempty
        # all-false map). N6 preserves the audio flag on disable.
        if data[8:-2] == bytes.fromhex("a10000000000030000"):
            if self.profile == "motion_flex" and self.audio:
                # N-ALARM-ACK accepts this configured disabled status too.
                self.alarm = bytes.fromhex("01000413a10000000000030000")
                return _HEADER + self.alarm
            self.alarm = bytes((1, 0, 3, 11, self.audio))
            return _HEADER + self.alarm
        switch, hour, minute, seconds, days, repeat, mode, massage, sound = data[8:-2]
        if (
            switch not in ((1, 0xA1) if self.profile == "motion_flex" else (1,))
            or _decimal(hour) > 23
            or _decimal(minute) > 59
            or seconds
            or days & 1
            or repeat != bool(days)
            or massage not in (0, 1)
            or mode not in (
                (3, 4, 5, 6) if self.side_alarm
                else (1, 2, 3, 4, 5, 6) if self.profile == "motion_flex"
                else (1, 2, 3)
            )
            or not (
                sound == 0
                or (sound == 1 and not (self.profile == "flexirest" and self.audio))
                or (self.audio and 0x11 <= sound <= 0x15)
            )
        ):
            raise ValueError("invalid Solace alarm fields")
        # N8 (Sophie) and N7 (FlexiRest). 0F and AF say that the bed has no speaker.
        if switch == 0xA1:
            status = 0xA1 if self.audio else 0xAF
        else:
            status = 0x1F if self.audio else 0x0F
        self.alarm = bytes((1, 0, 4, 19, status)) + data[9:-2]
        return _HEADER + self.alarm

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.profile == "motion_flex"
            and self.silent_preset_query
            and error == "ServiceValidationError"
            and detail.startswith("The bed has not reported whether this position is saved.")
        ):
            return "An unanswered Q2 read does not authorize a save"
        if (
            self.profile == "flexirest"
            and self.audio_reported
            and not self.audio
            and name in _NO_AUDIO
            and not declared
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support music on a bed that reports no audio."
        ):
            return "FlexiRest reported no audio in its alarm status"
        if (
            self.profile == "motion_flex"
            and not self.audio
            and error == "ServiceValidationError"
            and detail == "The bed has not reported that it has a speaker."
        ):
            return "The reported alarm status says the bed has no speaker"
        if (
            self.profile == "motion_flex"
            and self.no_alarm_massage
            and name == "qms2_alarm_massage"
            and detail == "This bed does not offer an alarm massage setting."
        ):
            return "QMS2 hides alarm massage"
        if (
            self.profile == "motion_flex"
            and name == "clear_then_recall"
            and detail == "Save this memory position before recalling it."
        ):
            return "The preceding clear echo marks memory 1 as empty"
        if error != "ValueError":
            return None
        silent = self.profile == "sophie" and not self.reports
        if not declared:
            if (
                silent
                and name in {"set_synchro_on", "set_synchro_off"}
                and detail == ("Sophie synchronization support has not been reported")
            ):
                return "No synchronization reply on this silent connection"
            return None
        if silent:
            if name in {"memory_recall_1", "memory_recall_2"} and detail == (
                "Save this memory position before recalling it"
            ):
                return "Neither a saved marker nor a program echo was received"
            if name in _BRIGHTNESS and detail == (
                "Sophie has not reported brightness support yet; try again in a moment"
            ):
                return "No brightness reply on this silent connection"
            if (
                name == "program_local_alarm"
                and detail == "Sophie alarm support has not been reported"
            ):
                return "No alarm status on this silent connection"
        if (
            self.profile in _PANELS
            and self.cleared
            and name == "recall_after_clear"
            and detail == ("Save this memory position before recalling it")
        ):
            return "The preceding memory 1 clear removed its saved marker"
        if (
            self.no_alarm_massage
            and name == "qms2_alarm_massage"
            and detail == ("QMS2 does not expose alarm massage")
        ):
            return "QMS2 hides the alarm massage option"
        if (
            self.side_alarm
            and name == "memory_alarm"
            and detail == ("This bed model does not offer that wake action")
        ):
            return "The side alarm editor offers left, right, both or neither"
        return None


def _alarm(
    wake: str,
    *,
    hour: int = 7,
    minute: int = 30,
    weekdays: tuple[int, ...] = (0, 2, 6),
    enabled: bool = True,
    massage: bool = True,
    sound: str = "none",
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(weekdays),
                "wake_action": wake,
                "massage": massage,
                "sound": sound,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "solace" or route.variant not in {None, "auto", "homekobo", "motion_flex", *_PANELS}:
        return None
    raw = str(route.entry_data.get("ble_device_name", ""))
    name = raw.strip().upper()
    if route.variant in _PANELS:
        profile = route.variant
        # A161 checks the raw name. A124 checks a punctuation-normalized title,
        # preserving case for query selection and folding it for the alarm gates.
        name = (
            raw if profile == "sleep_sophie" else raw.translate(str.maketrans(":;<=>?", "ABCDEF"))
        )
    elif route.variant == "motion_flex" or name.startswith("SEALYMF"):
        profile = "motion_flex"
    elif name.startswith(("QMS-IQ", "QMS-I06", "QMS-LQ", "QMS-L04", "QMS-NQ", "QMS3")):
        profile = "home_k1"
    elif name.startswith(("QMS-JQ-D", "QMS4")):
        profile = "home_k2"
    elif name.startswith(("QMS-MQ", "QMS2", "MY QMS2")):
        profile = "home_w4" if route.variant == "homekobo" else "common"
    else:
        profile = "unverified"

    bed = Solace(profile, name, route)
    extra: dict[str, Description] = {}
    if profile in _PANELS and bed.reports:
        extra["recall_after_clear"] = method("preset_memory", 1)
    if profile != "unverified" and bed.reports:
        save = "program_memory_confirmed" if profile == "motion_flex" else "program_memory"
        if profile == "motion_flex":
            extra["clear_then_recall"] = steps(method(save, 1), method("preset_memory", 1))
        extra["save_and_recall"] = steps(method(save, 1), method("preset_memory", 1))
        if profile not in _PANELS:
            extra["toggle_memory_2"] = method(save, 2)
    disabled = _alarm("none", enabled=False, hour=0, minute=0, weekdays=(), massage=False)
    if profile in _CLOCKS:
        if profile in {"sophie", "motion_flex"} and bed.reports:
            extra["disable_alarm"] = disabled
        if bed.side_alarm:
            extra["program_local_alarm"] = _alarm("zero_g_left", sound="alarm")
            extra["memory_alarm"] = _alarm("memory_1")
        elif profile == "motion_flex":
            extra["program_local_alarm"] = _alarm(
                "memory_1", hour=6, minute=45, massage=not bed.no_alarm_massage,
                sound="music_5" if bed.audio else "alarm",
            )
        elif profile == "flexirest":
            extra["program_local_alarm"] = _alarm(
                "memory_1",
                weekdays=(0, 4),
                massage=not bed.no_alarm_massage,
                sound="music_3" if bed.audio else "alarm",
            )
        else:
            extra["program_local_alarm"] = _alarm("memory_1", massage=not bed.no_alarm_massage)
        if bed.no_alarm_massage:
            extra["qms2_alarm_massage"] = _alarm("memory_1")
    loss = route.receiver_options.get("link_loss") is True
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:move"] = method("hold_control", "legs_down", 1000)
        panel = "flexirest" if profile == "flexirest" else "sophie"
        for key in ("tv", "zero_g", "anti_snore"):
            extra[f"recall_and_clear:{key}"] = steps(
                method(f"preset_{key}"), press(f"{panel}_program_{key}")
            )
        extra["clear_memory_2"] = method("program_memory", 2)
        if profile == "sleep_sophie":
            extra["repeat_massage_timer"] = steps(
                method("set_massage_timer", 10), method("set_massage_timer", 10)
            )
        if profile == "flexirest":
            extra["after_reconnect:reapply_alarm"] = press("flexirest_reapply_alarm")
    if profile == "flexirest":
        extra["disable_alarm"] = disabled
    if bed.audio:
        for level in range(1, 5):
            extra[f"solace_volume_{level}"] = method("solace_set_audio_volume", level)
    if profile == "motion_flex":
        for key in ("tv", "zero_g", "anti_snore"):
            extra[f"save_then_clear:{key}"] = steps(
                press(f"solace_save_{key}"), press(f"solace_program_{key}"),
            )
        extra["repeat_massage_timer"] = steps(
            method("set_massage_timer", 10), method("set_massage_timer", 10)
        )
        extra["repeat_light_timer"] = steps(
            method("set_light_timer", "10 min"), method("set_light_timer", "10 min")
        )
        extra["light_off_controls"] = steps(
            method("set_light_level", 5), method("set_light_timer", "10 min"),
            method("set_light_timer", "Off"),
            method("set_light_level", 5), method("set_light_timer", "8 hours"),
            method("lights_off"),
        )
    # Let detached name-route queries finish before the first manual press.
    startup = (
        ({"wait_ms": 4000},) if profile in {"home_k1", "home_k2", "common", "motion_flex"} else ()
    )
    finite = FiniteProbe(cover("back", "open"), 90, 40) if profile == "unverified" else None
    return Recipe(
        bed,
        startup=startup,
        extra=extra,
        first_command="button:solace_reapply_alarm" if profile == "motion_flex" else None,
        finite=finite,
        renew=None if finite else (1200, 800),
        loss_after_ms=150 if loss else None,
    )
