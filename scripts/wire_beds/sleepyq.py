"""星港智能 (com.jx.sleepyq) 1.1.3 (60): both protocols from the accepted report.

Frames, reply types and refusals follow the report. The report cadence, travel
speed and first settings are synthetic: the app does not establish them. The
whole-bed lift report repeats each value, so either reading order gives the same
place. The model samples movement on GATT activity.
"""

from __future__ import annotations

from functools import reduce
from operator import xor
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts.wire_calls import method, press, set_value

from . import FiniteProbe, Notify, Recipe, Route

ENCRYPTED = ("0000ffe2-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb")
PLAIN = ("00003001-0606-0505-0404-030302020101", "00003002-0606-0505-0404-030302020101")
KEY = b"yzm_blue_2020_01"
STEP_MS = 500
ACCOUNT = 13800000000


def crc(data: bytes) -> bytes:
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ 0xA001 if value & 1 else value >> 1
    return value.to_bytes(2, "little")


def encrypt(*records: bytes) -> bytes:
    body = b"".join(bytes((len(record) + 1,)) + record for record in records)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(bytes((len(body) + 1,)) + body) + padder.finalize()
    cipher = Cipher(algorithms.AES(KEY), modes.ECB()).encryptor()
    sealed = cipher.update(padded) + cipher.finalize()
    frame = bytes((0xAA, 0x10, len(sealed) + 5)) + sealed
    return frame + crc(frame)


def decrypt(frame: bytes) -> bytes:
    if frame[:2] != b"\xaa\x10" or frame[2] != len(frame) or crc(frame[:-2]) != frame[-2:]:
        raise ValueError(f"invalid SleepyQ frame {frame.hex()}")
    cipher = Cipher(algorithms.AES(KEY), modes.ECB()).decryptor()
    unpadder = padding.PKCS7(128).unpadder()
    padded = cipher.update(frame[3:-2]) + cipher.finalize()
    return unpadder.update(padded) + unpadder.finalize()


class Bed:
    def __init__(self, lift: str, *, plain: bool = False, short: bool = False) -> None:
        self.lift, self.plain, self.short = lift, plain, short
        self.write_uuid, self.notify_uuid = PLAIN if plain else ENCRYPTED
        self.subscribed = False
        self.pending = b""
        self.deaf = 0
        self.now = 0
        # Left head, left foot, right head, right foot in thousandths of a step.
        self.place = [4000, 2000, 6000 if lift == "split" else 4000, 2000]
        self.target = self.place.copy()
        self.mode = 0
        self.zones = [40, 50, 60, 70, 45, 55, 65, 75]
        self.automatic = [0, 0]
        self.experience = 0
        self.top_up = bytes((12, 0, 1))
        self.snore = bytes((0, 0, 0, 0, 5, 8, 1, 44))
        self.alarms = [0, 0]
        self.pump = [0, 0]
        self.version = False
        self.last: dict[int, bytes] = {}

    def advance(self, now_ms: int) -> None:
        moved = (now_ms - self.now) * 1000 // STEP_MS
        self.now = now_ms
        self.place = [
            place + min(moved, max(-moved, target - place))
            for place, target in zip(self.place, self.target, strict=True)
        ]

    def lift_report(self) -> bytes:
        head, foot, right, other = (value // 1000 for value in self.place)
        if self.plain:
            return bytes((head, right, foot, other))
        return bytes((head, foot, right, other) if self.lift == "split" else (head, head, foot, foot))

    def reports(self, notify: Notify, *, everything: bool = False) -> None:
        if self.plain:
            fields = self.lift_report() + bytes((self.mode,)) + self.top_up + bytes((0, 0, 7, 30, 31))
            state = {
                1: bytes((0, 40, 45, 40, 45, 38, 44, 1, 62, 15, 0, 0, 0)),
                3: bytes((0, 0, 0, 0, 0, 70, 17, 0, 0, 0, 0, 0, 0, 0, 0)),
                5: fields,
                6: bytes((1, 2, 3, 4, 5, 6, 5, 7)),
            }
            for kind, value in state.items():
                if everything or self.last.get(kind) != value:
                    notify(
                        self.notify_uuid, bytes((0xBB, len(value) + 5, 0x31, kind)) + value + b"\xff"
                    )
                    self.last[kind] = value
            return
        words = b"".join(value.to_bytes(2, "big") for value in self.zones)
        state = {
            0x19: bytes((self.mode,)),
            0x1A: self.top_up,
            0x1C: bytes(self.alarms),
            0x1E: self.snore,
            0x48: words,
            0x49: words + bytes(25),
            0x4D: bytes((62, 16, 0, 70, 18, 0)),
            0x5C: bytes((*bytes(8), *self.pump)),
            0x5E: bytes((self.experience,)),
        }
        if self.lift != "none":
            state[0x18] = self.lift_report()
        if self.version:
            state |= {0x14: b"V2.0.1", 0x15: b"B1.4"}
        changed = [
            bytes((kind,)) + value
            for kind, value in state.items()
            if everything or self.last.get(kind) != value
        ]
        self.last.update(state)
        self.pump = [0, 0]
        for start in range(0, len(changed), 4):
            self.send(notify, *changed[start : start + 4])

    def send(self, notify: Notify, *records: bytes) -> None:
        frame = encrypt(*records)
        for start in range(0, len(frame), 20):
            notify(self.notify_uuid, frame[start : start + 20])

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self.advance(now_ms)
        if action == "disconnect":
            self.subscribed, self.pending = False, b""
        elif action == "subscribe" and uuid == self.notify_uuid:
            self.subscribed = True
            self.reports(notify, everything=True)
        elif action == "before":
            # A command that was cut off never reaches the bed as a whole.
            self.pending = b""
            if self.subscribed:
                self.reports(notify)
        elif action == "write" and uuid == self.write_uuid and self.subscribed:
            if self.plain:
                self.plain_command(data)
                self.reports(notify)
            else:
                self.encrypted_part(data, notify)
        else:
            raise ValueError(f"unexpected SleepyQ GATT {action} on {uuid}")
        return b""

    def encrypted_part(self, data: bytes, notify: Notify) -> None:
        if data.startswith(b"\xaa\x10"):
            if len(data) != 20:
                raise ValueError("the first part has 20 bytes")
            self.pending = data
            return
        if not self.pending or len(self.pending) + len(data) != self.pending[2]:
            raise ValueError("a second part without its first")
        text, self.pending = decrypt(self.pending + data), b""
        if self.deaf:
            self.deaf -= 1
            return
        answer = self.command(text)
        if answer is not None:
            self.send(notify, answer)
        else:
            self.send(notify, b"\x0f\x01")
        self.reports(notify)

    def command(self, text: bytes) -> bytes | None:
        if len(text) == 19 and text[:3] == b"\x14\x13\x48" and self.short:
            # Without the final byte a recall looks like four moved zones.
            self.set_zones(text[3:19], 1)
            return None
        if text[0] != len(text) or text[1] > len(text) - 1:
            raise ValueError(f"wrong SleepyQ lengths {text.hex()}")
        kind, value = text[2], text[3 : text[1] + 1]
        match kind, len(value):
            case 0x4C, 0:
                return bytes((0x61, *(6 if mode == 5 else mode for mode in self.automatic)))
            case 0x13, 6 if not any(value):
                self.version = True
            case 0x12, 4:
                other = text[text[1] + 1 :]
                if other != b"\x08\x13\xf1" + ACCOUNT.to_bytes(5, "big"):
                    raise ValueError("the clock carries the account")
            case 0x18, 6 if self.lift != "none":
                *steps, tail, last = value
                if (tail, last) != (0x14, 0x12) or max(steps) > 20 or steps[1] != steps[3]:
                    raise ValueError("invalid lift target")
                if self.lift == "whole" and steps[0] != steps[2]:
                    raise ValueError("a whole bed has one head")
                if self.mode == 4:
                    raise ValueError("the app never lifts in child mode")
                self.target = [step * 1000 for step in steps]
            case 0x19, 1 if value[0] <= 4:
                self.mode = value[0]
            case 0x1A, 3 if value[0] < 24 and value[1] < 60 and value[2] < 128:
                self.top_up = value
            case 0x1C, 42 if self.lift != "none" and self.mode != 4:
                for side in (0, 1):
                    count, rows = value[side * 21], value[side * 21 + 1 : side * 21 + 21]
                    for i in range(5):
                        hour, minute, days, level = rows[i * 4 : i * 4 + 4]
                        row = hour < 24 and minute < 60 and 0 < days < 128 and level in (3, 5, 7)
                        if not (row if i < count else (hour, minute, days, level) == (255,) * 4):
                            raise ValueError("invalid alarm table")
                    self.alarms[side] = count
            case 0x1E, 8 if self.lift != "none" and self.mode != 4:
                if any(value[i] not in (3, 4, 5, 7) or value[i + 1] > 20 for i in (0, 4)):
                    raise ValueError("invalid anti-snore settings")
                if self.lift == "whole" and value[:4] != value[4:]:
                    raise ValueError("a whole bed has one anti-snore setting")
                self.snore = value
            case 0x48, 17 if not self.short and value[16] <= 1:
                self.set_zones(value[:16], value[16])
            case (0x4A | 0x4B), 25:
                self.set_automatic(kind - 0x4A, value)
            case 0x58, 8 if value[:4] == b"\xff" * 4 or value[4:] == b"\xff" * 4:
                pass
            case 0x5E, 1 if value[0] <= 1:
                self.experience = value[0]
            case 0x60, 2 if value in (b"\x01\x00", b"\x00\x01"):
                if self.automatic[value[1]] < 2:
                    raise ValueError("the reset only shows in an automatic mode")
            case _:
                raise ValueError(f"unknown SleepyQ command {text.hex()}")
        return None

    def set_zones(self, value: bytes, recall: int) -> None:
        levels = [int.from_bytes(value[i : i + 2], "big") for i in range(0, 16, 2)]
        moved = [i for i, level in enumerate(levels) if level]
        if (
            any(level % 5 or level > 100 for level in levels)
            or len({i // 4 for i in moved}) != 1
            or not recall and len(moved) != 1
        ):
            raise ValueError("invalid zones")
        for i in moved:
            self.zones[i] = levels[i]
            self.pump[i // 4] = 2

    def set_automatic(self, side: int, value: bytes) -> None:
        age, height, weight, sex, mode, *rest = value
        if mode == 1:
            marks = [0, 0] if side else [255, 255]
            if [age, height, weight, sex] != [0] * 4 or rest != [*marks, *[0] * 18]:
                raise ValueError("invalid automatic off")
        elif (
            mode not in (2, 4, 5)
            or sex not in (1, 2)
            or rest[:4] != [0] * 4
            or rest[4:8] * 4 != rest[4:]
            or height < 100
            or weight < 10
        ):
            raise ValueError("invalid automatic mode")
        self.automatic[side] = mode

    def plain_command(self, data: bytes) -> None:
        if data[0] != 0xAA:
            raise ValueError(f"invalid plain write {data.hex()}")
        kind, value = data[2], data[3:]
        match kind, len(data):
            case 0xC7, 9 if data[1] == 8 and value[4:] == b"\x14\x12" and self.lift != "none":
                if max(value[:4]) > 20 or value[1] != value[3] or self.mode == 4:
                    raise ValueError("invalid lift target")
                if self.lift == "whole" and value[0] != value[2]:
                    raise ValueError("a whole bed has one head")
                self.target = [step * 1000 for step in value[:4]]
            case 0xD8, 9 if data[1] == 10 and value[0] <= 4 and not any(value[1:]):
                self.mode = value[0]
            case 0xC8, 8 if data[1] == 8 and not reduce(xor, data[1:]) and not value[3]:
                self.top_up = value[:3]
            case 0xC3, 16 if data[1] == 16 and not reduce(xor, data[1:]):
                if value[6:12] != b"\xf1" + ACCOUNT.to_bytes(5, "big"):
                    raise ValueError("the clock carries the account")
            case _:
                raise ValueError(f"unknown plain command {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError" and detail.endswith(
            "does not support adjustable base motors or position presets."
        ):
            return "The app only sends absolute targets. It has no movement keys and no stop."
        if not declared and self.lift == "none" and detail.endswith("does not support legs."):
            return "The app shows no lift page for this bed type."
        if declared and detail.startswith(("Automatic firmness is off", "No firmness is saved")):
            return "The app shows this only once an automatic mode is on or firmness is saved."
        if declared and detail == "Child mode is on. Turn off child mode before using this control.":
            return "The app covers these screens in child mode."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "sleepyq":
        return None
    lift = str(route.entry_data["product_type"])
    plain = bool(route.receiver_options.get("plain"))
    short = bool(route.receiver_options.get("short"))
    bed = Bed(lift, plain=plain, short=short)
    split = lift == "split"
    extra: dict[str, dict[str, Any]] = {
        "startup": method("async_refresh_diagnostics"),
        "clock": method("sync_clock"),
        "top_up:on": method("set_top_up", [7, 45], 96),
        "top_up:off": method("set_top_up", None, 0),
        "privacy:on": set_value("switch", "sleepyq_privacy", True),
        "privacy:off": set_value("switch", "sleepyq_privacy", False),
        "child:on": set_value("switch", "sleepyq_child_mode", True),
        "child:off": set_value("switch", "sleepyq_child_mode", False),
    }
    if "sleepyq_account" not in route.entry_data:
        del extra["clock"]
    if lift != "none":
        extra["lift:head"] = method("set_motor_position", "back", 60)
        extra["lift:foot"] = method("set_motor_position", "legs", 35)
        extra["lift:lost_zero"] = method(
            # 0/20/0/20 percent: the app builds this target but never writes it.
            "set_motor_positions",
            {"back": 0, "legs": 20, **({"right_back": 0} if split else {})},
        )
        # Long enough for the bed to arrive, so the reports cover the full travel.
        arrived = {"before": {"wait_ms": 12_000}}
        extra["lift:up"] = method("set_motor_position", "legs", 100)
        extra["lift:top"] = {**method("set_motor_position", "legs", 0), **arrived}
        extra["lift:bottom"] = {**method("set_motor_position", "back", 5), **arrived}
    if split:
        extra["lift:right"] = method("set_motor_position", "right_back", 45)
    if not plain:
        for side, zone in (("left", "shoulder"), ("right", "waist")):
            key = f"sleepyq_{side}_{zone}_firmness"
            extra[f"firmness:{side}"] = set_value("number", key, 85)
        for side in ("left", "right"):
            extra[f"save:{side}"] = press(f"sleepyq_{side}_firmness_save")
            extra[f"recall:{side}"] = press(f"sleepyq_{side}_firmness_recall")
            for mode in ("adaptive", "sleep", "sleep_aid"):
                extra[f"automatic:{side}:{mode}"] = method(
                    "set_automatic", side, mode, ["female", 34, 168, 61]
                )
            extra[f"reset:{side}"] = press(f"sleepyq_{side}_automatic_reset")
            extra[f"automatic:{side}:off"] = method("set_automatic", side, "off", None)
            extra[f"hours:{side}"] = method("set_automatic_hours", side, [9, 0], [21, 0])
        extra["pressure:on"] = set_value("switch", "sleepyq_extra_pressure", True)
        extra["pressure:off"] = set_value("switch", "sleepyq_extra_pressure", False)
        if lift != "none":
            for side in ("left", "right") if split else ("left",):
                extra[f"snore:{side}:strength"] = set_value(
                    "select", f"sleepyq_{side}_snore_strength", "high"
                )
                extra[f"snore:{side}:level"] = set_value(
                    "number", f"sleepyq_{side}_snore_sensitivity", 12
                )
                extra[f"snore:{side}:time"] = set_value(
                    "select", f"sleepyq_{side}_snore_duration", "2_h"
                )
            extra["wake_strength"] = set_value("select", "sleepyq_wake_strength", "medium")
            alarm = {
                "enabled": True,
                "hour": 6,
                "minute": 40,
                "slot": 2,
                "mattress_side": "right" if split else None,
                "weekdays": [0, 1, 2, 3, 4],
                "reference_time": "local_start",
                "record_identity": None,
            }
            extra["alarm:on"] = method("configure_alarm", {"alarm": alarm})
            extra["alarm:off"] = method(
                "configure_alarm", {"alarm": {**alarm, "enabled": False, "weekdays": []}}
            )
    # Nothing can be held. The capture cuts one target off during its second part
    # and one between its two parts, which leaves the second part unsent.
    move = (
        method("set_motor_position", "legs", 80)
        if lift != "none"
        else set_value("number", "sleepyq_left_hip_firmness", 30)
    )
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        blocked_hold=plain,
        finite=None if plain else FiniteProbe(move, 403, 200, cancel_only=True),
    )
