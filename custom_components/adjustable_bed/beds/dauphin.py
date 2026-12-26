"""FJORA controls on an explicitly selected DAUPHIN Bluetooth receiver."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_MASSAGE
from ..codec import dauphin as codec
from ..codec import okin_nframe, xiaobao
from ..const import CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import dauphin as app
from ..profiles.harlequin import OKIN_STOP_WORD
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .base import require_controller
from .cancellation import cancellable
from .catalog_buttons import massage_button, save_button, save_name
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .okin_uart import Link, OkinUartController, _wait
from .running_position import only_releases
from .uart_roles import gatt_roles

if TYPE_CHECKING:
    from bleak import BleakClient

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

RECEIVER_ERROR = "dauphin_receiver"
ROUTE_ERROR = "dauphin_route_mismatch"
MASSAGE_HEAD: Final = massage_intensity("head")
MASSAGE_FOOT: Final = massage_intensity("foot")
MASSAGE_MODE: Final = StateKey[int | None]("massage_mode")
ALARM_ENABLED: Final = StateKey[bool]("dauphin_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("dauphin_alarm_time")
_ALARM_SOFT: Final = StateKey[bool]("dauphin_alarm_soft")
_DAILY: Final = frozenset(range(7))


def validate_receiver_route(
    route: str | None, device_name: str | None, advertised_name: str | None,
) -> None:
    """Keep explicit setup and reject a contradiction from a recognized name."""
    observed = app.receiver_route(device_name) or app.receiver_route(advertised_name)
    if observed is not None and observed != route:
        raise BedNotConnectedError(ROUTE_ERROR)


def select_link(client: BleakClient, address: str) -> Link:
    """Resolve the selected connected peer's exact UART roles."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(RECEIVER_ERROR)
    try:
        services = client.services
        roles = gatt_roles(services)
    except BleakError as error:
        raise BedNotConnectedError(RECEIVER_ERROR) from error
    if roles is None:
        raise BedNotConnectedError(RECEIVER_ERROR)
    tx, rx = roles
    if tx.handle == rx.handle or any(
        services.get_characteristic(char.handle) is not char for char in roles
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    # A UUID lookup can pick the first duplicate within a service.
    if any(
        sum(candidate.uuid == char.uuid for candidate in services.characteristics.values()) != 1
        for char in roles
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return Link(client, tx, rx)


async def probe_receiver(
    client: BleakClient, address: str, route: str | None,
    device_name: str | None, advertised_name: str | None,
) -> None:
    """Verify that the qualified receiver accepts an RX subscription without sending commands."""
    validate_receiver_route(route, device_name, advertised_name)
    link = select_link(client, address)
    async with asyncio.timeout(3):
        await client.start_notify(link.notify, lambda _sender, _data: None)
        await client.stop_notify(link.notify)
    if not client.is_connected:
        raise BedNotConnectedError(RECEIVER_ERROR)


class DauphinController(OkinUartController):
    """Send the selected model's controls with per-route recall and release."""

    gatt_error_key = RECEIVER_ERROR
    settle_writes = require_movement_write = require_subscription_for_writes = True
    respect_lease_deadline = pace_from_submission = True
    write_timeout = 1.0
    refresh_ms = app.REFRESH_MS
    release_ms = 0
    stop_repeat_ms = app.STOP_REPEAT_MS

    def __init__(self, coordinator: AdjustableBedCoordinator, route: codec.Route, model: str) -> None:
        super().__init__(coordinator)
        self.route = route
        self.model = model
        self.stop_frame = app.stop(route)
        if route == "p2":
            self.interrupt_frame = xiaobao.STOP
        self._massage: codec.MassageState | None = None
        self._massage_received = asyncio.Event()
        self._light: codec.LightState | None = None
        self._light_mode = 0
        self._light_received = asyncio.Event()
        self._mfp_reply: tuple[int, asyncio.Future[codec.MfpPage]] | None = None
        self._movement = {
            f"{axis.key}_{direction}": axis.frame(route, up)
            for axis in app.LAYOUTS[model]
            for direction, up in (("up", True), ("down", False))
        }
        self._presets = {preset: app.recall(route, preset) for preset in app.PRESETS}
        if route == "p1":
            self.tap_frame = okin_nframe.frame40(OKIN_STOP_WORD)
            self.position_frames = frozenset(self._presets.values())
            self.motor_frames = frozenset(self._movement.values())

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        if self.route == "p2":
            return not only_releases()
        return super().reconnect_for_explicit_stop

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError(RECEIVER_ERROR)
        self._link = select_link(client, self._coordinator.address)

    async def async_validate_linked_readiness(self) -> None:
        self._live()
        if not self._subscribed:
            raise BedNotConnectedError(RECEIVER_ERROR)

    def _is_current(self, link: Link) -> bool:
        if not super()._is_current(link):
            return False
        try:
            services = link.client.services
        except BleakError:
            return False
        return all(
            services.get_characteristic(char.handle) is char
            for char in (link.write, link.notify)
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._massage = self._light = self._mfp_reply = None
        self._massage_received.clear()
        self._light_mode = 0
        self._light_received.clear()

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        return self._receive_state

    def _receive_state(self, data: bytes) -> None:
        match codec.parse(self.route, data):
            case codec.MassageState() as report if self.supports_massage:
                self._massage = report
                mode = report.mode if report.mode in range(5) else None
                if mode is None:
                    self._massage_received.clear()
                else:
                    self._massage_received.set()
                self.forward_controller_state_updates(
                    MASSAGE_ACTIVE(report.active), MASSAGE_HEAD(report.head),
                    MASSAGE_FOOT(report.foot), MASSAGE_MODE(mode),
                    MASSAGE_TIMER_MINUTES(report.timer * 10 if report.timer <= 3 else None),
                )
            case codec.LightState() as report if self.supports_light_state_feedback:
                self._light = report
                if report.mode is not None:
                    self._light_mode = report.mode
                self._light_received.set()
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(report.on))
            case codec.MfpPage() as report:
                if report.light_mode is not None:
                    self._light_mode = report.light_mode
                if self._mfp_reply is not None:
                    page, waiter = self._mfp_reply
                    if report.page == page and not waiter.done():
                        waiter.set_result(report)
            case codec.AlarmState() as report:
                valid = report.enabled and report.hour < 24 and report.minute < 60
                time = f"{report.hour:02}:{report.minute:02}" if valid else None
                # The app treats exactly 1 as true and retains that flag on disabled reports.
                soft = (_ALARM_SOFT(report.soft == 1),) if report.enabled else ()
                self.forward_controller_state_updates(
                    ALARM_ENABLED(report.enabled), ALARM_TIME(time), *soft,
                )

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link, cancel = self._live(), asyncio.Event()
        loop = asyncio.get_running_loop()
        clock_at = loop.time() + app.CLOCK_DELAY_MS / 1000
        if self.route == "p2":
            await self._read_mfp(link, cancel, clock_at)
        await _wait(cancel, clock_at - loop.time())
        await self._write(link, codec.clock(self.route, dt_util.now()), cancel, track=False)
        await self._read_feedback(link, cancel, track=False)

    async def _read_feedback(
        self, link: Link, cancel: asyncio.Event, *, track: bool, include_settings: bool = False,
    ) -> None:
        frames = codec.QUERIES[self.route]
        queries = [frames["settings"]] if include_settings else []
        queries.append(frames["alarm"])
        if self.supports_massage:
            queries.append(frames["massage"])
        if self.supports_light_state_feedback:
            queries.append(frames["light"])
        for frame in dict.fromkeys(queries):
            await self._write(link, frame, cancel, track=track)

    async def _read_mfp(self, link: Link, cancel: asyncio.Event, deadline: float) -> None:
        loop = asyncio.get_running_loop()
        page: int | None = 1
        while page is not None and loop.time() < deadline and not cancel.is_set():
            reply: asyncio.Future[codec.MfpPage] = loop.create_future()
            self._mfp_reply = page, reply
            try:
                await self._write(link, codec.mfp_query(page), cancel, track=False)
                async with asyncio.timeout_at(deadline):
                    page = (await reply).next_page
            except TimeoutError:
                return
            finally:
                self._mfp_reply = None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*self._movement, *self._presets) if self.route == "p1" else tuple(self._movement)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise self.not_supported("this hold duration")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        frame = self._movement.get(control)
        if frame is None:
            frame = self._presets[control]
        await self._held(frame, duration_ms)

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(control, min(count * self.refresh_ms, HOLD_CEILING_MS))

    async def move_head_up(self) -> None:
        await self._tap("both_heads_up" if self.model == "duo" else "head_up")

    async def move_head_down(self) -> None:
        await self._tap("both_heads_down" if self.model == "duo" else "head_down")

    async def move_feet_up(self) -> None:
        await self._tap("feet_up")

    async def move_feet_down(self) -> None:
        await self._tap("feet_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = OkinUartController.stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis.key, axis.key,
                lambda ctrl, key=axis.key: require_controller(ctrl, DauphinController)._tap(f"{key}_up"),
                lambda ctrl, key=axis.key: require_controller(ctrl, DauphinController)._tap(f"{key}_down"),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"{axis.key}_up", f"{axis.key}_down", stop_scope="side", press_hold_ms=None,
                ),
                timed_move_fn=lambda ctrl, up, ms, key=axis.key: ctrl.hold_control(
                    f"{key}_{'up' if up else 'down'}", ms
                ),
            )
            for axis in app.LAYOUTS[self.model]
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_presets(self) -> bool:
        return True

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return ControllerHoldSpec(key) if self.route == "p1" and key in self._presets else None

    async def _recall(self, key: str) -> None:
        if self.route == "p1":
            await self.hold_control(key, app.PRESET_PRESS_MS)
        else:
            await self._send_preset(self._presets[key])

    async def _send_preset(self, frame: bytes) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if self._pending_stop is link and not cancel.is_set():
            await self._stop_link(link, track=False)
        await self._write(link, frame, cancel)

    async def preset_flat(self) -> None:
        await self._recall("preset_flat")

    async def preset_zero_g(self) -> None:
        await self._recall("preset_zero_g")

    async def preset_tv(self) -> None:
        await self._recall("preset_tv")

    async def preset_anti_snore(self) -> None:
        await self._recall("preset_anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"Memory {memory_num}")
        await self._recall(f"preset_memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported("memory programming")
        raise invalid("button_confirmation_required")

    @property
    def supports_memory_programming(self) -> bool:
        return self.route == "p2"

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self.supports_memory_programming and self.is_memory_slot_recallable(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported("memory programming")
        await self._save(f"preset_memory_{memory_num}")

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1)) if self.supports_memory_programming else frozenset()

    def _memory_save_button(self, slot: int) -> ControllerButtonSpec:
        return save_button(
            f"program_memory_{slot}", f"Save memory {slot}",
            lambda ctrl: ctrl.program_memory(slot),
            confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
            requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
            scheduler_resource="configuration",
        )

    async def _save(self, key: str) -> None:
        if self.route != "p2" or key not in self._presets or key == "preset_flat":
            raise self.not_supported("saving this preset")
        await self._send_preset(app.save(key))

    @property
    def supports_lights(self) -> bool:
        return self.model in app.ACCESSORY_MODELS

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights and self.route == "p2"

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_light_state_feedback

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control:
            raise self.not_supported("light toggle")
        if self.route == "p1":
            await self.write_command(codec.light(self.route, False))
        else:
            await self._set_light(None)

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    async def _set_light(self, on: bool | None) -> None:
        if not self.supports_discrete_light_control:
            raise self.not_supported("light power")
        link, cancel = self._live(), self._coordinator.cancel_command
        self._light_received.clear()
        await self._write(link, codec.QUERIES[self.route]["light"], cancel, track=False)
        try:
            async with asyncio.timeout(1):
                await self._light_received.wait()
        except TimeoutError:
            if cancel.is_set():
                return
            raise invalid("light_state_unknown") from None
        if self._light is None:
            raise BedNotConnectedError()
        if on is None:
            on = not self._light.on
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self._write(link, codec.light(self.route, on, self._light_mode, self._light.channels), cancel)
        await self._write(link, codec.QUERIES[self.route]["light"], cancel, track=False)

    @property
    def supports_massage(self) -> bool:
        return self.model in app.ACCESSORY_MODELS

    @property
    def reports_massage_state(self) -> bool:
        return self.supports_massage

    async def _step_massage(self, control: codec.MassageControl) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        if self.route == "p2" and not self._massage_received.is_set():
            link, cancel = self._live(), self._coordinator.cancel_command
            await self._write(link, codec.QUERIES[self.route]["massage"], cancel, track=False)
            try:
                async with asyncio.timeout(1):
                    await cancellable(self._massage_received.wait(), cancel)
            except TimeoutError:
                raise invalid("dauphin_massage_state_unknown") from None
            self._live(link)
        state = self._massage
        if self.route == "p2" and (state is None or not self._massage_received.is_set()):
            raise invalid("dauphin_massage_state_unknown")
        previous = 0 if state is None else {
            "timer": state.timer, "mode": state.mode, "head": state.head, "foot": state.foot,
        }[control]
        await self._send_massage(codec.massage_step(self.route, control, previous))

    async def _send_massage(self, frame: bytes) -> None:
        if self.route == "p2":
            self._massage = None
            self._massage_received.clear()
        await self._send_then_query(frame, "massage", app.MASSAGE_QUERY_DELAY_MS)

    async def _send_then_query(self, frame: bytes, query: str, delay_ms: int) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        submitted = loop.time()

        def mark_submission() -> None:
            nonlocal submitted
            submitted = loop.time()

        await self._write(link, frame, cancel, on_submit=mark_submission)
        if not await _wait(cancel, submitted + delay_ms / 1000 - loop.time()):
            await self._write(link, codec.QUERIES[self.route][query], cancel, track=False)

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage and self.route == "p2"

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "foot"] if self.supports_massage_intensity_control else []

    @property
    def massage_intensity_max(self) -> int:
        return 4

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage_intensity_control or zone not in ("head", "foot") or not 0 <= level <= 4:
            raise self.not_supported("this massage level")
        with self.sent_state(massage_intensity(zone)(level)):
            await self._send_massage(codec.massage_level(zone, level))

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage_intensity_control

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30] if self.supports_massage_timer else []

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in (0, *self.massage_timer_options):
            raise self.not_supported("this massage timer")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._send_massage(codec.massage_timer(minutes // 10))

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(self.route, dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        modes = tuple(app.WAKE_MODES) if self.supports_massage else ("memory_1", "memory_2")
        return AlarmCapability(
            wake_actions=modes, weekdays=True, requires_wake_action=True,
            confirm_actions=frozenset(("memory_1", "memory_2")),
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and frozenset(alarm.weekdays) != _DAILY:
            raise invalid("dauphin_daily_alarm")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        frame = codec.alarm(
            self.route, enabled=alarm.enabled, hour=alarm.hour, minute=alarm.minute,
            days=0xFF, mode=app.WAKE_MODES[alarm.wake_action] if alarm.enabled else 0,
            soft=int(self._coordinator.controller_state.get(_ALARM_SOFT, False)),
        )
        await self._send_then_query(frame, "alarm", app.ALARM_QUERY_DELAY_MS)

    async def async_refresh_diagnostics(self) -> None:
        await self._read_feedback(
            self._live(), self._coordinator.cancel_command, track=True, include_settings=True,
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            ControllerButtonSpec(
                "dauphin_refresh", "Refresh bed state",
                lambda ctrl: ctrl.async_refresh_diagnostics(), translation_key="dauphin_refresh",
                diagnostic=True, cancel_movement=False,
            ),
        ]
        if self.supports_massage:
            steps: tuple[tuple[codec.MassageControl, str], ...] = (
                ("timer", "Cycle massage timer"), ("mode", "Cycle massage mode"),
                ("head", "Cycle head massage intensity"), ("foot", "Cycle foot massage intensity"),
            )
            buttons.extend(
                massage_button(
                    f"dauphin_massage_{control}", label,
                    lambda ctrl, key=control: require_controller(ctrl, DauphinController)._step_massage(key),
                )
                for control, label in steps
                if self.route == "p1" or control == "mode"
            )
        if self.route == "p2":
            buttons.extend(self._memory_save_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets))
            buttons.extend(
                save_button(
                    f"dauphin_save_{key}", save_name(key.removeprefix("preset_")),
                    lambda ctrl, preset=key: require_controller(ctrl, DauphinController)._save(preset),
                    enforce_confirmation=True, combine_sides=False, scheduler_resource="configuration",
                )
                for key in ("preset_zero_g", "preset_tv", "preset_anti_snore")
            )
        return tuple(buttons)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec("dauphin_alarm_time", "dauphin_alarm_time", ALARM_TIME, "mdi:alarm"),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        alarm = ControllerStateBinarySensorSpec(
            "dauphin_alarm_enabled", "dauphin_alarm_enabled", ALARM_ENABLED, "mdi:alarm-check",
        )
        if not self.supports_massage:
            return (alarm,)
        return (
            alarm,
            ControllerStateBinarySensorSpec(
                "dauphin_massage_active", "dauphin_massage_active", MASSAGE_ACTIVE, "mdi:vibrate",
                attribute_keys=(MASSAGE_HEAD, MASSAGE_FOOT, MASSAGE_MODE),
                entity_registry_enabled_default=True, entity_category=None, card=CARD_MASSAGE,
            ),
        )


async def build_controller(ctx: BuildContext) -> DauphinController:
    route, model = ctx.variant, ctx.data.get(CONF_PRODUCT_TYPE)
    if (
        route not in app.ROUTES or model not in app.LAYOUTS
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    if ctx.client is not None:
        validate_receiver_route(route, ctx.live_device_name, ctx.advertisement_local_name)
    return DauphinController(ctx.coordinator, route, model)
