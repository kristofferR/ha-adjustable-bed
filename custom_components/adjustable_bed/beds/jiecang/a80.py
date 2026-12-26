"""Progressive Sleep A80 on the Jiecang F1 transport."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import memory_card
from ...codec import jiecang as codec
from ...command_scheduler import (
    admit_frame,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...const import CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    A80,
    A80_ALARM_ACTIONS,
    A80_ALARM_DELAY_MS,
    A80_MODELS,
    A80_STOP,
    QUERY_LIGHT,
    A80Model,
    memory_command,
)
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from ..base import LIGHT_REPORT_WAIT_SECONDS, BedController
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from ..running_position import RunningPosition
from .controller import JiecangProfileController

if TYPE_CHECKING:
    from collections.abc import Callable

    from ...command_scheduler import CommandContext
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


_GATT_TIMEOUT = 2.0


@dataclass(frozen=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


class A80Controller(JiecangProfileController, RunningPosition):
    """Use the first matching route in GATT enumeration order."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, model: A80Model) -> None:
        super().__init__(coordinator, A80, model.layout)
        self._model = model
        self.position_frames = frozenset(
            codec.preset(preset, codec.BILATERAL) for preset in codec.PRESET_OPCODES
        ) | frozenset(memory_command(A80, slot) for slot in range(1, A80.memory_slots + 1))
        self.motor_frames = frozenset(
            codec.motion(axis, up, codec.BILATERAL)
            for axis in A80.layouts[model.layout]
            for up in (True, False)
        )
        self._link: _Link | None = None
        self._subscription: object | None = None
        self._notifying = False
        self._lamp_on: bool | None = None
        self._accept_lamp_reports = True
        self._lamp_reported = asyncio.Event()
        self._motors: tuple[int, ...] | None = None
        self._massage: tuple[int, ...] | None = None

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def has_neck_support(self) -> bool:
        return self.layout == "standard_3_neck"

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "write_response": self._link.response if self._link else None,
            "lamp_on": self._lamp_on,
            "motor_tokens": self._motors,
            "massage_tokens": self._massage,
        }

    def _current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _live(self) -> _Link:
        if self._link is None or not self._current(self._link):
            raise BedNotConnectedError()
        return self._link

    def _select_transport(self) -> None:
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        routes = {
            codec.TRANSPORTS[key].service_uuid: codec.TRANSPORTS[key] for key in A80.transports
        }
        for service in client.services:
            route = routes.get(service.uuid.lower())
            if route is None:
                continue
            writes = [
                char for char in service.characteristics if char.uuid.lower() == route.write_uuid
            ]
            notifies = [
                char for char in service.characteristics if char.uuid.lower() == route.notify_uuid
            ]
            if (
                len(writes) == len(notifies) == 1
                and {"write", "write-without-response"}.intersection(writes[0].properties)
                and {"notify", "indicate"}.intersection(notifies[0].properties)
            ):
                self._link = _Link(client, writes[0], notifies[0], "write" in writes[0].properties)
                self._write_uuid = writes[0].uuid
                return
            break
        raise invalid("progressive_sleep_gatt")

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        self._select_transport()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        async with self._ble_lock:
            if not self._current(link) or self._notifying:
                return
            # Keep track of an ambiguous subscription so teardown can remove it.
            subscription = self._subscription = object()

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._subscription is subscription and self._current(link):
                    self.forward_raw_notification(sender.uuid, bytes(data))
                    self._receive(bytes(data))

            async def subscribe() -> None:
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await link.client.start_notify(link.notify, receive)
                self._notifying = self._current(link)

            await settled(subscribe(), eager_start=True)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self._hydrate(self._coordinator.cancel_command)

    async def async_resume_session(self) -> None:
        await self._hydrate(asyncio.Event())

    async def _hydrate(self, cancel: asyncio.Event) -> None:
        link = self._live()
        if not await self._pause(A80.bootstrap[0][0], cancel):
            queries = A80.bootstrap if self.supports_massage else A80.bootstrap[:1]
            for _, command in queries:
                await self._write(link, command, cancel, command_frame=False)

    async def stop_notify(self) -> None:
        link = self._link
        async with self._ble_lock:
            if link is None or not self._current(link):
                return
            subscribed = self._subscription is not None
            self._subscription = None
            self._notifying = False
            self._clear_status()
            if subscribed:

                async def unsubscribe() -> None:
                    async with asyncio.timeout(_GATT_TIMEOUT):
                        await link.client.stop_notify(link.notify)

                await settled(unsubscribe(), eager_start=True)

    def on_disconnect(self) -> None:
        self._link = None
        self._write_uuid = ""
        self._subscription = None
        self._notifying = False
        self._clear_status()

    def _clear_status(self) -> None:
        self._accept_lamp_reports = True
        self._clear_lamp()
        self._motors = self._massage = None
        self.forward_controller_state_updates(
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
        )

    def _clear_lamp(self) -> None:
        self._lamp_reported.clear()
        self._lamp_on = None
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    def _receive(self, data: bytes) -> None:
        if not data.startswith(b"\xf2\xf2") or len(data) < 5:
            return
        fields = data[4:-2]
        if data[2] == 1 and len(fields) >= 5:
            self._motors = tuple(fields[:4])
            if self._accept_lamp_reports:
                self._lamp_on = fields[4] == 0x40
                self._lamp_reported.set()
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._lamp_on))
        elif data[2] == 6 and len(fields) >= 4:
            self._massage = tuple(fields[:4])
            levels = {wire: level for level, wire in enumerate(A80.massage_levels)}
            self.forward_controller_state_updates(
                massage_intensity("head")(levels.get(fields[0])),
                massage_intensity("foot")(levels.get(fields[2])),
            )

    async def _write(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        command_frame: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> bool:
        caller_cancelling = capture_caller_cancellation()
        context = current_command_context()
        scheduler_cancelling = context.caller_is_cancelling if context is not None else None
        async with self._ble_lock:
            if (
                not self._current(link)
                or cancel.is_set()
                or (
                    command_frame
                    and (caller_cancelling() or (scheduler_cancelling and scheduler_cancelling()))
                )
            ):
                if command_frame:
                    note_frame_skipped()
                return False

            async def send() -> None:
                if command_frame:
                    admit_frame(cancel)
                self._record_command_trace(
                    link.write.uuid, command, response=link.response, characteristic=link.write
                )
                async with asyncio.timeout(_GATT_TIMEOUT):
                    if on_submit is not None:
                        on_submit()
                    self._frame_submitted(command)
                    await link.client.write_gatt_char(link.write, command, response=link.response)
                    self._frame_written(command)
                if command_frame:
                    note_frame_written(cancel)
                else:
                    note_write_not_counted()

            await settled(send(), eager_start=True)
            return True

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._repeat(
            self._live(),
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
        )

    async def _repeat(
        self,
        link: _Link,
        command: bytes,
        count: int,
        interval: int,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        for index in range(count):
            if await self._pause(index * interval - (loop.time() - started) * 1000, cancel):
                note_frame_skipped()
                return
            if not await self._write(link, command, cancel, on_submit=on_submit):
                return

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(replace(spec, stop_scope="side") for spec in super().motor_control_specs)

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    async def stop_all(self) -> None:
        link = self._live()
        direction = codec.motion("back", True, codec.BILATERAL)

        async def release() -> None:
            if not await self._write(link, A80_STOP, asyncio.Event(), command_frame=False):
                raise BedNotConnectedError()

        await self._press_then_stop(
            lambda: self._write(link, direction, asyncio.Event()),
            release,
            repeat=True,
            interval_s=A80.hold.repeat_ms / 1000,
        )

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    def _bind_abort(self, link: _Link) -> None:
        context = current_command_context()
        if context is None or context.group_id is None:
            return

        async def stop_original(operation: CommandContext) -> None:
            if not operation.cleanup_stop_sent:
                await self._stop_original(link, operation)

        context.paired_abort_stop = stop_original

    async def _stop_original(self, link: _Link, context: CommandContext | None) -> None:
        async def send_stop() -> None:
            if (
                await self._write(link, A80_STOP, asyncio.Event(), command_frame=False)
                and context is not None
            ):
                context.cleanup_stop_sent = True

        await settled(send_stop(), eager_start=True)

    async def _move_axis(self, axis: codec.Axis, up: bool) -> None:
        if self.layout is None or axis not in A80.layouts[self.layout]:
            raise invalid("progressive_sleep_motor")
        link = self._live()
        interval = A80.hold.repeat_ms
        count = self.leased_hold_refreshes(interval) or self._coordinator.motor_pulse_count
        context = current_command_context()
        submitted = False

        def submit() -> None:
            nonlocal submitted
            if not submitted:
                self._bind_abort(link)
                submitted = True

        try:
            await self._repeat(
                link,
                codec.motion(axis, up, codec.BILATERAL),
                count,
                interval,
                self._coordinator.cancel_command,
                on_submit=submit,
            )
        finally:
            if submitted:
                await self._stop_original(link, context)

    async def _preset(self, preset: codec.Preset) -> None:
        link = self._live()
        context = current_command_context()
        submitted = False

        def submit() -> None:
            nonlocal submitted
            submitted = True
            self._bind_abort(link)

        try:
            await self._write(
                link,
                codec.preset(preset, codec.BILATERAL),
                self._coordinator.cancel_command,
                on_submit=submit,
            )
        except (Exception, asyncio.CancelledError) as err:
            # Linked groups own their abort. Ordinary operations must settle
            # an ambiguous submission before yielding their connection.
            if submitted and (context is None or context.group_id is None):
                try:
                    await self._stop_original(link, context)
                except Exception as stop_error:
                    err.add_note(f"Original-session STOP failed: {stop_error}")
            raise

    async def preset_memory(self, memory_num: int) -> None:
        command = memory_command(A80, memory_num)
        link = self._live()
        cancel = self._coordinator.cancel_command
        if await self._pause(200, cancel):
            note_frame_skipped()
            return

        submitted = False

        def submit() -> None:
            nonlocal submitted
            self._bind_abort(link)
            submitted = True

        try:
            await self._write(link, command, cancel, on_submit=submit)
        finally:
            if submitted:
                await settled(
                    self._write(link, codec.LONG_RELEASE, asyncio.Event(), command_frame=False),
                    eager_start=True,
                )

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset({"program_memory_1", "program_memory_2"})

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def require_confirmation(_controller: BedController) -> None:
            raise invalid("button_confirmation_required")

        return tuple(
            ControllerButtonSpec(
                key=f"program_memory_{slot}",
                name=f"Save to memory {slot}",
                translation_key=f"program_memory_{slot}",
                icon="mdi:content-save",
                press_fn=require_confirmation,
                confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
                cancel_movement=False,
                scheduler_resource="configuration",
                card=memory_card(slot, save=True),
            )
            for slot in (1, 2)
        )

    @property
    def supports_lights(self) -> bool:
        return self._model.accessories

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise invalid("not_supported_by_bed", feature="toggling the light")
        await self._toggle_lamp(self._live(), self._coordinator.cancel_command)

    async def _toggle_light_to(self, on: bool) -> None:
        if not self.supports_lights:
            raise invalid("not_supported_by_bed", feature="switching the light")
        link = self._live()
        cancel = self._coordinator.cancel_command
        if self._lamp_on is None:
            if not await self._query_lamp(link, cancel):
                note_frame_skipped()
                return
            try:
                async with asyncio.timeout(LIGHT_REPORT_WAIT_SECONDS):
                    await cancellable(self._lamp_reported.wait(), cancel)
            except TimeoutError as err:
                raise invalid("light_state_unknown") from err
        if not self._current(link):
            raise BedNotConnectedError()
        if self._lamp_on is None:
            raise invalid("light_state_unknown")
        if self._lamp_on != on:
            await self._toggle_lamp(link, cancel)

    async def _toggle_lamp(self, link: _Link, cancel: asyncio.Event) -> None:
        def invalidate() -> None:
            # A delayed report from the previous query can arrive during the write.
            self._accept_lamp_reports = False
            self._clear_lamp()

        written = await self._write(
            link, codec.light_toggle(codec.BILATERAL), cancel, on_submit=invalidate
        )
        if written and not await self._pause(A80.bootstrap[0][0], cancel):
            await self._query_lamp(link, cancel)

    async def _query_lamp(self, link: _Link, cancel: asyncio.Event) -> bool:
        def accept_reports() -> None:
            self._accept_lamp_reports = True

        return await self._write(
            link, QUERY_LIGHT, cancel, command_frame=False, on_submit=accept_reports
        )

    @property
    def supports_massage(self) -> bool:
        return self._model.accessories

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "foot"]

    @property
    def massage_intensity_max(self) -> int:
        return 3

    def massage_intensity_min(self, zone: str) -> int:
        return 1

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if (
            not self.supports_massage
            or zone not in self.massage_intensity_zones
            or level not in (1, 2, 3)
        ):
            raise invalid("progressive_sleep_massage")
        command = codec.massage(
            "back" if zone == "head" else "legs", A80.massage_levels[level], bilateral=True
        )
        link, previous = self._live(), self._massage
        with self.sent_state(
            massage_intensity(zone)(level),
            is_current=lambda: self._current(link) and self._massage is previous,
        ):
            await self._write(link, command, self._coordinator.cancel_command)

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise invalid("not_supported_by_bed", feature="changing massage mode")
        await self.write_command(codec.massage_mode(bilateral=True))

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise invalid("not_supported_by_bed", feature="stopping massage")
        link, previous = self._live(), self._massage
        with self.sent_state(
            massage_intensity("head")(0),
            massage_intensity("foot")(0),
            is_current=lambda: self._current(link) and self._massage is previous,
        ):
            await self._write(
                link, codec.massage_stop(bilateral=True), self._coordinator.cancel_command
            )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now(), iso_weekday=True))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._model.accessories:
            return None
        return AlarmCapability(
            wake_actions=A80_ALARM_ACTIONS,
            weekdays=True,
            slots=5,
            requires_slot=True,
            massage_levels=3,
            light=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        if (alarm.enabled or alarm.time_provided) and alarm.wake_action not in A80_ALARM_ACTIONS:
            raise invalid(
                "alarm_wake_action_not_supported",
                device_name=self._coordinator.name,
                wake_action=alarm.wake_action,
                wake_actions=", ".join(A80_ALARM_ACTIONS),
            )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if alarm.enabled or alarm.time_provided:
            frame = codec.slotted_alarm(
                alarm.slot,
                enabled=alarm.enabled,
                weekdays=alarm.weekdays,
                hour=alarm.hour,
                minute=alarm.minute,
                wake=cast("codec.Wake", alarm.wake_action),
                back_level=alarm.head_massage_level,
                leg_level=alarm.foot_massage_level,
                light=alarm.light,
            )
        else:
            frame = codec.slotted_alarm(alarm.slot)

        link = self._live()
        cancel = self._coordinator.cancel_command
        if not await self._write(
            link, codec.clock(dt_util.now(), iso_weekday=True), cancel, command_frame=False
        ):
            note_frame_skipped()
            if not self._current(link):
                raise BedNotConnectedError
            return
        if await self._pause(A80_ALARM_DELAY_MS, cancel):
            note_frame_skipped()
            return
        if not await self._write(link, frame, cancel) and not self._current(link):
            raise BedNotConnectedError


async def build_controller(ctx: BuildContext) -> A80Controller:
    model = A80_MODELS.get(str(ctx.data.get(CONF_PRODUCT_TYPE)), A80_MODELS["classic"])
    return A80Controller(ctx.coordinator, model=model)
