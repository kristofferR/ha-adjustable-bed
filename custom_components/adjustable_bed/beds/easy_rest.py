"""Address-bound Easy Rest receiver controls on the Okin UART runtime."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
)
from ..codec import okin_5a, okin_cb37
from ..codec.okin_nframe import frame40
from ..command_scheduler import note_frame_skipped
from ..const import DEVICE_INFO_CHARS, DEVICE_INFO_SERVICE_UUID
from ..errors import BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import easy_rest as app
from ..profiles.easy_rest import Receiver
from ..profiles.easy_rest_feedback import cb25_feedback, cb37_feedback
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    StateKey,
    massage_intensity,
)
from .base import require_controller
from .cancellation import cancellable
from .catalog_buttons import massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .okin_uart import Link, PeriodicOkinUartController, _wait
from .uart_roles import gatt_roles

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .base import BedController
    from .lifecycle import ControllerSession

ALARM_TIME: Final = StateKey[str | None]("easy_rest_alarm_time")
ALARM_ENABLED: Final = StateKey[bool]("easy_rest_alarm_enabled")
_LOGGER = logging.getLogger(__name__)
_ALARM: Final = AlarmCapability(
    wake_actions=tuple(app.WAKE_ACTIONS), confirm_actions=frozenset({"zero_g", "memory_1"}),
)


@dataclass(frozen=True, slots=True)
class ReceiverLink(Link):
    receiver: Receiver
    software: BleakGATTCharacteristic | None = None
    manufacturer: BleakGATTCharacteristic | None = None


def resolve_receiver(hass: HomeAssistant, address: str, client: BleakClient) -> ReceiverLink:
    """Verify the selected peer's advertisement and its connected UART roles."""
    address = address.upper()
    if not client.is_connected or client.address.upper() != address:
        raise BedNotConnectedError("easy_rest_receiver")
    observations = (
        bluetooth.async_last_service_info(hass, address, connectable=True),
        bluetooth.async_last_service_info(hass, address, connectable=False),
    )
    now = advertisement_time_marker()
    advertisement = max(
        (
            info for info in observations
            if info is not None
            and info.address.upper() == address
            and info.device.address.upper() == address
            and 0 <= now - info.time <= MAX_ADVERTISEMENT_AGE_SECONDS
        ),
        key=lambda info: info.time,
        default=None,
    )
    if advertisement is None or advertisement.rssi <= RSSI_INVALIDATED:
        raise BedNotConnectedError("easy_rest_receiver")
    receiver = app.advertised_receiver(advertisement)
    roles = gatt_roles(client.services)
    if receiver is None or roles is None:
        raise BedNotConnectedError("easy_rest_receiver")
    if not receiver.cb25:
        return ReceiverLink(client, *roles, receiver)
    device_info = client.services.get_service(DEVICE_INFO_SERVICE_UUID)
    if device_info is None:
        raise BedNotConnectedError("easy_rest_receiver")
    software = device_info.get_characteristic(DEVICE_INFO_CHARS["software_revision"])
    if software is None:
        raise BedNotConnectedError("easy_rest_receiver")
    manufacturer = device_info.get_characteristic(DEVICE_INFO_CHARS["manufacturer_name"])
    return ReceiverLink(client, *roles, receiver, software, manufacturer)


def _tap(control: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await controller.hold_control(control, app.TAP_MS)

    return press


class EasyRestController(PeriodicOkinUartController):
    """One periodic sender, bound to the admitted connection generation."""

    refresh_ms = app.TICK_MS
    stop_frame = frame40(app.STOP)
    require_movement_write = True
    require_subscription_for_writes = True
    skip_busy_ticks = True
    release_unwritten_hold = True
    respect_lease_deadline = True
    _link_generation: int | None = None

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._receiver = Receiver.DOT
        self._star = False
        self._box_version = 0
        self._configuration_retry: asyncio.Task[None] | None = None
        self._massage_reported = asyncio.Event()
        self._status: app.BedStatus = {}

    def _use_dialect(self, *, star: bool) -> None:
        receiver = self._receiver
        self.stop_frame = app.stop_frame(receiver, star)
        self.position_frames = frozenset(
            {app.flat_frame(receiver, star), *(frame40(key) for key in app.PRESETS.values())}
        )
        self.motor_frames = frozenset(
            app.movement_frame(receiver, star, control) for control in self.held_control_options
        )
        # The app's library has an interrupt command, but nothing in the app sends it. On
        # CB37 STOP is a command of its own, and a motor key runs on until it arrives.
        taps = receiver not in (Receiver.CB37, Receiver.ELEVATE)
        self.tap_frame = app.movement_frame(receiver, star, "head_up") if taps else None

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError("easy_rest_receiver")
        link = resolve_receiver(self._coordinator.hass, self._coordinator.address, client)
        self._receiver = link.receiver
        self._use_dialect(star=False)
        self._link = link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link_generation = self._coordinator.connection_generation
        await super().async_on_connect(session)
        self._phase = asyncio.get_running_loop().time()
        link = self._live()
        assert isinstance(link, ReceiverLink)
        if link.receiver.cb25:
            self._star = (await self._read_text(link, link.manufacturer, timeout=1)).lower() == "star"
            self._use_dialect(star=self._star)
            if self._star:
                await self._send_frame(link, okin_5a.WAKE, asyncio.Event(), track=False)
            version = await self._read_text(link, link.software, timeout=5)
            if version:
                self._status["software_version"] = version
                if match := re.fullmatch(r"[+-]?(?:(0[xX])[0-9a-fA-F]+|[0-9]+)", version.strip()):
                    self._box_version = int(match[0], 16 if match[1] else 10)
            await self._send_frame(link, self._clock_frame(), asyncio.Event(), track=False)
        elif link.receiver == Receiver.CB37:
            for frame in (okin_cb37.QUERY_CONFIG, self._clock_frame(), okin_cb37.QUERY_SOFTWARE):
                await self._send_frame(link, frame, asyncio.Event(), track=False)
            if "configuration_pages" not in self._status:
                self._configuration_retry = asyncio.create_task(self._retry_configuration(link))
        elif link.receiver == Receiver.ELEVATE:
            await self._send_frame(link, okin_5a.WAKE, asyncio.Event(), track=False)

    async def _read_text(
        self, link: Link, characteristic: BleakGATTCharacteristic | None, *, timeout: float,
    ) -> str:
        if characteristic is None:
            return ""
        try:
            async with asyncio.timeout(timeout), self._ble_lock:
                self._live(link)
                data = await link.client.read_gatt_char(characteristic)
        except (BleakError, ConnectionError, TimeoutError):
            return ""
        self._live(link)
        return bytes(data).decode("latin-1")

    async def _retry_configuration(self, link: Link) -> None:
        await asyncio.sleep(12)
        if self._is_current(link) and "configuration_pages" not in self._status:
            try:
                await self._send_frame(link, okin_cb37.QUERY_CONFIG, asyncio.Event(), track=False)
            except (BedNotConnectedError, BleakError, ConnectionError, TimeoutError):
                _LOGGER.debug("Easy Rest configuration retry failed", exc_info=True)

    def on_disconnect(self) -> None:
        self._link_generation = None
        if self._configuration_retry is not None:
            self._configuration_retry.cancel()
            self._configuration_retry = None
        self._star = False
        self._box_version = 0
        self._massage_reported.set()
        self._massage_reported = asyncio.Event()
        self._status = {}
        super().on_disconnect()
        if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is not None:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        status = self._status
        receiver = self._receiver
        loop = asyncio.get_running_loop()
        last: bytes | None = None
        last_at = 0.0

        def receive(data: bytes) -> None:
            nonlocal last, last_at
            now = loop.time()
            duplicate = data == last and now - last_at < 0.2
            if not duplicate:
                last, last_at = data, now
            if receiver.cb25:
                report = cb25_feedback(receiver, self._box_version, data, duplicate_base=duplicate)
            elif receiver == Receiver.CB37:
                report = cb37_feedback(data)
            elif receiver == Receiver.DOT and not duplicate:
                report = app.status_fields(data)
            else:
                return
            if "alarm_slots" in report:
                report["alarm_slots"] = status.get("alarm_slots", {}) | report["alarm_slots"]
            if "configuration_pages" in report:
                report["configuration_pages"] = status.get("configuration_pages", {}) | report["configuration_pages"]
            status.update(report)
            if "under_bed_light_on" in report:
                self.forward_controller_state_updates(
                    UNDER_BED_LIGHTS_ON(report["under_bed_light_on"]),
                )
            if "massage" in report:
                massage = report["massage"]
                self._massage_reported.set()
                self.forward_controller_state_updates(
                    MASSAGE_ACTIVE(massage["working"]),
                    MASSAGE_TIMER_MINUTES(massage["timer_index"] * 10),
                    MASSAGE_PATTERN(massage["mode"]),
                    massage_intensity("head")(massage["head_intensity"]),
                    massage_intensity("foot")(massage["foot_intensity"]),
                )
            if "alarm" in report:
                alarm = report["alarm"]
                hour, minute = alarm["hour"], alarm["minute"]
                self.forward_controller_state_updates(
                    ALARM_TIME(f"{hour:02}:{minute:02}" if hour < 24 and minute < 60 else None),
                    ALARM_ENABLED(alarm["enabled"]),
                )

        return receive

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return dict(self._status)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._receiver == Receiver.ELEVATE:
            return ()
        specs = (
            ControllerButtonSpec(
                "easy_rest_status_refresh", "Refresh bed status",
                lambda ctrl: ctrl.async_refresh_diagnostics(), "mdi:refresh",
                cancel_movement=False, combine_sides=False, diagnostic=True, inspection=True,
            ),
        )
        if self.supports_massage:
            specs += (massage_button(
                "easy_rest_massage_timer", "Cycle massage timer",
                lambda ctrl: require_controller(ctrl, EasyRestController)._massage("timer"),
            ),)
        if self.supports_memory_programming:
            specs += tuple(
                save_button(
                    f"easy_rest_save_{key}", label,
                    lambda ctrl, preset=key: require_controller(ctrl, EasyRestController)._save(preset),
                    scheduler_resource="*",
                )
                for key, label in app.PRESET_SAVE_LABELS.items()
            )
        return specs

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self.alarm_capability is None:
            return ()
        return (ControllerStateSensorSpec(
            ALARM_TIME, ALARM_TIME, ALARM_TIME, "mdi:alarm",
            attribute_keys=(ALARM_ENABLED,), entity_category=None,
            entity_registry_enabled_default=True,
        ),)

    async def _send_frame(
        self, link: Link, frame: bytes, cancel: asyncio.Event, *,
        track: bool = True, on_submit: Callable[[], None] | None = None,
    ) -> bool:
        loop = asyncio.get_running_loop()
        while not await _wait(cancel, self._tick_delay(loop.time())):
            if await self._write(
                link, frame, cancel, track=track, on_submit=on_submit, skip_if_busy=True,
            ):
                return True
        if track:
            note_frame_skipped()
        return False

    async def async_refresh_diagnostics(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if self._receiver == Receiver.CB37:
            for query in (okin_cb37.QUERY_CONFIG, okin_cb37.QUERY_SOFTWARE):
                await self._send_frame(link, query, cancel)
        if self.supports_massage:
            await self._send_frame(link, app.massage_query(self._star), cancel)
        if self.alarm_capability is not None:
            await self._send_frame(link, app.alarm_query(self._receiver, self._star), cancel)

    @property
    def supports_clock_sync(self) -> bool:
        return self._receiver.normal_alarm

    def _clock_frame(self) -> bytes:
        return app.clock_frame(
            dt_util.now(), self._receiver, star=self._star, version=self._box_version,
        )

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise self.not_supported("sync_clock")
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._send_frame(link, self._clock_frame(), cancel)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return _ALARM if self._receiver.normal_alarm else None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise self.not_supported("set_alarm")
        link, cancel = self._live(), self._coordinator.cancel_command
        if alarm.enabled and self._receiver != Receiver.CB37:
            await self._send_frame(link, self._clock_frame(), cancel, track=False)
        frame = app.alarm_frame(alarm, self._status.get("alarm"), self._receiver)
        if await self._send_frame(link, frame, cancel):
            query = app.alarm_query(self._receiver, self._star)
            for _ in range(1 if self._receiver == Receiver.DOT else 3):
                if not await self._send_frame(link, query, cancel, track=False):
                    break

    def _is_current(self, link: Link) -> bool:
        return (
            self._link_generation == self._coordinator.connection_generation
            and link.client.address.upper() == self._coordinator.address.upper()
            and super()._is_current(link)
        )

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        # A pair must not close the link under a Stop that still has a position to end.
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        if self._receiver == Receiver.CB37:
            return ExecutionCapabilities(hold="latched")
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.ELEVATE_MOVEMENT if self._receiver == Receiver.ELEVATE else app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= 60000:
            raise invalid("easy_rest_hold_duration")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        single = self._receiver == Receiver.CB37
        await self._held(
            app.movement_frame(self._receiver, self._star, control),
            self.leased_hold_ms(duration_ms), single=single, wait_for_release_after_write=single,
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = []
        for key, control, max_angle in (
            ("back", "head", 68),
            ("legs", "foot", 45),
            ("both", "head_foot", 68),
            ("lumbar", "lumbar", 68),
        ):
            if key == "lumbar" and not self.has_lumbar_support:
                continue
            if key == "both" and self._receiver == Receiver.CB37:
                continue
            up, down = f"{control}_up", f"{control}_down"
            specs.append(MotorControlSpec(
                key, key, _tap(up), _tap(down), lambda ctrl: ctrl.stop_all(),
                max_angle=max_angle,
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
            ))
        return tuple(specs)

    @property
    def has_lumbar_support(self) -> bool:
        return self._receiver != Receiver.ELEVATE

    @property
    def memory_slot_count(self) -> int:
        return int(self.supports_memory_presets)

    @property
    def supports_memory_presets(self) -> bool:
        return self._receiver == Receiver.DOT

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.supports_memory_presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.supports_memory_presets

    @property
    def supports_preset_tv(self) -> bool:
        return self.supports_memory_presets

    @property
    def supports_preset_reading(self) -> bool:
        return self.supports_memory_presets

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("foot_up", app.TAP_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("foot_down", app.TAP_MS)

    async def move_lumbar_up(self) -> None:
        await self.hold_control("lumbar_up", app.TAP_MS)

    async def move_lumbar_down(self) -> None:
        await self.hold_control("lumbar_down", app.TAP_MS)

    move_lumbar_stop = PeriodicOkinUartController.stop_all

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = PeriodicOkinUartController.stop_all

    async def preset_flat(self) -> None:
        # Allow one more sender tick if the first is busy.
        copies = 3 if self._receiver.cb25 else 1
        await self._held(
            app.flat_frame(self._receiver, self._star),
            app.TAP_MS + copies * app.TICK_MS, max_writes=copies,
        )

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._recall("memory_1")

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save("memory_1")

    async def _save(self, preset: str) -> None:
        if not self.supports_memory_programming:
            raise self.not_supported(preset)
        cancel = self._coordinator.cancel_command
        await self._held(
            frame40(app.PRESETS[preset]), app.PRESET_HOLD_MS,
            max_writes=app.PRESET_ATTEMPTS, save_ms=app.PRESET_ATTEMPTS * app.TICK_MS,
        )
        self._position_saved(cancel)

    async def _recall(self, preset: str) -> None:
        if not self.supports_memory_presets:
            raise self.not_supported(preset)
        await self._held(frame40(app.PRESETS[preset]), app.TAP_MS)

    async def preset_zero_g(self) -> None:
        await self._recall("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._recall("anti_snore")

    async def preset_reading(self) -> None:
        await self._recall("reading")

    async def preset_tv(self) -> None:
        await self._recall("tv")

    @property
    def supports_lights(self) -> bool:
        return self._receiver == Receiver.DOT

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return self.supports_lights

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("lights")
        link, cancel = self._live(), self._coordinator.cancel_command
        submitted = False

        def invalidate_light() -> None:
            nonlocal submitted
            submitted = True
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        async def release() -> None:
            if submitted:
                await self._release(link)

        async with self.releasing(release):
            if await self._send_frame(link, frame40(app.LIGHT_TOGGLE), cancel, on_submit=invalidate_light):
                await self._send_frame(link, app.STATUS_QUERIES[0], cancel, track=False)

    async def _apply_light_toggle(self, on: bool) -> None:
        await self.lights_toggle()

    @property
    def supports_massage(self) -> bool:
        return self._receiver.basic_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def reports_massage_state(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    async def _massage(self, control: str) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        link, cancel = self._live(), self._coordinator.cancel_command
        query = app.massage_query(self._star)
        if self._receiver == Receiver.DOT:
            if await self._send_frame(link, frame40(app.MASSAGE_KEYS[control]), cancel):
                await self._send_frame(link, query, cancel, track=False)
            return
        report = self._status.get("massage")
        if self._star and control == "timer" and report is None:
            # A release-mode link can be fresh when the timer button is pressed.
            ready = self._massage_reported
            if not await self._send_frame(link, query, cancel, track=False):
                note_frame_skipped()
                return
            try:
                async with asyncio.timeout(0.5):
                    await cancellable(ready.wait(), cancel)
            except TimeoutError:
                note_frame_skipped()
                return
            self._live(link)
            report = self._status.get("massage")
        frames = app.cb25_massage_frames(
            self._star, control, bool(report and report["working"]),
            self._status.get("massage_seconds", 0),
        )
        if not frames:
            note_frame_skipped()
            await self._send_frame(link, query, cancel, track=False)
            return
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if submitted:
                await self._release(link)

        async with self.releasing(release):
            for frame in frames:
                if not await self._send_frame(link, frame, cancel, on_submit=mark_submitted):
                    return
        await self._send_frame(link, query, cancel, track=False)

    async def massage_head_up(self) -> None:
        await self._massage("head")

    async def massage_foot_up(self) -> None:
        await self._massage("foot")

    async def massage_mode_step(self) -> None:
        await self._massage("mode")
