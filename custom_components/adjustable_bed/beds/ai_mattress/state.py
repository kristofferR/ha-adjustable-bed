"""Connection-scoped control feedback, child lock, settings and diagnostic reports."""

from __future__ import annotations

import asyncio
import re
from typing import Final, Literal

from ...alarm import WEEKDAYS
from ...controller_state import StateKey
from ...profiles import ai_mattress as app
from ...profiles import sensai as shared
from ...profiles.sensai import SIDES, Side
from ..sensai import protocol as common
from ..sensai import state as s
from . import protocol as wire
from .transport import Transport


def keys[T](kind: type[T], name: str) -> dict[Side, StateKey[T | None]]:
    return {side: StateKey[T | None](f"mattress_{side}_{name}") for side in SIDES}


FLAT = keys(int, "flat_timer")
REMAINING = keys(str, "flat_remaining")
L22 = keys(int, "firmness")
ACTUAL = keys(int, "pressure")
AIR_TIME = keys(str, "air_remaining")
HEAT_PLAN = {
    tile: StateKey[str | None]("mattress_" + name + "_schedule") for name, tile in app.TILES.items()
}
QUALITY: Final = StateKey[str | None]("mattress_quality")
RESTORED: Final = StateKey[str | None]("mattress_restore_result")
UPDATE: Final = StateKey[str | None]("mattress_update")
SOFA = {
    op: StateKey[int | None]("mattress_" + name)
    for op, name in ((0xF1, "reminder"), (0xF2, "support"), (0xF4, "electric"))
}
SOFA_MODE = [StateKey[str | None]("mattress_" + name + "_mode") for name in ("support", "electric")]
_PRESETS = {value: name for name, value in shared.PRESETS.items()}
_TEST_RESULTS = ("Normal", "Intake", "Tube", "Leak", "Vent")


class Feedback(Transport):
    def _reset_state(self) -> None:
        super()._reset_state()
        self.locked: bool | None = None
        self.lock_guard: Literal["writing", "confirm"] | None = None
        self.levels: dict[int, int] = {}
        self.tiles: dict[int, bytes] = {}
        self.sofa_level = 0
        self.test_armed: float | None = None
        self.test_latched = False
        self.intensity_edit: tuple[Side, str] | None = None
        self.firmware_suffix = 0
        self.progress = 0
        self.diagnostics: dict[str, object] = {}

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return self.diagnostics

    @property
    def motor_sides(self) -> tuple[Side, ...]:
        if not self.profile.motors:
            return ()
        return SIDES if self.motor_count in (3, 4) else SIDES[:1]

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self.profile.motors or self.profile.pad

    def _ack(self, data: bytes) -> None:
        op = data[1]
        if op in (0x18, 0x53, 0x80, 0x8D):
            for key in (0x18, 0x53, 0x80):
                self.pending.pop(key, None)
        if op == 0x75 and self.intensity_edit and self._pending(op):
            side, option = self.intensity_edit
            self.forward_controller_state_update(s.INTENSITY[side], option)
            self.intensity_edit = None
        if op in (0xB3, 0xEE):
            self.forward_controller_state_update(
                RESTORED, "Succeeded" if data[0] == 1 else "Failed"
            )
        self.pending.pop(op, None)
        if (
            op == 0x58
            and self.route.settings
            or op == 0x66
            and self.profile.heat
            or op in (0x6A, 0x6B)
            and self.profile.alarms
        ):
            self._send_later(lambda: common.SETTINGS)

    def _quality(self, data: bytes) -> None:
        if (
            self.test_armed is None
            or self.test_latched
            or asyncio.get_running_loop().time() < self.test_armed
        ):
            return
        if data[0] in (0x10, 1, 0x11):
            self.forward_controller_state_update(QUALITY, "Running")
        stages = divmod(data[0], 16)
        if not {2, 3}.intersection(stages):
            return
        self.forward_controller_state_update(QUALITY, "Checking")
        if 1 in stages or len(data) < 13:
            return
        self.test_latched = True
        results = ", ".join(
            f"{i}: {_TEST_RESULTS[v] if v < 5 else 'Unknown'}" for i, v in enumerate(data[1:13], 1)
        )
        link = self._live()
        armed = self.test_armed

        async def display() -> None:
            await asyncio.sleep(app.TEST_DELAY)
            if self._owns(link) and self.test_armed == armed:
                self.forward_controller_state_update(QUALITY, results)

        task = self._coordinator.entry.async_create_background_task(
            self._coordinator.hass, display(), "Mattress test results"
        )
        link.tasks.add(task)
        task.add_done_callback(link.tasks.discard)

    def _tile(self, data: bytes) -> None:
        tile = data[0]
        if tile not in HEAT_PLAN:
            return
        old = self.tiles.get(tile, b"\xff" * 11)
        merged = bytes(b if b != 255 else old[i] for i, b in enumerate(data[:9]))
        data = merged + (old[9:] if data[9:11] == b"\xff\xff" else data[9:11])
        self.tiles[tile] = data
        if 255 not in data[1:9]:
            days = " ".join(day[:3].title() for i, day in enumerate(WEEKDAYS) if data[6] & 1 << i)
            self.forward_controller_state_update(
                HEAT_PLAN[tile],
                f"{'On' if data[1] else 'Off'} {wire.describe(data[2:])} {days} {data[7]} °C",
            )
        side: Side = "left" if tile >= 16 else "right"
        if side in self.profile.sides:
            zone = shared.HEAT_ZONES[SIDES.index(side)].index(tile)
            seconds = int.from_bytes(data[9:], "big")
            if seconds <= 28800:
                self.forward_controller_state_update(s.MINUTES[zone][side], (seconds + 30) // 60)
            if 30 <= data[8] <= 42:
                self.forward_controller_state_update(s.HEAT[zone][side], data[8])

    def _air_report(self, op: int, data: bytes) -> None:
        configured = op in (0x62, 0x8B)
        if self.route.model == "L22":
            for i, side in enumerate(SIDES):
                v = int.from_bytes(data[2 * i : 2 * i + 2], "big")
                if configured:
                    self.levels[i] = v
                    self.forward_controller_state_update(L22[side], v)
                elif len(data) >= 50:
                    self.forward_controller_state_update(
                        ACTUAL[side], v if data[48 + i] else self.levels.get(i)
                    )
            return
        count = len(self.profile.zones)
        if not count or len(data) < 2 * count * len(self.profile.sides):
            return
        if configured:
            record = (bytes((len(data) + 2, op)) + data).hex()
            self.volume_format = (
                0x62
                if "1a62" in record
                else 0x8B
                if "2a8b" in record
                else self.volume_format or 0x62
            )
        for i, side in enumerate(self.profile.sides):
            for j, zone in enumerate(self.profile.zones):
                index = i * count + (common.ZONE_ORDER[j] if count == 6 else j)
                v = int.from_bytes(data[2 * index : 2 * index + 2], "big")
                if configured:
                    self.levels[i * count + j] = v
                self.forward_controller_state_update(
                    (s.FIRMNESS if configured else s.PRESSURE)[zone][side], v
                )

    def _record(self, op: int, data: bytes) -> None:
        if not data:
            return
        publish = self.forward_controller_state_updates
        p = self.route
        match op:
            case 0x5B if len(data) >= 2:
                self._ack(data)
            case 0x14:
                version = data.decode(errors="replace").strip()
                if match := re.fullmatch(r"[vV]?(\d+(?:\.\d+)*)(?:-(.*))?", version):
                    parts = match[1].split(".")
                    self.firmware_suffix = (
                        int(match[2])
                        if len(parts) >= 3 and match[2] and match[2].isdecimal()
                        else 0
                    )
                    self.firmware_component = int(parts[2]) if len(parts) >= 3 else 0
                    publish(s.FIRMWARE(version))
            case 0x24 if len(data) >= 2 and data[0] <= 3:
                stage = data[0]
                if stage == 0:
                    self.progress = 0
                if data[1] <= 100:
                    self.progress = max(self.progress, data[1])
                if stage == 2:
                    self.progress = 100
                reason = (
                    "",
                    "Same or older version",
                    "URL",
                    "HTTP initialization",
                    "Connection",
                    "Download or flash",
                )
                text = ("Started", "Downloading", "Succeeded", "Failed")[stage]
                if stage == 3 and len(data) > 2 and 0 < data[2] < len(reason):
                    text += " " + reason[data[2]]
                publish(UPDATE(f"{text} ({self.progress}%)"))
            case 0x8D if p.motors:
                if self.lock_guard is not None and data[0] == 0:
                    return
                if self.lock_guard == "confirm" and data[0] == 1:
                    self.lock_guard = None
                self.locked = bool(data[0]) if data[0] in (0, 1) else None
                publish(s.LOCK(self.locked))
            case 0x81 if p.motors and len(data) >= 4:
                super()._record(op, data[:4])
            case 0x55 if p.motors and len(data) >= 10:
                if not (self._pending(0x18) or self._pending(0x53)):
                    for i, side in enumerate(self.motor_sides):
                        publish(
                            s.PRESET[side](_PRESETS.get(data[i])),
                            s.LEVEL["head"][side](data[6 + 2 * i]),
                            s.LEVEL["foot"][side](data[9 if i and self.motor_count == 4 else 7]),
                        )
            case 0x80 if p.motors and len(data) >= 6 and not self._pending(op):
                for i, side in enumerate(self.motor_sides):
                    publish(
                        FLAT[side](data[3 * i]),
                        REMAINING[side](wire.countdown(data[3 * i + 1 : 3 * i + 3])),
                    )
            case 0x62 | 0x63 | 0x8B | 0x8C if len(data) >= 4:
                self._air_report(op, data)
            case 0x6C if p.zones and len(data) >= 6:
                for i, side in enumerate(p.sides):
                    self.diagnostics[f"{side}_air_state"] = data[3 * i]
                    publish(AIR_TIME[side](wire.countdown(data[3 * i + 1 : 3 * i + 3])))
            case 0x88 if p.zones and len(data) >= len(p.sides):
                self.diagnostics["posture"] = list(data[: len(p.sides)])
            case 0x72 if p.rates and len(data) >= 8:
                for i, side in enumerate(p.sides):
                    publish(s.HEART[side](data[4 * i]), s.BREATH[side](data[4 * i + 1]))
            case 0x58 if p.settings and len(data) >= 8:
                for i, side in enumerate(p.sides):
                    window = data[i * 4 : i * 4 + 4]
                    if max(window[::2]) < 24 and max(window[1::2]) < 60:
                        publish(s.WINDOW[side](wire.describe(window)))
            case 0x6A | 0x6B if len(data) >= 12:
                super()._record(op, data[:12])
            case 0x66 if p.heat and len(data) >= 11:
                self._tile(data)
            case 0x7E if p.knead and len(data) >= 24:
                super()._record(op, data[:26].ljust(26, b"\xff"))
            case 0x6E if p.settings:
                self._quality(data)
            case 0xF1 | 0xF2 | 0xF4 if p.model == "sofa":
                if op == 0xF2:
                    self.sofa_level = data[0]
                publish(SOFA[op](data[0]))
            case 0xF3 if p.model == "sofa":
                for i, v in enumerate(data[:2]):
                    if v != 255:
                        publish(
                            SOFA_MODE[i](
                                next((k for k, n in app.SOFA_MODES[i].items() if n == v), None)
                            )
                        )
            case 0x15:
                try:
                    version = data.decode()
                except UnicodeDecodeError:
                    version = ""
                publish(s.BLUETOOTH(version))
            case 0x68 | 0x69 if len(data) >= 3:
                super()._record(op, data[:3])
            case 0x6F if len(data) >= 5:
                super()._record(op, data[:5])
            case 0x75 if p.settings and len(data) >= 2:
                super()._record(op, data[:2])
