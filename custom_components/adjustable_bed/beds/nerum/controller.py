"""Nerum profile execution with physical-session ownership of every deferred effect."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError, AlarmRequest
from ...card import CARD_HIDDEN, CARD_LIGHTING
from ...command_scheduler import (
    admit_frame,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    recheck_next_frame,
)
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE, CONF_PROTOCOL_VARIANT
from ...profiles import nerum as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, ProfileExecution
from ..builder import BuildContext
from ..cancellation import attempt_all, settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..lifecycle import ControllerSession
from ..running_position import RunningPosition
from . import state

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


# How long to wait for the bed's alarm replies before giving up on a change.
ALARM_REPLY_TIMEOUT_S: Final = 3.0


class NerumController(ProfileExecution[app.NerumProfile], RunningPosition):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, protocol: app.Protocol = "p2"
    ) -> None:
        super().__init__(coordinator)
        self.profile = app.PROFILES[protocol]
        self.layout = str(coordinator.entry.data.get(CONF_PRODUCT_TYPE, "nerum"))
        if self.layout not in app.LAYOUTS:
            raise ValueError("Choose a Nerum motor layout")
        controls = self._held()
        self.position_frames = frozenset(
            app.build(protocol, *control) for name, control in controls.items() if name in app.PRESETS
        )
        self.motor_frames = frozenset(
            app.build(protocol, *control) for control in controls.values() if control[1] in (1, 2)
        )
        self._link: Link | None = None
        self._notifying = False
        self._replies = state.Replies()
        # The three alarms as the bed reported them on this connection.
        self._reported: list[app.Alarm | None] = [None, None, None]
        self._alarm_reply = asyncio.Event()

    @property
    def control_characteristic_uuid(self) -> str:
        return self.profile.write

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _live(self, link: Link | None = None) -> Link:
        current = self._link
        if (
            current is None
            or link is not None
            and current is not link
            or self.client is not current.client
            or not current.client.is_connected
        ):
            raise ConnectionError("Nerum physical BLE session changed or disconnected")
        return current

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Nerum is disconnected")
        write = notify = None
        for service in client.services:
            for char in service.characteristics:
                role = service.uuid.lower(), char.uuid.lower()
                if role == (self.profile.service, self.profile.write):
                    write = char
                if role == (self.profile.notify_service, self.profile.notify):
                    notify = char
        if (
            write is None
            or notify is None
            or not {"write", "write-without-response"}.intersection(write.properties)
            or not {"notify", "indicate"}.intersection(notify.properties)
        ):
            raise ValueError(
                "Nerum requires the selected protocol's exact write and notify GATT roles"
            )
        # Android leaves the discovered/framework write type alone. Prefer the
        # characteristic's acknowledged default when both properties exist.
        self._link = Link(client, write, notify, "write" in write.properties)

    async def _write(
        self, link: Link, command: bytes, cancel: asyncio.Event, deadline: float | None = None
    ) -> None:
        async with self._ble_lock:
            self._live(link)
            if not command:
                return  # The app sends nothing here (P1 has no clock frame).
            if (
                cancel.is_set()
                or deadline is not None
                and asyncio.get_running_loop().time() >= deadline - 1e-9
            ):
                note_frame_skipped()
                return
            admit_frame(cancel)
            self._record_command_trace(
                link.write.uuid, command, response=link.response, characteristic=link.write
            )
            async def deliver() -> None:
                self._frame_submitted(command)
                await link.client.write_gatt_char(link.write, command, response=link.response)
                self._frame_written(command)
                note_frame_written(cancel)

            await settled(deliver(), eager_start=True)
            self._live(link)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 300,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        for index in range(repeat_count):
            if index and await self._pause(repeat_delay_ms / 1000, cancel):
                note_frame_skipped()
                return
            await self._write(link, command, cancel)

    @staticmethod
    async def _pause(seconds: float, cancel: asyncio.Event) -> bool:
        try:
            async with asyncio.timeout(seconds):
                await cancel.wait()
            return True
        except TimeoutError:
            return False

    async def _release(self, link: Link, *, motor: bool = False) -> None:
        async def release() -> None:
            loop = asyncio.get_running_loop()
            started = loop.time()
            current = True

            async def stop(offset: int) -> None:
                nonlocal current
                if current:
                    await asyncio.sleep(max(0, started + offset / 1000 - loop.time()))
                    current = (
                        self._link is link
                        and self.client is link.client
                        and link.client.is_connected
                    )
                if current:
                    await self._write(link, app.build(self.profile.key, 6), asyncio.Event())

            # One motorStop on Nerum; the generic 2/3/4 pages dispatch it twice.
            twice = 2 if motor and self.layout != "nerum" else 1
            await attempt_all(
                partial(stop, offset) for offset in self.profile.release_ms for _ in range(twice)
            )
            if current and (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True

        await settled(release())

    def _held(self) -> dict[str, tuple[int, int]]:
        return {
            **{
                f"{axis}_{direction}": (app.AXES[axis], 1 if direction == "up" else 2)
                for axis in app.LAYOUTS[self.layout]
                for direction in ("up", "down")
            },
            **{
                name: (function, 0)
                for name, function in app.PRESETS.items()
                if (name != "memory_2" or self.profile.key != "p1")
                and (name != "tv" or self.layout != "nerum")
            },
            "light": (14, 0),
        }

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._held())

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._held() or not 1 <= duration_ms <= 60000:
            raise ValueError("Choose a control this bed offers and a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        command = app.build(self.profile.key, *self._held()[control])
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        duration_ms = self.leased_hold_ms(duration_ms)
        deadline = loop.time() + duration_ms / 1000
        try:
            with self._save_hold(app.MEMORY_SAVE_MS if control in ("memory_1", "memory_2") else None):
                while not cancel.is_set() and loop.time() < deadline - 1e-9:
                    started = loop.time()
                    await self._write(link, command, cancel, deadline)
                    interval = self.profile.refresh_ms / 1000
                    next_tick = started + (int((loop.time() - started) / interval) + 1) * interval
                    if loop.time() >= deadline - 1e-9 or await self._pause(
                        min(next_tick, deadline) - loop.time(), cancel
                    ):
                        break
        finally:
            await self._release(link, motor=self._held()[control][0] <= 5)

    async def _press(self, control: str) -> None:
        if control not in self._held():
            raise NotImplementedError("This Nerum layout has no such control")
        await self.hold_control(
            control, max(1, self._coordinator.motor_pulse_count) * self.profile.refresh_ms
        )

    async def move_back_up(self) -> None:
        await self._press("back_up")

    async def move_back_down(self) -> None:
        await self._press("back_down")

    async def move_head_up(self) -> None:
        await self._press("head_up")

    async def move_head_down(self) -> None:
        await self._press("head_down")

    async def move_legs_up(self) -> None:
        await self._press("legs_up")

    async def move_legs_down(self) -> None:
        await self._press("legs_down")

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def move_lumbar_up(self) -> None:
        await self._press("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._press("lumbar_down")

    async def stop_all(self) -> None:
        if self._position_may_run:
            link = self._live()
            tap = app.build(self.profile.key, app.AXES["back"], 1)
            await self._press_then_stop(
                lambda: self._write(link, tap, asyncio.Event()),
                lambda: self._release(self._live(), motor=True),
                repeat=True, interval_s=self.profile.refresh_ms / 1000,
            )
            return
        context = current_command_context()
        if context is not None:
            if context.cleanup_stop_sent:
                return
            for preempted in context.preempted_contexts:
                if preempted.cleanup_stop_sent:
                    preempted.cleanup_stop_sent = False
                    return
        await self._release(self._live())

    move_back_stop = stop_all
    move_head_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all
    move_lumbar_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                "neck" if axis == "head" else axis,
                lambda c, axis=axis: require(c)._press(f"{axis}_up"),
                lambda c, axis=axis: require(c)._press(f"{axis}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", stop_scope="side", press_is_native=True
                ),
            )
            for axis in app.LAYOUTS[self.layout]
        )

    async def preset_flat(self) -> None:
        await self._press("flat")

    async def preset_zero_g(self) -> None:
        await self._press("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._press("anti_snore")

    async def preset_lounge(self) -> None:
        await self._press("lounge")

    # The app's own page calls the same position Reading.
    preset_reading = preset_lounge

    async def preset_tv(self) -> None:
        await self._press("tv")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._press(f"memory_{memory_num}")

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self.validate_memory_recall(slot)
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError(
            "Nerum has repeated recall and local feedback, no proven SAVE command"
        )

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1 if self.profile.key == "p1" else 2

    @property
    def supports_memory_programming(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return self.layout != "nerum"

    @property
    def supports_preset_reading(self) -> bool:
        return self.layout == "nerum"

    @property
    def supports_preset_tv(self) -> bool:
        return self.layout != "nerum"

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = "lounge" if key == "preset_reading" else key.removeprefix("preset_")
        return ControllerHoldSpec(control) if control in self._held() else None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = []
        if self.profile.key != "p1":
            specs.append(
                ControllerButtonSpec(
                    "nerum_light",
                    "Toggle light",
                    lambda c: require(c)._press("light"),
                    hold=ControllerHoldSpec("light"),
                    translation_key="nerum_light",
                    # A held button: the card's lighting buttons keep its hold.
                    card=CARD_LIGHTING,
                )
            )
        if self.profile.key != "p1":
            specs.append(
                ControllerButtonSpec(
                    "nerum_alarm_refresh",
                    "Refresh alarms",
                    lambda c: require(c).refresh_alarms(),
                    translation_key="nerum_alarm_refresh",
                    # Alarms are only reported in reply to a query.
                    diagnostic=True,
                )
            )
        return tuple(specs)

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.key != "p1"

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise ValueError("This bed has no clock")
        await self.write_command(app.clock(self.profile.key, dt_util.now()))

    def validate_alarm_bank(self, bank: tuple[app.Alarm, app.Alarm, app.Alarm]) -> None:
        if self.profile.key == "p1" or len(bank) != 3:
            raise ValueError("Enter all three alarms")
        # A reported wake type round-trips: P2 stores its byte, P3 its wake code.
        kinds = range(256) if self.profile.key == "p2" else {0, *app.WAKE_CODES}
        if any(
            not 0 <= a.hour <= 23
            or not 0 <= a.minute <= 59
            or not 0 <= a.repeat <= 255
            or a.kind not in kinds
            for a in bank
        ):
            raise ValueError("Check the alarm times, weekdays and wake actions, then try again")

    async def set_alarms(self, bank: tuple[app.Alarm, app.Alarm, app.Alarm]) -> None:
        self.validate_alarm_bank(bank)
        link = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        await self._write(link, app.clock(self.profile.key, dt_util.now()), cancel)
        recheck_next_frame()
        frames = app.alarms(self.profile.key, bank)
        for index, frame in enumerate(frames, 1):
            offset = 0.3 if self.profile.key == "p2" else index * 0.1
            if await self._pause(max(0, started + offset - loop.time()), cancel):
                return
            await self._write(link, frame, cancel)
        if self.profile.key == "p3":
            if await self._pause(max(0, started + 0.4 - loop.time()), cancel):
                return
            await self._query_alarms(link)

    async def _query_alarms(self, link: Link) -> None:
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        for slot in range(1, 2 if self.profile.key == "p2" else 4):
            if slot > 1 and await self._pause(
                max(0, started + (slot - 1) * 0.2 - loop.time()), cancel
            ):
                return
            await self._write(link, app.query(self.profile.key, slot), cancel)

    async def refresh_alarms(self) -> None:
        if self.profile.key == "p1":
            raise ValueError("Nerum P1 has no alarm query")
        await self._query_alarms(self._live())

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.profile.key == "p1":
            return None
        # The app writes all three alarms as one bank, so the other two come
        # from the bed's own report on this connection.
        return AlarmCapability(
            wake_actions=tuple(app.WAKE),
            weekdays=True,
            slots=3,
            live_check=True,
            resource=None,
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        # Read a fresh, complete bank for every change.
        self._reported = [None, None, None]
        await self._read_bank()
        self.validate_alarm_bank(self._planned_bank(alarm))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        # A reconnect or an earlier write since the check cleared the bank:
        # read it again, so the other two alarms are the bed's current ones.
        if None in self._reported:
            await self._read_bank()
        bank = self._planned_bank(alarm)
        # The next change reads the bed again instead of trusting this write.
        self._reported = [None, None, None]
        await self.set_alarms(bank)

    async def _read_bank(self) -> None:
        link = self._live()
        self._alarm_reply.clear()
        await self._query_alarms(link)
        try:
            async with asyncio.timeout(ALARM_REPLY_TIMEOUT_S):
                while None in self._reported:
                    await self._alarm_reply.wait()
                    self._alarm_reply.clear()
        except TimeoutError:
            pass

    def _planned_bank(self, alarm: AlarmRequest) -> tuple[app.Alarm, app.Alarm, app.Alarm]:
        """Return the bed's reported bank with the requested slot replaced."""
        if None in self._reported:
            raise AlarmError("alarm_refresh_needed", "The bed did not report its alarms; try again")
        bank = [a for a in self._reported if a is not None]
        if alarm.enabled:
            # Bits 0-6 are Sunday-Saturday, bit 7 repeats; a one-shot alarm
            # carries only its next day's bit.
            days = alarm.weekdays or (alarm.occurrence().weekday(),)
            repeat = sum(1 << ((day + 1) % 7) for day in set(days))
            bank[alarm.slot - 1] = app.Alarm(
                alarm.hour,
                alarm.minute,
                repeat | (0x80 if alarm.weekdays else 0),
                app.WAKE[alarm.wake_action],
                True,
            )
        else:
            bank[alarm.slot - 1] = replace(bank[alarm.slot - 1], on=False)
        return bank[0], bank[1], bank[2]

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        link = self._live()
        if not self._notifying:
            await link.client.start_notify(
                link.notify, lambda sender, data: self._receive(link, sender, bytes(data))
            )
            self._live(link)
            self._notifying = True

    def _receive(self, link: Link, sender: BleakGATTCharacteristic, data: bytes) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
            or sender.handle != link.notify.handle
        ):
            return
        self.forward_raw_notification(sender.uuid, data)
        reply = self._replies.feed(self.profile.key, data)
        if isinstance(reply, state.Status):
            if reply.head is not None:
                self.forward_controller_state_updates(state.HEAD(reply.head))
            if reply.foot is not None:
                self.forward_controller_state_updates(state.FOOT(reply.foot))
            if reply.minutes is not None:
                self.forward_controller_state_updates(state.MINUTES(reply.minutes))
            if reply.wave is not None:
                self.forward_controller_state_updates(state.WAVE(reply.wave))
            if reply.massage is not None:
                self.forward_controller_state_updates(state.MASSAGE(reply.massage))
            if reply.light is not None:
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(reply.light))
        elif reply is not None and not isinstance(reply, state.Operation):
            # P1 operation replies only echo which app control ran; not state.
            for slot, alarm in reply:
                self._reported[slot - 1] = alarm
                self._alarm_reply.set()
                self.forward_controller_state_updates(
                    state.ALARM_KEYS[slot - 1](f"{alarm.hour:02}:{alarm.minute:02}"),
                    state.ALARM_DETAIL_KEYS[slot - 1](state.alarm_detail(alarm)),
                )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = (
            [
                massage_timer_sensor_spec(str(key), str(key), key)
                if key is state.MINUTES
                else ControllerStateSensorSpec(
                    str(key),
                    str(key),
                    key,
                    "mdi:vibrate",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
                for key in (state.HEAD, state.FOOT, state.MINUTES, state.WAVE)
            ]
            if self.profile.key != "p3"
            else []
        )
        if self.profile.key != "p1":
            specs.extend(
                ControllerStateSensorSpec(
                    str(key),
                    str(key),
                    key,
                    "mdi:alarm",
                    attribute_keys=(detail,),
                    # Filled by the alarm refresh or a P3 alarm write.
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
                for key, detail in zip(state.ALARM_KEYS, state.ALARM_DETAIL_KEYS, strict=True)
            )
        return tuple(specs)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(
                str(key),
                str(key),
                key,
                "mdi:information-outline",
                card=CARD_HIDDEN,
                entity_registry_enabled_default=False,
            )
            for key in (state.MASSAGE,)
            if self.profile.key in ("p1", "p2")
        )

    async def stop_notify(self) -> None:
        link = self._link
        if (
            link is not None
            and self._notifying
            and self.client is link.client
            and link.client.is_connected
        ):
            await link.client.stop_notify(link.notify)
        self._notifying = False

    def on_disconnect(self) -> None:
        self._link = None
        self._notifying = False
        self._replies = state.Replies()
        self._reported = [None, None, None]
        if self.supports_light_state_feedback:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    # P1 reports the light; it has only the app's toggle key.
    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.key == "p1"

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.profile.key == "p1"

    async def lights_toggle(self) -> None:
        await self._press("light")

    async def read_positions(self, motor_count: int = 2) -> None:
        return

    async def async_on_connect(self, session: ControllerSession) -> None:
        await self.start_notify()

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._live()
        await asyncio.sleep(0.2)
        self._live(link)
        if self.supports_clock_sync:
            await self._write(link, app.clock(self.profile.key, dt_util.now()), asyncio.Event())


def require(controller: BedController) -> NerumController:
    if not isinstance(controller, NerumController):
        raise TypeError("Nerum controller required")
    return controller


async def build_controller(ctx: BuildContext) -> BedController:
    variant = ctx.variant or ctx.data.get(CONF_PROTOCOL_VARIANT, "auto")
    if variant not in app.PROFILES:
        found = app.advertisement(str(ctx.data.get(CONF_BLE_DEVICE_NAME, "")))
        variant = found.protocol if found else "p2"
    return NerumController(ctx.coordinator, app.PROFILES[variant].key)
