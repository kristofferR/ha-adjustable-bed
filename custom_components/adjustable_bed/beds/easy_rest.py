"""Address-bound Easy Rest P1 motion on the Okin UART runtime."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from homeassistant.components import bluetooth
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
)
from ..codec.okin_nframe import frame40
from ..command_scheduler import note_frame_skipped
from ..errors import BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import easy_rest as app
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    StateKey,
    massage_intensity,
)
from .base import require_controller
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
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .base import BedController
    from .lifecycle import ControllerSession

ALARM_TIME: Final = StateKey[str | None]("easy_rest_alarm_time")
ALARM_ENABLED: Final = StateKey[bool]("easy_rest_alarm_enabled")
_ALARM: Final = AlarmCapability(
    wake_actions=tuple(app.WAKE_ACTIONS), confirm_actions=frozenset({"zero_g", "memory_1"}),
)


def resolve_receiver(hass: HomeAssistant, address: str, client: BleakClient) -> Link:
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
    if (
        advertisement is None
        or advertisement.rssi <= RSSI_INVALIDATED
        or not app.advertises_p1(advertisement)
    ):
        raise BedNotConnectedError("easy_rest_receiver")
    roles = gatt_roles(client.services)
    if roles is None:
        raise BedNotConnectedError("easy_rest_receiver")
    return Link(client, *roles)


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
        self._status: app.BedStatus = {}

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError("easy_rest_receiver")
        self._link = resolve_receiver(self._coordinator.hass, self._coordinator.address, client)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link_generation = self._coordinator.connection_generation
        await super().async_on_connect(session)
        self._phase = asyncio.get_running_loop().time()

    def on_disconnect(self) -> None:
        self._link_generation = None
        self._status = {}
        super().on_disconnect()
        if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is not None:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        status = self._status

        def receive(data: bytes) -> None:
            report = app.status_fields(data)
            status.update(report)
            if "under_bed_light_on" in report:
                self.forward_controller_state_updates(
                    UNDER_BED_LIGHTS_ON(report["under_bed_light_on"]),
                )
            if "massage" in report:
                massage = report["massage"]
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
        return (
            ControllerButtonSpec(
                "easy_rest_status_refresh", "Refresh bed status",
                lambda ctrl: ctrl.async_refresh_diagnostics(), "mdi:refresh",
                cancel_movement=False, combine_sides=False, diagnostic=True, inspection=True,
            ),
            massage_button(
                "easy_rest_massage_timer", "Cycle massage timer",
                lambda ctrl: require_controller(ctrl, EasyRestController)._massage("timer"),
            ),
            *(
                save_button(
                    f"easy_rest_save_{key}", label,
                    lambda ctrl, preset=key: require_controller(ctrl, EasyRestController)._save(preset),
                    scheduler_resource="*",
                )
                for key, label in app.PRESET_SAVE_LABELS.items()
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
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
        for query in app.STATUS_QUERIES:
            await self._send_frame(link, query, cancel)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._send_frame(link, app.clock_frame(dt_util.now()), cancel)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return _ALARM

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if alarm.enabled:
            await self._send_frame(link, app.clock_frame(dt_util.now()), cancel, track=False)
        frame = app.alarm_frame(alarm, self._status.get("alarm"))
        if await self._send_frame(link, frame, cancel):
            await self._send_frame(link, app.STATUS_QUERIES[1], cancel, track=False)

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
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVEMENT:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= 60000:
            raise invalid("easy_rest_hold_duration")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._held(frame40(app.MOVEMENT[control]), self.leased_hold_ms(duration_ms))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = []
        for key, control, max_angle in (
            ("back", "head", 68),
            ("legs", "foot", 45),
            ("both", "head_foot", 68),
            ("lumbar", "lumbar", 68),
        ):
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
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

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
        await self._held(frame40(app.FLAT), app.TAP_MS + app.TICK_MS, single=True)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._recall("memory_1")

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save("memory_1")

    async def _save(self, preset: str) -> None:
        await self._held(
            frame40(app.PRESETS[preset]), app.PRESET_HOLD_MS, max_writes=app.PRESET_ATTEMPTS,
        )

    async def _recall(self, preset: str) -> None:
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
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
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
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def reports_massage_state(self) -> bool:
        return True

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return True

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return True

    async def _massage(self, control: str) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if await self._send_frame(link, frame40(app.MASSAGE_KEYS[control]), cancel):
            await self._send_frame(link, app.STATUS_QUERIES[0], cancel, track=False)

    async def massage_head_up(self) -> None:
        await self._massage("head")

    async def massage_foot_up(self) -> None:
        await self._massage("foot")

    async def massage_mode_step(self) -> None:
        await self._massage("mode")
