"""Axis Adjustable Base controls on a checked, session-bound Nordic UART link."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...bluetooth_transport import async_connected_ble_device
from ...card import CARD_MASSAGE_TIMER
from ...codec import axis, keeson
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS
from ...profiles import axis as app
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import massage_button
from ..entity_specs import (
    POSITION_AXIS_COMMANDS,
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    receiver: BleakGATTCharacteristic
    response: bool
    flag_attempted: bool = False


def require_transport(
    hass: HomeAssistant,
    client: BleakClient,
    address: str,
    configured_id: object,
    *,
    allow_unknown_name: bool = False,
) -> keeson.Transport:
    """Match the selected receiver and derive its UART roles from the actual link."""
    if not client.is_connected:
        raise BedNotConnectedError
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("axis_device_id_mismatch")
    peer = async_connected_ble_device(hass, client)
    if peer is not None and peer.address.casefold() != address.casefold():
        raise BedNotConnectedError("axis_device_id_mismatch")
    name = peer.name if peer is not None else None
    transport = app.transport_for_name(name)
    if (
        configured_id
        and name != configured_id
        and transport is not app.ALTERNATE
        and (name or not allow_unknown_name)
    ):
        raise BedNotConnectedError("axis_device_id_mismatch")
    return transport


def require_link(client: BleakClient, transport: keeson.Transport) -> _Link:
    """Resolve the two exact roles under the service selected for this receiver."""
    if not client.is_connected:
        raise BedNotConnectedError
    try:
        service = client.services.get_service(transport.service_uuid)
    except BleakError as error:
        raise BedNotConnectedError("axis_gatt_roles") from error
    if service is not None:
        writer = service.get_characteristic(transport.write_uuid)
        receiver = service.get_characteristic(transport.notify_uuid)
        if (
            writer is not None
            and {"write", "write-without-response"}.intersection(writer.properties)
            and receiver is not None
            and "notify" in receiver.properties
        ):
            # Android defaults to no response when the characteristic offers it.
            return _Link(
                client, writer, receiver, "write-without-response" not in writer.properties
            )
    raise BedNotConnectedError("axis_gatt_roles")


class AxisController(ProfileExecution[app.Model], RunningPosition):
    """Keep the Axis command schedule and notifications independent of Sleep Assist Pro."""

    position_frames = frozenset(map(keeson.p2, (*app.PRESETS.values(), *app.MEMORY)))

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Model, transport: keeson.Transport
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.motor_frames = frozenset(
            keeson.p2(word) for directions in profile.motors.values() for word in directions
        )
        self._transport = transport
        self._link: _Link | None = None
        self._subscription: object | None = None
        self._timer_seconds: int | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._transport.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    def _live(self, expected: _Link | None = None) -> _Link:
        link = self._link
        if (
            link is None
            or (expected is not None and link is not expected)
            or link.client is not self.client
            or not link.client.is_connected
        ):
            raise BedNotConnectedError
        return link

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = require_link(client, self._transport)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if self._subscription is not None:
            return
        token = self._subscription = object()

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._subscription is not token
                or self._link is not link
                or self.client is not link.client
                or not link.client.is_connected
            ):
                return
            raw = bytes(data)
            self.forward_raw_notification(link.receiver.uuid, raw)
            if self.profile.massage_light and (status := axis.status(raw)) is not None:
                self._timer_seconds = status.timer_seconds
                self.forward_controller_state_updates(
                    MASSAGE_TIMER_MINUTES(status.timer_indicator_minutes)
                )
                if status.light is not None:
                    self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(status.light))

        subscribed = False
        try:
            async with asyncio.timeout(app.GATT_TIMEOUT):
                await link.client.start_notify(link.receiver, receive)
            self._live(link)
            subscribed = True
        except BleakError, TimeoutError:
            # Subscription is best effort in the app. The checked writer can still be used.
            _LOGGER.debug("Axis status subscription failed", exc_info=True)
        finally:
            if not subscribed and self._subscription is token:
                self._subscription = None

    async def stop_notify(self) -> None:
        link, token = self._link, self._subscription
        self._subscription = None
        if (
            token is not None
            and link is not None
            and link.client is self.client
            and link.client.is_connected
        ):
            await link.client.stop_notify(link.receiver)

    def on_disconnect(self) -> None:
        self._link = None
        self._subscription = None
        self._timer_seconds = None
        if self.profile.massage_light:
            self.forward_controller_state_updates(
                UNDER_BED_LIGHTS_ON(None),
                MASSAGE_TIMER_MINUTES(None),
            )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "model": self.profile.label,
            "service": self._transport.service_uuid,
            "write_with_response": self._link.response if self._link is not None else None,
            "model_flag_attempted": self._link.flag_attempted if self._link is not None else False,
            "massage_timer_seconds": self._timer_seconds,
        }

    async def async_resume_session(self) -> None:
        await self.start_notify()

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        event: asyncio.Event,
        *,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
        deadline: float | None = None,
    ) -> None:
        def validate_link() -> None:
            self._live(link)

        def validate_submission() -> None:
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise GattWriteDeadlineExpired
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            cancel_event=event,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=validate_link,
            track_command_write=track,
            settle_write=True,
            write_timeout=app.GATT_TIMEOUT,
            on_submit=validate_submission,
            write_deadline=deadline,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        event = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        for index in range(repeat_count):
            next_write = loop.time() + repeat_delay_ms / 1000
            await self._write(link, command, event)
            if index + 1 < repeat_count:
                await cancellable(asyncio.sleep(max(0, next_write - loop.time())), event)

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_INTERVAL

    async def async_refresh_diagnostics(self) -> None:
        """Run one idle poll train. The coordinator preempts it for commands."""
        link = self._live()
        event = self._coordinator.cancel_command

        def flag_submitted() -> None:
            link.flag_attempted = True

        for _ in range(self.profile.poll_count):
            await cancellable(asyncio.sleep(self.profile.poll_delay_s), event)
            if not link.flag_attempted:
                try:
                    await self._write(
                        link,
                        axis.model_flag(self.profile.flag),
                        event,
                        track=False,
                        on_submit=flag_submitted,
                    )
                except BleakError, TimeoutError:
                    _LOGGER.debug("Axis model flag write failed", exc_info=True)
            try:
                await self._write(link, keeson.STATUS_QUERY, event, track=False)
            except BleakError, TimeoutError:
                _LOGGER.debug("Axis status query failed", exc_info=True)

    @property
    def has_lumbar_support(self) -> bool:
        return self.profile.lumbar is not None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{axis}_{direction}" for axis in self.profile.motors for direction in ("up", "down")
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor,
                motor,
                *POSITION_AXIS_COMMANDS[motor],
                scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up",
                    f"{motor}_down",
                    press_hold_ms=None,
                    stop_scope="side",
                ),
            )
            for motor in self.profile.motors
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("axis_control_unavailable")
        motor, direction = control.rsplit("_", 1)
        await self._move(motor, down=direction == "down", duration_ms=duration_ms)

    async def _move(
        self, motor: str, *, down: bool = False, duration_ms: int | None = None
    ) -> None:
        words = self.profile.motors.get(motor)
        if words is None:
            raise invalid("axis_control_unavailable")
        link = self._live()
        event = self._coordinator.cancel_command
        frame = keeson.p2(words[1 if down else 0])
        cadence = self.profile.repeat_ms / 1000
        requested_ms = (
            self._coordinator.motor_pulse_count * self.profile.repeat_ms
            if duration_ms is None
            else duration_ms
        )
        loop = asyncio.get_running_loop()
        start_delay = self.profile.movement_delay_ms / 1000
        budget_ms = min(self.leased_hold_ms(requested_ms), HOLD_CEILING_MS)
        count = (budget_ms + self.profile.repeat_ms - 1) // self.profile.repeat_ms
        deadline = loop.time() + start_delay + budget_ms / 1000
        try:
            await cancellable(asyncio.sleep(start_delay), event)
            for _ in range(count):
                if loop.time() >= deadline or event.is_set():
                    note_frame_skipped()
                    break
                next_write = loop.time() + cadence
                async with gatt_write_deadline(deadline):
                    await self._write(link, frame, event, deadline=deadline)
                await cancellable(
                    asyncio.sleep(max(0, min(next_write, deadline) - loop.time())), event
                )
        except GattWriteDeadlineExpired:
            note_frame_skipped()
        except asyncio.CancelledError:
            note_frame_skipped()
            raise
        # Release ends the refresh loop. The idle query lane resumes separately.

    async def move_back_up(self) -> None:
        await self._move("back")

    async def move_back_down(self) -> None:
        await self._move("back", down=True)

    move_head_up = move_back_up
    move_head_down = move_back_down

    async def move_legs_up(self) -> None:
        await self._move("legs")

    async def move_legs_down(self) -> None:
        await self._move("legs", down=True)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar", down=True)

    async def stop_all(self) -> None:
        """The app ends a direction by letting its refresh expire."""
        if self._position_may_run:
            link = self._live()
            frame = keeson.p2(self.profile.head[0])
            await self._press_then_stop(
                lambda: self._write(link, frame, asyncio.Event()),
                None,
                repeat=True,
                interval_s=self.profile.repeat_ms / 1000,
            )

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = move_lumbar_stop = stop_all

    async def preset_flat(self) -> None:
        await self.write_command(keeson.p2(app.PRESETS["flat"]))

    async def preset_zero_g(self) -> None:
        await self.write_command(keeson.p2(app.PRESETS["zero_g"]))

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.write_command(keeson.p2(app.MEMORY[memory_num - 1]))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("axis_control_unavailable")

    @property
    def supports_massage(self) -> bool:
        return self.profile.massage_light

    @property
    def supports_lights(self) -> bool:
        return self.profile.massage_light

    supports_light_toggle_control = supports_light_state_feedback = supports_lights
    supports_explicit_light_on_control = supports_lights

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise invalid("axis_control_unavailable")
        await self.write_command(keeson.p2(app.LIGHT_WORD))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.supports_massage:
            return ()
        return (
            massage_timer_sensor_spec(
                "massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE_TIMER
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.profile.massage_light:
            return ()
        return (
            *(
                massage_button(f"axis_{key}", label, _feature_button(word), cancel_movement=False)
                for key, (label, word) in app.MASSAGE.items()
                if key != "massage_timer"
            ),
            ControllerButtonSpec(
                "axis_massage_timer",
                app.MASSAGE["massage_timer"][0],
                _feature_button(app.MASSAGE["massage_timer"][1]),
                translation_key="axis_massage_timer",
                card=CARD_MASSAGE_TIMER,
                cancel_movement=False,
            ),
            ControllerButtonSpec(
                "axis_snore",
                "Press snore key",
                _feature_button(app.SNORE_WORD),
                translation_key="axis_snore",
                invalidates_position=True,
                scheduler_resource="motor:*",
            ),
        )


def _feature_button(word: int) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        axis_controller = require_controller(controller, AxisController)
        if not axis_controller.profile.massage_light:
            raise invalid("axis_control_unavailable")
        await axis_controller.write_command(keeson.p2(word))

    return run


async def build_controller(ctx: BuildContext) -> AxisController:
    """Keep the explicitly selected model on both live and offline builds."""
    try:
        model = app.selected(ctx.data)
    except ValueError as err:
        raise invalid("axis_control_unavailable") from err
    transport = (
        require_transport(
            ctx.coordinator.hass,
            ctx.client,
            ctx.coordinator.address,
            ctx.data.get(CONF_BLE_DEVICE_NAME),
        )
        if ctx.client is not None
        else app.REGULAR
    )
    return AxisController(ctx.coordinator, model, transport)
