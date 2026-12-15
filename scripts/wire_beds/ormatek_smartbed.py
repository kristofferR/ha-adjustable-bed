"""Receiver model from OrmatekSmartBed 1.0.0 (2) frozen layout and literal vectors."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import TypedDict

from scripts.wire_calls import method, set_value

from . import Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_START = (("subscribe", _CHANGED), ("subscribe", _RX), ("read", _MODEL), ("read", _FIRMWARE))
_ROOT = Path(__file__).resolve().parents[2] / "tests/fixtures/ormatek_smartbed"
_MOVE = {
    "head": ("head", "head"),
    "foot": ("foot", "feet"),
    "flat_column": ("m3m4", "extra"),
    "lumbar": ("m3", "lumbar"),
    "head_foot": ("m1m2", "head_foot"),
    "midbody_combined": ("m3m4", "midbody"),
    "midbody_solo": ("m3", "midbody"),
    "head_tilt_combined": ("m3m4", "head_tilt"),
    "head_tilt_solo": ("m4", "head_tilt"),
    "tflat": ("m4", "tflat"),
}
_PRESET = {"zero_gravity": "zero_gravity", "tv": "tv", "zz": "qs", "qs": "qs"}
_WAKE = {
    "Zero Gravity": "zero_g",
    "TV": "tv",
    "QS": "anti_snore",
    "M1": "memory_1",
    "M2": "memory_2",
    "None": "none",
}
_EFFECTS = {"Zero Gravity": "zero_gravity", "TV": "tv", "QS": "qs", "M1": "m1", "M2": "m2"}


class WakeOptions(TypedDict):
    light: bool
    massage: bool
    position_choices: list[str]


class Layout(TypedDict):
    index: int
    aliases: list[str]
    system_top: list[str]
    system_bottom: list[str]
    favorites_presets: list[str]
    favorites_recall_and_save: list[str]
    massage_tab: bool
    system_underbed: bool
    massage_underbed: bool
    wake_ups: WakeOptions


@cache
def layouts() -> list[Layout]:
    return json.loads((_ROOT / "layouts.json").read_text())


@cache
def vectors() -> dict[str, tuple[bytes, ...]]:
    return {
        case["id"]: tuple(bytes.fromhex(line) for line in case["expected_bytes"].splitlines())
        for case in json.loads((_ROOT / "vectors.json").read_text())
    }


class Receiver:
    def __init__(self, remote: Layout) -> None:
        self.remote = remote
        literal = vectors()
        self.zero = literal["release"][0]
        self.off = (literal["massage_off"][0], literal["massage_off_sequence"][0])
        self.controls = {
            literal[f"{_MOVE[group][0]}_{direction}"][0]
            for group in remote["system_top"]
            for direction in ("up", "down")
        }
        self.positions = [50] * 4  # Synthetic movement; the signed app has no position readback.
        self.writes: list[tuple[int, bytes]] = []
        self.wake_slots: set[int] = set()
        self.pending = list(_START)
        self.memories = {
            literal[name.replace("memory_", "m")][0] for name in remote["favorites_recall_and_save"]
        }
        self.presses = (
            self.controls
            | self.memories
            | {literal[_PRESET[control]][0] for control in remote["favorites_presets"]}
            | {
                literal[control][0]
                for control in ("flat", "tilt")
                if control in remote["system_bottom"]
            }
        )
        if remote["system_underbed"]:
            self.presses.add(literal["bed_light"][0])

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.writes.clear()
            self.pending = list(_START)
        elif self.pending:
            if (action, uuid) != (expected := self.pending.pop(0)):
                raise ValueError(f"Expected GATT {expected}, got {(action, uuid)}")
            if uuid == _MODEL:
                return b"HE150"
            if uuid == _FIRMWARE:
                return b"1.0"
            if uuid == _RX:
                for sample in ("notify_short", "notify_other", "notify_match"):
                    notify(_RX, vectors()[sample][0])
        elif action in ("before", "unsubscribe"):
            if self.writes:
                self._finish()
                self.writes.clear()
        elif action == "write" and uuid == _TX:
            self.writes.append((now_ms, data))
            if data in self.controls:
                mask = data[-1]
                for i, current in enumerate(self.positions):
                    up, down = 1 << (2 * i), 2 << (2 * i)
                    self.positions[i] = max(
                        0, min(100, current + bool(mask & up) - bool(mask & down))
                    )
        else:
            raise ValueError("Unexpected OrmatekSmartBed GATT operation")
        return b""

    def _finish(self) -> None:
        times = [ms - self.writes[0][0] for ms, _ in self.writes]
        frames = tuple(frame for _, frame in self.writes)
        first = frames[0]
        store = vectors()["memory_store"][0]
        if first in self.off:
            if frames != self.off * 2 or times != [0, 7, 100, 107]:
                raise ValueError("Incorrect full massage off exchange")
        elif len(first) == 13:
            self._schedule(frames, times)
        elif first == store:
            if (
                frames != (store,) * 40 + (frames[-1],) * 3
                or frames[-1] not in self.memories
                or times != list(range(0, 4300, 100))
            ):
                raise ValueError("Incorrect memory programming burst")
        elif first in self.presses or set(frames) == {self.zero}:
            count = frames.index(self.zero) if self.zero in frames else len(frames)
            if (
                frames[:count] != (first,) * count
                or times[:count] != list(range(0, count * 100, 100))
                or frames[count:] not in ((self.zero,) * 2, (self.zero,) * 4)
                or times[count + 1] - times[count] != 100
                or count > 0
                and times[count] - times[count - 1] < 200
            ):
                raise ValueError("Incorrect hold or release cadence")
        elif self.remote["massage_tab"] and self._massage_frames(frames):
            if times != list(range(0, len(times) * 200, 200)):
                raise ValueError("Incorrect live massage cadence")
        else:
            raise ValueError("Unexpected OrmatekSmartBed control")

    @staticmethod
    def _massage_frames(frames: tuple[bytes, ...]) -> bool:
        v = vectors()
        zero, head, feet, wave, duration = (
            v[name][0]
            for name in (
                "massage_zero",
                "massage_head",
                "massage_foot",
                "massage_wave",
                "massage_timer_kick",
            )
        )
        if frames == (head, zero, feet):
            return True
        return (
            not len(frames) % 2
            and all(frame == zero for frame in frames[::2])
            and (
                frames[1::2] in ((head,), (feet,), (wave,))
                or any(
                    frames[1::2] == (duration,) * minutes + mode
                    for minutes in range(1, 4)
                    for level in range(1, 4)
                    for mode in (
                        (head,) * level,
                        (feet,) * level,
                        (head,) * level + (feet,) * level,
                        (wave,),
                    )
                )
            )
        )

    def _schedule(self, frames: tuple[bytes, ...], times: list[int]) -> None:
        slot = frames[0][2]
        if not 1 <= slot <= 0x99 or slot & 0xF > 9:
            raise ValueError("Invalid decimal wake-up slot")
        if times != list(range(0, len(frames) * 100, 100)):
            raise ValueError("Incorrect wake-up pacing")
        if frames[0][3:] == bytes(10):
            self.wake_slots.discard(slot)
            frames = frames[1:]
        if not frames:
            return
        if slot in self.wake_slots or len(frames) % 2 != 1:
            raise ValueError("Wake write must start at an empty slot and contain complete effects")
        effects = []
        for step, frame in enumerate(frames):
            ticks = int.from_bytes(frame[4:8], "big")
            if (
                len(frame) != 13
                or frame[:3] != b"\x0b\x0d" + bytes([slot])
                or frame[3] != int(str(step), 16)
            ):
                raise ValueError("Incorrect wake-up framing or cursor")
            if ticks % 10 or step and ticks:
                raise ValueError("Delay belongs only to the first wake step")
            if not step or step % 2:
                if frame[8:] != b"\x00\x00\x00\x00\x05":
                    raise ValueError("Wake separator is missing")
            else:
                effects.append(frame[8:])
        choices = self.remote["wake_ups"]
        v = vectors()
        allowed = {
            v[_EFFECTS[choice]][0][2:] + b"\x05"
            for choice in choices["position_choices"]
            if choice != "None"
        }
        if effects and effects[-1] in allowed:
            effects.pop()
        if effects and effects[-1] == v["bed_light"][0][2:] + b"\x00" and choices["light"]:
            effects.pop()
        if effects and (
            not choices["massage"]
            or any(effect[-1] for effect in effects)
            or not self._massage_frames(
                tuple(
                    piece for effect in effects for piece in (self.zero, b"\x04\x02" + effect[:4])
                )
            )
        ):
            raise ValueError("Invalid wake-up effects for this remote")
        self.wake_slots.add(slot)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if name in {"preset_flat", "preset_zero_g", "preset_tv", "preset_anti_snore"}:
            return "The selected remote omits this standard preset."
        if not self.remote["system_underbed"] and name in {
            "lights_toggle",
            "lights_on",
            "lights_off",
        }:
            return "The selected remote has no underbed light."
        if not self.remote["massage_tab"] and name in {"massage_toggle", "massage_off"}:
            return "The selected remote has no live massage."
        if not self.memories and name == "memory_program_1":
            return "The selected remote has no immediate memories."
        return None


def build(route: Route) -> Recipe | None:
    if _TX not in route.layout.get("services", {}).get(_SERVICE, ()):
        return None
    variant = route.variant
    if variant == "15":
        code = route.entry_data["ormatek_smartbed_remote_code"]
        remote = next(row for row in layouts() if code in row["aliases"])
    else:
        remote = layouts()[int((variant or "ormatek_0").removeprefix("ormatek_"))]
    options = remote["wake_ups"]
    slot = 12 if remote["index"] == 12 else 1
    position = "M2" if remote["index"] in (1, 12) else options["position_choices"][0]
    alarm = {
        "reference_time": "local_start",
        "record_identity": None,
        "weekdays": [],
        "enabled": True,
        "hour": 3,
        "minute": 15,
        "slot": slot,
        "wake_action": _WAKE[position],
        "confirm_custom_position": True,
        "light": options["light"],
        "massage": options["massage"],
        "massage_zone": "both" if options["massage"] else None,
        "massage_intensity": 3 if options["massage"] else 1,
        "massage_duration": 30 if options["massage"] else None,
    }
    extra = {
        "wake:add": method("configure_alarm", {"alarm": alarm}),
        "wake:edit": method("configure_alarm", {"alarm": {**alarm, "minute": 30}}),
        "wake:disable": method("change_wake", slot, "disable"),
        "wake:enable": method("change_wake", slot, "enable", confirmed=position in ("M1", "M2")),
        "wake:delete": method("change_wake", slot, "delete", confirmed=True),
    }
    if remote["system_underbed"]:
        extra["light:hold"] = method("hold_control", "light", 225)
    if remote["favorites_presets"]:
        preset = _PRESET[remote["favorites_presets"][0]].replace("zero_gravity", "zero_g")
        extra["preset:hold"] = method("hold_control", preset, 225)
    if remote["massage_tab"]:
        extra.update(
            {
                "massage:mode": set_value("select", "ormatek_smartbed_massage_mode", "both"),
                "massage:start": set_value("switch", "ormatek_smartbed_massage_active", True),
                "massage:off": set_value("switch", "ormatek_smartbed_massage_active", False),
            }
        )
    return Recipe(
        Receiver(remote),
        connect=("async_discover_capabilities", "async_on_connect"),
        lease_control=_MOVE[remote["system_top"][-1]][1] + "_up",
        renew=(1200, 800),
        extra=extra,
    )
