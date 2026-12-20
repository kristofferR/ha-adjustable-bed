"""AI MATTRESS one-shot adjustments, typed recall and settings."""

from __future__ import annotations

import asyncio
from datetime import time

from ...errors import invalid
from ...profiles import ai_mattress as app
from ...profiles import sensai as shared
from ...profiles.sensai import SIDES, Side
from ..sensai import protocol as common
from ..sensai import state as s
from . import protocol as wire
from . import state
from .pad import Pad


class Commands(Pad):
    def require_motion(self, side: Side, count: int | None) -> None:
        if (
            side not in self.motor_sides
            or count is None
            or count != self.motor_count
            or self.locked is not False
        ):
            raise invalid("ai_mattress_motion")

    async def motor(self, side: Side, axis: str, level: float) -> None:
        count = self.motor_count
        self.require_motion(side, count)
        if axis not in s.LEVEL or not shared.MOTOR_LEVEL.in_range(level):
            raise invalid("option_unavailable")
        await self._change(
            wire.message(wire.motor(side, axis, round(level), count or 2)),
            pending=0x18,
            check=lambda: self.require_motion(side, count),
        )

    async def recall(self, side: Side, preset: int) -> None:
        count = self.motor_count
        await self._change(
            common.paired(0x53, side, preset),
            pending=0x53,
            check=lambda: self.require_motion(side, count),
        )

    async def flat_timer(self, side: Side, minutes: float) -> None:
        count = self.motor_count
        if not 0 <= minutes <= 60:
            raise invalid("option_unavailable")
        await self._change(
            wire.message(wire.partial(0x80, 6, 3 * SIDES.index(side), round(minutes))),
            state.FLAT[side](round(minutes)),
            pending=0x80,
            check=lambda: self.require_motion(side, count),
        )

    async def lock(self, enabled: bool) -> None:
        link = self._live()
        started = False

        # Settings replies carry no request id. Ignore a stale unlock until
        # the bed confirms the lock or we deliver an explicit unlock.
        def submitted() -> None:
            nonlocal started
            started = True
            self.lock_guard = "writing"
            self.locked = True if enabled else None
            self.forward_controller_state_update(s.LOCK, self.locked)

        def written() -> None:
            self.lock_guard = "confirm" if enabled else None
            self.refresh()

        try:
            await self._send(common.child_lock(enabled), on_submit=submitted, on_write=written)
        finally:
            if started and self._owns(link) and self.lock_guard == "writing":
                self.lock_guard = "confirm"
                self.refresh()

    async def saved_motor(self, side: Side, head: int, foot: int) -> None:
        count = self.motor_count
        if not all(v in shared.MOTOR_LEVEL.values for v in (head, foot)):
            raise invalid("option_unavailable")
        # Saved settings always use the shared foot slot, even on four motors.
        await self._change(
            wire.message(wire.motor(side, "head", head, 3), wire.motor(side, "foot", foot, 3)),
            pending=0x18,
            check=lambda: self.require_motion(side, count),
        )

    async def firmness(self, zones: list[str], value: float) -> None:
        if value not in shared.FIRMNESS.values:
            raise invalid("sensai_zones")
        await self.set_pressure(dict.fromkeys(zones, int(value)), saved=False)

    async def set_pressure(self, levels: dict[str, int], *, saved: bool) -> None:
        op = self.volume_format
        self.selected_zones(list(levels))
        maximum = 65535 if op == 0x8B else 255
        if not op or any(not 0 <= n <= maximum for n in levels.values()):
            raise invalid("sensai_zones")
        indexed = {next(iter(self.selected_zones([key]))): n for key, n in levels.items()}

        def check() -> None:
            if self.volume_format != op:
                raise invalid("sensai_volume")

        record = wire.pressure(op, len(self.profile.zones), indexed, saved=saved)
        await self._change(wire.message(record), pending=op, check=check)

    async def step_pressure(self, zone: str, up: bool) -> None:
        (index,) = self.selected_zones([zone])
        level = self.levels[index]
        if (up and level >= 100) or (not up and level <= 15):
            raise invalid("sensai_zones")
        await self.set_pressure({zone: level + (5 if up else -5)}, saved=False)

    async def l22(self, side: Side, value: float) -> None:
        if self.route.model != "L22":
            raise invalid("option_unavailable")
        level = min(100, max(15, round(value)))
        await self._change(
            wire.message(wire.pressure(0x62, 1, {SIDES.index(side): level})),
            state.L22[side](level),
            pending=0x62,
        )

    async def heat(self, side: Side, zone: int, timer: bool, value: float) -> None:
        if (
            not self.profile.heat
            or side not in self.profile.sides
            or not (shared.TIMER_MINUTES if timer else shared.TILE_TEMPERATURE).in_range(value)
        ):
            raise invalid("option_unavailable")
        tile = shared.HEAT_ZONES[SIDES.index(side)][zone]
        record = (
            wire.manual_heat(tile, minutes=round(value))
            if timer
            else wire.manual_heat(tile, round(value))
        )
        key = (s.MINUTES if timer else s.HEAT)[zone][side]
        await self._change(
            wire.message(record), key(round(value)), pending=0x66, remember=self.refresh
        )

    def refresh(self) -> None:
        self._send_later(lambda: common.SETTINGS)

    async def saved_heat(self, settings: dict[str, int]) -> None:
        if (
            not self.profile.heat
            or not settings
            or any(
                k not in app.TILES or k.split("_")[0] not in self.profile.sides or not 30 <= v <= 42
                for k, v in settings.items()
            )
        ):
            raise invalid("option_unavailable")
        records = [
            wire.manual_heat(tile, settings[key])
            for key, tile in app.TILES.items()
            if key in settings
        ]
        await self._change(wire.message(*records), pending=0x66, remember=self.refresh)

    async def schedule(
        self, tile: int, enabled: bool, start: time, end: time, days: int, preset: int, current: int
    ) -> None:
        if (
            not self.profile.heat
            or tile not in app.TILES.values()
            or not all(30 <= t <= 42 for t in (preset, current))
        ):
            raise invalid("option_unavailable")
        record = wire.schedule(tile, enabled, start, end, days, preset, current)
        prior = self.tiles.get(tile)

        def remember() -> None:
            if self.tiles.get(tile) is prior:
                self._tile(record[1:])

        await self._send(wire.message(record), on_write=remember)

    async def apply_schedules(self) -> None:
        tiles = self.tiles.copy()

        def check() -> None:
            if (
                not self.profile.heat
                or tiles != self.tiles
                or any(tile not in tiles or 255 in tiles[tile][1:9] for tile in app.TILES.values())
            ):
                raise invalid("ai_mattress_sync")

        check()
        await self._send(
            wire.message(*(b"\x66" + tiles[tile][:9] + b"\xff\xff" for tile in app.TILES.values())),
            on_submit=check,
            on_write=self.refresh,
        )

    async def sleep_window(self, side: Side, start: time, end: time) -> None:
        if not self.route.settings:
            raise invalid("option_unavailable")
        # This app stores the start first.
        await super().sleep_window(side, end, start)

    async def intensity(self, side: Side, option: str) -> None:
        if not self.route.settings or side not in self.profile.sides:
            raise invalid("option_unavailable")

        def remember() -> None:
            self.intensity_edit = side, option

        await self._change(
            common.paired(0x75, side, shared.INTENSITY.index(option)), pending=0x75, check=remember
        )

    async def quality(self) -> None:
        if not self.route.settings:
            raise invalid("option_unavailable")

        def arm() -> None:
            self.test_armed = asyncio.get_running_loop().time() + app.TEST_DELAY
            self.test_latched = False

        await self._change(wire.message(b"\x6d\xaa"), state.QUALITY("Starting"), remember=arm)

    async def sofa(self, op: int, level: float) -> None:
        value = min(10 if op == 0xF4 else 100, max(0, round(level)))
        record = bytes((op, value)) + b"\xff" * {0xF1: 0, 0xF2: 2, 0xF4: 1}[op]

        def remember() -> None:
            if op == 0xF2:
                self.sofa_level = value

        await self._change(wire.message(record), state.SOFA[op](value), remember=remember)

    async def sofa_mode(self, index: int, option: str) -> None:
        record = wire.partial(0xF3, 2, index, app.SOFA_MODES[index][option])
        await self._change(wire.message(record), state.SOFA_MODE[index](option))

    async def sofa_memory(self) -> None:
        await self.write_command(wire.message(bytes((0xF5, self.sofa_level))))
