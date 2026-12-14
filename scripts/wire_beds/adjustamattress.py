"""AdjustaMattress, com.okin.adjustamattress 1.6.0 (10), correction 003.

P1–P4 use distinct packet builders. The manual layout controls which keys
can reach them, including P2's two massage pages and the 05 exceptions.
The parser establishes the report shapes. Initial values, readback, busy
signals, event timing and link loss are synthetic. There is no position ACK.
HA bounds P2's timer holds and releases them. The app leaves them running.
P2 lighting reuses a stale buffer, so it has no independent light opcode.
"""

from __future__ import annotations

from datetime import datetime, time

from scripts.wire_calls import cover, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5" + _BASE
_FFE0 = "0000ffe0" + _BASE
_FFE9 = "0000ffe9" + _BASE
_FFE4 = "0000ffe4" + _BASE
_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_AXIS_KEYS = {
    "P1_L0": {16, 32, 64, 128},
    "P1_L1": {5, 10},
    "P1_L2": {5, 10},
    "P2_L0": {16, 32, 64, 128},
    "P2_L4": set(),
    "P3_L5": {16, 32},
    "P4_L3": {5, 10, 64, 128},
    "P4_L6": set(),  # Lift keys use 05 even on P4.
}
_CYCLIC = {0x0200, 0x0400, 0x0800, 0x10000000}
_STATUS = b"\x00\xb0"
_ALARM_QUERY = b"\x00\xc0"
_P1_MASSAGE = bytes.fromhex("e6fe16030000000002")
_ALARM_INITIAL = {
    "P1": bytes.fromhex("ed800000000000000000"),
    "P2": bytes.fromhex("e2fe00ffff00ffffffff"),
    "P3": bytes.fromhex("a50c0000000800000000"),
    "P4": bytes.fromhex("a50c0000000800000000"),
}
_REFUSAL = {
    "error": "ConnectionError",
    "detail": "AdjustaMattress requires its exact writable and notifying GATT roles",
}
_NO_WRITER = ("ConnectionError", "AdjustaMattress write role is unresolved")
# The WWR-only probe selects P1/L1. Local settings still work without a writer.
_P1_L1_WRITES = {
    *(f"{axis}_{op}" for axis in ("head", "back", "legs", "feet") for op in ("up", "down", "stop")),
    "stop_all",
    *(f"preset_{key}" for key in ("flat", "zero_g", "anti_snore", "tv", "lounge")),
    *(
        f"cover:{axis}_{op}"
        for axis in ("back", "legs", "back_legs")
        for op in ("open", "close", "stop")
    ),
    *(f"stop:{axis}_{op}" for axis in ("back", "legs", "back_legs") for op in ("open", "close")),
    *(
        "hold_" + key
        for key in (
            "headUp",
            "headDown",
            "footUp",
            "footDown",
            "unionUp",
            "unionDown",
            "flatPosition",
            "zeroGravity",
            "anti",
            "lounge",
            "tv",
            "underbedLighting",
            "headStrengthAdd",
            "footStrengthAdd",
            "waveAdd",
            "massageTimer",
        )
    ),
    *(
        "button:adjustamattress_" + key
        for key in (
            "query_massage",
            "head_strength_add",
            "foot_strength_add",
            "wave_add",
            "massage_timer",
            "underbed_lighting",
        )
    ),
    "switch:adjustamattress_alarm=on",
    "switch:adjustamattress_alarm=off",
}


class AdjustaMattress:
    loss_deadline_ms = 600

    def __init__(self, variant: str, *, scoped: bool = False, refused: bool = False) -> None:
        self.variant = variant
        self.model = variant[:2]
        self.nordic = self.model in ("P3", "P4")
        self.tx, self.rx = (_NUS_TX, _NUS_RX) if self.nordic else (_FFE9, _FFE4)
        self.target = f"{_FFE0}/{_FFE4}" if scoped else self.rx
        self.refusal = _REFUSAL if refused else None
        self.subscribed = False
        self.interrupted = False
        self.startup = ""
        self.held = b""
        self.last_ms = self.start_ms = 0
        self.followups = 0
        self.alarm = _ALARM_INITIAL[self.model]
        self.readback = False
        self.status_count = 0
        self.mode, self.strength = 0, 1
        self.sleeping = False
        self.sleep_ready = False
        self.prelude = False
        self.sleep_due: int | None = None

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        expected = _NUS if self.nordic else _FFE0 if action == "subscribe" else _FFE5
        if service_uuid != expected:
            raise ValueError("wrong AdjustaMattress service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held == bytes.fromhex("e6fe16010000000004")
            self.subscribed = False
            self.held = b""
            self.startup = ""
            self.readback = False
            self.followups = 0
            self.sleep_due = None
        elif action == "before":
            if self.held or self.followups:
                raise ValueError("missing release or massage refresh")
            if self.readback or self.startup or self.sleep_due is not None:
                raise ValueError("unfinished setup or readback")
            self.start_ms = now_ms
            self.sleep_ready = self.prelude = False
        elif action == "subscribe" and uuid == self.rx and not self.refusal and not self.subscribed:
            self.subscribed = True
            self.startup = "alarm" if self.model == "P2" else "clock"
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected AdjustaMattress {action} on {uuid}")
        self.last_ms = now_ms
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        elapsed = now_ms - self.last_ms
        if (
            data[:1] in (b"\xe2", b"\xe5", b"\xe6", b"\xe7", b"\xeb", b"\xed")
            and sum(data) % 256 != 255
        ):
            raise ValueError("invalid AdjustaMattress checksum")
        if self.startup == "clock":
            if elapsed < 200:
                raise ValueError("early clock write")
            self._clock(data)
            self.startup = "alarm"
            return
        if self.startup or self.readback:
            if elapsed < (400 if self.readback else 200) or not self._alarm_query(data):
                raise ValueError("expected delayed alarm query")
            self.startup = ""
            self.readback = False
            notify(self.target, self.alarm)
            return
        if self.followups or self.sleep_due is not None:
            query = _P1_MASSAGE if self.model == "P1" else _STATUS
            if (
                data != query
                or elapsed < 200
                or (self.sleep_due is not None and now_ms < self.sleep_due)
            ):
                raise ValueError("expected delayed status query")
            if self.followups:
                self.followups -= 1
            self.sleep_due = None
            self._status(notify)
            return
        if self.held:
            if elapsed < 200:
                raise ValueError("early refresh or release")
            if self.held == data:
                return
            if self._key(data) != "stop":
                raise ValueError("changed key without release")
            if self.nordic and self._key(self.held) == "cyclic":
                self.followups = 2
            self.held = b""
            return
        if self.nordic and data == _STATUS:
            self.sleep_ready = True
            self._status(notify)
        elif self.model == "P1" and data == _P1_MASSAGE:
            self.followups = 1
            self._status(notify)
        elif self.variant == "P4_L3" and data[:2] in (b"\x05\x0b", b"\x01\xb5"):
            self._sleep(data, now_ms, notify)
        elif data[:1] in (b"\xed", b"\xeb", b"\x07", b"\x08"):
            if elapsed < 200:
                raise ValueError("early alarm write")
            self.alarm = self._program_alarm(data)
            self.readback = True
        else:
            kind = self._key(data)
            if kind in ("motion", "stop") and now_ms - self.start_ms < 200:
                raise ValueError("early movement or release")
            if kind not in ("stop", "selector"):
                self.held = data

    def _key(self, data: bytes) -> str:
        if self.model == "P1" and len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and data[7] == 0:
            word = int.from_bytes(data[3:7], "little")
        elif self.model == "P2" and len(data) == 8 and data[:3] == b"\xe5\xfe\x16":
            word = int.from_bytes(data[3:7], "big")
            if self.variant == "P2_L0":
                if word in (0x01000041, 0x01000042, 0x01000043):
                    return "timer"
                if word & ~3 in (0x10000010, 0x11000010, 0x10000020):
                    return "selector"
        elif len(data) == 7 and data[:2] == b"\x05\x02" and data[-1] == 0:
            word = int.from_bytes(data[2:6], "big")
            if self.variant == "P4_L6" and word in (16, 32, 64, 128):
                return "motion"
            if (self.model == "P4" and word == 0x10000000) or (
                self.variant == "P2_L4" and word in _CYCLIC
            ):
                return "cyclic"
            if self.model != "P3":
                raise ValueError("wrong model for 05 key")
        elif (
            self.model == "P4"
            and len(data) == 8
            and data[:2] == b"\x06\x02"
            and data[6:] == b"\0\0"
        ):
            word = int.from_bytes(data[2:6], "big")
        else:
            raise ValueError("invalid AdjustaMattress key envelope")
        if word == 0:
            return "stop"
        if word in {1, 2, 4, 8} | _AXIS_KEYS[self.variant]:
            return "motion"
        if self.model == "P2":
            if word in (0x01000001, 0x01000002, 0x01000004, 0x01000009) or (
                word == 0x01000008 and self.variant == "P2_L0"
            ):
                return "preset"
        else:
            if word in _CYCLIC and not (self.model == "P4" and word == 0x10000000):
                return "cyclic"
            if word in (0x1000, 0x08000000) or (
                self.variant != "P4_L6" and word in (0x2000, 0x4000, 0x8000)
            ):
                return "preset"
            if (word == 0x100000 and self.variant == "P1_L0") or (
                word == 0x20000 and self.variant != "P1_L2"
            ):
                return "button"
        raise ValueError("key absent from AdjustaMattress layout")

    def _clock(self, data: bytes) -> None:
        if self.model == "P1" and len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, month, day, hour, minute, second)
        elif self.nordic and len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, weekday, hour, minute, second = data[2:]
            if self.model == "P4":
                month += 1
                year += 1900
            else:
                year += 2000
            if datetime(year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("wrong clock weekday")
        else:
            raise ValueError("expected AdjustaMattress clock")

    def _alarm_query(self, data: bytes) -> bool:
        if self.model == "P1":
            return data == bytes.fromhex("e28003009a")
        if self.model == "P2":
            if len(data) != 8 or data[:3] != b"\xe2\xfe\x16":
                return False
            time(data[5], data[4], data[3])
            return 1 <= data[6] <= 7
        return data == _ALARM_QUERY

    def _program_alarm(self, data: bytes) -> bytes:
        if (
            self.model == "P1"
            and len(data) == 16
            and data[:3] == b"\xed\x80\x03"
            and data[7:15] == bytes(8)
        ):
            hour, minute, repeat, kind = data[3:7]
            if repeat in (0, 255) and kind in (9, 17, 19):
                time(hour, minute)
                return b"\xed\x80\x00" + data[3:7] + bytes(3)
        elif (
            self.model == "P2"
            and len(data) == 14
            and data[:3] == b"\xeb\xfe\x16"
            and 1 <= data[8] <= 7
        ):
            time(data[5], data[4], data[3])
            if data[6:8] == b"\xff\xff" and data[9:13] == bytes([255]) * 4:
                return _ALARM_INITIAL["P2"]
            if data[9] == 255 and data[10:13] in (
                b"\x11\x11\xff",
                b"\xff\xff\x08",
                b"\xff\xff\x09",
                b"\xff\xff\xff",
            ):
                time(data[7], data[6])
                return b"\xe2\xfe\x00" + data[6:8] + b"\0" + data[9:13]
        elif self.nordic:
            prefix, tail = (b"\x07\x05", b"\x01") if self.model == "P3" else (b"\x08\x05", b"\0\0")
            if (
                data[:2] == prefix
                and data[8:] == tail
                and data[2] in (0, 255)
                and data[3] in (5, 6, 8)
                and data[6:8] == bytes((0, int(bool(data[2]))))
            ):
                time(data[4], data[5])
                return b"\xa5\x0c\x00\x00" + data[2:8]
        raise ValueError("invalid AdjustaMattress alarm")

    def _status(self, notify: Notify) -> None:
        if self.model == "P1":
            # Exercise all three length-based forms and one split F4 FE 16.
            frame = bytes.fromhex("0000000000000000000000060300000000000007000400")
            index = self.status_count % 4
            self.status_count += 1
            if index == 3:
                notify(self.target, b"\xf4\xfe\x16" + frame[3:18])
                notify(self.target, frame[18:])
                return
            if index == 1:
                frame = bytes.fromhex("00000000000000030600000000004500")
            elif index == 2:
                frame = bytes.fromhex("00000000000000000900")
        elif self.model == "P3":
            frame = bytes.fromhex("a50b0e000259040306")
        else:
            frame = bytes.fromhex("a50b00005902040306000000000002") + bytes(
                (self.mode, self.strength, 0, 0, 2 | self.sleeping << 2)
            )
        notify(self.target, frame)

    def _sleep(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) == 7
            and data[:2] == b"\x05\x0b"
            and data[4:] == b"\x01\x23\x00"
            and data[2] in (0, 1, 2)
            and data[3] in (1, 3, 6)
        ):
            if self.sleep_ready:
                if (
                    self.sleeping
                    or self.mode == 1
                    or data[2:4] != bytes((2 if self.mode == 2 else 1, 3))
                ):
                    raise ValueError("invalid sleep prelude")
                self.prelude = True
            self.mode, self.strength = data[2:4]
            return
        if not self.sleep_ready or data != bytes((1, 0xB5, int(not self.sleeping))):
            raise ValueError("sleep toggle needs fresh matching status")
        if not self.sleeping and self.mode != 1 and not self.prelude:
            raise ValueError("missing sleep prelude")
        if self.prelude and now_ms - self.last_ms < 200:
            raise ValueError("early sleep toggle")
        self.sleeping = not self.sleeping
        self.sleep_due = now_ms + (300 if self.prelude else 500)
        self.sleep_ready = False
        notify(self.target, b"\xa6\x40")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.refusal
            and name == "connect"
            and {"error": error, "detail": detail} == self.refusal
        ):
            return "The app requires Write with response on the FFE5/FFE9 role."
        if self.refusal and name in _P1_L1_WRITES and (error, detail) == _NO_WRITER:
            return "The refused P1/L1 setup left this control without a writable characteristic."
        if (
            self.interrupted
            and self.variant == "P1_L1"
            and name == "fault:link_loss"
            and declared
            and (error, detail) == _NO_WRITER
        ):
            return "The synthetic link loss clears the write role before the next refresh."
        if not declared and error == "ValueError":
            if (
                name == "memory_recall_1"
                and not self.variant.endswith("_L0")
                and detail == "This bed model cannot recall that memory position"
            ):
                return "Only layout 0 has an M1 key."
            for key, action in (
                ("preset_anti_snore", "anti"),
                ("preset_tv", "tv"),
                ("preset_lounge", "lounge"),
            ):
                if (
                    self.variant == "P4_L6"
                    and name == key
                    and detail == f"This bed model does not offer {action}"
                ):
                    return "The Lo lo page offers only flat and zero gravity presets."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "adjustamattress":
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    variant = route.variant
    if variant in (None, "auto"):
        if (
            not str(route.entry_data.get("ble_device_name", "")).lower().startswith("okin")
            or "0000fff0" + _BASE in services
        ):
            return None
        variant = "P1_L1"
    if variant not in _AXIS_KEYS:
        return None
    nordic = variant[:2] in ("P3", "P4")
    write_service, tx, notify_service, rx = (
        (_NUS, _NUS_TX, _NUS, _NUS_RX) if nordic else (_FFE5, _FFE9, _FFE0, _FFE4)
    )
    if (
        tx not in services.get(write_service, ())
        or rx not in services.get(notify_service, ())
        or "notify" not in props.get(rx, ())
    ):
        return None
    refused = variant == "P1_L1" and props.get(tx) == ["write-without-response"]
    if not refused and "write" not in props.get(tx, ()):
        return None
    bed = AdjustaMattress(
        variant, scoped=route.layout.get("service_scoped", False), refused=refused
    )
    if refused:
        return Recipe(bed)

    on = set_value("switch", "adjustamattress_alarm", True)
    off = set_value("switch", "adjustamattress_alarm", False)
    extra = {
        "alarm:memory_b": steps(
            set_value("number", "adjustamattress_alarm_draft_hour", 7),
            set_value("number", "adjustamattress_alarm_draft_minute", 30),
            set_value("select", "adjustamattress_alarm_draft_type", "19"),
            on,
        ),
    }
    fault = route.variant is None
    if fault:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back_up"] = method("move_back_up")
        extra["after_reconnect:massage"] = press("adjustamattress_query_massage")
    extra["alarm:disable"] = off
    extra["alarm:memory_a"] = steps(
        set_value("select", "adjustamattress_alarm_draft_type", "17"), on
    )
    extra["alarm:off"] = off
    if variant == "P2_L0":
        for zone in ("head", "foot", "wave"):
            extra[f"massage:{zone}"] = steps(
                *(set_value("number", f"adjustamattress_{zone}_massage", i) for i in (2, 3))
            )
    if variant == "P4_L3":
        sleep = set_value("switch", "adjustamattress_sleep", True)
        wake = set_value("switch", "adjustamattress_sleep", False)
        snore = set_value("switch", "adjustamattress_snore_control", True)
        extra["snore:demo"] = steps(
            set_value("switch", "adjustamattress_snore_control", False),
            set_value("select", "adjustamattress_strength_setting", "2"),
            press("adjustamattress_demonstration"),
        )
        extra["sleep:demo"] = sleep
        extra["sleep:already_asleep"] = sleep
        extra["sleep:stop"] = wake
        extra["sleep:enabled"] = steps(snore, sleep)
        extra["sleep:wake"] = wake
        extra["snore:low"] = steps(
            set_value("switch", "adjustamattress_snore_control", False),
            set_value("select", "adjustamattress_strength_setting", "0"),
            snore,
            set_value("switch", "adjustamattress_snore_control", False),
        )
    if nordic:
        return Recipe(bed, extra=extra, finite=FiniteProbe(cover("back", "open"), 850, 475))
    return Recipe(
        bed,
        extra=extra,
        lease_control="headUp",
        renew=(1200, 800),
        loss_after_ms=275 if fault else None,
    )
