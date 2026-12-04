"""Manual Morpheus Bed control over one exact Nordic UART link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ..alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ..card import CARD_HIDDEN, CARD_MASSAGE, CARD_MASSAGE_TIMER, CARD_PRESET_SAVE, CARD_UTILITY
from ..command_scheduler import note_frame_skipped
from ..const import (
    CONF_MORPHEUS_RECEIVER,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..execution import ExecutionCapabilities
from ..profiles import morpheus as app
from ..state_keys import ALARM_WAKE_ACTION, ALARM_WEEKDAYS, MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES
from .base import BedController, require_controller
from .catalog_buttons import massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .okin_uart import Link, OkinUartController, _wait

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from .builder import BuildContext
    from .lifecycle import ControllerSession

MASSAGE_INTENSITY: Final = StateKey[int]("massage_intensity")
MASSAGE_MODE: Final = StateKey[int]("massage_mode")
ALARM_ENABLED: Final = StateKey[bool]("alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("alarm_time")
_RELEASE_BUTTON: Final = "release_held_control"
_MEMORY_SAVE_BUTTON: Final = "program_memory_1"
_ALARM_REPLY_TIMEOUT: Final = 2.0
_WAKE_BY_CODE: Final = {value: action for action, value in app.WAKE_CODES.items()}


@dataclass(frozen=True, slots=True)
class _PreparedDisable:
    link: Link
    record: app.AlarmStatus
    identity: tuple[int, int]


def qualify_receiver(
    client: BleakClient, address: str, confirmed_address: object
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Resolve the observed handles only for the explicitly selected peer."""
    if not app.receiver_confirmed(address, confirmed_address) or not app.receiver_confirmed(
        address, client.address
    ):
        raise BedNotConnectedError("morpheus_receiver")
    if not client.is_connected:
        raise BedNotConnectedError
    table = client.services
    services = [service for service in table if service.uuid.lower() == NORDIC_UART_SERVICE_UUID]
    if len(services) != 1:
        raise BedNotConnectedError("morpheus_gatt")
    roles = services[0].characteristics
    writers = [char for char in roles if char.uuid.lower() == NORDIC_UART_WRITE_CHAR_UUID]
    notifiers = [char for char in roles if char.uuid.lower() == NORDIC_UART_READ_CHAR_UUID]
    if len(writers) != 1 or len(notifiers) != 1:
        raise BedNotConnectedError("morpheus_gatt")
    (write,), (notify,) = writers, notifiers
    if (
        "write-without-response" not in write.properties
        or not {"notify", "indicate"}.intersection(notify.properties)
        or table.get_characteristic(write.handle) is not write
        or table.get_characteristic(notify.handle) is not notify
    ):
        raise BedNotConnectedError("morpheus_gatt")
    return write, notify


def _massage_button_press(action: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await require_controller(controller, MorpheusController)._massage(action)

    return press


def _save_press(action: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await require_controller(controller, MorpheusController)._save(action)

    return press


class MorpheusController(OkinUartController):
    """Run the shipped selector 1 on its confirmed physical receiver."""

    gatt_error_key = "morpheus_gatt"
    refresh_ms = app.REFRESH_MS
    release_ms = app.RELEASE_MS
    stop_frame = app.STOP
    settle_writes = True
    write_timeout = 5.0
    require_movement_write = True
    respect_lease_deadline = True
    pace_from_submission = True
    _generation: int | None = None
    _alarm_reply: asyncio.Future[None] | None = None
    _reported_alarm: app.AlarmStatus | None = None
    _prepared_disable: _PreparedDisable | None = None
    _alarm_revision: int = 0

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
        return qualify_receiver(
            client,
            self._coordinator.address,
            self._coordinator.entry.data.get(CONF_MORPHEUS_RECEIVER),
        )

    def _is_current(self, link: Link) -> bool:
        return (
            super()._is_current(link)
            and self._generation == self._coordinator.connection_generation
            and app.receiver_confirmed(self._coordinator.address, link.client.address)
        )

    def on_disconnect(self) -> None:
        self._generation = None
        self._reported_alarm = None
        self._prepared_disable = None
        if self._alarm_reply is not None:
            self._alarm_reply.cancel()
        super().on_disconnect()

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        return False

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.HELD_CONTROLS)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.HELD_CONTROLS:
            raise self.not_supported(control)
        if (
            control in app.PRESETS
            and control != "flat"
            and duration_ms + app.RELEASE_MS >= app.MEMORY_TOAST_MS
        ):
            raise invalid("morpheus_preset_hold")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control in app.MOTION:
            duration_ms = self.leased_hold_ms(duration_ms)
        await self._held(app.control_frame(app.HELD_CONTROLS[control]), duration_ms)

    async def _move(self, control: str) -> None:
        await self.hold_control(
            control, min(60000, self.motor_pulse_settings()[0] * app.REFRESH_MS)
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up",
                    f"{spec.key}_down",
                    release_button_key=_RELEASE_BUTTON,
                    press_hold_ms=None,
                    stop_scope="side",
                ),
            )
            for spec in super().motor_control_specs
            if spec.key in app.MOTORS
        )

    async def move_head_up(self) -> None:
        await self._move("back_up")

    async def move_head_down(self) -> None:
        await self._move("back_down")

    async def move_feet_up(self) -> None:
        await self._move("legs_up")

    async def move_feet_down(self) -> None:
        await self._move("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = OkinUartController.stop_all
    move_back_stop = OkinUartController.stop_all
    move_feet_stop = OkinUartController.stop_all
    move_legs_stop = OkinUartController.stop_all

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset({_MEMORY_SAVE_BUTTON})

    async def _tap(self, action: str) -> None:
        await self._held(app.control_frame(action), app.REFRESH_MS, single=True)

    async def preset_flat(self) -> None:
        await self._tap("Flat")

    async def preset_zero_g(self) -> None:
        await self._tap("Zero gravity")

    async def preset_anti_snore(self) -> None:
        await self._tap("Anti-snore")

    async def preset_reading(self) -> None:
        await self._tap("Reading")

    async def preset_tv(self) -> None:
        await self._tap("TV")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._tap("Memory 1")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save("Memory 1")

    async def _save(self, action: str) -> None:
        await self._held(app.control_frame(action), app.MEMORY_HOLD_MS)

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self._tap("Toggle under-bed light")

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    async def massage_toggle(self) -> None:
        await self._massage("Toggle massage")

    async def massage_intensity_up(self) -> None:
        await self._massage("Increase massage intensity")

    async def massage_intensity_down(self) -> None:
        await self._massage("Decrease massage intensity")

    async def _massage(self, action: str) -> None:
        await self._send_sequence(
            self._live(),
            (
                (0, app.control_frame(action), True),
                *((ms, app.MASSAGE_QUERY, False) for ms in app.MASSAGE_QUERY_OFFSETS_MS),
            ),
            self._coordinator.cancel_command,
        )

    async def _send_sequence(
        self,
        link: Link,
        schedule: tuple[tuple[int, bytes, bool], ...],
        cancel: asyncio.Event,
        *,
        before_first_write: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        for ms, frame, track in schedule:
            if await _wait(cancel, start + ms / 1000 - loop.time()):
                if track:
                    note_frame_skipped()
                return
            await self._write(link, frame, cancel, track=track, before_send=before_first_write)
            before_first_write = None

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._generation = self._coordinator.connection_generation
        await session.async_start_notify()
        await self._send_sequence(
            self._live(),
            (
                (0, app.clock_frame(dt_util.now()), False),
                (app.STARTUP_MASSAGE_QUERY_MS, app.MASSAGE_QUERY, False),
                (app.CLOCK_REPEAT_MS, app.MASSAGE_QUERY, False),
            ),
            asyncio.Event(),
        )

    async def sync_clock(self) -> None:
        frame = app.clock_frame(dt_util.now())
        await self._send_sequence(
            self._live(),
            ((0, frame, True), (app.CLOCK_REPEAT_MS, frame, True)),
            self._coordinator.cancel_command,
        )

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        parser = app.StatusParser()

        def receive(data: bytes) -> None:
            report = parser.feed(data)
            if isinstance(report, app.MassageStatus):
                self.forward_controller_state_updates(
                    MASSAGE_ACTIVE(report.active),
                    MASSAGE_INTENSITY(report.intensity),
                    MASSAGE_MODE(report.mode),
                    MASSAGE_TIMER_MINUTES(report.timer_minutes),
                )
            elif isinstance(report, app.AlarmStatus):
                if self._reported_alarm != report:
                    self._reported_alarm = report
                    self._alarm_revision += 1
                    self._prepared_disable = None
                if self._alarm_reply is not None and not self._alarm_reply.done():
                    self._alarm_reply.set_result(None)
                alarm_time = (
                    f"{report.hour:02d}:{report.minute:02d}"
                    if report.enabled and report.hour < 24 and report.minute < 60
                    else None
                )
                self.forward_controller_state_updates(
                    ALARM_ENABLED(report.enabled),
                    ALARM_TIME(alarm_time),
                    ALARM_WEEKDAYS(report.weekdays),
                    ALARM_WAKE_ACTION(_WAKE_BY_CODE.get(report.wake_code)),
                )

        return receive

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=tuple(app.WAKE_CODES), weekdays=True, resource="*", live_check=True
        )

    async def _read_alarm(self, link: Link, cancel: asyncio.Event) -> app.AlarmStatus | None:
        reply: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        until_cancelled = asyncio.create_task(cancel.wait())
        try:
            await self._write(
                link,
                app.ALARM_QUERY,
                cancel,
                on_submit=lambda: setattr(self, "_alarm_reply", reply),
                track=False,
            )
            done, _ = await asyncio.wait(
                (reply, until_cancelled),
                timeout=_ALARM_REPLY_TIMEOUT,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            if self._alarm_reply is reply:
                self._alarm_reply = None
            until_cancelled.cancel()
            reply.cancel()
            await asyncio.gather(until_cancelled, return_exceptions=True)
        if cancel.is_set():
            return None
        self._live(link)
        if reply not in done or reply.cancelled():
            raise invalid("morpheus_alarm_unavailable")
        # The first reply wakes the query. Further replies can still replace the record.
        return self._reported_alarm

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            return
        self._prepared_disable = None
        link, cancel = self._live(), self._coordinator.cancel_command
        report = await self._read_alarm(link, cancel)
        if report is None:
            return
        if report.wake_code not in _WAKE_BY_CODE or report.hour >= 24 or report.minute >= 60:
            raise invalid("morpheus_alarm_unavailable")
        self._prepared_disable = _PreparedDisable(
            link, report, (report.record_id, self._alarm_revision)
        )

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        prepared = self._prepared_disable
        if not alarm.enabled and prepared is not None and self._is_current(prepared.link):
            return prepared.identity
        return None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        revision = None
        if alarm.enabled:
            mask = app.alarm_repeat(alarm.weekdays)
            action, hour, minute = alarm.wake_action, alarm.hour, alarm.minute
        else:
            prepared = self._prepared_disable
            if (
                prepared is None
                or prepared.link is not link
                or prepared.identity != alarm.record_identity
            ):
                raise invalid("morpheus_alarm_unavailable")
            report = prepared.record
            mask = max(app.ALARM_ONCE, report.repeat)
            action, hour, minute = _WAKE_BY_CODE[report.wake_code], report.hour, report.minute
            revision = prepared.identity[1]
        self._prepared_disable = None
        frame = app.alarm_frame(
            mask, action, hour, minute, enabled=alarm.enabled, now=alarm.reference_time
        )

        admit = ALARM_WRITE_ADMISSION.get()

        def check_first_setting() -> None:
            try:
                if revision is not None and revision != self._alarm_revision:
                    raise invalid("morpheus_alarm_unavailable")
                if admit is not None:
                    admit()
            except Exception:
                note_frame_skipped()
                raise

        await self._send_sequence(
            link,
            tuple(
                (ms, frame if setting else app.ALARM_QUERY, setting)
                for ms, setting in app.ALARM_SCHEDULE
            ),
            cancel,
            before_first_write=(
                check_first_setting if revision is not None or admit is not None else None
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            save_button(
                _MEMORY_SAVE_BUTTON,
                "Save memory 1",
                lambda c: c.program_memory(1),
                icon="mdi:content-save",
                scheduler_resource="*",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmed_press_fn=lambda c: c.program_memory_confirmed(1),
            ),
            *(
                massage_button(
                    f"morpheus_{key}", label, _massage_button_press(label), scheduler_resource="*"
                )
                for key, label in (
                    ("massage_timer", "Cycle massage timer"),
                    ("massage_mode_next", "Next massage mode"),
                    ("massage_mode_previous", "Previous massage mode"),
                )
            ),
            *(
                save_button(
                    f"morpheus_save_{preset}",
                    f"Save {label}",
                    _save_press(label),
                    scheduler_resource="*",
                    enforce_confirmation=True,
                    confirmed_press_fn=_save_press(label),
                )
                for preset, label in app.PRESETS.items()
                if preset not in ("flat", "memory_1")
            ),
            ControllerButtonSpec(
                "morpheus_reset_memory",
                "Reset saved positions",
                _save_press("Reset memory chord"),
                translation_key="morpheus_reset_memory",
                scheduler_resource="*",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmed_press_fn=_save_press("Reset memory chord"),
                card=CARD_PRESET_SAVE,
            ),
            *(
                ControllerButtonSpec(
                    f"morpheus_refresh_{kind}",
                    label,
                    lambda c, f=frame: c.write_command(f),
                    translation_key=f"morpheus_refresh_{kind}",
                    scheduler_resource="*",
                    diagnostic=True,
                )
                for kind, label, frame in (
                    ("massage", "Refresh massage", app.MASSAGE_QUERY),
                    ("alarm", "Refresh alarm", app.ALARM_QUERY),
                )
            ),
            ControllerButtonSpec(
                _RELEASE_BUTTON,
                "Release held control",
                lambda c: c.stop_all(),
                translation_key=_RELEASE_BUTTON,
                scheduler_resource="*",
                release_only=True,
                card=CARD_HIDDEN,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE_TIMER
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "morpheus_massage_active",
                "morpheus_massage_active",
                MASSAGE_ACTIVE,
                "mdi:vibrate",
                attribute_keys=(MASSAGE_INTENSITY, MASSAGE_MODE),
                entity_registry_enabled_default=True,
                card=CARD_MASSAGE,
                entity_category=None,
            ),
            ControllerStateBinarySensorSpec(
                "morpheus_alarm_enabled",
                "morpheus_alarm_enabled",
                ALARM_ENABLED,
                "mdi:alarm",
                attribute_keys=(ALARM_TIME, ALARM_WEEKDAYS, ALARM_WAKE_ACTION),
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
                entity_category=None,
            ),
        )


async def build_controller(ctx: BuildContext) -> MorpheusController:
    if not app.receiver_confirmed(ctx.coordinator.address, ctx.data.get(CONF_MORPHEUS_RECEIVER)):
        raise BedNotConnectedError("morpheus_receiver")
    return MorpheusController(ctx.coordinator)
