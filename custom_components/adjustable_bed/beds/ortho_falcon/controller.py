"""Ortho Falcon and Ortho Titan controls over the Keeson codec."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import keeson as codec
from ...command_scheduler import current_command_context, note_frame_skipped, recheck_next_frame
from ...const import BED_TYPE_ORTHO_TITAN_10
from ...errors import BedNotConnectedError
from ...profiles import ortho_falcon as app
from ...profiles.keeson import KeesonProfile, encode
from ..base import BedController, ProfileExecution, require_controller
from ..cancellation import settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from . import state

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool
    assembler: codec.FalconAssembler
    ready: bool = False


def select_roles(
    client: BleakClient,
    *,
    address: str | None = None,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Resolve the endpoints both the setup probe and runtime require."""
    if not client.is_connected:
        raise BedNotConnectedError
    if address is not None and client.address.casefold() != address.casefold():
        raise BedNotConnectedError("ortho_titan_10_address")

    def role(service_uuid: str, char_uuid: str) -> BleakGATTCharacteristic | None:
        if address is None:
            service = client.services.get_service(service_uuid)
            return service.get_characteristic(char_uuid) if service else None
        services = [service for service in client.services if service.uuid == service_uuid]
        if len(services) != 1:
            return None
        matches = [char for char in services[0].characteristics if char.uuid == char_uuid]
        return matches[0] if len(matches) == 1 else None

    write = role(codec.JALON_WRITE_SERVICE, codec.JALON_WRITE)
    notify = role(codec.JALON_NOTIFY_SERVICE, codec.JALON_NOTIFY)
    if (
        write is None
        or not {"write", "write-without-response"}.intersection(write.properties)
        or notify is None
        or not {"notify", "indicate"}.intersection(notify.properties)
    ):
        raise BedNotConnectedError("ortho_falcon_gatt")
    return write, notify


class OrthoFalconController(ProfileExecution[KeesonProfile], BedController):
    """Drive a single receiver using the selected app's fixed layout."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, app_key: str) -> None:
        super().__init__(coordinator)
        self._app = app.PROFILES[app_key]
        self.profile = self._app.wire
        self._held_presets = self._app.held_presets
        self._link: _Link | None = None
        self._status: codec.JalonStatus | None = None
        self._massage: codec.FalconMassage | None = None
        self._alarm: codec.FalconAlarm | None = None

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.JALON_WRITE

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        self.on_disconnect()
        address = self._coordinator.address if self.profile.key == BED_TYPE_ORTHO_TITAN_10 else None
        write, notify = select_roles(client, address=address)
        self._link = _Link(
            session,
            client,
            write,
            notify,
            "write" in write.properties,
            codec.FalconAssembler(self._app.report_mode),
        )
        await session.async_start_notify()

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and link.session.is_current()

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready or not self._is_current(link):
            raise BedNotConnectedError
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError
        async with self._ble_lock:
            if not self._is_current(link):
                raise BedNotConnectedError
            if link.ready:
                return
            try:
                await link.client.start_notify(
                    link.notify, lambda sender, data: self._receive(link, sender, bytes(data))
                )
            except BaseException:
                if self._is_current(link):
                    self._retire_subscription(link)
                raise
            if not self._is_current(link):
                raise BedNotConnectedError
            link.ready = True

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            self._clear_reported_state()

    def _clear_reported_state(self) -> None:
        self._status = self._massage = self._alarm = None
        self.forward_controller_state_updates(*state.CLEARED)

    def _retire_subscription(self, link: _Link) -> None:
        self._link = replace(
            link,
            ready=False,
            assembler=codec.FalconAssembler(self._app.report_mode),
        )
        self._clear_reported_state()

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link = self._link
            if link is None or not self._is_current(link):
                return
            # A failed disconnect can restart notifications on this same GATT.
            # Replace the callback owner while keeping the discovered roles.
            self._retire_subscription(link)
            if link.ready:
                await link.client.stop_notify(link.notify)

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        *,
        count: int = 1,
        delay_ms: int = 0,
        cancel_event: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        def check_session() -> None:
            if not link.ready or not self._is_current(link):
                note_frame_skipped()
                raise BedNotConnectedError

        check_session()
        await self._write_gatt_with_retry(
            codec.JALON_WRITE,
            frame,
            repeat_count=count,
            repeat_delay_ms=delay_ms,
            cancel_event=cancel_event,
            response=link.response,
            wall_clock_pacing=True,
            characteristic=link.write,
            expected_client=link.client,
            before_write=check_session,
            settle_write=True,
            write_timeout=2,
            on_submit=on_submit,
        )

    async def _write_redundant(
        self,
        link: _Link,
        frame: bytes,
        count: int,
        *,
        cancel_event: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        failure: BleakError | TimeoutError | None = None
        for _ in range(count):
            try:
                await self._write(link, frame, cancel_event=cancel_event, on_submit=on_submit)
            except (BleakError, TimeoutError) as error:
                # A transient failure still leaves the other attempt useful on
                # the original session. Preserve the first failure for the caller.
                if not self._is_current(link):
                    raise
                if failure is None:
                    failure = error
                else:
                    failure.add_note(f"Another attempt failed: {error}")
        if failure is not None:
            raise failure

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write(
            self._ready_link(),
            command,
            count=repeat_count,
            delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    async def _move(self, word: int) -> None:
        link = self._ready_link()
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        try:
            await self._write(
                link,
                encode(self.profile, word),
                count=self.leased_hold_refreshes(app.REFRESH_MS)
                or self._coordinator.motor_pulse_count,
                delay_ms=app.REFRESH_MS,
                on_submit=mark_submitted,
            )
        finally:
            if submitted:
                if self._is_current(link):
                    await settled(self._release_movement(link), eager_start=True)
                else:
                    note_frame_skipped()

    async def _release_movement(self, link: _Link) -> None:
        await self._write_redundant(
            link,
            encode(self.profile, codec.RELEASE),
            len(self.profile.release.steps),
            cancel_event=asyncio.Event(),
        )
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        await self._release_movement(self._ready_link())

    async def move_head_up(self) -> None:
        await self._move(codec.HEAD_UP)

    async def move_head_down(self) -> None:
        await self._move(codec.HEAD_DOWN)

    async def move_feet_up(self) -> None:
        await self._move(codec.FOOT_UP)

    async def move_feet_down(self) -> None:
        await self._move(codec.FOOT_DOWN)

    async def move_lumbar_up(self) -> None:
        if not self.has_lumbar_support:
            return await super().move_lumbar_up()
        await self._move(codec.LUMBAR_UP)

    async def move_lumbar_down(self) -> None:
        if not self.has_lumbar_support:
            return await super().move_lumbar_down()
        await self._move(codec.LUMBAR_DOWN)

    async def move_lumbar_stop(self) -> None:
        if not self.has_lumbar_support:
            return await super().move_lumbar_stop()
        await self.stop_all()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    @property
    def has_lumbar_support(self) -> bool:
        return self.profile.lumbar

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        axes = (
            MotorControlSpec(
                "back",
                "head",
                lambda ctrl: ctrl.move_head_up(),
                lambda ctrl: ctrl.move_head_down(),
                lambda ctrl: ctrl.move_head_stop(),
            ),
            MotorControlSpec(
                "legs",
                "feet",
                lambda ctrl: ctrl.move_feet_up(),
                lambda ctrl: ctrl.move_feet_down(),
                lambda ctrl: ctrl.move_feet_stop(),
                max_angle=45,
            ),
        )
        if not self.has_lumbar_support:
            return axes
        return (
            *axes,
            MotorControlSpec(
                "lumbar",
                "lumbar",
                lambda ctrl: ctrl.move_lumbar_up(),
                lambda ctrl: ctrl.move_lumbar_down(),
                lambda ctrl: ctrl.move_lumbar_stop(),
                max_angle=30,
            ),
        )

    async def _tap(self, word: int) -> None:
        await self.write_command(encode(self.profile, word))

    async def preset_flat(self) -> None:
        await self._tap(self.profile.presets["flat"])

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots

    async def preset_zero_g(self) -> None:
        await self._tap(self.profile.presets["zero_g"])

    async def preset_reading(self) -> None:
        await self._tap(self.profile.presets["reading"])

    async def preset_anti_snore(self) -> None:
        await self._tap(self.profile.presets["anti_snore"])

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._tap(self.profile.memory[memory_num])

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError("The preset gesture has no verified save operation")

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if (
            key.startswith("preset_")
            and (preset := key.removeprefix("preset_")) in self._held_presets
        ):
            return ControllerHoldSpec(preset)
        return None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._held_presets)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._held_presets:
            raise self.not_supported("holding this preset")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration_ms = min(app.PRESET_LIMIT_MS, self.leased_hold_ms(duration_ms))
        timeout = asyncio.timeout(duration_ms / 1000)
        try:
            async with timeout:
                await self.write_command(
                    encode(self.profile, self._held_presets[control]),
                    repeat_count=(duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS,
                    repeat_delay_ms=app.REFRESH_MS,
                )
        except TimeoutError:
            if not timeout.expired():
                raise

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self.validate_memory_recall(slot)
        await self.hold_control(f"memory_{slot}", hold_ms)

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        await self._tap(app.ACCESSORIES["light_toggle"])

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_wave_direction_control(self) -> bool:
        return self.profile.wave_controls

    @property
    def massage_mode_step_is_timer(self) -> bool:
        return True

    async def massage_toggle(self) -> None:
        await self._tap(app.ACCESSORIES["massage_toggle"])

    async def massage_mode_step(self) -> None:
        await self._tap(app.ACCESSORIES["massage_timer_step"])

    async def massage_head_up(self) -> None:
        await self._tap(app.ACCESSORIES["massage_head_up"])

    async def massage_head_down(self) -> None:
        await self._tap(app.ACCESSORIES["massage_head_down"])

    async def massage_foot_up(self) -> None:
        await self._tap(app.ACCESSORIES["massage_foot_up"])

    async def massage_foot_down(self) -> None:
        await self._tap(app.ACCESSORIES["massage_foot_down"])

    async def massage_wave_next(self) -> None:
        if not self.supports_massage_wave_direction_control:
            return await super().massage_wave_next()
        await self._tap(app.ACCESSORIES["massage_wave_next"])

    async def massage_wave_previous(self) -> None:
        if not self.supports_massage_wave_direction_control:
            return await super().massage_wave_previous()
        await self._tap(app.ACCESSORIES["massage_wave_previous"])

    async def press_wave(self) -> None:
        if (word := self._app.wave_word) is None:
            raise self.not_supported("massage wave")
        await self._tap(word)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(wake_actions=("massage",), resource=None)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._ready_link()
        frame = app.alarm_frame(
            alarm.reference_time, enabled=alarm.enabled, hour=alarm.hour, minute=alarm.minute
        )
        if alarm.enabled:
            await self._write(link, codec.clock(alarm.reference_time))
            await asyncio.sleep(app.ALARM_DELAY_MS / 1000)
            recheck_next_frame()

        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        try:
            await self._write_redundant(
                link, frame, 1 if alarm.enabled else app.ALARM_CLEAR_WRITES, on_submit=mark_submitted
            )
        finally:
            if submitted and self._is_current(link):
                # The app follows explicit alarm writes with one raw STOP.
                await settled(
                    self._write(link, encode(self.profile, codec.RELEASE), cancel_event=asyncio.Event()),
                    eager_start=True,
                )

    async def refresh_alarm(self) -> None:
        await self.write_command(codec.FALCON_ALARM_QUERY)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = (
            ControllerButtonSpec(
                "falcon_refresh_alarm",
                "Refresh alarm",
                lambda ctrl: require_controller(ctrl, OrthoFalconController).refresh_alarm(),
                translation_key="falcon_refresh_alarm",
                diagnostic=True,
                entity_registry_enabled_default=False,
                cancel_movement=False,
            ),
        )
        if self._app.wave_word is None:
            return buttons
        return (
            *buttons,
            ControllerButtonSpec(
                "massage_wave",
                "Wave",
                lambda ctrl: require_controller(ctrl, OrthoFalconController).press_wave(),
                icon="mdi:waveform",
                translation_key="massage_wave",
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return state.SENSORS

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return state.BINARY_SENSORS

    def _receive(self, link: _Link, sender: BleakGATTCharacteristic, data: bytes) -> None:
        if not self._is_current(link) or sender.handle != link.notify.handle:
            return
        self.forward_raw_notification(link.notify.uuid, data)
        if (packet := link.assembler.feed(data)) is None:
            return
        report = codec.parse_falcon_report(packet)
        if isinstance(report, codec.FalconAlarm):
            self._alarm = report
            self.forward_controller_state_updates(
                state.ALARM_ON(report.enabled),
                state.ALARM_TIME(
                    f"{report.hour:02d}:{report.minute:02d}"
                    if report.enabled and report.hour < 24 and report.minute < 60
                    else None
                ),
                state.ALARM_WEEKDAYS(
                    tuple(WEEKDAYS[(day - 1) % 7] for day in range(7) if report.week & (1 << day))
                ),
                state.ALARM_WAKE_ACTION(report.wake_action),
            )
            return

        self._status = codec.parse_jalon_status(packet)
        if isinstance(report, codec.FalconMassage):
            self._massage = report
            self.forward_controller_state_updates(
                state.MASSAGE_TIMER(self._status.timer_minutes),
                state.MASSAGE_ON(bool(report.head_level or report.foot_level)),
                state.MASSAGE_HEAD(min(report.head_level, 3)),
                state.MASSAGE_FOOT(min(report.foot_level, 3)),
                state.MASSAGE_WAVE(report.wave if 1 <= report.wave <= 4 else None),
            )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        status = self._status
        return {
            **super().protocol_diagnostics,
            "ubb_raw": status.light_value if status is not None else None,
            "reported_timer_bucket": status.timer_minutes if status is not None else None,
            "massage_wave_raw": self._massage.wave if self._massage is not None else None,
            "alarm_week_mask": self._alarm.week if self._alarm is not None else None,
            "alarm_kind_raw": self._alarm.kind if self._alarm is not None else None,
        }
