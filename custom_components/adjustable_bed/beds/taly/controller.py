"""Ordinary Taly Sleep bed frames, airbags, temperature units and hubs."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Literal

from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CLIMATE, memory_card
from ...codec import taly as wire
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey, sided
from ...errors import BedGattAccessDeniedError, BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...labels import display_label
from ...profiles import taly
from ...state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
)
from ..base import BedController, require_controller
from ..cancellation import attempt_all, settled
from ..catalog_buttons import EXTRA_KEY
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .temperature import TemperatureAction
from .transport import Link, TalyTransport

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

Family = wire.Family
Preset = tuple[int, int, int, int]
PRESETS: tuple[Preset, ...] = (
    (0x05, 0x51, 0x50, 0x5F),
    (0x09, 0x91, 0x90, 0x9F),
    (0x0A, 0xA1, 0xA0, 0xAF),
    (0x0B, 0xB1, 0xB0, 0xBF),
    (0x0F, 0xF1, 0xF0, 0xFF),
)
MOTION = {"back_up": 3, "back_down": 4, "legs_up": 6, "legs_down": 7}
SLOT_KIND = {1: Family.BED, 2: Family.AIRBAG, 3: Family.TEMPERATURE}
SLOT_POSITIONS = {0: "left", 1: "right"}
LIGHT_TIMERS = ("Off", "10 min", "8 hours", "10 hours")
MASSAGE_TIMERS = (0, 10, 20, 30)
WAKE_ACTIONS = ("none", "zero_g", "memory_1")
ALARM_ENABLED = StateKey[bool | None]("taly_alarm_enabled")
HUB_RECEIVER_COUNT = StateKey[int]("taly_hub_receiver_count")


@dataclass(frozen=True, slots=True)
class Target:
    family: Family
    scope: bytes
    side: str = ""

    @property
    def tx_scope(self) -> bytes:
        return wire.BROADCAST if self.family == Family.TEMPERATURE else self.scope

    @property
    def rx_scopes(self) -> tuple[bytes, ...]:
        return (self.scope, wire.BROADCAST) if self.family == Family.TEMPERATURE else (self.scope,)

    def key(self, name: str) -> str:
        return f"{self.side}_{name}" if self.side else name


@dataclass(slots=True)
class BedState:
    memory: dict[int, bool] = field(default_factory=dict)
    features_received: bool = False
    massage: bool = False
    massage_running: bool = False
    massage_power_reports: int = 0
    massage_back: int | None = None
    massage_legs: int | None = None
    massage_frequency: int | None = None
    light_memory: tuple[int, int] | None = None
    massage_memory: tuple[int, ...] | None = None
    observer: bool = False
    observer_type: int | None = None
    light_on: bool | None = None
    light_power_reports: int = 0
    light_level: int | None = None
    light_level_reports: int = 0
    light_timer: int | None = None
    light_timer_reports: int = 0
    massage_timer: int | None = None
    massage_timer_reports: int = 0


TEMPERATURE = StateKey[float | None]("taly_water_temperature")
LEFT_TEMPERATURE = StateKey[float | None]("taly_left_water_temperature")
RIGHT_TEMPERATURE = StateKey[float | None]("taly_right_water_temperature")
TEMPERATURE_KEYS = {"": TEMPERATURE, "left": LEFT_TEMPERATURE, "right": RIGHT_TEMPERATURE}
TEMPERATURE_POWER_KEYS = {
    "": StateKey[bool | None]("taly_temperature_power"),
    "left": StateKey[bool | None]("taly_left_temperature_power"),
    "right": StateKey[bool | None]("taly_right_temperature_power"),
}
BED_LOCK = StateKey[bool | None]("taly_child_lock")
AIR_PRESSURES = tuple(StateKey[float | None](f"taly_pressure_{i + 1}") for i in range(12))


async def build_controller(ctx: BuildContext) -> BedController:
    stored = taly.identify(ctx.data.get("ble_device_name"))
    name = ctx.advertisement_local_name or ctx.advertisement_name
    if stored is None or (name and taly.identify(name) != stored):
        raise BedNotConnectedError("taly_receiver_mismatch")
    if ctx.variant not in (None, "auto", stored[0].key):
        raise BedNotConnectedError("taly_receiver_mismatch")
    return TalyController(ctx.coordinator, *stored)


class TalyController(TalyTransport):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: taly.Profile, scope: bytes
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.scope = scope
        self._slots: dict[tuple[Family, str], Target] = {}
        self._bed: dict[bytes, BedState] = {}
        self._slots_by_index: dict[int, wire.SlotReport] = {}
        self._inventory_ready = False
        self._pressure: tuple[float, ...] = ()
        self._sequence: wire.Sequence = ()
        self._pump_counts: dict[bytes, int] = {}
        self._poll: asyncio.Task[None] | None = None
        self._alarm: wire.BedAlarm | None = None
        self._hub_features: int | None = None
        self._remote_pairing: str | None = None
        self._air_reports: dict[bytes, JsonObjectType] = {}
        self._temp_reports: dict[bytes, JsonObjectType] = {}

    def target(self, family: Family, side: str = "") -> Target:
        if self.profile.family == family and not side:
            return Target(family, self.scope)
        if self.profile.family == Family.HUB and (target := self._slots.get((family, side))):
            return target
        raise invalid("taly_target_unavailable")

    def routes(self, family: Family) -> tuple[Target, ...]:
        if self.profile.family == family:
            return (Target(family, self.scope),)
        return tuple(target for (kind, _), target in self._slots.items() if kind == family)

    def check_target(self, target: Target) -> None:
        if target != self.target(target.family, target.side):
            raise invalid("taly_target_unavailable")

    def _broadcast_bed(self) -> Target | None:
        beds = self.routes(Family.BED)
        if len(beds) != 1:
            return None
        if self.profile.family == Family.HUB and sum(
            slot.kind == 1 and slot.status != 0 for slot in self._slots_by_index.values()
        ) != 1:
            return None
        return beds[0]

    async def send_target(
        self,
        link: Link,
        target: Target,
        frame: bytes,
        *,
        preparation: bool = False,
        on_admit: Callable[[], None] | None = None,
    ) -> None:
        await self.send(
            link,
            frame,
            preparation=preparation,
            validate=partial(self.check_target, target),
            on_admit=on_admit,
        )

    async def request_target(
        self,
        link: Link,
        target: Target,
        frame: bytes,
        match: Callable[[wire.Reply], bool],
        *,
        preparation: bool = False,
        timeout: float = 1.0,
        attempts: int = 3,
        on_admit: Callable[[], None] | None = None,
    ) -> wire.Reply:
        return await self.request(
            link,
            frame,
            target.rx_scopes,
            match,
            preparation=preparation,
            timeout=timeout,
            attempts=attempts,
            validate=partial(self.check_target, target),
            on_admit=on_admit,
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        if self._poll is not None:
            self._poll.cancel()
            self._poll = None
        self._bed.clear()
        self._slots_by_index.clear()
        self._slots.clear()
        self._inventory_ready = False
        self._pressure = ()
        self._sequence = ()
        self._pump_counts.clear()
        self._air_reports.clear()
        self._temp_reports.clear()
        self._alarm = None
        self._hub_features = None
        self._remote_pairing = None

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        async with self.transaction() as link:
            await self._admit(link)
            if self.profile.family == Family.HUB:
                await self._inventory(link)
            for family in (Family.BED, Family.AIRBAG, Family.TEMPERATURE):
                for target in self.routes(family):
                    await self._refresh(link, target, startup=True)
        if (
            self.routes(Family.TEMPERATURE)
            and self.profile.key != taly.MONO_V1
            or self.profile.key == taly.SEALY
        ):
            self._poll = self._coordinator.entry.async_create_background_task(
                session.hass, self._poll_state(link), "taly status refresh"
            )

    async def _admit(self, link: Link) -> None:
        pin = self._coordinator.entry.data.get(taly.CONF_TALY_PIN, "")
        if not taly.valid_pin(pin):
            raise BedGattAccessDeniedError()
        family = self.profile.family
        mac = bytes.fromhex(link.client.address.replace(":", ""))
        frame = wire.password_check(
            family, self.scope, mac, bytes.fromhex(pin.rjust(6, "D") if pin else "FFFFFF")
        )
        signature = {
            Family.BED: (Family.SHORT, 0, 0x2B, 0xAF),
            Family.AIRBAG: (Family.AIRBAG, 2, 0x11, None),
            Family.HUB: (Family.HUB, 2, 6, None),
            Family.TEMPERATURE: (Family.TEMPERATURE, 0, 0x0B, None),
        }[family]
        header, operation, opcode, subcode = signature
        scopes = (self.scope, wire.BROADCAST) if family == Family.TEMPERATURE else (self.scope,)
        try:
            reply = await self.request(
                link,
                frame,
                scopes,
                lambda value: (
                    value.is_kind(header, operation, opcode)
                    and len(value.raw) >= 16
                    and (subcode is None or value.raw[8] == subcode)
                ),
                preparation=True,
            )
        except TimeoutError:
            return  # A receiver without a PIN stays silent. The app goes on then too.
        # 0xAA is a match. The app goes on after any other answer as well.
        if reply.raw[15] == 0xBB:
            raise BedGattAccessDeniedError()

    async def _inventory(self, link: Link) -> None:
        scopes = (self.scope, wire.BROADCAST)
        now = dt_util.now()
        await self.send(link, self._clock(now, Target(Family.HUB, self.scope)), preparation=True)
        count = await self.request(
            link,
            wire.bed_query(wire.BROADCAST, 0x26, b"\x01"),
            scopes,
            lambda reply: (
                reply.is_kind(Family.SHORT, 0, 0x27)
                and len(reply.raw) >= 10
                and reply.raw[8] == 0x11
            ),
            preparation=True,
        )
        if count.raw[9] > 8:
            raise BedNotConnectedError("taly_receiver_mismatch")
        rows: dict[int, wire.SlotReport] = {}
        for index in range(count.raw[9]):
            reply = await self.request(
                link,
                wire.bed_query(wire.BROADCAST, 0x26, bytes((2, index))),
                scopes,
                lambda value, index=index: (
                    (slot := wire.slot_report(value)) is not None and slot.index == index
                ),
                preparation=True,
            )
            if (slot := wire.slot_report(reply)) is not None:
                rows[index] = slot
        self._slots_by_index = rows
        self._inventory_ready = True
        self._update_slots()
        await self.send(link, wire.record(self.scope, Family.HUB, 2, 3, b"\0"), preparation=True)

    def _update_slots(self) -> None:
        previous = self._slots
        self._slots = {
            (SLOT_KIND[slot.kind], SLOT_POSITIONS[slot.position]): Target(
                SLOT_KIND[slot.kind], slot.scope, SLOT_POSITIONS[slot.position]
            )
            for slot in self._slots_by_index.values()
            if slot.kind in SLOT_KIND
            and slot.position in SLOT_POSITIONS
            and slot.status == 8
            and slot.scope not in (wire.BROADCAST, bytes(4), self.scope)
            and sum(
                (row.kind, row.position) == (slot.kind, slot.position)
                for row in self._slots_by_index.values()
            )
            == 1
            and sum(row.scope == slot.scope for row in self._slots_by_index.values()) == 1
            # Hub temperature writes have no slot selector. A second active
            # temperature receiver makes their physical destination ambiguous.
            and (
                slot.kind != 3
                or sum(row.kind == 3 and row.status != 0 for row in self._slots_by_index.values())
                == 1
            )
        }
        for side, key in TEMPERATURE_POWER_KEYS.items():
            slot = (Family.TEMPERATURE, side)
            if slot in previous and previous[slot] != self._slots.get(slot):
                self.forward_controller_state_updates(key(None))
        if any(
            previous.get((Family.BED, side)) != self._slots.get((Family.BED, side))
            for side in SLOT_POSITIONS.values()
        ):
            self._alarm = None
            self.forward_controller_state_updates(ALARM_ENABLED(None))
        if self._inventory_ready:
            self.forward_controller_state_updates(HUB_RECEIVER_COUNT(len(self._slots)))

    async def _refresh(self, link: Link, target: Target, *, startup: bool = False) -> None:
        scope = target.tx_scope
        broadcast: tuple[bytes, ...] = ()
        if target.family == Family.BED:
            frames = (
                wire.bed_query(scope, 0x2A),
                wire.bed_query(scope, 0x1C, b"\x02"),
                wire.bed_query(scope, 0x1C, b"\x04"),
            )
            if target == self._broadcast_bed():
                broadcast = (
                    self._clock(dt_util.now(), target),
                    wire.bed_query(wire.BROADCAST, 0x0C, b"\x0f", length=11),
                )
        elif target.family == Family.AIRBAG:
            frames = (wire.airbag(scope, 2, 9, bytes(10)),)
        else:
            frames = (self._clock(dt_util.now(), target), wire.temperature(0))
            if self.profile.key == taly.STEREO:
                frames += (wire.temperature(0x10),)
        def check_broadcast_target() -> None:
            if self._broadcast_bed() != target:
                raise invalid("taly_target_unavailable")

        for index, frame in enumerate((*broadcast, *frames)):
            if index:
                await asyncio.sleep(0.1)
            if index < len(broadcast):
                try:
                    await self.send(link, frame, preparation=startup, validate=check_broadcast_target)
                except ServiceValidationError as err:
                    if err.translation_key != "taly_target_unavailable":
                        raise
            else:
                await self.send_target(link, target, frame, preparation=startup)

    async def _poll_state(self, link: Link) -> None:
        trial = self.profile.key == taly.SEALY
        interval = taly.AIRBAG_POLL_INTERVAL if trial else taly.TEMPERATURE_POLL_INTERVAL
        while self._link is link:
            await asyncio.sleep(interval)
            if link.tx_lock.locked():
                continue
            with suppress(BedNotConnectedError, BleakError, TimeoutError):
                async with self.transaction(link):
                    targets = self.routes(Family.AIRBAG if trial else Family.TEMPERATURE)
                    for target in targets:
                        frame = (
                            wire.airbag(target.scope, 2, 0, b"\0\xff\x0f")
                            if trial
                            else wire.temperature(0)
                        )
                        await self.send(
                            link,
                            frame,
                            cancel=asyncio.Event(),
                            preparation=True,
                            validate=partial(self.check_target, target),
                        )

    def process_reply(self, reply: wire.Reply) -> None:
        data = reply.raw
        if reply.scope == self.scope and reply.is_kind(Family.HUB, 2, 3) and len(data) >= 10:
            self._hub_features = data[9]
        bed = self._broadcast_bed()
        if bed is not None and reply.scope in (self.scope, bed.scope, wire.BROADCAST):
            if reply.is_kind(Family.SHORT, 0, 0x0C) and len(data) >= 9:
                state = self._bed.setdefault(bed.scope, BedState())
                state.observer_type = data[8]
                state.observer = data[8] != 0
            if (alarm := wire.bed_alarm(reply)) is not None:
                self._alarm = alarm
                self._bed.setdefault(bed.scope, BedState())
                self.forward_controller_state_updates(ALARM_ENABLED(alarm.enabled))
        if self.profile.family == Family.HUB and reply.scope in (self.scope, wire.BROADCAST):
            if (pairing := wire.remote_pairing(reply)) is not None:
                self._remote_pairing = pairing
            if (slot := wire.slot_report(reply)) is not None and slot.index in self._slots_by_index:
                self._slots_by_index[slot.index] = slot
                self._update_slots()
        for target in self.routes(Family.BED):
            if reply.scope == target.scope and reply.family in (
                Family.BED, Family.SHORT, Family.SAVED_PRESET
            ):
                self._bed_reply(target, reply)
        for target in self.routes(Family.AIRBAG):
            if reply.scope != target.scope or reply.family != Family.AIRBAG:
                continue
            if reply.is_kind(Family.AIRBAG, 2, 9) and len(data) >= 12:
                self._pump_counts[target.scope] = data[11]
            self._record_air_report(target, reply)
            if self.profile.key != taly.SEALY:
                continue
            if (sequence := wire.airbag_sequence_reply(reply)) is not None:
                self._sequence = sequence
            if reply.is_kind(Family.AIRBAG, 2, 0) and 13 <= len(data) <= 37:
                self._pressure = tuple(
                    int.from_bytes(data[i : i + 2], "little") / 10
                    for i in range(11, len(data) - 3, 2)
                )
                self.forward_controller_state_updates(
                    *(key(value) for key, value in zip(AIR_PRESSURES, self._pressure, strict=False))
                )
        for target in self.routes(Family.TEMPERATURE):
            if reply.scope not in target.rx_scopes or reply.family != Family.TEMPERATURE:
                continue
            reports = self._temp_reports.setdefault(target.scope, {})
            flags = None
            if (schedule := wire.temperature_schedule(reply)) is not None:
                reports["schedule"] = asdict(schedule)
                flags = schedule.flags
            elif reply.is_kind(Family.TEMPERATURE, 0, 0x13) and len(data) >= 11:
                flags = data[10]
                previous = reports.get("schedule")
                if isinstance(previous, dict):
                    reports["schedule"] = {**previous, "flags": flags}
            if flags is not None:
                reports["enabled"] = bool(flags & 1)
                reports["subordinate_enabled"] = bool(flags & 0x10)
            if reply.is_kind(Family.TEMPERATURE, 0, 3) and len(data) >= 11:
                reports["alarm_enabled"] = bool(data[10])
            if reply.is_kind(Family.TEMPERATURE, 0, 0x0D) and len(data) >= 11:
                reports["subordinate_gear"] = data[10]
            if reply.is_kind(Family.TEMPERATURE, 0, 0x10) and len(data) >= 12:
                reports["subordinate_gear"] = data[11]
            if (history := wire.temperature_history(reply)) is not None:
                reports["last_execution"] = asdict(history)
            if (state := wire.temperature_state(reply)) is not None:
                reports["state"] = state
                reports["gear"] = data[10]
                if reply.opcode == 0:
                    reports.update(
                        {
                            "alarm_enabled": bool(data[9] & 0x10),
                            "subordinate_alarm_enabled": bool(data[9] & 0x20),
                            "alarm_hour": data[11],
                            "alarm_minute": data[12],
                            "alarm_mode": data[13],
                            "alarm_gear": data[14],
                        }
                    )
                measured = float(f"{data[15]}.{data[16]}")
                reports["water_temperature"] = measured
                self.forward_controller_state_updates(
                    TEMPERATURE_KEYS[target.side](measured),
                    TEMPERATURE_POWER_KEYS[target.side](
                        bool(state) if state in (0, 1, 2, 3) else None
                    ),
                )
            elif (execution := wire.temperature_execution_reply(reply)) is not None:
                state, gear = execution
                reports.update(state=state, gear=gear)
                self.forward_controller_state_updates(TEMPERATURE_POWER_KEYS[target.side](bool(state)))

    def _record_air_report(self, target: Target, reply: wire.Reply) -> None:
        data = reply.raw
        reports = self._air_reports.setdefault(target.scope, {})
        if reply.is_kind(Family.AIRBAG, 2, 8) or reply.is_kind(Family.AIRBAG, 3, 0x0E):
            if len(data) >= 15:
                reports[f"massage_{data[9]}"] = [
                    int.from_bytes(data[10:12], "little") / 10,
                    data[14],
                ]
        elif reply.is_kind(Family.AIRBAG, 2, 4) or reply.is_kind(Family.AIRBAG, 3, 5):
            reports["autofit_pressures"] = [
                int.from_bytes(data[i : i + 2], "little") / 10 for i in range(10, len(data) - 3, 3)
            ]
        elif (schedule := wire.airbag_autofit_schedule(reply)) is not None:
            reports["autofit_enabled"] = schedule.enabled
            reports["autofit_start"] = schedule.start
            reports["autofit_end"] = schedule.end
            reports["autofit_weekdays"] = list(schedule.weekdays)
        elif (
            reply.is_kind(Family.AIRBAG, 2, 0x0F) or reply.is_kind(Family.AIRBAG, 3, 0x14)
        ) and len(data) >= 13:
            reports["autofit_interval_seconds"] = int.from_bytes(
                data[9:13], "little", signed=True
            ) / 1000
        elif (
            reply.is_kind(Family.AIRBAG, 2, 0x10) or reply.is_kind(Family.AIRBAG, 3, 0x15)
        ) and len(data) >= 13:
            reports["autofit_tolerance"] = [
                int.from_bytes(data[9:11], "little") / 10,
                int.from_bytes(data[11:13], "little") / 10,
            ]

    def _bed_reply(self, target: Target, reply: wire.Reply) -> None:
        data = reply.raw
        state = self._bed.setdefault(target.scope, BedState())
        if (preset := wire.saved_preset(reply)) is not None:
            state.memory[preset] = True
        if (massage := wire.bed_massage_settings(reply)) is not None:
            if massage.back is not None:
                state.massage_back = massage.back
            if massage.legs is not None:
                state.massage_legs = massage.legs
            if massage.frequency is not None:
                state.massage_frequency = massage.frequency
            if massage.timer is not None and massage.timer in range(len(MASSAGE_TIMERS)):
                state.massage_timer = massage.timer
                state.massage_timer_reports += 1
        if reply.is_kind(Family.SHORT, 0, 0x2A) and len(data) >= 14:
            state.memory = {index: bool(data[8] & 1 << index) for index in range(5)}
            state.features_received = True
            state.massage = data[10] == 1
            if state.observer_type is None:
                state.observer = data[9] == 1
            state.light_on = data[11] == 1
            state.light_power_reports += 1
            state.massage_running = data[12] == 1
            state.massage_power_reports += 1
            self.forward_controller_state_updates(
                sided(BED_LOCK, target.side or None)({0x0A: False, 0x0C: True}.get(data[13]))
            )
        elif reply.is_kind(Family.SHORT, 0, 0x1C) and len(data) >= 9:
            if data[8] in (2, 3) and len(data) >= 12:
                state.light_memory = (data[10], data[11])
            elif data[8] == 4 and len(data) >= 13:
                state.massage_memory = (*data[9:12], data[12] + 1)
        elif reply.family == Family.BED and len(data) >= 9:
            argument, opcode = data[7:9]
            if reply.operation == 0:
                for index, (preset, _, first, restore) in enumerate(PRESETS):
                    if opcode == preset and argument in (first, restore):
                        state.memory[index] = argument == first
                # The app handles 02:23 as leg strength before the duplicate light case.
                if opcode == 0x23 and argument <= 10 and massage is None:
                    state.light_level = argument
                    state.light_on = bool(argument)
                    state.light_power_reports += 1
                    state.light_level_reports += 1
                if argument == 0 and opcode in (0x19, 0x1A, 0x1B, 0x4B):
                    state.light_timer = 0 if opcode == 0x4B else opcode - 0x18
                    state.light_timer_reports += 1
                    if opcode == 0x4B:
                        state.light_on, state.light_level = False, 0
                        state.light_power_reports += 1
                        state.light_level_reports += 1
                if argument == 1 and opcode == 0x1C:
                    # This reply zeros the light settings without a fast-open report.
                    state.light_level = state.light_timer = 0
                    state.light_level_reports += 1
                    state.light_timer_reports += 1
                if argument == 0 and massage is not None and massage.timer is not None:
                    state.massage_running = massage.timer != 0
                    state.massage_power_reports += 1
                if opcode == 0x0C and argument in (0x0A, 0x0C) and not target.side:
                    self.forward_controller_state_updates(BED_LOCK(argument == 0x0C))

        if not target.side:
            self._publish_bed_state(state)

    def _publish_bed_state(self, state: BedState) -> None:
        updates = [UNDER_BED_LIGHTS_ON(state.light_on), LIGHT_LEVEL(state.light_level)]
        if state.massage:
            updates.append(MASSAGE_ACTIVE(state.massage_running))
        if state.light_timer is not None:
            updates.append(LIGHT_TIMER_OPTION(LIGHT_TIMERS[state.light_timer]))
        if state.massage_timer is not None:
            updates.append(MASSAGE_TIMER_MINUTES(MASSAGE_TIMERS[state.massage_timer]))
        self.forward_controller_state_updates(*updates)

    @staticmethod
    def _clock(now: datetime, target: Target) -> bytes:
        if target.family == Family.TEMPERATURE:
            return wire.temperature(7, b"\0\0" + wire.clock_fields(now, date_first=True), length=20)
        fields = wire.clock_fields(now, date_first=False)
        if target.family == Family.HUB:
            return wire.record(target.scope, Family.HUB, 3, 4, b"\0\0" + fields + b"\0")
        return wire.bed_query(wire.BROADCAST, 1, fields, length=17)

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.family in (Family.BED, Family.HUB, Family.TEMPERATURE)

    async def sync_clock(self) -> None:
        now = dt_util.now()
        async with self.transaction() as link:
            await self.send(link, self._clock(now, Target(self.profile.family, self.scope)))

    async def _move(
        self,
        target: Target,
        frame: bytes,
        release: bytes,
        duration_ms: int,
        release_delay: float,
    ) -> None:
        async with self.transaction() as link:
            cancel = self._coordinator.cancel_command
            if cancel.is_set():
                note_frame_skipped()
                return
            admitted = False

            def started() -> None:
                nonlocal admitted
                admitted = True

            try:
                await self.send_target(link, target, frame, on_admit=started)
                with suppress(TimeoutError):
                    async with asyncio.timeout(duration_ms / 1000):
                        await cancel.wait()
            finally:

                async def finish() -> None:
                    if release_delay:
                        await asyncio.sleep(release_delay)
                    if (
                        self._link is link
                        and self.client is link.client
                        and link.client.is_connected
                    ):
                        await self.send(link, release, cancel=asyncio.Event())
                        if target.family == Family.BED:
                            await asyncio.sleep(taly.MOVEMENT_DEADTIME)

                if admitted:
                    await settled(finish())

    def _check_bed_frame(self) -> None:
        if self.profile.family != Family.BED:
            raise NotImplementedError

    async def bed_move(self, opcode: int, duration_ms: int = 300, side: str = "") -> None:
        target = self.target(Family.BED, side)
        await self._move(
            target,
            wire.bed_move(target.scope, opcode),
            wire.bed_move(target.scope, 0),
            duration_ms,
            0,
        )

    async def bed_command(self, opcode: int, argument: int = 0, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            await self.send_target(link, target, wire.bed_move(target.scope, opcode, argument))

    async def bed_preset(
        self,
        index: int,
        *,
        operation: Literal["recall", "save", "restore"] = "recall",
        side: str = "",
    ) -> None:
        target = self.target(Family.BED, side)
        opcode, recall, first, restore = PRESETS[index]
        async with self.transaction() as link:
            state = self._bed.setdefault(target.scope, BedState())
            built_in = index not in (2, 3)
            if index not in state.memory:
                try:
                    await self.request_target(
                        link,
                        target,
                        wire.bed_query(target.scope, 0x2A),
                        lambda value: value.is_kind(Family.SHORT, 0, 0x2A) and len(value.raw) >= 14,
                        preparation=True,
                    )
                except TimeoutError:
                    # For the app a silent bed has nothing saved: it can still go to
                    # a built-in position, and save.
                    if operation == "restore" or operation == "recall" and not built_in:
                        raise
            saved = state.memory.get(index, False)
            if operation == "recall":
                if saved or built_in:
                    await self.send_target(
                        link,
                        target,
                        wire.bed_move(target.scope, opcode, recall if saved else 0),
                    )
                return
            if saved:
                # A second long press in the app restores the default. When HA
                # is saving over it, confirm the restore before saving again.
                await self.request_target(
                    link,
                    target,
                    wire.bed_move(target.scope, opcode, restore),
                    lambda value: (
                        value.family == Family.BED
                        and value.operation == 0
                        and value.raw[7:9] == bytes((restore, opcode))
                    ),
                )
            if operation == "save":
                await self.send_target(link, target, wire.bed_move(target.scope, opcode, first))

    @property
    def supports_motor_control(self) -> bool:
        return self.profile.family == Family.BED

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.supports_motor_control:
            return ()
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up",
                    f"{spec.key}_down",
                    press_hold_ms=300,
                    press_is_native=True,
                    stop_scope="side",
                ),
            )
            for spec in super().motor_control_specs[:2]
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        options = tuple(target.key(key) for target in self.routes(Family.BED) for key in MOTION)
        if self.profile.key == taly.SEALY:
            options += tuple(
                f"{action}_chamber_{index + 1}"
                for index in range(12)
                for action in ("inflate", "deflate")
            )
        return options

    @property
    def held_control_options_require_live(self) -> bool:
        return self.profile.family == Family.HUB and not self._inventory_ready

    @property
    def execution(self) -> ExecutionCapabilities:
        return (
            ExecutionCapabilities(hold="latched")
            if self.supports_motor_control
            else super().execution
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        for target in self.routes(Family.BED):
            for key, opcode in MOTION.items():
                if control == target.key(key):
                    await self.bed_move(opcode, duration_ms, target.side)
                    return
        if self.profile.key == taly.SEALY and control in self.held_control_options:
            action, _, chamber_str = control.split("_")
            await self.air_jog(
                int(chamber_str) - 1, 0x10 if action == "inflate" else 1, duration_ms
            )
            return
        raise invalid("taly_target_unavailable")

    async def move_back_up(self) -> None:
        self._check_bed_frame()
        await self.bed_move(3)

    async def move_back_down(self) -> None:
        self._check_bed_frame()
        await self.bed_move(4)

    async def move_legs_up(self) -> None:
        self._check_bed_frame()
        await self.bed_move(6)

    async def move_legs_down(self) -> None:
        self._check_bed_frame()
        await self.bed_move(7)

    async def move_back_stop(self) -> None:
        self._check_bed_frame()
        await self.bed_command(0)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_head_stop = move_back_stop
    move_legs_stop = move_back_stop
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_feet_stop = move_back_stop

    @property
    def supports_stop_all(self) -> bool:
        return bool(self.routes(Family.BED))

    async def stop_all(self) -> None:
        async with self.transaction() as link:
            await attempt_all(
                partial(
                    self.send,
                    link,
                    wire.bed_move(target.scope, 0),
                    cancel=asyncio.Event(),
                    validate=partial(self.check_target, target),
                )
                for target in self.routes(Family.BED)
            )

    @property
    def supports_preset_flat(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.supports_motor_control

    @property
    def memory_slot_count(self) -> int:
        return 2 if self.supports_motor_control else 0

    @property
    def supports_memory_presets(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_motor_control

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.supports_memory_programming

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2)) if self.supports_memory_programming else frozenset()

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        self._check_bed_frame()
        await self.bed_command(0x08)

    async def preset_zero_g(self) -> None:
        self._check_bed_frame()
        await self.bed_preset(1)

    async def preset_anti_snore(self) -> None:
        self._check_bed_frame()
        await self.bed_preset(4)

    supports_preset_tv = supports_motor_control

    async def preset_tv(self) -> None:
        self._check_bed_frame()
        await self.bed_preset(0)

    async def preset_memory(self, memory_num: int) -> None:
        self._check_bed_frame()
        if memory_num not in (1, 2):
            raise invalid("taly_invalid_setting")
        await self.bed_preset(memory_num + 1)

    async def program_memory(self, memory_num: int) -> None:
        self._check_bed_frame()
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_bed_frame()
        if memory_num not in (1, 2):
            raise invalid("taly_invalid_setting")
        await self.bed_preset(memory_num + 1, operation="save")

    async def air_jog(self, chamber: int, operation: int, duration_ms: int) -> None:
        if self.profile.key != taly.SEALY:
            raise invalid("taly_target_unavailable")
        target = self.target(Family.AIRBAG)
        await self._move(
            target,
            wire.airbag_jog(target.scope, chamber, operation),
            wire.airbag_jog(target.scope, chamber, 0),
            duration_ms,
            taly.AIRBAG_RELEASE_DELAY,
        )

    async def air_program(self, opcode: int, side: str = "") -> None:
        target = self.target(Family.AIRBAG, side)
        async with self.transaction() as link:
            data = b"" if opcode == 2 and self.profile.key == taly.SEALY else b"\0"
            await self.send_target(link, target, wire.airbag(target.scope, 1, opcode, data))

    @property
    def supports_lights(self) -> bool:
        return self.supports_motor_control

    supports_discrete_light_control = supports_lights
    supports_light_state_feedback = supports_lights
    supports_light_level_control = supports_lights
    supports_light_timer = supports_lights

    @property
    def light_timer_options(self) -> list[str]:
        return list(LIGHT_TIMERS)

    async def lights_on(self) -> None:
        self._check_bed_frame()
        await self.bed_light(True)

    async def lights_off(self) -> None:
        self._check_bed_frame()
        await self.bed_light(False)

    async def bed_light(self, on: bool, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            state = self._bed.setdefault(target.scope, BedState())
            reports = state.light_power_reports
            cancel = self._coordinator.cancel_command
            applied = False
            updates = () if side else (UNDER_BED_LIGHTS_ON(on),)

            def record_admission() -> None:
                nonlocal reports
                reports = state.light_power_reports

            with self.sent_state(*updates, is_current=lambda: applied):
                await self.send_target(
                    link,
                    target,
                    wire.bed_move(target.scope, 0x4A if on else 0x4B),
                    on_admit=record_admission,
                )
                self.live(link)
                self.check_target(target)
                if not cancel.is_set() and state.light_power_reports == reports:
                    state.light_on = on
                    applied = True

    async def set_light_level(self, level: int) -> None:
        self._check_bed_frame()
        await self.bed_light_level(level)

    async def bed_light_level(self, level: int, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            state = self._bed.setdefault(target.scope, BedState())
            reports = state.light_level_reports
            cancel = self._coordinator.cancel_command
            applied = False
            updates = () if side else (LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(bool(level)))
            with self.sent_state(*updates, is_current=lambda: applied):
                await self.send_target(
                    link, target, wire.bed_move(target.scope, 0x23, wire.bcd(level))
                )
                self.live(link)
                self.check_target(target)
                if not cancel.is_set() and state.light_level_reports == reports:
                    state.light_level, state.light_on = level, bool(level)
                    applied = True

    async def set_light_timer(self, timer_option: str) -> None:
        self._check_bed_frame()
        await self.bed_timer(LIGHT_TIMERS.index(timer_option))

    async def bed_timer(self, choice: int, *, massage: bool = False, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            if massage:
                await self._write_massage_timer(link, target, choice)
                return
            state = self._bed.setdefault(target.scope, BedState())
            off = choice == 0
            opcode = 0x4B if off else 0x18 + choice
            cancel = self._coordinator.cancel_command
            power_reports, timer_reports = state.light_power_reports, state.light_timer_reports
            power_applied = timer_applied = False
            power_updates = (UNDER_BED_LIGHTS_ON(False),) if off and not side else ()
            timer_updates = () if side else (LIGHT_TIMER_OPTION(LIGHT_TIMERS[choice]),)

            def record_admission() -> None:
                nonlocal power_reports, timer_reports
                power_reports, timer_reports = state.light_power_reports, state.light_timer_reports

            with (
                self.sent_state(*power_updates, is_current=lambda: power_applied),
                self.sent_state(*timer_updates, is_current=lambda: timer_applied),
            ):
                await self.send_target(
                    link, target, wire.bed_move(target.scope, opcode), on_admit=record_admission
                )
                self.live(link)
                self.check_target(target)
                if not cancel.is_set():
                    if off and state.light_power_reports == power_reports:
                        state.light_on = False
                        power_applied = True
                    if state.light_timer_reports == timer_reports:
                        state.light_timer = choice
                        timer_applied = True

    async def _write_massage_timer(self, link: Link, target: Target, choice: int) -> None:
        state = await self._require_live_massage(link, target)
        running = choice != 0
        opcode = 0x15 + choice if running else 0x1C
        cancel = self._coordinator.cancel_command
        power_reports, timer_reports = state.massage_power_reports, state.massage_timer_reports
        power_applied = timer_applied = False
        power_updates = () if target.side else (MASSAGE_ACTIVE(running),)
        timer_updates = () if target.side else (MASSAGE_TIMER_MINUTES(MASSAGE_TIMERS[choice]),)

        def record_admission() -> None:
            nonlocal power_reports, timer_reports
            power_reports, timer_reports = state.massage_power_reports, state.massage_timer_reports

        with (
            self.sent_state(*power_updates, is_current=lambda: power_applied),
            self.sent_state(*timer_updates, is_current=lambda: timer_applied),
        ):
            await self.send_target(
                link, target, wire.bed_move(target.scope, opcode, int(running)),
                on_admit=record_admission,
            )
            self.live(link)
            self.check_target(target)
            if not cancel.is_set():
                if state.massage_power_reports == power_reports:
                    state.massage_running = running
                    power_applied = True
                if state.massage_timer_reports == timer_reports:
                    state.massage_timer = choice
                    timer_applied = True

    @property
    def supports_massage(self) -> bool:
        state = self._bed.get(self.scope)
        return self.supports_motor_control and state is not None and state.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    reports_massage_state = auto_enable_massage
    supports_massage_toggle_control = auto_enable_massage
    supports_massage_off_control = auto_enable_massage
    supports_head_massage_intensity_step_control = auto_enable_massage
    supports_foot_massage_intensity_step_control = auto_enable_massage
    supports_massage_timer = auto_enable_massage
    supports_massage_wave_frequency_control = auto_enable_massage

    async def async_require_live_massage(self, side: str) -> None:
        """Resolve massage support on the current receiver before a command."""
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            await self._require_live_massage(link, target)

    async def _require_live_massage(self, link: Link, target: Target) -> BedState:
        state = await self._read_bed_features(link, target)
        if state is None or not state.massage:
            raise invalid("taly_target_unavailable")
        return state

    async def _read_bed_features(self, link: Link, target: Target) -> BedState | None:
        self.check_target(target)
        state = self._bed.get(target.scope)
        if state is None or not state.features_received:
            await self.request_target(
                link,
                target,
                wire.bed_query(target.scope, 0x2A),
                lambda reply: reply.is_kind(Family.SHORT, 0, 0x2A) and len(reply.raw) >= 14,
                preparation=True,
            )
            state = self._bed.get(target.scope)
        return state

    @property
    def massage_timer_options(self) -> list[int]:
        return list(MASSAGE_TIMERS[1:])

    async def set_massage_timer(self, minutes: int) -> None:
        self._check_bed_frame()
        await self.bed_timer(MASSAGE_TIMERS.index(minutes), massage=True)

    async def bed_massage(self, on: bool | None, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            state = await self._require_live_massage(link, target)
            on = not state.massage_running if on is None else on
            cancel = self._coordinator.cancel_command
            reports = state.massage_power_reports
            applied = False
            updates = () if side else (MASSAGE_ACTIVE(on),)

            def record_admission() -> None:
                nonlocal reports
                reports = state.massage_power_reports

            with self.sent_state(*updates, is_current=lambda: applied):
                await self.send_target(
                    link, target, wire.bed_move(target.scope, 0x1C, int(on)),
                    on_admit=record_admission,
                )
                self.live(link)
                self.check_target(target)
                if not cancel.is_set() and state.massage_power_reports == reports:
                    state.massage_running = on
                    applied = True

    async def massage_toggle(self) -> None:
        self._check_bed_frame()
        await self.bed_massage(None)

    async def massage_off(self) -> None:
        self._check_bed_frame()
        await self.bed_massage(False)

    async def bed_massage_step(self, opcode: int, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            await self._require_live_massage(link, target)
            await self.send_target(link, target, wire.bed_move(target.scope, opcode, 1))

    async def massage_head_up(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x10)

    async def massage_head_down(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x11)

    async def massage_foot_up(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x12)

    async def massage_foot_down(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x13)

    async def massage_wave_frequency_up(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x14)

    async def massage_wave_frequency_down(self) -> None:
        self._check_bed_frame()
        await self.bed_massage_step(0x15)

    async def save_comfort_memory(self, *, light: bool, side: str = "") -> None:
        target = self.target(Family.BED, side)
        async with self.transaction() as link:
            if light:
                values = await self._light_settings_to_save(link, target)
                await self._save_light_memory(link, target, values)
                return
            state = await self._require_live_massage(link, target)
            await self.request_target(
                link,
                target,
                wire.bed_query(target.scope, 0x1C, b"\x01"),
                lambda reply: (
                    reply.is_kind(Family.SHORT, 0, 0x1C)
                    and len(reply.raw) >= 9
                    and reply.raw[8] == 1
                ),
            )
            # Subcode 01 acknowledges the save without reporting its values.
            state.massage_memory = None

    async def _light_settings_to_save(self, link: Link, target: Target) -> tuple[int, int]:
        state = self._bed.setdefault(target.scope, BedState())
        if state.light_level is not None and state.light_timer is not None:
            return state.light_level, state.light_timer
        # Settings in the app start with the stored strength and duration.
        # Resolve any unknown field on the live side before a mutating write.
        reply = await self.request_target(
            link,
            target,
            wire.bed_query(target.scope, 0x1C, b"\x02"),
            lambda reply: (
                reply.is_kind(Family.SHORT, 0, 0x1C)
                and len(reply.raw) >= 12
                and reply.raw[8] == 2
                and reply.raw[10] <= 10
                and reply.raw[11] < len(LIGHT_TIMERS)
            ),
        )
        return (
            state.light_level if state.light_level is not None else reply.raw[10],
            state.light_timer if state.light_timer is not None else reply.raw[11],
        )

    async def _save_light_memory(
        self,
        link: Link,
        target: Target,
        values: tuple[int, int],
    ) -> None:
        data = bytes((3, 0, *values))
        await self.request_target(
            link,
            target,
            wire.bed_query(target.scope, 0x1C, data),
            lambda reply: (
                reply.is_kind(Family.SHORT, 0, 0x1C)
                and len(reply.raw) >= 12
                and reply.raw[8] == 3
                and reply.raw[10:12] == data[2:]
            ),
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        target = self._broadcast_bed()
        if target is None:
            return None
        state = self._bed.get(target.scope)
        return AlarmCapability(
            wake_actions=WAKE_ACTIONS,
            weekdays=True,
            massage=state is not None and state.massage,
            massage_requires_live_check=True,
            sounds=("none", "alarm"),
            live_check=self.alarm_capability_requires_live,
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return self.profile.family == Family.HUB

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        target = self._broadcast_bed()
        if target is None or not target.side:
            return None
        return int(target.side == "right"), int.from_bytes(target.scope, "big")

    async def prepare_alarm_capability(self, alarm: AlarmRequest) -> None:
        async with self.transaction() as link:
            if (target := self._broadcast_bed()) is None:
                raise invalid("taly_target_unavailable")
            await self._read_bed_features(link, target)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self.bed_alarm(alarm)

    async def bed_alarm(self, alarm: AlarmRequest) -> None:
        target = self._broadcast_bed()
        if target is None:
            raise invalid("taly_target_unavailable")

        def validate() -> None:
            if self._broadcast_bed() != target or (
                alarm.record_identity is not None
                and self.alarm_record_identity(alarm) != alarm.record_identity
            ):
                raise invalid("bed_changed")

        days = wire.weekday_mask(alarm.weekdays)
        data = bytes(
            (
                1 if alarm.enabled else 0xA1,
                wire.bcd(alarm.hour),
                wire.bcd(alarm.minute),
                0,
                days,
                int(not days),
                WAKE_ACTIONS.index(alarm.wake_action),
                int(alarm.massage),
                int(alarm.sound == "alarm"),
            )
        )
        async with self.transaction() as link:
            await self.request(
                link,
                wire.bed_query(wire.BROADCAST, 2, data, length=19),
                (self.scope, target.scope, wire.BROADCAST),
                lambda reply: reply.is_kind(Family.SHORT, 0, 4) and wire.bed_alarm(reply) is not None,
                validate=validate,
            )

    @property
    def entry_id(self) -> str:
        return self._coordinator.entry.entry_id

    def temperature_running(self, link: Link, target: Target) -> bool:
        self.live(link)
        self.check_target(target)
        return self._temp_reports.get(target.scope, {}).get("state") in (1, 2, 3)

    def feedback(self, target: Target) -> JsonObjectType:
        self.check_target(target)
        if target.family == Family.BED:
            state = self._bed.get(target.scope)
            if state is None:
                return {}
            result: JsonObjectType = {
                "presets_saved": {
                    name: state.memory[index]
                    for index, name in enumerate(
                        ("television", "zero_gravity", "memory_1", "memory_2", "anti_snore")
                    )
                    if index in state.memory
                },
                "observer": state.observer,
                "observer_type": {1: "gw", 2: "gw", 3: "th", 4: "th"}.get(state.observer_type or 0),
                "light_on": state.light_on,
                "light_level": state.light_level,
                "light_timer": state.light_timer,
                "light_memory": list(state.light_memory)
                if state.light_memory is not None
                else None,
                "massage_running": state.massage_running,
                "massage_settings": {
                    "back": state.massage_back,
                    "legs": state.massage_legs,
                    "frequency": state.massage_frequency,
                    "timer": state.massage_timer,
                },
                "massage_memory": list(state.massage_memory)
                if state.massage_memory is not None
                else None,
            }
            if target == self._broadcast_bed() and self._alarm is not None:
                alarm = self._alarm
                result["alarm"] = {
                    "kind": alarm.kind,
                    "enabled": alarm.enabled,
                    "time": alarm.time,
                    "weekdays": list(alarm.weekdays),
                    "wake_action": WAKE_ACTIONS[alarm.action]
                    if alarm.action < len(WAKE_ACTIONS)
                    else None,
                    "massage": alarm.massage,
                    "ring": alarm.ring,
                }
            return result
        if target.family == Family.AIRBAG:
            return {
                "pump_count": self._pump_counts.get(target.scope),
                "pressures": list(self._pressure),
                "sequence": [
                    {
                        "chamber": chamber + 1,
                        "inflate": inflate / 10,
                        "deflate": deflate / 10,
                    }
                    for chamber, inflate, deflate in self._sequence
                ],
                **self._air_reports.get(target.scope, {}),
            }
        return self._temp_reports.get(target.scope, {}).copy()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "profile": self.profile.key,
            "slots": tuple(
                (slot.kind, slot.position, slot.status) for slot in self._slots_by_index.values()
            ),
            "hub_features": self._hub_features,
            "remote_pairing": self._remote_pairing,
            **{
                family.name.lower(): {
                    target.side or "direct": self.feedback(target) for target in self.routes(family)
                }
                for family in (Family.BED, Family.AIRBAG, Family.TEMPERATURE)
            },
        }

    @property
    def has_dynamic_buttons(self) -> bool:
        return self.profile.family in (Family.BED, Family.HUB)

    has_dynamic_controller_entities = has_dynamic_buttons

    @property
    def controller_entity_discovery_complete(self) -> bool:
        if self.profile.family == Family.HUB and not self._inventory_ready:
            return False
        return all(
            (state := self._bed.get(target.scope)) is not None and state.features_received
            for target in self.routes(Family.BED)
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []

        def button(
            target: Target,
            key: str,
            name: str,
            action: ButtonAction,
            *,
            held: bool = False,
            save: bool = False,
        ) -> None:
            button_key = target.key(key)
            label = display_label(f"{target.side} {name}")
            buttons.append(
                ControllerButtonSpec(
                    button_key,
                    label,
                    partial(_press, action),
                    translation_key=EXTRA_KEY,
                    translation_placeholders={"action": label},
                    hold=ControllerHoldSpec(button_key) if held else None,
                    combine_sides=False,
                    requires_confirmation=save,
                    enforce_confirmation=save,
                )
            )

        for target in self.routes(Family.BED):
            side = target.side
            if side:
                for key, opcode in MOTION.items():
                    button(
                        target,
                        key,
                        key.replace("_", " ").capitalize(),
                        partial(TalyController.bed_move, opcode=opcode, side=side),
                        held=True,
                    )
                button(
                    target, "stop", "Stop", partial(TalyController.bed_command, opcode=0, side=side)
                )
                button(
                    target, "flat", "Flat", partial(TalyController.bed_command, opcode=8, side=side)
                )
            button(
                target,
                "cradle",
                "Cradle",
                partial(TalyController.bed_command, opcode=0x6A, side=side),
            )
            button(
                target,
                "save_light_memory",
                "Save light settings",
                partial(TalyController.save_comfort_memory, light=True, side=side),
                save=True,
            )
            if (state := self._bed.get(target.scope)) is not None and state.massage:
                button(
                    target,
                    "save_massage_memory",
                    "Save massage settings",
                    partial(TalyController.save_comfort_memory, light=False, side=side),
                    save=True,
                )
            for index, (key, label) in enumerate(
                (
                    ("television", "TV"),
                    ("zero_gravity", "Zero gravity"),
                    ("memory_1", "Memory 1"),
                    ("memory_2", "Memory 2"),
                    ("anti_snore", "Anti-snore"),
                )
            ):
                preset_label = display_label(label, mid_sentence=True)
                if side:
                    button(
                        target,
                        key,
                        label,
                        partial(TalyController.bed_preset, index=index, side=side),
                    )
                if side or index not in (2, 3):
                    button(
                        target,
                        f"save_{key}",
                        f"Save {preset_label}",
                        partial(
                            TalyController.bed_preset, index=index, operation="save", side=side
                        ),
                        save=True,
                    )
                button(
                    target,
                    f"restore_{key}",
                    f"Restore {preset_label}",
                    partial(TalyController.bed_preset, index=index, operation="restore", side=side),
                    save=True,
                )
        for target in self.routes(Family.AIRBAG):
            profile = self.profile.airbag
            assert profile is not None
            programs = (
                (*profile.programs, ("Sleep mode", 9), ("Stop air massage", 6))
                if not profile.trial
                else (
                    ("Run autofit", 9),
                    ("Run air sequence", 2),
                )
            )
            for label, opcode in programs:
                button(
                    target,
                    label.lower().replace(" ", "_"),
                    label,
                    partial(TalyController.air_program, opcode=opcode, side=target.side),
                )
            if profile.trial:
                for index in range(profile.chambers):
                    for action, opcode in (("inflate", 0x10), ("deflate", 1)):
                        button(
                            target,
                            f"{action}_chamber_{index + 1}",
                            f"{action.title()} chamber {index + 1}",
                            partial(
                                TalyController.air_jog,
                                chamber=index,
                                operation=opcode,
                                duration_ms=300,
                            ),
                            held=True,
                        )
        if self.supports_memory_programming:
            buttons.extend(
                ControllerButtonSpec(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    partial(_press, partial(TalyController.program_memory, memory_num=slot)),
                    translation_key=f"program_memory_{slot}",
                    confirmed_press_fn=partial(
                        _press, partial(TalyController.program_memory_confirmed, memory_num=slot)
                    ),
                    card=memory_card(slot, save=True),
                    combine_sides=False,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
                for slot in sorted(self.memory_slots_programmed_by_presets)
            )
        for target in self.routes(Family.TEMPERATURE):
            button(
                target,
                "temperature_super_cool",
                "Super cool",
                TemperatureAction("super_cool", side=target.side).execute,
            )
        return tuple(buttons)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(
            ControllerSwitchSpec(
                target.key("temperature_power"),
                f"taly_{target.key('temperature_power')}",
                partial(_set_temperature_power, side=target.side),
                state_key=TEMPERATURE_POWER_KEYS[target.side],
                icon="mdi:thermometer",
                card=CARD_CLIMATE,
            )
            for target in self.routes(Family.TEMPERATURE)
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        pressure = (
            tuple(
                ControllerStateSensorSpec(
                    str(key),
                    str(key),
                    key,
                    "mdi:gauge",
                    "kPa",
                )
                for key in AIR_PRESSURES
            )
            if self.profile.key == taly.SEALY
            else ()
        )
        return pressure + tuple(
            ControllerStateSensorSpec(
                target.key("water_temperature"),
                f"taly_{target.key('water_temperature')}",
                TEMPERATURE_KEYS[target.side],
                "mdi:thermometer",
                "°C",
                entity_registry_enabled_default=True,
                entity_category=None,
            )
            for target in self.routes(Family.TEMPERATURE)
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self.supports_motor_control:
            return ()
        return (
            ControllerStateBinarySensorSpec(str(BED_LOCK), str(BED_LOCK), BED_LOCK, "mdi:lock"),
            ControllerStateBinarySensorSpec(
                str(ALARM_ENABLED), str(ALARM_ENABLED), ALARM_ENABLED, "mdi:alarm"
            ),
        )


type ButtonAction = Callable[[TalyController], Coroutine[object, object, None]]


async def _press(action: ButtonAction, controller: BedController) -> None:
    await action(require_controller(controller, TalyController))


async def _set_temperature_power(controller: BedController, on: bool, *, side: str) -> None:
    taly_controller = require_controller(controller, TalyController)
    operation = "run" if taly_controller.profile.key == taly.MONO_V1 else "start"
    await TemperatureAction(operation if on else "stop", side=side).execute(taly_controller)
