"""Dreamask, Dreamotion and Dream Motion HD app profiles, from accepted APK reports.

Movement, presets and memory come from the shared Jiecang glue. This module
keeps what these apps add: their transport choice and startup queries,
capability-gated RGB lighting, the bed alarm and wake executor, and rename.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.const import CONF_ADDRESS
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability
from ...card import CARD_MASSAGE, memory_card
from ...codec import jiecang as codec
from ...codec.jiecang import Notification, TransportKey, Wake
from ...command_scheduler import (
    Delivery,
    admit_frame,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_frame_written,
)
from ...const import (
    BED_TYPE_JIECANG_APP,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_JIECANG_APP_LAYOUT,
    CONF_JIECANG_APP_PROFILE,
    CONF_JIECANG_APP_TRANSPORT,
    HAS_LIGHT_DEFAULTS,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    APP_LAYOUT_AXES,
    APP_PROFILES,
    COMFORT_MOTION,
    DREAMASK_V2,
    DREAMHD,
    DREAMOTION_108,
    DREAMOTION_108_LIGHT_REFRESH,
    QUERY_LIGHT,
    Layout,
    Schedule,
    Tap,
    automatic_light_on,
    is_bilateral,
    light_toggle_command,
    massage_command,
    massage_zones,
    preset_command,
    wake_schedule,
)
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)
from ..family_actions import YogaPresetActions
from .controller import RELEASE_TIMEOUT_S, JiecangProfileController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...codec.jiecang import MassageZone
    from ...coordinator import AdjustableBedCoordinator

_ZONES: dict[str, MassageZone] = {"head": "back", "foot": "legs", "right": "right"}
CAPABILITIES_KNOWN: Final = StateKey[bool]("jiecang_capabilities_known")
ALARM_VISIBLE: Final = StateKey[bool]("jiecang_alarm_visible")
ALARM: Final = StateKey[dict[str, object]]("jiecang_alarm")
_ALARM_ENABLED: Final = StateKey[bool]("alarm_enabled")
_ALARM_TIME: Final = StateKey[str]("alarm_time")
_ALARM_DAYS: Final = StateKey[tuple[str, ...]]("weekdays")
_ALARM_WAKE: Final = StateKey[str | None]("wake_action")
_ALARM_HEAD: Final = StateKey[int | None]("head_massage_level")
_ALARM_FOOT: Final = StateKey[int | None]("foot_massage_level")
_WEEKDAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WAKE_PRESETS: tuple[Wake, ...] = (
    "flat",
    "zero_g",
    "anti_snore",
    "memory_1",
    "memory_2",
    "yoga",
)
LIGHT_TIMEOUTS: Final = (0, 60, 120, 180, 240, 300, 600, 900, 1200, 1500, 1800)


@dataclass
class DreamHDLightControls:
    """E18 consumer state, distinct from a physical RGB/sensor capability claim.

    Android visibility constants are retained in diagnostics: 0 visible, 4 hidden,
    8 gone. A positive feature reply deliberately does not clear suppression.
    HA additionally honors the user's explicit has_light gate.
    """

    picker: int = 4
    human: int = 4
    container: int = 4
    suppressed: bool = False

    def connected(self) -> None:
        self.picker = self.human = self.container = 4
        self.suppressed = False

    def receive(self, update: Notification, *, has_light: bool, split_series: bool) -> None:
        if update.rgb is not None and not self.suppressed:
            self.picker = 0
        if update.capabilities is not None and has_light:
            if update.capabilities.light_config:
                self.picker = self.human = self.container = 0
            else:
                self.picker = 8
                self.human = self.container = 4
                self.suppressed = True
        if update.reapply_layout and not has_light and not split_series:
            self.picker = self.human = self.container = 4


class JiecangAppController(JiecangProfileController, YogaPresetActions):
    """Control the complete artifact-proven app profiles without guessing hardware."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        profile: str,
        layout: str,
        transport: str = "auto",
        has_light: bool = True,
        stop_recalled_positions: bool = True,
        has_massage: bool = False,
    ) -> None:
        app = APP_PROFILES.get(profile)
        if app is None or app is COMFORT_MOTION:
            raise ValueError("Select an explicit Jiecang app profile")
        if layout not in APP_LAYOUT_AXES:
            raise ValueError("Select an explicit Jiecang app actuator layout")
        selected: Layout | None = next((key for key in app.layouts if key == layout), None)
        if selected is None:
            raise ValueError("Layout unavailable in Dream Motion HD")
        if transport not in ("auto", *app.transports):
            raise ValueError("Unknown Jiecang app transport")
        super().__init__(coordinator, app, selected, stop_recalled_positions=stop_recalled_positions)
        self._layout: Layout = selected
        self.dreamhd = app is DREAMHD
        self._updated_dreamotion = app is DREAMOTION_108
        if self._updated_dreamotion:
            self._recall_stop_frame = None
        self._candidates: tuple[TransportKey, ...] = tuple(
            key for key in app.transports if transport in ("auto", key)
        )
        self._transport = ""
        self._notify_uuids: tuple[str, ...] = ()
        self._name_uuid: str | None = None
        self._name_wrapped = False
        self._late_name_uuid: str | None = None
        self._bootstrap_ready = False
        self._has_light = has_light
        self._has_massage = not self._updated_dreamotion or has_massage or selected in (
            "split_series", "split_after_bilateral"
        )
        self._subscriptions: list[str] = []
        self._started = False
        self._capabilities: codec.Capabilities | None = None
        self._capabilities_received = asyncio.Event()
        self._rgb: codec.RGBState | None = None
        self._rgb_received = asyncio.Event()
        self._rgb_reports = 0
        self._power_reports = 0
        self._light_on: bool | None = None
        self._automatic_light: bool | None = None
        self._alarm: codec.AlarmState | None = None
        self._alarm_visible = False
        self._massage = dict.fromkeys(massage_zones(self._layout, self.profile), 0)
        self._massage_report = 0
        if app is not DREAMASK_V2:
            self.forward_controller_state_updates(*self._massage_levels())
        self._clock_task: asyncio.Task[None] | None = None
        self._hd_light = DreamHDLightControls()

    def _select_transport(self) -> None:
        if self.client is None or self.client.services is None:
            raise ConnectionError("Discover GATT services before using this app profile")
        services = self.client.services
        g1_or_g3 = any(
            services.get_service(codec.TRANSPORTS[key].service_uuid) is not None
            for key in ("g1", "g3")
        )
        complete_profiles = set()
        for key in ("g1", "g3"):
            transport = codec.TRANSPORTS[key]
            service = services.get_service(transport.service_uuid)
            if service and all(
                role and service.get_characteristic(role) is not None
                for role in (transport.write_uuid, transport.notify_uuid, transport.name_uuid)
            ):
                complete_profiles.add(key)
        candidates = self._candidates
        if self._updated_dreamotion:
            # The app keeps the last command characteristic discovered. Its
            # name pointer and name encoding are selected independently.
            candidates = tuple(
                key for service in services for key in self._candidates
                if service.uuid.casefold() == codec.TRANSPORTS[key].service_uuid
            )
            complete_profiles.intersection_update(candidates)
        channels = []
        for key in candidates:
            if key == "g2" and self.profile.key == "dreamask" and not g1_or_g3:
                continue
            transport = codec.TRANSPORTS[key]
            service = services.get_service(transport.service_uuid)
            if service is None:
                continue
            characteristic = service.get_characteristic(transport.write_uuid)
            data = service.get_characteristic(transport.notify_uuid)
            if characteristic is None or data is None:
                continue
            if self._updated_dreamotion and not {"notify", "indicate"}.intersection(data.properties):
                continue
            properties = set(characteristic.properties)
            if "write" not in properties and "write-without-response" not in properties:
                continue
            self._write_with_response = self._uses_write_response(properties)
            self._transport = key
            self._bootstrap_ready = (
                bool(complete_profiles) if key == "g2" else key in complete_profiles
            )
            self._write_uuid = transport.write_uuid
            channels.append(transport.notify_uuid)
            self._name_uuid = (
                transport.name_uuid
                if transport.name_uuid and service.get_characteristic(transport.name_uuid)
                else None
            )
            self._name_wrapped = key == "g3"
            self._late_name_uuid = self._name_uuid if key == "g3" else None
            if not self._updated_dreamotion:
                break
        if not channels:
            raise ConnectionError("No supported GATT roles for the selected app and transport")
        self._notify_uuids = tuple(channels)
        if self._updated_dreamotion:
            name_routes = [key for key in candidates if key in ("g1", "g3") and key in complete_profiles]
            self._name_uuid = codec.TRANSPORTS[name_routes[-1]].name_uuid if name_routes else None
            self._name_wrapped = "g1" not in name_routes
            self._late_name_uuid = self._name_uuid if "g3" in name_routes else None
            self._bootstrap_ready = bool(name_routes)

    def _uses_write_response(self, properties: Collection[str]) -> bool:
        # Android initializes a dual-mode characteristic to WRITE_TYPE_NO_RESPONSE.
        return "write" in properties and (
            not self._updated_dreamotion or "write-without-response" not in properties
        )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self.dreamhd or self._updated_dreamotion

    @property
    def controller_entity_discovery_complete(self) -> bool:
        """Return whether any expected capability response was received."""
        return not self._bootstrap_ready or self._capabilities_received.is_set()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app_profile": self.profile.key,
            "layout": self.layout,
            "transport": self._transport,
            "capabilities_known": self._capabilities is not None,
            "capabilities": asdict(self._capabilities) if self._capabilities else None,
            "alarm": asdict(self._alarm) if self._alarm else None,
            "alarm_visible": self._alarm_visible,
            "dreamhd_light_controls": asdict(self._hd_light) if self.dreamhd else None,
        }

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self._bind_wire_client()
        self._notify_callback = callback
        if self._started:
            return
        self._select_transport()
        receive = self._guard_notifications(self._handle_notification)
        if self.dreamhd or self._updated_dreamotion:
            if self.dreamhd:
                self._hd_light.connected()
            # Retain Yoga, but never reuse stale light state after reconnecting.
            self._rgb = None
            self._rgb_received.clear()
            self._light_on = None
            self._automatic_light = None
            if self._updated_dreamotion and self._has_light:
                self.forward_controller_state_updates(
                    UNDER_BED_LIGHTS_ON(None), UNDER_BED_LIGHTS_RGB(None), LIGHT_LEVEL(None),
                    LIGHT_TIMER_OPTION(None), AUTOMATIC_LIGHT(None),
                )
        try:
            for uuid in self._notify_uuids:
                self._require_wire_session()
                await client.start_notify(uuid, receive)
                self._subscriptions.append(uuid)
            # HA awaits CCCD setup, avoiding the Android descriptor/query race.
            if self._bootstrap_ready:
                if await self._pause(1000, self._coordinator.cancel_command):
                    raise ConnectionError("Notification initialization cancelled")
                ready_time = asyncio.get_running_loop().time()
                if not await self._schedule(self.profile.bootstrap):
                    raise ConnectionError("Notification initialization cancelled")
                if not self._capabilities_received.is_set():
                    try:
                        await asyncio.wait_for(self._capabilities_received.wait(), 0.5)
                    except TimeoutError:
                        pass
                if self._late_name_uuid:
                    self._require_wire_session()
                    characteristic = client.services.get_characteristic(self._late_name_uuid)
                    if characteristic and "notify" in characteristic.properties:
                        elapsed = asyncio.get_running_loop().time() - ready_time
                        if await self._pause(
                            3000 - elapsed * 1000, self._coordinator.cancel_command
                        ):
                            raise ConnectionError("Notification initialization cancelled")
                        self._require_wire_session()
                        await client.start_notify(self._late_name_uuid, receive)
                        self._subscriptions.append(self._late_name_uuid)
            self._require_wire_session()
            self._started = True
        except BaseException:
            await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        client = self._retire_notifications()
        self._cancel_clock_reply()
        subscriptions, self._subscriptions = self._subscriptions, []
        self._started = False
        self._notify_callback = None
        if client is not None:
            for uuid in subscriptions:
                if not self._wire_is_current():
                    break
                await client.stop_notify(uuid)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._cancel_clock_reply()

    def _cancel_clock_reply(self) -> None:
        if self._clock_task is not None:
            self._clock_task.cancel()
            self._clock_task = None

    def _handle_notification(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._updated_dreamotion or sender.uuid != self._name_uuid:
            self.forward_raw_notification(sender.uuid, bytes(data))
        levels = self.profile.massage_levels
        update = codec.parse_notification(
            bytes(data), massage_levels=levels, max_alarm_level=255 if self._updated_dreamotion else 3,
        )
        if update is None:
            return
        if self.dreamhd:
            self._hd_light.receive(
                update, has_light=self._has_light, split_series=self.layout == "split_series"
            )
        if update.capabilities is not None:
            self._capabilities = update.capabilities
            self._capabilities_received.set()
        if update.rgb is not None:
            self._rgb_reports += 1
            self._rgb = update.rgb
            self._light_on = update.rgb.on
            self._rgb_received.set()
        if update.legacy_light is not None and (
            not self.dreamhd or update.legacy_light or self._has_light
        ):
            self._power_reports += 1
            self._light_on = update.legacy_light
            if self._rgb is not None:
                self._rgb = replace(self._rgb, on=update.legacy_light)
        if update.automatic_light is not None and (self._has_light or not self._updated_dreamotion):
            self._automatic_light = automatic_light_on(self.profile, update.automatic_light)
        if update.alarm_visible:
            self._alarm_visible = True
        if update.alarm is not None:
            self._alarm = (
                replace(update.alarm, wake=self._alarm.wake)
                if (self.dreamhd or self._updated_dreamotion) and update.alarm.wake is None and self._alarm
                else update.alarm
            )
        for zone, value in (("back", update.massage_back), ("legs", update.massage_legs)):
            mapped = "right" if zone == "legs" and is_bilateral(self._layout) else zone
            if value is not None and mapped in self._massage:
                self._massage[mapped] = levels.index(value)
        if update.massage_back is not None or update.massage_legs is not None:
            self._massage_report += 1
        if (self.dreamhd or self._updated_dreamotion) and update.massage_legs is not None and "right" in self._massage:
            # The app consumes byte 6 for both legs and right back, not a third offset.
            self._massage["right"] = levels.index(update.massage_legs)
        self._publish_state()
        if update.clock_requested and (self._clock_task is None or self._clock_task.done()):
            self._clock_task = self._coordinator.hass.async_create_task(self._respond_with_clock())

    async def _respond_with_clock(self) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._wire_is_current():
                await self._write_clock()

        if self._wire_is_current():
            await self._coordinator.async_execute_controller_command(send, cancel_running=False)

    def _publish_state(self) -> None:
        state = [
            CAPABILITIES_KNOWN(self._capabilities is not None),
            ALARM_VISIBLE(self._alarm_visible),
        ]
        if self._automatic_light is not None:
            state.append(AUTOMATIC_LIGHT(self._automatic_light))
        if self._light_on is not None:
            state.append(UNDER_BED_LIGHTS_ON(self._light_on))
        if self._rgb is not None:
            state.extend(self._rgb_updates(self._rgb))
        if self._alarm is not None:
            state.extend(self._clock_alarm_updates(self._alarm))
        self.forward_controller_state_updates(*state, *self._massage_levels())

    @staticmethod
    def _rgb_updates(rgb: codec.RGBState) -> tuple[StateUpdate, ...]:
        return (
            UNDER_BED_LIGHTS_RGB((rgb.red, rgb.green, rgb.blue)),
            LIGHT_LEVEL(rgb.brightness),
            LIGHT_TIMER_OPTION(str(rgb.seconds)),
        )

    def _clock_alarm_updates(self, alarm: codec.AlarmState) -> list[StateUpdate]:
        updates = [ALARM(asdict(alarm))]
        if self._updated_dreamotion:
            updates += [
                _ALARM_ENABLED(alarm.enabled), _ALARM_TIME(f"{alarm.hour:02d}:{alarm.minute:02d}"),
                _ALARM_DAYS(tuple(day for day, enabled in zip(_WEEKDAYS, alarm.weekdays, strict=True) if enabled)),
                _ALARM_WAKE(alarm.wake),
                _ALARM_HEAD(alarm.back_level if alarm.back_level <= 3 else None),
                _ALARM_FOOT(alarm.leg_level if alarm.leg_level <= 3 else None),
            ]
        return updates

    def _massage_levels(self) -> list[StateUpdate]:
        return [
            massage_intensity(key)(self._massage[value])
            for key, value in _ZONES.items()
            if value in self._massage
        ]

    async def move_lumbar_up(self) -> None:
        await self._move_axis("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self._move_axis("lumbar", False)

    async def move_lumbar_stop(self) -> None:
        await self.stop_all()

    async def move_neck_up(self) -> None:
        await self.move_head_up()

    async def move_neck_down(self) -> None:
        await self.move_head_down()

    async def move_neck_stop(self) -> None:
        await self.stop_all()

    async def move_bed_height_up(self) -> None:
        await self._move_axis("bed_height", True)

    async def move_bed_height_down(self) -> None:
        await self._move_axis("bed_height", False)

    async def move_bed_height_stop(self) -> None:
        await self.stop_all()

    async def _send_releases(
        self, releases: Schedule, interrupted: asyncio.Event, *, elapsed_ms: float = 0,
    ) -> None:
        if not self._updated_dreamotion or releases is not self.profile.hold.releases:
            await super()._send_releases(releases, interrupted, elapsed_ms=elapsed_ms)
            return
        await settled(self._release_direction(releases[0][0] - elapsed_ms, interrupted))

    async def _release_direction(self, first_delay: float, interrupted: asyncio.Event) -> None:
        client = self.client
        generation = self._coordinator.connection_generation
        # A STOP can shorten the first delay, but the two releases stay 100 ms apart.
        await self._pause(first_delay, interrupted)
        await self._stop_motion()
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = (generation, client)

    async def stop_all(self) -> None:
        context = current_command_context()
        if self._updated_dreamotion and context is not None and any(
            owner.cleanup_stop_matches(self._coordinator.connection_generation, self.client)
            for owner in context.preempted_contexts
        ):
            return
        await super().stop_all()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("flat",) if self._updated_dreamotion else ()

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if self._updated_dreamotion and key == "preset_flat":
            # Android supplies its own long-press timeout. This delay is for the card.
            return ControllerHoldSpec("flat", start_delay_ms=200, tap_before_hold=True)
        return super().standard_button_hold_spec(key)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(f"holding {control}")
        interval = self.profile.hold.repeat_ms
        repeats = self.leased_hold_refreshes(interval) or (duration_ms + interval - 1) // interval
        await self.write_command(preset_command(self._layout, "flat"), repeats, interval)

    async def _tap(self, command: bytes, tap: Tap) -> None:
        if tap.release is None:
            await super()._tap(command, tap)
            return

        release_due = False

        def mark_submitted() -> None:
            nonlocal release_due
            release_due = True

        try:
            await self._write_profile_command(command, tap.repeats, tap.repeat_ms, on_submit=mark_submitted)
            if release_due:
                await self._pause(tap.release_after_ms, self._coordinator.cancel_command)
            elif self.dreamhd and self._coordinator.cancel_command.is_set():
                # HD ends even a cancelled tap with a short release.
                release_due = True
        finally:
            if release_due:
                context = current_command_context()
                paired_yoga = (
                    context is not None and context.group_id is not None
                    and command == preset_command(self._layout, "yoga")
                )
                async with asyncio.timeout(RELEASE_TIMEOUT_S if self._updated_dreamotion or paired_yoga else None):
                    await self.write_command(tap.release, cancel_event=asyncio.Event())

    async def _click(self, command: bytes, release_after_ms: int | None = None) -> None:
        """Tap with the app's release; Dream Motion HD always releases after 100 ms."""
        tap = self.profile.recall
        if release_after_ms is not None and not self.dreamhd:
            tap = Tap(release_after_ms=release_after_ms, release=tap.release)
        await self._tap(command, tap)

    @property
    def supports_preset_yoga(self) -> bool:
        return self._capabilities is not None and self._capabilities.yoga

    @property
    def reported_preset_yoga(self) -> bool | None:
        return self.supports_preset_yoga if self._capabilities is not None else None

    def command_capabilities_require_live(self, action: str) -> bool:
        return action == "yoga"

    @property
    def command_capability_session(self) -> object | None:
        return self._wire_session if self._wire_is_current() else None

    def _check_write(self, command: bytes) -> None:
        if not self.supports_preset_yoga and (
            command == preset_command(self._layout, "yoga")
            or (len(command) == 14 and command[2:4] == b"\x51\x08" and command[9] == codec.WAKE_CODES["yoga"])
        ):
            raise invalid("option_unavailable")

    async def preset_yoga(self) -> None:
        if not self.supports_preset_yoga:
            raise ValueError("The bed has not reported that it offers yoga. Reconnect it and try again")
        await self._preset("yoga")

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self._updated_dreamotion

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1)) if self._updated_dreamotion else frozenset()

    async def program_memory(self, memory_num: int) -> None:
        if self._updated_dreamotion:
            raise invalid("button_confirmation_required")
        await super().program_memory(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    # Massage

    @property
    def supports_massage(self) -> bool:
        return self._has_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self._updated_dreamotion and self._layout in ("split_series", "split_after_bilateral")

    @property
    def supports_massage_off_control(self) -> bool:
        return self._has_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self._has_massage

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return [key for key, value in _ZONES.items() if value in self._massage] if self._has_massage else []

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones:
            raise ValueError("This bed model has no such massage zone")
        target = _ZONES[zone]
        command = massage_command(self.profile, self._layout, target, level)
        if self._updated_dreamotion:
            await self._set_reported_massage(target, level, command, release=is_bilateral(self._layout))
            return
        if is_bilateral(self._layout):
            await self._click(command)
        else:
            await self.write_command(command)
        if not self.dreamhd and not self._coordinator.cancel_command.is_set():
            self._massage[target] = level
            self._publish_state()

    async def _set_reported_massage(
        self, target: MassageZone, level: int, command: bytes, *, release: bool,
    ) -> None:
        key = next(key for key, zone in _ZONES.items() if zone == target)
        report = self._massage_report

        def current() -> bool:
            return self._wire_is_current() and self._massage_report == report

        def cache(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and current():
                self._massage[target] = level

        try:
            with delivered(cache), self.sent_state(massage_intensity(key)(level), is_current=current):
                await self.write_command(command)
            if release:
                await self._pause(self.profile.recall.release_after_ms, self._coordinator.cancel_command)
        finally:
            if release:
                await self.write_command(codec.LONG_RELEASE, cancel_event=asyncio.Event())

    async def _set_split_back(self, side: MassageZone, level: int) -> None:
        if self._layout != "split_after_bilateral" or not self._updated_dreamotion:
            raise self.not_supported("split back massage")
        await self._set_reported_massage(
            side, level, codec.massage(side, self.profile.massage_levels[level]), release=False,
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._layout != "split_after_bilateral" or not self._updated_dreamotion:
            return ()
        return (
            ControllerNumberSpec(
                "dreamotion_split_left_massage", "dreamotion_split_left_massage", massage_intensity("head"),
                0, 3, 1, lambda c, level: require_controller(c, JiecangAppController)._set_split_back("back", int(level)),
                card=CARD_MASSAGE,
            ),
            ControllerNumberSpec(
                "dreamotion_split_right_massage", "dreamotion_split_right_massage", massage_intensity("right"),
                0, 3, 1, lambda c, level: require_controller(c, JiecangAppController)._set_split_back("right", int(level)),
                card=CARD_MASSAGE,
            ),
        )

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        # The zone intensity numbers set any level, so no step buttons.
        return False

    async def massage_head_up(self) -> None:
        await self.set_massage_intensity("head", min(3, self._massage["back"] + 1))

    async def massage_head_down(self) -> None:
        await self.set_massage_intensity("head", max(0, self._massage["back"] - 1))

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return False

    async def massage_foot_up(self) -> None:
        await self.set_massage_intensity("foot", min(3, self._massage.get("legs", 0) + 1))

    async def massage_foot_down(self) -> None:
        await self.set_massage_intensity("foot", max(0, self._massage.get("legs", 0) - 1))

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        command = codec.massage_mode(bilateral=is_bilateral(self._layout))
        if self.dreamhd:
            await self.write_command(command)
        else:
            await self._click(command, 1000)

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self.write_command(codec.massage_stop(bilateral=is_bilateral(self._layout)))
        if not self._coordinator.cancel_command.is_set():
            self._massage = dict.fromkeys(self._massage, 0)
            self._publish_state()

    # Lights

    @property
    def supports_lights(self) -> bool:
        return self._has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._has_light

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_light_color_control

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._updated_dreamotion and self._has_light

    @property
    def publishes_rgb_light_state(self) -> bool:
        return self._updated_dreamotion

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return self._updated_dreamotion

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return self._updated_dreamotion and self._has_light

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        if self._updated_dreamotion and self._has_light and self._rgb is None:
            return ("under_bed_lights",)
        return super().unavailable_controller_entity_keys

    @property
    def uses_native_rgb_power(self) -> bool:
        return self._updated_dreamotion

    @property
    def supports_light_color_control(self) -> bool:
        if self.dreamhd:
            return self._has_light and self._hd_light.picker == 0
        return (
            self._has_light
            and (self._updated_dreamotion or not is_bilateral(self._layout))
            and self._capabilities is not None
            and self._capabilities.light_config
        )

    @property
    def supported_color_mode(self) -> str | None:
        if self.supports_light_color_control:
            return "rgb"
        return "onoff" if self.has_dynamic_light_color_modes else None

    @property
    def supported_color_modes(self) -> frozenset[str]:
        return frozenset({"onoff"}) if self.supported_color_mode == "onoff" else super().supported_color_modes

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (self._rgb.red, self._rgb.green, self._rgb.blue) if self._rgb else None

    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def supports_light_timer(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_timer_available_fn(self) -> Callable[[BedController], bool] | None:
        if not self._updated_dreamotion:
            return super().light_timer_available_fn
        return lambda controller: (
            isinstance(controller, JiecangAppController)
            and controller.supports_light_timer
            and controller._rgb is not None
        )

    @property
    def light_timer_options(self) -> list[str]:
        return [str(seconds) for seconds in LIGHT_TIMEOUTS]

    async def _known_rgb(self) -> codec.RGBState:
        if self._rgb is None:
            await self.write_command(
                codec.query() if self.dreamhd else QUERY_LIGHT,
                repeat_count=2,
                repeat_delay_ms=100,
            )
            try:
                await asyncio.wait_for(self._rgb_received.wait(), 1.0)
            except TimeoutError as error:
                raise ValueError(
                    "No light state received; preserving unknown color and timer settings"
                ) from error
        assert self._rgb is not None
        return self._rgb

    async def _write_rgb(self, state: codec.RGBState) -> None:
        await self._write_light_setting(state, repeats=0)

    async def _write_light_setting(self, state: codec.RGBState, *, repeats: int) -> None:
        if state.seconds not in LIGHT_TIMEOUTS and not self._updated_dreamotion:
            raise ValueError("Unsupported light timeout")
        packet = codec.rgb(state.red, state.green, state.blue, state.brightness, state.seconds, state.on)
        if not self._updated_dreamotion:
            await self.write_command(packet)
            if not self._coordinator.cancel_command.is_set():
                self._rgb = state
                self._light_on = state.on
                self._publish_state()
            return

        rgb_reports = self._rgb_reports
        power_reports = self._power_reports

        def rgb_current() -> bool:
            return self._wire_is_current() and self._rgb_reports == rgb_reports

        def power_current() -> bool:
            return rgb_current() and self._power_reports == power_reports

        def cache(delivery: Delivery) -> None:
            if not rgb_current():
                return
            if delivery is Delivery.SENT:
                if power_current():
                    self._light_on = state.on
                self._rgb = replace(state, on=self._light_on) if self._light_on is not None else state
            elif delivery is Delivery.PARTIAL:
                if power_current():
                    self._light_on = None
                self._rgb = None
                self._rgb_received.clear()

        # Settle the cache before notifying listeners. A power-only report
        # supersedes the on/off bit, but not the color, level or timer.
        settings = self._rgb_updates(state)
        with (
            self.sent_state(UNDER_BED_LIGHTS_ON(state.on), *settings, is_current=power_current),
            self.sent_state(*settings, is_current=lambda: rgb_current() and not power_current()),
            delivered(cache),
        ):
            await self.write_command(packet)
            try:
                if repeats and await self._pause(100, self._coordinator.cancel_command):
                    note_frame_skipped()
                    return
                for _ in range(repeats):
                    await self.write_command(packet)
            except asyncio.CancelledError:
                note_frame_skipped()
                raise

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise ValueError("Lighting was not configured")
        state = await self._known_rgb()
        if self.dreamhd:
            try:
                await self._write_rgb(replace(state, on=not state.on))
                if await self._pause(100, self._coordinator.cancel_command):
                    return
                await self.write_command(codec.SHORT_RELEASE)
                if await self._pause(100, self._coordinator.cancel_command):
                    return
                await self.write_command(light_toggle_command(self.profile))
                await self._pause(100, self._coordinator.cancel_command)
            finally:
                await self.write_command(codec.SHORT_RELEASE, cancel_event=asyncio.Event())
            return
        try:
            await self._write_rgb(replace(state, on=not state.on))
            if not await self._pause(150, self._coordinator.cancel_command):
                await self.write_command(light_toggle_command(self.profile))
                await self._pause(80, self._coordinator.cancel_command)
        finally:
            await self._send_releases(
                ((0, codec.SHORT_RELEASE), (0, codec.LONG_RELEASE)), asyncio.Event()
            )

    async def lights_on(self) -> None:
        if not self.supports_lights:
            raise ValueError("Lighting was not configured")
        if self._updated_dreamotion and self._light_on is True:
            return
        state = await self._known_rgb()
        if not self._updated_dreamotion:
            await self._write_rgb(replace(state, on=True))
        elif not state.on:
            await self.lights_toggle()

    async def lights_off(self) -> None:
        if not self.supports_lights:
            raise ValueError("Lighting was not configured")
        if self._updated_dreamotion and self._light_on is False:
            return
        state = await self._known_rgb()
        if not self._updated_dreamotion:
            await self._write_rgb(replace(state, on=False))
        elif state.on:
            await self.lights_toggle()

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control:
            raise ValueError("Color lighting requires the bed's reported capability")
        state = await self._known_rgb()
        await self._write_rgb(
            replace(state, red=rgb_color[0], green=rgb_color[1], blue=rgb_color[2],
                    on=self._updated_dreamotion or state.on)
        )

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self._updated_dreamotion:
            await super().set_light_color_with_level(rgb_color, level)
            return
        if not self.supports_light_color_control:
            raise self.not_supported("color lighting")
        red, green, blue = rgb_color
        state = replace(await self._known_rgb(), red=red, green=green, blue=blue, brightness=level, on=True)
        await self._write_light_setting(state, repeats=2 if level == 0 else 1)

    async def set_light_level(self, level: int) -> None:
        if not self.supports_light_level_control:
            raise ValueError("Light level requires the bed's reported capability")
        current = await self._known_rgb()
        state = replace(current, brightness=level, on=self._updated_dreamotion or current.on)
        await self._write_light_setting(state, repeats=2 if level == 0 else 1)

    async def set_light_timer(self, timer_option: str) -> None:
        if not self.supports_light_timer or timer_option not in self.light_timer_options:
            raise ValueError("Unsupported light timer")
        current = await self._known_rgb()
        state = replace(current, seconds=int(timer_option), on=self._updated_dreamotion or current.on)
        await self._write_light_setting(state, repeats=1)

    @property
    def supports_automatic_light(self) -> bool:
        if self.dreamhd:
            return self._has_light and self._hd_light.human == 0
        return self.supports_light_color_control

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._updated_dreamotion:
            return ()
        buttons = [self._save_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets)]
        if not self._has_light:
            return tuple(buttons)
        buttons.append(ControllerButtonSpec(
            "dreamotion_refresh_light", "Refresh light settings",
            lambda c: require_controller(c, JiecangAppController)._refresh_light_settings(),
            translation_key="dreamotion_refresh_light", diagnostic=True, cancel_movement=False,
        ))
        if self.supports_automatic_light and self._automatic_light is None:
            buttons.append(ControllerButtonSpec(
                "dreamotion_toggle_automatic_light", "Toggle automatic light",
                lambda c: require_controller(c, JiecangAppController)._toggle_automatic_light(),
                translation_key="dreamotion_toggle_automatic_light", icon="mdi:lightbulb-auto",
            ))
        return tuple(buttons)

    @staticmethod
    def _save_button(slot: int) -> ControllerButtonSpec:
        return ControllerButtonSpec(
            key=f"program_memory_{slot}", name=f"Save memory {slot}",
            translation_key=f"program_memory_{slot}", icon="mdi:content-save",
            press_fn=lambda c: c.program_memory(slot),
            confirmed_press_fn=lambda c: c.program_memory_confirmed(slot),
            cancel_movement=False, requires_confirmation=True, enforce_confirmation=True,
            combine_confirmed=True, save_preset_slot=slot,
            card=memory_card(slot, save=True),
        )

    async def _refresh_light_settings(self) -> None:
        if not self._has_light:
            raise self.not_supported("under-bed light")
        await self._schedule(DREAMOTION_108_LIGHT_REFRESH)

    async def _toggle_automatic_light(self) -> None:
        if not self.supports_automatic_light:
            raise self.not_supported("automatic light")
        if self._automatic_light is not None:
            await self.set_automatic_light(not self._automatic_light)
            return
        await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)

    async def set_automatic_light(self, enabled: bool) -> None:
        if not self.supports_automatic_light:
            raise ValueError("Automatic lighting requires the bed's reported capability")
        # No startup query is known to ask for this report, so only wait for
        # one still in flight from the connect-time queries.
        if not await self.await_report(lambda: self._automatic_light is not None):
            if self._coordinator.cancel_command.is_set():
                return
            raise ValueError("Read automatic-light state before changing its toggle")
        if not self.supports_automatic_light:
            raise ValueError("Automatic lighting requires the bed's reported capability")
        if self._automatic_light != enabled:
            if self.dreamhd:
                await self._click(codec.AUTOMATIC_LIGHT_TOGGLE)
            else:
                await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)
            if not self._coordinator.cancel_command.is_set():
                self._automatic_light = enabled
                self._publish_state()

    # Rename

    @property
    def supports_device_rename(self) -> bool:
        if self._name_uuid is None:
            return False
        if not self._updated_dreamotion:
            return True
        characteristic = self.client.services.get_characteristic(self._name_uuid) if self.client else None
        return characteristic is not None and bool({"write", "write-without-response"}.intersection(characteristic.properties))

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return self._updated_dreamotion or super().device_rename_needs_live_validation

    def validate_device_rename(self, name: str) -> None:
        self._encode_name(name)

    def _encode_name(self, name: str) -> bytes:
        payload = self._name_rule.encode(name)
        if self._updated_dreamotion and self._name_wrapped and 10 <= len(payload) <= 15:
            raise invalid("dreamotion_g3_name_length")
        return codec.g3_name(payload) if self._name_wrapped else payload

    async def rename_device(self, name: str) -> None:
        client = self._bind_wire_client()
        uuid = self._name_uuid
        if not uuid or not self.supports_device_rename:
            raise ValueError("This bed cannot be renamed")
        command = self._encode_name(name)
        characteristic = client.services.get_characteristic(uuid)
        if characteristic is None:
            raise ValueError("This bed cannot be renamed")
        response = self._uses_write_response(characteristic.properties)
        for offset in (0, 500):
            if await self._pause(offset, self._coordinator.cancel_command):
                note_frame_skipped()
                return
            if not self._updated_dreamotion:
                self._record_command_trace(uuid, command, response=response, characteristic=characteristic)
            async with self._ble_lock:
                self._require_wire_session()
                admit_frame(self._coordinator.cancel_command)
                await client.write_gatt_char(uuid, command, response=response)
                self._require_wire_session()
                note_frame_written(self._coordinator.cancel_command)

    # Alarm and wake

    @property
    def supports_clock_alarm(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return self._updated_dreamotion

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            await super().sync_clock()
            return
        await self._write_clock()

    async def _write_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._updated_dreamotion:
            return ()
        return (ControllerStateSensorSpec(
            "dreamotion_alarm_time", "dreamotion_alarm_time", _ALARM_TIME, "mdi:alarm",
            attribute_keys=(_ALARM_DAYS, _ALARM_WAKE, _ALARM_HEAD, _ALARM_FOOT),
        ),)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self._updated_dreamotion:
            return ()
        return (ControllerStateBinarySensorSpec(
            "dreamotion_alarm_enabled", "dreamotion_alarm_enabled", _ALARM_ENABLED, "mdi:alarm",
        ),)

    @property
    def supports_wake_routine(self) -> bool:
        return True

    @staticmethod
    def _wake_preset(preset: str) -> Wake:
        if preset not in _WAKE_PRESETS:
            raise ValueError("Unsupported wake preset")
        return next(value for value in _WAKE_PRESETS if value == preset)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        yoga = ("yoga",) if self.supports_preset_yoga else ()
        return AlarmCapability(
            wake_actions=("flat", "zero_g", "anti_snore", "memory_1", "memory_2", *yoga),
            weekdays=True,
            massage_levels=3 if self._has_massage else 0,
        )

    async def configure_clock_alarm(
        self,
        *,
        enabled: bool,
        weekdays: Sequence[int],
        hour: int,
        minute: int,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        if any(day not in range(7) for day in weekdays) or len(set(weekdays)) != len(weekdays):
            raise ValueError("Weekdays must be distinct Monday=0 through Sunday=6")
        if not self._has_massage and (head_level or foot_level):
            raise self.not_supported("alarm massage")
        wake = self._wake_preset(preset)
        if wake == "yoga" and not self.supports_preset_yoga:
            raise ValueError("The bed has not reported that it offers yoga. Reconnect it and try again")
        selected = tuple(day in weekdays for day in range(7))
        requested = codec.AlarmState(enabled, selected, hour, minute, wake, head_level, foot_level)
        previous = self._alarm

        def current() -> bool:
            return self._wire_is_current() and (self._alarm is previous or self._alarm == requested)

        def cache(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and current():
                self._alarm = requested

        with delivered(cache), self.sent_state(*self._clock_alarm_updates(requested), is_current=current):
            await self.write_command(codec.alarm(enabled, selected, hour, minute, wake, head_level, foot_level))

    def validate_wake_massage(self, head_level: int, foot_level: int) -> None:
        if not self._has_massage and (head_level or foot_level):
            raise self.not_supported("alarm massage")

    async def execute_wake_routine(
        self,
        *,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        self.validate_wake_massage(head_level, foot_level)
        schedule = wake_schedule(
            self.profile, self._layout, self._wake_preset(preset), head_level, foot_level
        )
        completed = False
        try:
            completed = await self._schedule(schedule)
        finally:
            if self.dreamhd:
                # Android's broadcast executor omits preset release and cancellation.
                try:
                    await self.write_command(codec.SHORT_RELEASE, cancel_event=asyncio.Event())
                finally:
                    if not completed:
                        await self.stop_wake_routine()
            elif not completed:
                await self.write_command(codec.LONG_RELEASE, cancel_event=asyncio.Event())

    async def stop_wake_routine(self) -> None:
        """Stop the app alarm's massage, whose packet is standard even on bilateral beds."""
        await self.write_command(codec.massage_stop(), cancel_event=asyncio.Event())
        self._massage = dict.fromkeys(self._massage, 0)
        self._publish_state()


def require_app_transport(client: BleakClient, data: Mapping[str, Any]) -> None:
    """Raise ConnectionError unless the link exposes the selected app's GATT roles.

    A guided change checks a candidate link with the controller's own transport
    selection, so the check is exactly what the runtime will require.
    """
    from ...const import (
        CONF_JIECANG_APP_LAYOUT,
        CONF_JIECANG_APP_PROFILE,
        CONF_JIECANG_APP_TRANSPORT,
    )

    if (address := data.get(CONF_ADDRESS)) and client.address.casefold() != address.casefold():
        raise BedNotConnectedError("bed_changed")

    # The probe link discards the state a controller publishes at construction.
    link = cast(
        "AdjustableBedCoordinator",
        SimpleNamespace(
            client=client,
            controller_state={},
            handle_controller_state_updates=lambda *_updates: None,
        ),
    )
    profile = data[CONF_JIECANG_APP_PROFILE]
    layout = data[CONF_JIECANG_APP_LAYOUT]
    transport = data.get(CONF_JIECANG_APP_TRANSPORT, "auto")
    if profile == DREAMASK_V2.key:
        from .dreamask import select_roles

        select_roles(client, transport)
        return
    controller: JiecangProfileController
    if profile == COMFORT_MOTION.key:
        from ..comfort_motion import ComfortMotionController

        controller = ComfortMotionController(link, layout=layout, transport=transport)
    else:
        controller = JiecangAppController(link, profile=profile, layout=layout, transport=transport)
    controller._select_transport()


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the controller for the stored app profile."""
    if ctx.client is not None and ctx.client.address.casefold() != ctx.coordinator.address.casefold():
        raise BedNotConnectedError("bed_changed")
    data = ctx.data
    if data[CONF_JIECANG_APP_PROFILE] == DREAMASK_V2.key:
        await ctx.preload("jiecang.dreamask")
        from .dreamask import DreamaskController

        return DreamaskController(
            ctx.coordinator,
            layout=data[CONF_JIECANG_APP_LAYOUT],
            transport=data.get(CONF_JIECANG_APP_TRANSPORT, "auto"),
            has_light=data.get(CONF_HAS_LIGHT, True),
            has_massage=data.get(CONF_HAS_MASSAGE, False),
        )
    if data[CONF_JIECANG_APP_PROFILE] == "comfort_motion":
        await ctx.preload("comfort_motion")
        from ..comfort_motion import ComfortMotionController

        return ComfortMotionController(
            ctx.coordinator,
            layout=data[CONF_JIECANG_APP_LAYOUT],
            transport=data.get(CONF_JIECANG_APP_TRANSPORT, "auto"),
            has_light=data.get(CONF_HAS_LIGHT, True),
        )
    return JiecangAppController(
        ctx.coordinator,
        profile=data[CONF_JIECANG_APP_PROFILE],
        layout=data[CONF_JIECANG_APP_LAYOUT],
        transport=data.get(CONF_JIECANG_APP_TRANSPORT, "auto"),
        has_light=data.get(CONF_HAS_LIGHT, HAS_LIGHT_DEFAULTS[BED_TYPE_JIECANG_APP]),
        has_massage=data.get(CONF_HAS_MASSAGE, False),
    )
