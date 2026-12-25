"""LACLOUD Pharaoh (BODYFRIEND): Keeson keys on the FFE5 service, a clock and one daily alarm."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..command_scheduler import current_command_context
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import lacloud_pharaoh as app
from ..state_keys import ALARM_WAKE_ACTION
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .keeson.clock_reply import ReplyAfterStop, queue_clock_reply
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

ALARM_ENABLED: Final = StateKey[bool | None]("lacloud_pharaoh_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("lacloud_pharaoh_alarm_time")
REFRESH_ALARM: Final = "lacloud_pharaoh_refresh_alarm"
_DAILY: Final = frozenset(range(7))


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic


async def _move(motor: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, LacloudPharaohController).move(motor, up)


async def _comfort(key: str, controller: BedController) -> None:
    await require_controller(controller, LacloudPharaohController).comfort(key)


class LacloudPharaohController(RunningPosition):
    """The app's one remote on one checked FFE5 link."""

    tap_hold_s = app.REFRESH_MS / 1000
    position_frames = frozenset(map(app.key, (
        app.FLAT, app.ZERO_G, *app.MEMORY.values(), *(word for _, word, _ in app.COMFORT.values()),
    )))
    motor_frames = frozenset(
        app.key(word) for directions in app.MOTORS.values() for word in directions
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._notify_char: BleakGATTCharacteristic | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.TRANSPORT.write_uuid

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    # Session: the app subscribes, then sets the clock when its bed page opens.
    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        service = client.services.get_service(app.TRANSPORT.service_uuid)
        writer = service.get_characteristic(app.TRANSPORT.write_uuid) if service else None
        if writer is None or not {"write", "write-without-response"}.intersection(
            writer.properties
        ):
            raise BedNotConnectedError("bed_missing_service")
        self._link = link = _Link(client, writer)
        await session.async_start_notify()
        try:
            await self._send(link, app.clock(dt_util.now()), asyncio.Event(), tracked=False)
        except (BleakError, TimeoutError):
            # No control waits for the clock.
            _LOGGER.debug("Could not set the bed's clock", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._notify_char is not None:
            return
        link = self._live()

        def current() -> bool:
            return self._link is link and link.client.is_connected

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if current():
                self._receive(link, bytes(data), current)

        service = link.client.services.get_service(app.NOTIFY_SERVICE)
        char = service.get_characteristic(app.TRANSPORT.notify_uuid) if service else None
        if char is None:
            _LOGGER.debug("The bed has no reply characteristic")
            return
        try:
            await link.client.start_notify(char, receive)
        except (BleakError, TimeoutError):
            # Only the stored alarm arrives this way.
            _LOGGER.debug("Could not subscribe to the bed's replies", exc_info=True)
        else:
            if self._link is link:
                self._notify_char = char

    async def stop_notify(self) -> None:
        link, char, self._notify_char = self._link, self._notify_char, None
        if link is not None and char is not None and link.client.is_connected:
            await link.client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._link = self._notify_char = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        tracked: bool = True,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            # The app sets no write type, and Android then prefers no response.
            response="write-without-response" not in link.writer.properties,
            wall_clock_pacing=True,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=before_write,
            settle_write=True,
            track_command_write=tracked,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(),
            command,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
        )

    # Movement: one key repeats while held, and one STOP ends every motor.
    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], app.REFRESH_MS

    async def _release(self, link: _Link) -> None:
        """Send STOP on a fresh event, so the Stop that ended a hold cannot suppress it."""
        await self._send(link, app.STOP, asyncio.Event(), tracked=False)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        link = self._live()
        frame = app.key(app.MOTORS["head"][0])
        await self._press_then_stop(
            lambda: self._send(link, frame, asyncio.Event()),
            lambda: self._release(link),
            repeat=True,
        )

    async def move(self, motor: str, up: bool) -> None:
        link = self._live()
        refreshes = self.leased_hold_refreshes(app.REFRESH_MS) or self.motor_pulse_settings()[0]
        async with self.releasing(lambda: self._release(link)):
            await self._send(
                link, app.key(app.MOTORS[motor][0 if up else 1]),
                self._coordinator.cancel_command, repeat_count=refreshes,
            )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor,
                motor,
                partial(_move, motor, True),
                partial(_move, motor, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=45 if motor == "legs" else 68,
                scheduler_resource="*",
                stop_scope="side",
            )
            for motor in app.MOTORS
        )

    async def move_head_up(self) -> None:
        await self.move("head", True)

    async def move_head_down(self) -> None:
        await self.move("head", False)

    async def move_back_up(self) -> None:
        await self.move("back", True)

    async def move_back_down(self) -> None:
        await self.move("back", False)

    async def move_legs_up(self) -> None:
        await self.move("legs", True)

    async def move_legs_down(self) -> None:
        await self.move("legs", False)

    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Positions: the app sends one frame and no STOP, and leaves the rest to the bed.
    async def preset_flat(self) -> None:
        await self.write_command(app.key(app.FLAT))

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self.write_command(app.key(app.ZERO_G))

    async def comfort(self, key: str) -> None:
        _, word, writes = app.COMFORT[key]
        await self.write_command(app.key(word), writes, app.COMFORT_REPEAT_MS)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *unique_buttons(
                catalog_button(key, label, partial(_comfort, key), kind=Kind.PRESET)
                for key, (label, _, _) in app.COMFORT.items()
            ),
            ControllerButtonSpec(
                REFRESH_ALARM,
                "Refresh alarm",
                lambda ctrl: require_controller(ctrl, LacloudPharaohController).refresh_alarm(),
                translation_key=REFRESH_ALARM,
                diagnostic=True,
                cancel_movement=False,
                entity_registry_enabled_default=False,
            ),
        )

    # The bed's own remote saves the two memories; the app can only recall them.
    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY)

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        return ("Memory A", "Memory B")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.write_command(app.key(app.MEMORY[memory_num]))

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("saving memory presets")

    # Clock and alarm
    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(app.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=tuple(app.WAKE), weekdays=True, requires_wake_action=True,
            confirm_actions=frozenset(app.WAKE),
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and frozenset(alarm.weekdays) != _DAILY:
            raise invalid("dauphin_daily_alarm")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if alarm.enabled:
            stored = app.Alarm(alarm.hour, alarm.minute, True, alarm.wake_action)
            frame = app.alarm(alarm.hour, alarm.minute, alarm.wake_action)
        else:
            stored, frame = None, app.ALARM_OFF
        with self.sent_state(*_alarm_state(stored)):
            await self.write_command(frame)

    async def refresh_alarm(self) -> None:
        """Ask for the stored alarm, subscribing again if the bed refused before."""
        await self.start_notify()
        if self._notify_char is None:
            raise failed("zseries_alarm_unknown", device_name=self._coordinator.name)
        await self.write_command(app.ALARM_QUERY)

    def _receive(self, link: _Link, data: bytes, current: Callable[[], bool]) -> None:
        self.forward_raw_notification(app.TRANSPORT.notify_uuid, data)
        if not app.is_report(data):
            return
        if (alarm := app.parse_alarm(data)) is not None:
            self.forward_controller_state_updates(*_alarm_state(alarm if alarm.enabled else None))

        def admit() -> None:
            if not current():
                raise BedNotConnectedError
            if self._coordinator.command_scheduler.has_pending_stop:
                raise ReplyAfterStop

        async def acknowledge(_controller: BedController) -> None:
            await self._send(
                link, app.END_REPORT, asyncio.Event(), tracked=False, before_write=admit
            )

        queue_clock_reply(self._coordinator, current, acknowledge, preemptible=False)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                ALARM_TIME, ALARM_TIME, ALARM_TIME, "mdi:alarm",
                attribute_keys=(ALARM_WAKE_ACTION,), entity_category=None,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                ALARM_ENABLED, ALARM_ENABLED, ALARM_ENABLED, "mdi:alarm", entity_category=None,
            ),
        )


def _alarm_state(alarm: app.Alarm | None) -> tuple[StateUpdate, ...]:
    """What the entities show for this alarm, or for none."""
    return (
        ALARM_ENABLED(alarm is not None),
        ALARM_TIME(f"{alarm.hour:02d}:{alarm.minute:02d}" if alarm else None),
        ALARM_WAKE_ACTION(alarm.wake if alarm else None),
    )
