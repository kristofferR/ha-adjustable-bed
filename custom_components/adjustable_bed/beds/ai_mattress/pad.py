"""Water pad modes, firmware gates and reconciliation of the three plan slots."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import time
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import ai_mattress as app
from ...profiles.sensai import SIDES, Side
from ..cancellation import cancellable
from ..sensai import state as s
from . import protocol as wire
from .state import Feedback, keys

if TYPE_CHECKING:
    from ..builder import BuildContext

FAN: Final = StateKey[str | None]("mattress_fan")
BUZZER: Final = StateKey[bool | None]("mattress_buzzer")
UNIT: Final = StateKey[str | None]("mattress_unit")
AMBIENT: Final = StateKey[float | None]("mattress_room_temperature")
BELT: Final = StateKey[bool | None]("mattress_belt_warning")
ERROR: Final = StateKey[str | None]("mattress_error")
DUAL: Final = StateKey[bool | None]("mattress_dual")
MITE: Final = StateKey[str | None]("mattress_anti_mite")
RESERVATION: Final = StateKey[str | None]("mattress_reservation")
COUNTDOWN = keys(str, "countdown")
HOURS = keys(int, "hours")
HEATING = keys(bool, "heating")
PLAN = [keys(str, f"plan_{n}") for n in (1, 2, 3)]
_ERROR_NAMES = (
    "",
    "Low water",
    "Blanket too cold",
    "Radiator too hot",
    "Tilt",
    "Update failed",
    "Blanket too cold",
    "Temperature control",
    "Circulation",
    "Pump",
    "Fan",
    "Pressure module",
)
MODES: Final = {"four_hours": 9, "two_hours": 14, "off": 0}
type Plans = list[bytes | None]


def _degrees(value: int, fahrenheit: bool) -> float | None:
    if fahrenheit and 15 <= value <= 45:
        value = round(value * 1.8 + 32)
    elif not fahrenheit and 59 <= value <= 114:
        value = round((value - 32) / 1.8)
    return float((value - 32) / 1.8 if fahrenheit else value) if 16 <= value <= 131 else None


def _active(plans: Plans) -> int:
    return next((i for i in (2, 1, 0) if (data := plans[i]) and data[10] == data[12] == 1), -1)


class Pad(Feedback):
    def __init__(self, ctx: BuildContext, profile: app.MattressProfile) -> None:
        self.dual = False
        self.firmware_component = 0
        self.plans: list[Plans] = [[None] * 3 for _ in SIDES]
        super().__init__(ctx, profile)

    def _reset_state(self) -> None:
        super()._reset_state()
        self.fahrenheit = False
        self.unit_policy: int | None = None
        self.modes: list[int | None] = [None, None]
        self.pad_power = False
        self.timer_after = 0.0
        self.short = False
        self.synced: set[int] = set()
        self.expected: dict[int, tuple[int, float]] = {}
        self.curve_generation = 0

    @property
    def persisted_app_state(self) -> dict[str, object] | None:
        if not self.route.pad:
            return None
        return {
            "dual": self.dual,
            "firmware": self.firmware_component,
            "plans": [[p.hex() if p else None for p in side] for side in self.plans],
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if not self.route.pad:
            return
        self.dual = not self.route.forced_single and state.get("dual") is True
        version = state.get("firmware")
        if type(version) is int:
            self.firmware_component = version
        plans = state.get("plans")
        if isinstance(plans, list) and len(plans) == 2:
            for i, slots in enumerate(plans):
                if isinstance(slots, list) and len(slots) == 3:
                    self.plans[i] = [
                        bytes.fromhex(v) if isinstance(v, str) and len(v) == 28 else None
                        for v in slots
                    ]

    @property
    def switchable(self) -> bool:
        return (
            self.unit_policy == 1 if self.unit_policy is not None else self.firmware_suffix >= 200
        )

    def _pad_sides(self, side: Side) -> tuple[Side, ...]:
        if not self.route.pad or side not in SIDES or side == "right" and not self.dual:
            raise invalid("option_unavailable")
        return (side,) if self.dual else SIDES

    def _pad_check(self) -> None:
        if (
            not self.route.pad
            or self.modes[0] is None
            or self.pad_power
            and self.modes[0] in (9, 14)
        ):
            raise invalid("option_unavailable")

    async def pad_climate(self, side: Side, power: bool | None, target: float | None) -> None:
        sides = self._pad_sides(side)
        self._pad_check()
        if power is not None and (not power or target is None or not self.pad_enabled.get(side)):

            def remember() -> None:
                for selected in sides:
                    self.pad_enabled[selected] = power
                if "left" in sides:
                    self.pad_power = power

            await self._change(
                wire.message(bytes((0xE0, *(int(power) if s in sides else 255 for s in SIDES)))),
                *(s.POWER[k](power) for k in sides),
                pending=0xE7,
                remember=remember,
                check=self._pad_check,
            )
            return
        if target is None or not 16 <= target <= 40:
            raise invalid("option_unavailable")
        await self.pad_target(side, round(target * 1.8 + 32 if self.fahrenheit else target))

    async def pad_target(self, side: Side, level: int) -> None:
        sides = self._pad_sides(side)
        unit = self.fahrenheit

        def check() -> None:
            self._pad_check()
            if unit != self.fahrenheit or not (60 <= level <= 104 if unit else 16 <= level <= 40):
                raise invalid("option_unavailable")
            if not self.pad_enabled.get(side):
                raise invalid("sensai_pad_disabled")

        await self._change(
            wire.message(*(bytes((0xE1, SIDES.index(k), level)) for k in sides)),
            *(s.TARGET[k](_degrees(level, unit)) for k in sides),
            pending=0xE7,
            check=check,
        )

    async def timer(self, side: Side, hours: float, *, confirmed: bool = False) -> None:
        sides = self._pad_sides("left" if confirmed and not self.dual else side)
        index = SIDES.index(side)

        def check() -> None:
            self._pad_check()
            if not self.pad_enabled.get(side):
                raise invalid("sensai_pad_disabled")
            if not 0 <= hours <= 12 or (self.modes[index] == 0x13) != confirmed:
                raise invalid("option_unavailable")

        powers = {k: k in sides for k in SIDES} if confirmed else {}

        def remember() -> None:
            self.timer_after = asyncio.get_running_loop().time() + app.TIMER_GUARD
            if powers:
                self.pad_enabled.update(powers)
                self.pad_power = powers["left"]

        if confirmed:
            records = [
                bytes((0xE0, int("left" in sides), int("right" in sides))),
                bytes((0xE3, index, 0)),
            ]
        else:
            records = [
                bytes((0xE3, SIDES.index(k))) + b"\xff" * 8 + (round(hours) * 60).to_bytes(2, "big")
                for k in sides
            ]
        await self._change(
            wire.message(*records),
            *(HOURS[k](None if confirmed else round(hours)) for k in sides),
            *(s.POWER[k](on) for k, on in powers.items()),
            pending=0xE7,
            check=check,
            remember=remember,
        )

    async def change_unit(self, option: str) -> None:
        def check() -> None:
            if not self.route.pad or not self.switchable:
                raise invalid("option_unavailable")

        await self._change(
            wire.message(bytes((0x93, 255, int(option == "fahrenheit")))),
            UNIT(option),
            pending=0xE7,
            check=check,
            remember=lambda: setattr(self, "fahrenheit", option == "fahrenheit"),
        )

    async def anti_mite(self, mode: str) -> None:
        value = MODES[mode]

        def check() -> None:
            if (
                not self.route.pad
                or (value and self.modes[0] is None)
                or (value == 14 and self.firmware_component < 49)
                or (
                    value and self.pad_power and self.modes[0] in (9, 14) and self.modes[0] != value
                )
            ):
                raise invalid("option_unavailable")

        def remember() -> None:
            if self.modes[0] is not None:
                self.modes = [value, value]
                self.pad_power = bool(value)

        await self._change(
            wire.message(*(bytes((0xE2, i, value)) for i in range(2))),
            MITE(mode),
            pending=0xE7,
            check=check,
            remember=remember,
        )

    async def reserve(self, start: time, enabled: bool, short: bool) -> None:
        def check() -> None:
            if not self.route.pad or short and self.firmware_component < 49:
                raise invalid("option_unavailable")

        await self._send(
            wire.message(wire.reservation(dt_util.now(), start, enabled, short)), on_submit=check
        )

    def _show_plans(self, index: int) -> None:
        updates = []
        for j, item in enumerate(self.plans[index]):
            label = None
            if item and item[10] == 1:
                label = f"{wire.describe(item)} {'On' if item[12] else 'Off'} {'AI' if item[13] else 'Manual'}"
                label += " " + " ".join(
                    day
                    for k, day in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))
                    if item[11] & 1 << k
                )
                label += " " + ", ".join(f"{item[k]} at {item[k + 1]}°" for k in (4, 6, 8))
            updates.append(PLAN[j][SIDES[index]](label))
        self.forward_controller_state_updates(*updates)

    def _plan_report(self, index: int, data: bytes) -> None:
        width = 14 if len(data) >= 42 else 13 if len(data) >= 39 else 11
        merged = self.plans[index].copy()
        selected = -1
        for i, old in enumerate(merged):
            row = data[i * width : (i + 1) * width]
            if row[10] in (0, 255):
                merged[i] = old[:10] + bytes((0, old[11], 0, old[13])) if old else None
            elif row[10] == 1:
                defaults = old or (bytes(11) + b"\x7f\x01\x00")
                merged[i] = row + defaults[width:]
                if width < 13 or row[12] == 1:
                    selected = i
        expected = self.expected.get(index)
        if expected and expected[0] != selected and asyncio.get_running_loop().time() < expected[1]:
            return
        self.expected.pop(index, None)
        self.plans[index] = merged
        self.synced.add(index)
        self._show_plans(index)

    async def _write_plans(
        self, changes: dict[int, Plans], *, copy_slot: int | None = None
    ) -> None:
        previous = {i: self.plans[i] for i in changes}
        records = []
        for i, plans in changes.items():
            rows = plans
            if copy_slot is not None and (item := plans[copy_slot]):
                rows = [None] * 3
                rows[copy_slot] = item[:12] + bytes((1, item[13]))
            records.append(wire.plan_record(i, rows))

        def check() -> None:
            if any(self.plans[i] != old for i, old in previous.items()):
                raise invalid("ai_mattress_sync")
            for i, plans in changes.items():
                self.expected[i] = (
                    copy_slot if copy_slot is not None else _active(plans),
                    asyncio.get_running_loop().time() + app.PLAN_PENDING,
                )

        def remember() -> None:
            for i, plans in changes.items():
                if self.plans[i] is previous[i]:
                    self.plans[i] = plans
                    self._show_plans(i)

        try:
            await self._send(wire.message(*records), on_submit=check, on_write=remember)
        except BaseException:
            for i, old in previous.items():
                if self.plans[i] is old:
                    self.expected.pop(i, None)
            raise

    async def edit_plan(
        self, side: Side, slot: int, operation: str, data: bytes | None = None
    ) -> None:
        indices = [SIDES.index(k) for k in self._pad_sides(side)]
        if not 1 <= slot <= 3 or not self.synced.issuperset(indices):
            raise invalid("ai_mattress_sync")
        j = slot - 1
        self.curve_generation += 1
        rows = self.plans[indices[0]].copy()
        if operation == "delete":
            for i in indices:
                local = self.plans[i].copy()
                local[j] = None
                await self._write_plans({i: local})
            return
        if operation == "toggle" and (selected := rows[j]) and selected[10] == 1:
            enable = _active(rows) != j
            rows = [
                v[:12] + bytes((int(enable and k == j), v[13])) if v else None
                for k, v in enumerate(rows)
            ]
        elif operation == "edit" and data and len(data) == 14:
            rows[j] = data
        else:
            raise invalid("option_unavailable")
        await self._write_plans({i: rows.copy() for i in indices})

    async def change_layout(self, dual: bool) -> None:
        if not self.route.pad or self.route.forced_single or self.dual == dual:
            raise invalid("option_unavailable")
        if dual and len(self.synced) != 2:
            raise invalid("ai_mattress_sync")

        def remember() -> None:
            self.dual = dual
            self.curve_generation += 1
            # Re-evaluate the right thermostat and timer when their side becomes independent.
            self.forward_controller_state_updates(
                s.POWER["right"](self.pad_enabled.get("right")), HOURS["right"](None)
            )

        await self._change(
            wire.message(bytes((0xEB, dual))), DUAL(dual), pending=0xE7, remember=remember
        )
        if dual and self.dual:
            for j, item in enumerate(self.plans[0]):
                if item or self.plans[1][j]:
                    right = self.plans[1].copy()
                    right[j] = item
                    await self._write_plans({1: right}, copy_slot=j if item else None)

    async def upload_curve(self, side: Side, slot: int, points: list[float]) -> None:
        link = self._live()
        body = wire.curve(slot, points)
        sides = self._pad_sides(side)
        self.curve_generation += 1
        generation = self.curve_generation
        await cancellable(asyncio.sleep(app.CURVE_DELAY), self._coordinator.cancel_command)

        def check() -> None:
            if not self._owns(link) or self.curve_generation != generation:
                raise invalid("ai_mattress_sync")

        await self._send(
            wire.message(*(bytes((0xF0 + SIDES.index(k),)) + body for k in sides)), on_submit=check
        )

    def _record(self, op: int, data: bytes) -> None:
        if not self.route.pad or not data:
            super()._record(op, data)
            return
        publish = self.forward_controller_state_updates
        pending = self._pending(0xE7)
        match op:
            case 0xE7 if (
                len(data) >= 12 and all(v in (0, 1) for v in data[:2]) and 255 not in data[6:8]
            ):
                self.pad_power = data[0] == 1
                if pending:
                    return
                self.modes = list(data[6:8])
                self.diagnostics["pad_modes"] = self.modes
                mode = self.modes[0] if self.pad_power else 0
                if mode == 14 and self.firmware_component < 49:
                    mode = 0
                publish(
                    MITE(next((k for k, v in MODES.items() if mode == v), "off")), DUAL(self.dual)
                )
                for i, side in enumerate(SIDES):
                    self.pad_enabled[side] = data[i] == 1
                    publish(
                        s.POWER[side](data[i] == 1),
                        s.WATER_ALERT[side](data[8 + i] == 1),
                        HEATING[side](data[10 + i] == 1),
                    )
                    for j, key in enumerate((s.CURRENT[side], s.TARGET[side])):
                        if (value := _degrees(data[2 + 2 * i + j], self.fahrenheit)) is not None:
                            publish(key(value))
            case 0xE8 if (
                len(data) >= 20
                and not pending
                and asyncio.get_running_loop().time() >= self.timer_after
            ):
                for i, side in enumerate(SIDES):
                    publish(
                        HOURS[side](
                            min(
                                12,
                                (int.from_bytes(data[8 + 10 * i : 10 + 10 * i], "big") + 59) // 60,
                            )
                        )
                    )
            case 0xE9:
                if data[0] != 255 and (room := _degrees(data[0], self.fahrenheit)) is not None:
                    publish(AMBIENT(room))
                if len(data) > 1 and data[1] in (0, 1, 255):
                    publish(BELT(self.route.belt and data[1] == 0))
            case 0xEF:
                self.unit_policy = data[0]
                if data[0] in (0, 2):
                    self.fahrenheit = data[0] == 2
                publish(UNIT("fahrenheit" if self.fahrenheit else "celsius"))
                if len(data) > 1:
                    err = data[1]
                    publish(
                        ERROR(
                            None
                            if err in (0, 255)
                            else _ERROR_NAMES[err]
                            if err < len(_ERROR_NAMES)
                            else "Unknown"
                        )
                    )
            case 0x93 if not pending and all(v in (0, 1) for v in data[:2]):
                publish(BUZZER(bool(data[0])))
                if len(data) > 1 and self.unit_policy not in (0, 2):
                    self.fahrenheit = bool(data[1])
                    publish(UNIT("fahrenheit" if self.fahrenheit else "celsius"))
            case 0x72 if len(data) >= 6:
                rates = (data[:2], data[4:6])
                if not self.dual and not data[0] and data[4]:
                    rates = (rates[1], rates[1])
                for side, (heart, breath) in zip(SIDES, rates, strict=True):
                    if heart <= 200:
                        publish(s.HEART[side](heart))
                    if breath <= 60:
                        publish(s.BREATH[side](breath))
            case 0xEC if len(data) >= 3:
                if self.firmware_component < 49:
                    self.short = False
                elif len(data) >= 7 and data[6] in (2, 4):
                    self.short = data[6] == 2
                publish(
                    RESERVATION(
                        f"{'On' if data[0] else 'Off'} {data[1]:02}:{data[2]:02} ({2 if self.short else 4} h)"
                    )
                )
            case 0xED if len(data) >= 2:
                for i, side in enumerate(SIDES):
                    if len(data) >= 2 * i + 2:
                        publish(COUNTDOWN[side](wire.countdown(data[2 * i : 2 * i + 2])))
            case 0xF2 | 0xF3 if len(data) >= 33:
                self._plan_report(op - 0xF2, data)
            case 0xF4 if len(data) >= 2:
                fans = [app.PAD_FANS[v] if v in (1, 2) else "normal" for v in data[:2]]
                self.diagnostics["fans"] = fans
                publish(FAN(fans[0] if fans[0] == fans[1] else None))
            case _:
                super()._record(op, data)
