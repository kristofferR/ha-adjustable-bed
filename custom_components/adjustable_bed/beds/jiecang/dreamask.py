"""ERGOBALANCE 2.0 receiver selection, capabilities and state."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING
from ...codec import jiecang as codec
from ...command_scheduler import (
    Delivery,
    delivered,
    note_frame_skipped,
    recheck_next_frame,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    DREAMASK_V2,
    DREAMASK_V2_LIGHT_DEFAULT,
    QUERY_LIGHT,
    Layout,
    Tap,
    dreamask_layout,
    is_bilateral,
    light_toggle_command,
    massage_command,
    wake_schedule,
)
from ...state_keys import (
    ALARM_WAKE_ACTION,
    ALARM_WEEKDAYS,
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec, MotorControlSpec
from .app import ALARM, ALARM_VISIBLE, CAPABILITIES_KNOWN, LIGHT_TIMEOUTS, JiecangAppController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_ALARM_TIME: Final = StateKey[str]("alarm_time")
_ALARM_ENABLED: Final = StateKey[bool]("alarm_enabled")
_ALARM_HEAD: Final = StateKey[int]("alarm_head_level")
_ALARM_FOOT: Final = StateKey[int]("alarm_foot_level")
_LAYOUT: Final = StateKey[Layout]("dreamask_layout")
_AUTOMATIC_LIGHT_BUTTON: Final = "dreamask_automatic_light"
_PICKER_ORDER: Final[tuple[codec.Wake, ...]] = (
    "memory_1", "memory_2", "zero_g", "flat", "anti_snore", "yoga",
)
_SINGLE_WRITE: Final = Tap()


@dataclass(frozen=True)
class Roles:
    """All roles come from the current client's service discovery."""

    transport: codec.TransportKey
    output: BleakGATTCharacteristic
    notifications: tuple[BleakGATTCharacteristic, ...]
    bootstrap: bool
    name: BleakGATTCharacteristic | None
    name_wrapped: bool
    g3_name_notify: BleakGATTCharacteristic | None


def _writable(characteristic: BleakGATTCharacteristic | None) -> bool:
    return characteristic is not None and (
        "write" in characteristic.properties or "write-without-response" in characteristic.properties
    )


def select_roles(client: BleakClient, selected: str) -> Roles:
    """Use the last usable output and last assigned name; G1 wins name encoding."""
    usable: dict[codec.TransportKey, tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]] = {}
    service_keys = {role.service_uuid: key for key, role in codec.TRANSPORTS.items()}
    ready: set[codec.TransportKey] = set()
    name = g3_notify = None
    for service in client.services:
        key = service_keys.get(service.uuid)
        if key is None:
            continue
        roles = codec.TRANSPORTS[key]
        output = service.get_characteristic(roles.write_uuid)
        notify = service.get_characteristic(roles.notify_uuid)
        name_role = service.get_characteristic(roles.name_uuid) if roles.name_uuid else None
        if name_role is not None:
            name = name_role
        if (
            output is None or not _writable(output) or notify is None
            or not {"notify", "indicate"}.intersection(notify.properties)
        ):
            continue
        usable[key] = output, notify
        if name_role is not None:
            ready.add(key)
            if key == "g3" and "notify" in name_role.properties:
                g3_notify = name_role

    key = next(
        (candidate for candidate in reversed(usable) if selected in ("auto", candidate)), None
    )
    if key is None:
        raise BedNotConnectedError("dreamask_gatt")
    output, notify = usable[key]
    notifications = (notify, *(
        channel for candidate, (_, channel) in usable.items()
        if candidate != key and candidate in ready and selected == "auto"
    ))
    return Roles(
        key, output, notifications, bool(ready) if selected == "auto" or key == "g2" else key in ready,
        name if ready and _writable(name) else None, "g1" not in ready, g3_notify,
    )


@dataclass(frozen=True)
class _Link:
    client: BleakClient
    roles: Roles


class DreamaskController(JiecangAppController):
    """Use explicit setup or the bed's complete layout and capability reports."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        layout: str,
        transport: str,
        has_light: bool,
        has_massage: bool,
    ) -> None:
        super().__init__(
            coordinator, profile=DREAMASK_V2.key,
            layout="standard_2" if layout == "auto" else layout, transport=transport,
            has_light=has_light, stop_recalled_positions=False,
        )
        self._automatic_layout = layout == "auto"
        self._layout_ready = not self._automatic_layout
        self._legacy_massage = has_massage
        self._selected_transport = transport
        self._link: _Link | None = None
        self._operation: ContextVar[_Link | None] = ContextVar("dreamask_operation", default=None)
        self._role_subscriptions: list[BleakGATTCharacteristic] = []
        self._software: codec.SoftwareReport | None = None
        self._parts: int | None = None
        self._controls: int | None = None
        self._memory_completion: int | None = None
        self._alarm_readback: codec.ClockAlarmReport | None = None
        self._pending_alarm: codec.ClockAlarmReport | None = None
        self._alarm_index: int | None = None
        self._zone_levels: dict[str, int] = {}
        self._zone_reports: dict[str, int] = {}
        self._pending_massage: dict[str, int] = {}
        self._light_reports = 0
        self._automatic_light_reports = 0

    def _select_transport(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        roles = select_roles(client, self._selected_transport)
        self._link = _Link(client, roles)
        self._transport = roles.transport
        self._write_uuid = roles.output.uuid
        self._write_with_response = "write" in roles.output.properties

    def _live(self) -> _Link:
        link = self._link
        operation = self._operation.get()
        if (
            link is None or not self._link_is_current(link)
            or (operation is not None and operation is not link)
        ):
            raise BedNotConnectedError
        return link

    def _link_is_current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    @contextmanager
    def _on_link(self, link: _Link) -> Generator[None]:
        token = self._operation.set(link)
        try:
            yield
        finally:
            self._operation.reset(token)

    def _write_client(self) -> BleakClient:
        return self._live().client

    @property
    def _write_characteristic(self) -> BleakGATTCharacteristic:
        return self._live().roles.output

    def _tracks_write(self, command: bytes) -> bool:
        return command[2] != 0

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        return super().retained_entity_keys | {
            ("switch", "automatic_light"), ("button", _AUTOMATIC_LIGHT_BUTTON),
        }

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self._layout_ready and (
            self._capabilities_received.is_set()
            or self._software is not None and self._link is not None and not self._link.roles.bootstrap
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app_profile": self.profile.key,
            "layout": self._layout if self._layout_ready else None,
            "transport": self._transport,
            "software": asdict(self._software) if self._software else None,
            "part_flags": self._parts,
            "control_flags": self._controls,
            "memory_completion": self._memory_completion,
            "alarm": asdict(self._alarm_readback) if self._alarm_readback else None,
        }

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._started:
            return
        self._select_transport()
        link = self._live()
        self._layout_ready = not self._automatic_layout
        self._parts = self._controls = self._memory_completion = None
        self._software = None
        self._capabilities_received.clear()
        self._rgb = None
        self._rgb_received.clear()
        self._light_on = None
        self._clear_automatic_light()
        self._alarm_visible = False
        self._alarm_readback = None
        self._pending_alarm = None
        self._zone_levels.clear()
        self._zone_reports.clear()
        self._pending_massage.clear()
        try:
            cancel = self._coordinator.cancel_command
            if link.roles.bootstrap and await self._pause(1000, cancel):
                raise BedNotConnectedError
            for channel in link.roles.notifications:
                await link.client.start_notify(channel, partial(self._receive, link))
                self._role_subscriptions.append(channel)
            ready_at = asyncio.get_running_loop().time()
            if link.roles.bootstrap:
                with self._on_link(link):
                    if not await self._schedule(self.profile.bootstrap):
                        raise BedNotConnectedError
            # G2 can report its software on subscription without a startup query.
            if not self._capabilities_received.is_set():
                try:
                    await asyncio.wait_for(self._capabilities_received.wait(), 0.5)
                except TimeoutError:
                    pass
            if (channel := link.roles.g3_name_notify) is not None:
                elapsed = (asyncio.get_running_loop().time() - ready_at) * 1000
                if await self._pause(3000 - elapsed, cancel) or self._link is not link:
                    raise BedNotConnectedError
                # This carries the Bluetooth name, not controller state.
                await link.client.start_notify(channel, lambda _sender, _data: None)
                self._role_subscriptions.append(channel)
            self._live()
            self._started = True
            self._publish_state()
        except BaseException:
            await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        link = self._invalidate_link()
        subscriptions, self._role_subscriptions = self._role_subscriptions, []
        if link is not None and link.client.is_connected:
            for channel in subscriptions:
                await link.client.stop_notify(channel)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._invalidate_link()
        self._role_subscriptions.clear()

    def _invalidate_link(self) -> _Link | None:
        link, self._link = self._link, None
        if self._clock_task is not None:
            self._clock_task.cancel()
            self._clock_task = None
        self._started = False
        self._notify_callback = None
        self._clear_automatic_light()
        return link

    def _clear_automatic_light(self) -> None:
        if self._automatic_light is not None:
            self._automatic_light = None
            self._automatic_light_reports += 1
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(None))

    def _receive(
        self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if not self._link_is_current(link):
            return
        self.forward_raw_notification(sender.uuid, bytes(data))
        report = codec.parse_dreamask_report(bytes(data), massage_levels=self.profile.massage_levels)
        if report is None:
            return
        if report.parts is not None:
            self._parts = report.parts
        if report.controls is not None:
            self._controls = report.controls
        if report.memory_completion is not None:
            self._memory_completion = report.memory_completion
        if report.software is not None:
            self._software = report.software
            if self._alarm is not None and self._alarm.wake not in self._wake_options:
                self._select_alarm_wake(replace(self._alarm, wake="flat"))
        self._resolve_layout()
        if report.alarm_visible:
            self._alarm_visible = True
        if report.clock_alarm is not None:
            self._read_alarm(report.clock_alarm)
            if not self._layout_ready or self._software is None:
                self._pending_alarm = report.clock_alarm
        if self._layout_ready and self._software is not None and self._pending_alarm is not None:
            self._read_alarm(self._pending_alarm)
            self._pending_alarm = None
        if report.rgb is not None:
            self._light_reports += 1
            seconds = report.rgb.seconds // 60
            if seconds > 5:
                seconds = report.rgb.seconds // 300 * 5
            self._rgb = replace(report.rgb, seconds=seconds * 60)
            self._light_on = report.rgb.on
            self._rgb_received.set()
        if report.legacy_light is not None:
            self._light_reports += 1
            self._light_on = report.legacy_light
            if self._rgb is not None:
                self._rgb = replace(self._rgb, on=report.legacy_light)
        if report.automatic_light is not None:
            self._automatic_light_reports += 1
            self._automatic_light = report.automatic_light == 0
        for channel, level in (("back", report.massage_back), ("legs", report.massage_legs)):
            if level is not None:
                self._pending_massage[channel] = self.profile.massage_levels.index(level)
        zones = self._zones
        if zones:
            first, *others = zones
            for zone, channel in ((first, "back"), *(
                (other, "legs") for other in others
            )):
                if channel in self._pending_massage:
                    self._zone_levels[zone] = self._pending_massage[channel]
                    self._zone_reports[zone] = self._zone_reports.get(zone, 0) + 1
            self._pending_massage.clear()
        self._publish_state()
        if report.clock_requested and (self._clock_task is None or self._clock_task.done()):
            self._clock_task = self._coordinator.hass.async_create_task(self._reply_clock(link))

    def _resolve_layout(self) -> None:
        software = self._software
        complete = software is not None and (
            software.extension is None or self._parts is not None and self._controls is not None
        )
        if complete and not self._layout_ready:
            assert software is not None
            if software.extension is None:
                layout: Layout = "standard_2"
            else:
                assert self._parts is not None
                layout = dreamask_layout(self._parts, self._layout)
            self.layout = self._layout = layout
            self._layout_ready = True
        if complete:
            self._capabilities_received.set()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self._layout_ready:
            return ()
        axes = self.profile.layouts[self._layout]
        labels = {"back": "left_back"} if "right_back" in axes else {}
        if self._layout == "standard_4_bilateral":
            labels["legs"] = "left_legs"
        return tuple(
            replace(
                spec,
                translation_key=labels.get(spec.key, spec.translation_key),
                available_fn=partial(self._motor_available, spec.key),
            )
            for spec in super().motor_control_specs
        )

    @staticmethod
    def _motor_available(axis: str, controller: BedController) -> bool:
        return (
            isinstance(controller, DreamaskController)
            and controller._layout_ready
            and axis in controller.profile.layouts[controller._layout]
        )

    async def _move_axis(self, axis: codec.Axis, up: bool) -> None:
        if not self._motor_available(axis, self):
            raise invalid("option_unavailable")
        with self._on_link(self._live()):
            await super()._move_axis(axis, up)

    @property
    def timed_move_owns_release(self) -> bool:
        return True

    def command_capabilities_require_live(self, action: str) -> bool:
        return action in ("memory", "alarm", "yoga") or action == "motor" and self._automatic_layout

    async def stop_all(self) -> None:
        with self._on_link(self._live()):
            await super().stop_all()

    async def _tap(self, command: bytes, tap: Tap) -> None:
        with self._on_link(self._live()):
            await super()._tap(command, tap)

    @property
    def _extended(self) -> bool:
        return self._software is not None and self._software.extension is not None

    def _option(self, bit: int) -> bool:
        return self._software is not None and bool(self._software.options & (1 << bit))

    @property
    def supports_preset_zero_g(self) -> bool:
        return not self._extended or self._option(3)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return not self._extended or self._option(4)

    @property
    def supports_preset_yoga(self) -> bool:
        return self._option(1)

    @property
    def reported_preset_yoga(self) -> bool | None:
        return self.supports_preset_yoga if self._software is not None else None

    @property
    def memory_slot_count(self) -> int:
        if self._software is None:
            return 0
        if not self._extended:
            return self.profile.memory_slots
        # An M2 or M3 report also exposes both reachable memory buttons.
        return 2 if self._option(7) or self._extension_bit(5) else int(self._option(6))

    def _extension_bit(self, bit: int) -> bool:
        return self._software is not None and bool((self._software.extension or 0) & (1 << bit))

    async def _preset(self, preset: codec.Preset) -> None:
        if not self._layout_ready or preset not in self._wake_options:
            raise invalid("option_unavailable")
        await super()._preset(preset)

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        # Software can report the slots before the parts report selects a layout.
        return self._layout_ready and 1 <= memory_num <= self.memory_slot_count

    def _check_slot(self, slot: int) -> None:
        if not self.is_memory_slot_recallable(slot):
            raise invalid("option_unavailable")

    async def preset_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await super().preset_memory(memory_num)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return self.memory_slot_count > 0 and self._layout_ready

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self.is_memory_slot_recallable(memory_num)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1)) if self._layout_ready else frozenset()

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await super().program_memory(memory_num)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            *super().controller_button_specs,
            *(save_button(
                f"program_memory_{slot}", f"Save memory {slot}",
                lambda controller, slot=slot: controller.program_memory_confirmed(slot),
                requires_confirmation=True, enforce_confirmation=True,
            ) for slot in sorted(self.memory_slots_programmed_by_presets)),
        ]
        if self.controller_button_available(_AUTOMATIC_LIGHT_BUTTON):
            buttons.append(ControllerButtonSpec(
                _AUTOMATIC_LIGHT_BUTTON, "Toggle automatic light",
                lambda controller: require_controller(controller, DreamaskController).toggle_automatic_light(),
                translation_key=_AUTOMATIC_LIGHT_BUTTON, icon="mdi:lightbulb-auto",
                card=CARD_LIGHTING, cancel_movement=False,
            ))
        return tuple(buttons)

    def controller_button_available(self, key: str) -> bool:
        if key == _AUTOMATIC_LIGHT_BUTTON:
            return self._automatic_light_supported and not self.supports_automatic_light
        return super().controller_button_available(key)

    @property
    def supports_massage(self) -> bool:
        return self._layout_ready and (self._option(0) if self._extended else self._legacy_massage)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def _zones(self) -> dict[str, codec.MassageZone]:
        if not self._layout_ready:
            return {}
        if is_bilateral(self._layout):
            return {"left": "back", "right": "right"}
        if self._layout in ("standard_3_split_upper", "split_series"):
            return {"left": "back", "right": "right", "foot": "legs"}
        return {"head": "back", "foot": "legs"}

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(self._zones) if self.supports_massage else []

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones or not 0 <= level <= self.massage_intensity_max:
            raise invalid("option_unavailable")
        command = massage_command(self.profile, self._layout, self._zones[zone], level)
        await self._write_massage(
            {zone: level}, command, self.profile.recall if is_bilateral(self._layout) else _SINGLE_WRITE
        )

    async def _write_massage(
        self, levels: dict[str, int], command: bytes, tap: Tap = _SINGLE_WRITE,
    ) -> None:
        with self._massage_state(levels):
            await self._tap(command, tap)

    @contextmanager
    def _massage_state(self, levels: dict[str, int]) -> Generator[None]:
        link = self._live()
        reports = {zone: self._zone_reports.get(zone) for zone in levels}

        def current() -> bool:
            return self._link_is_current(link) and all(
                self._zone_reports.get(zone) == count for zone, count in reports.items()
            )

        def cache(result: Delivery) -> None:
            if result is Delivery.SENT and current():
                self._zone_levels.update(levels)

        with delivered(cache), self.sent_state(
            *(massage_intensity(zone)(level) for zone, level in levels.items()), is_current=current,
        ):
            yield

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise invalid("option_unavailable")
        await super().massage_mode_step()

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise invalid("option_unavailable")
        await self._write_massage(
            dict.fromkeys(self.massage_intensity_zones, 0),
            codec.massage_stop(bilateral=is_bilateral(self._layout)),
        )

    @property
    def supports_lights(self) -> bool:
        if not self._layout_ready or not self._has_light:
            return False
        return bool(self._controls & 8) if self._controls is not None else not self._extended

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return True

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def supports_rgb_turn_on(self) -> bool:
        return self.supports_light_color_control

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_color_control(self) -> bool:
        return self.supports_lights and not is_bilateral(self._layout) and self._option(2)

    @property
    def supported_color_mode(self) -> str:
        return "rgb" if self.supports_light_color_control else "onoff"

    @property
    def supported_color_modes(self) -> frozenset[str]:
        return frozenset((self.supported_color_mode,))

    @property
    def _automatic_light_supported(self) -> bool:
        return self.supports_light_color_control and (
            not self._extended or self._extension_bit(2)
        )

    @property
    def supports_automatic_light(self) -> bool:
        link = self._link
        return (
            link is not None and self._link_is_current(link)
            and self._automatic_light_supported and self._automatic_light is not None
        )

    @property
    def automatic_light_requires_live_state(self) -> bool:
        return True

    async def _known_rgb(self) -> codec.RGBState:
        if self._rgb is None:
            await self.write_command(QUERY_LIGHT, repeat_count=2)
            if not await self.await_report(lambda: self._rgb is not None):
                raise invalid("neomotion_light_state")
        assert self._rgb is not None
        return self._rgb

    @staticmethod
    def _rgb_command(state: codec.RGBState) -> bytes:
        return codec.rgb(
            state.red, state.green, state.blue, state.brightness, state.seconds, state.on,
            preserve_reported_brightness=True,
        )

    async def _write_rgb(self, state: codec.RGBState) -> None:
        previous = self._rgb

        def cache(result: Delivery) -> None:
            if result is Delivery.SENT and self._rgb is previous:
                self._rgb, self._light_on = state, state.on

        with delivered(cache), self.sent_state(*self._light_updates(state), is_current=lambda: self._rgb is previous):
            await self.write_command(self._rgb_command(state))

    def _light_updates(self, state: codec.RGBState) -> tuple[StateUpdate, ...]:
        return (
            UNDER_BED_LIGHTS_ON(state.on),
            UNDER_BED_LIGHTS_RGB((state.red, state.green, state.blue)),
            LIGHT_LEVEL(min(self.light_level_max, state.brightness)),
            LIGHT_TIMER_OPTION(str(state.seconds) if state.seconds in LIGHT_TIMEOUTS else None),
        )

    async def lights_toggle(self) -> None:
        await self._set_light_power(None)

    async def lights_on(self) -> None:
        await self._set_light_power(True)

    async def lights_off(self) -> None:
        await self._set_light_power(False)

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None,
    ) -> None:
        if rgb_color is None and level is None:
            await self.lights_on()
        else:
            await self._set_picker(color=rgb_color, level=level)

    async def _set_light_power(self, enabled: bool | None) -> None:
        if not self.supports_lights:
            raise invalid("option_unavailable")
        with self._on_link(self._live()):
            previous = self._light_on
            if enabled is not None and enabled == previous:
                return
            state = replace(
                self._rgb or DREAMASK_V2_LIGHT_DEFAULT,
                on=previous is not True if enabled is None else enabled,
            )
            started = asyncio.get_running_loop().time()
            cancel = self._coordinator.cancel_command
            try:
                if self._rgb is not None:
                    await self._write_rgb(state)
                elif previous is None and enabled is None:
                    # A blind toggle uses the app defaults without acquiring state.
                    await self.write_command(self._rgb_command(state))
                else:
                    await self._write_light_power_without_rgb(state)
                elapsed = (asyncio.get_running_loop().time() - started) * 1000
                if not await self._pause(150 - elapsed, cancel):
                    await self.write_command(light_toggle_command(self.profile))
                    elapsed = (asyncio.get_running_loop().time() - started) * 1000
                    await self._pause(230 - elapsed, cancel)
            finally:
                await self._send_releases(((0, codec.SHORT_RELEASE), (0, codec.LONG_RELEASE)), cancel)

    async def _write_light_power_without_rgb(self, state: codec.RGBState) -> None:
        reports = self._light_reports

        def unchanged() -> bool:
            return self._light_reports == reports

        def cache(result: Delivery) -> None:
            if result is Delivery.SENT and unchanged():
                self._light_on = state.on

        with delivered(cache), self.sent_state(UNDER_BED_LIGHTS_ON(state.on), is_current=unchanged):
            await self.write_command(self._rgb_command(state))

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        await self._set_picker(color=rgb_color, level=level)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        await self._set_picker(color=rgb_color)

    async def set_light_level(self, level: int) -> None:
        await self._set_picker(level=level)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise invalid("option_unavailable")
        await self._set_picker(seconds=int(timer_option))

    async def _set_picker(
        self, *, color: tuple[int, int, int] | None = None,
        level: int | None = None, seconds: int | None = None,
    ) -> None:
        if not self.supports_light_color_control or level is not None and not 0 <= level <= 100:
            raise invalid("option_unavailable")
        with self._on_link(self._live()):
            old = await self._known_rgb()
            if not self.supports_light_color_control:
                raise invalid("option_unavailable")
            red, green, blue = color if color is not None else (old.red, old.green, old.blue)
            await self._write_rgb(codec.RGBState(
                red, green, blue,
                level if level is not None else min(100, old.brightness),
                seconds if seconds is not None else min(1800, old.seconds),
                True,
            ))

    async def set_automatic_light(self, enabled: bool) -> None:
        if not self.supports_automatic_light:
            raise invalid("option_unavailable")
        with self._on_link(self._live()):
            previous = self._automatic_light
            if enabled == previous:
                return
            reports = self._automatic_light_reports

            def unchanged() -> bool:
                return self._automatic_light_reports == reports

            def cache(result: Delivery) -> None:
                if result is Delivery.SENT and unchanged():
                    self._automatic_light = enabled

            with delivered(cache), self.sent_state(AUTOMATIC_LIGHT(enabled), is_current=unchanged):
                await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)

    async def toggle_automatic_light(self) -> None:
        with self._on_link(self._live()):
            if not self._automatic_light_supported:
                raise invalid("option_unavailable")
            if (previous := self._automatic_light) is None:
                await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)
            else:
                await self.set_automatic_light(not previous)

    @property
    def supports_device_rename(self) -> bool:
        return self._link is not None and self._link.roles.name is not None

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        roles = self._live().roles
        if roles.name is None:
            raise invalid("not_supported_by_bed", feature="changing the Bluetooth name")
        try:
            self._name_rule.encode(name)
        except ValueError as error:
            raise invalid("dreamask_name") from error
        if roles.name_wrapped and 10 <= len(name) <= 15:
            raise invalid("dreamask_name_length")

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if not command.startswith(b"\xf1\xf1"):
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        link = self._live()
        target = link.roles.name
        assert target is not None
        command = self._name_rule.encode(name)
        if link.roles.name_wrapped:
            command = codec.g3_name(command)
        await self._write_gatt_with_retry(
            target.uuid, command, repeat_count=2, repeat_delay_ms=500,
            wall_clock_pacing=True, characteristic=target, expected_client=link.client,
            response="write" in target.properties, track_command_write=True,
        )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    async def _reply_clock(self, link: _Link) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._link is link and self.client is link.client:
                with self._on_link(link):
                    await self.sync_clock()

        await self._coordinator.async_execute_controller_command(send, cancel_running=False)

    @property
    def _wake_options(self) -> tuple[codec.Wake, ...]:
        available = {
            "flat": True,
            "zero_g": self.supports_preset_zero_g,
            "anti_snore": self.supports_preset_anti_snore,
            "memory_1": self.memory_slot_count >= 1,
            "memory_2": self.memory_slot_count >= 2,
            "yoga": self.supports_preset_yoga,
        }
        return tuple(wake for wake in _PICKER_ORDER if available[wake])

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._alarm_visible:
            return None
        return AlarmCapability(
            wake_actions=("flat", *(wake for wake in self._wake_options if wake != "flat")),
            weekdays=True, massage_levels=self.massage_intensity_max if self.supports_massage else 0,
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return True

    async def async_prepare_alarm_capability(self) -> None:
        await self.await_report(lambda: self._alarm_visible)

    async def prepare_alarm_capability(self, alarm: AlarmRequest) -> None:
        await self.async_validate_wake(alarm.wake_action, alarm.head_massage_level, alarm.foot_massage_level)

    def _select_alarm_wake(self, state: codec.AlarmState) -> None:
        self._alarm = state
        self._alarm_index = next(
            (index for index, wake in enumerate(self._wake_options) if wake == state.wake), None
        )

    def _read_alarm(self, report: codec.ClockAlarmReport) -> None:
        self._alarm_readback = report
        hour, minute = (self._alarm.hour, self._alarm.minute) if self._alarm else (7, 0)
        if not report.enabled:
            hour, minute = 7, 0
        else:
            if report.hour <= 23:
                hour = report.hour
            if report.minute <= 59:
                minute = report.minute
        options = self._wake_options
        index = self._alarm_index
        default = options[index] if index is not None and index in range(len(options)) else "flat"
        wake = next((option for option in options if codec.WAKE_CODES[option] == report.wake_code), default)
        self._select_alarm_wake(codec.AlarmState(
            report.enabled, report.weekdays, hour, minute, wake, report.back_level, report.leg_level,
        ))

    async def configure_clock_alarm(
        self, *, enabled: bool, weekdays: Sequence[int], hour: int, minute: int,
        preset: str, head_level: int = 0, foot_level: int = 0,
    ) -> None:
        wake = self._wake_choice(preset, head_level, foot_level)
        if not self._alarm_visible:
            raise invalid("option_unavailable")
        selected = tuple(day in weekdays for day in range(7))
        try:
            command = codec.alarm(enabled, selected, hour, minute, wake, head_level, foot_level)
        except ValueError as error:
            raise invalid("option_unavailable") from error
        state = codec.AlarmState(enabled, selected, hour, minute, wake, head_level, foot_level)
        previous = self._alarm

        def cache(result: Delivery) -> None:
            if result is Delivery.SENT and self._alarm is previous:
                self._pending_alarm = None
                self._select_alarm_wake(state)

        with (
            self._on_link(self._live()),
            delivered(cache),
            self.sent_state(*self._alarm_updates(state), is_current=lambda: self._alarm is previous),
        ):
            await self.write_command(command)

    def _wake_choice(self, value: str, head: int, foot: int) -> codec.Wake:
        wake = next((wake for wake in self._wake_options if wake == value), None)
        maximum = self.massage_intensity_max if self.supports_massage else 0
        if wake is None or not all(0 <= level <= maximum for level in (head, foot)):
            raise invalid("option_unavailable")
        return wake

    @property
    def wake_link_identity(self) -> object | None:
        """Identify the live notification session that supplied the wake options."""
        return self.command_capability_session

    @property
    def command_capability_session(self) -> object | None:
        link = self._link
        return link if link is not None and self._link_is_current(link) else None

    def validate_wake(self, preset: str, head_level: int, foot_level: int) -> codec.Wake:
        if not self._layout_ready or (preset != "flat" or head_level or foot_level) and self._software is None:
            raise invalid("dreamask_wake_capabilities_unknown")
        return self._wake_choice(preset, head_level, foot_level)

    def wake_requires_live_capabilities(self, preset: str, head_level: int, foot_level: int) -> bool:
        return self._automatic_layout or preset != "flat" or bool(head_level or foot_level)

    async def async_validate_wake(self, preset: str, head_level: int, foot_level: int) -> codec.Wake:
        """Use the current receiver's software report for optional wake controls."""
        needs_software = preset != "flat" or bool(head_level or foot_level)
        with self._on_link(self._live()):
            if not await self.await_report(
                lambda: self._layout_ready and (not needs_software or self._software is not None)
            ):
                raise invalid("dreamask_wake_capabilities_unknown")
            self._live()
            return self.validate_wake(preset, head_level, foot_level)

    async def execute_wake_routine(
        self, *, preset: str, head_level: int = 0, foot_level: int = 0,
    ) -> None:
        with self._on_link(self._live()):
            wake = await self.async_validate_wake(preset, head_level, foot_level)
            command = wake_schedule(self.profile, self._layout, wake, head_level, foot_level)
            completed = False
            active_written = False
            refused = False

            def remember_delivery(result: Delivery) -> None:
                nonlocal active_written
                active_written |= result is not Delivery.NONE

            async def send(frame: bytes, cancel: asyncio.Event) -> None:
                if frame in (codec.SHORT_RELEASE, codec.LONG_RELEASE):
                    await self.write_command(frame, cancel_event=cancel)
                    return
                try:
                    self.validate_wake(preset, head_level, foot_level)
                except ServiceValidationError:
                    note_frame_skipped()
                    raise
                recheck_next_frame()
                with delivered(remember_delivery):
                    await self.write_command(frame, cancel_event=cancel)

            try:
                completed = await self._schedule(command, write_frame=send)
            except ServiceValidationError:
                refused = not active_written
                raise
            finally:
                if not completed and not refused:
                    await self._send_releases(((0, codec.LONG_RELEASE),), self._coordinator.cancel_command)

    async def stop_wake_routine(self) -> None:
        with self._massage_state(dict.fromkeys(self.massage_intensity_zones, 0)):
            await self.write_command(codec.massage_stop(), cancel_event=asyncio.Event())

    @staticmethod
    def _alarm_updates(state: codec.AlarmState) -> tuple[StateUpdate, ...]:
        return (
            ALARM(asdict(state)),
            _ALARM_TIME(f"{state.hour:02}:{state.minute:02}"),
            _ALARM_ENABLED(state.enabled),
            ALARM_WEEKDAYS(tuple(day for day, enabled in zip(WEEKDAYS, state.weekdays, strict=True) if enabled)),
            ALARM_WAKE_ACTION(state.wake),
            _ALARM_HEAD(state.back_level),
            _ALARM_FOOT(state.leg_level),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._alarm_visible:
            return ()
        return (ControllerStateSensorSpec(
            "dreamask_alarm_time", "dreamask_alarm_time", _ALARM_TIME, "mdi:alarm",
            attribute_keys=(_ALARM_ENABLED, ALARM_WEEKDAYS, ALARM_WAKE_ACTION, _ALARM_HEAD, _ALARM_FOOT),
            entity_registry_enabled_default=True, entity_category=None,
        ),)

    def _publish_state(self) -> None:
        state = [CAPABILITIES_KNOWN(self._software is not None), ALARM_VISIBLE(self._alarm_visible)]
        if self._layout_ready:
            state.append(_LAYOUT(self._layout))
        if self._rgb is not None:
            state.extend(self._light_updates(self._rgb))
        elif self._light_on is not None:
            state.append(UNDER_BED_LIGHTS_ON(self._light_on))
        if self._automatic_light is not None:
            state.append(AUTOMATIC_LIGHT(self._automatic_light))
        if self._alarm is not None:
            state.extend(self._alarm_updates(self._alarm))
        state.extend(massage_intensity(zone)(level) for zone, level in self._zone_levels.items())
        self.forward_controller_state_updates(*state)
