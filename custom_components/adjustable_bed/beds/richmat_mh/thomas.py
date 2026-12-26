"""Thomas Cole Sleep on one explicitly selected Richmat receiver."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from contextvars import Context
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...bluetooth_transport import client_uses_hci_management
from ...codec import richmat as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles import richmat_thomas as app
from ...state_keys import LIGHT_TIMER_OPTION
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import ControllerButtonSpec
from ..richmat_stop import ends_position
from . import protocol as wire
from .controller import (
    ALARM_STATUS_KEY,
    INTENSITY_KEYS,
    LIGHT_TIMER_KEY,
    LIGHT_TIMER_MINUTES_KEY,
    MOTOR_MODE_KEY,
    SNORE_KEY,
    SNORE_OFF,
    VER0,
    VER1,
    Control,
    Features,
    Model,
    RichmatMhController,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

VER2: Final = "0002"
INIT: Final = {
    VER0: (*wire.INIT_VER0, app.MUSIC_QUERY),
    VER1: (*wire.INIT_VER1, app.MUSIC_QUERY),
    VER2: wire.INIT_VER2,
}
_WRITE_TIMEOUT: Final = 5.0
_VERSION_HEADER: Final = bytes.fromhex(wire.RX_VERSION_HEAD)
_CALENDAR_ACTIONS: Final = {
    0x45: "zero_g", 0x46: "anti_snore", 0x58: "tv", 0x59: "lounge",
    0x2E: "memory_1", 0x2F: "memory_2", 0x30: "memory_3",
    0xF2: "reading", 0x5D: "massage", 0xBF: "light",
}
_CALENDAR_LIST: Final = codec.record_20_len(5, 1, 0, (0,))
_LOGGER = logging.getLogger(__name__)
_NO_FEATURES: Final = Features(
    led=False,
    btn_led=False,
    aroma=False,
    snore=False,
    music=False,
    sleep=False,
    sleep_type=None,
    speech=False,
    smart_set_lock=False,
    smart_light_lock=False,
    new_alarm=False,
    alarm=(),
    snore_list=(),
    alarm_call=(),
    angles=(),
    intensity=(),
    motor_modes=(),
    call=False,
)
_MOTOR_LABELS: Final = {
    "HEAD": "Head",
    "FOOT": "Foot",
    "HEAD_FOOT_BOTH": "Head and foot",
    "PILLOW": "Pillow",
    "LUMBAR": "Lumbar",
    "MOTOR5": "Lumbar2",
    "MOTOR6": "Sixth motor",
    "ALL_MOTORS": "All motors",
    "LIFT": "Lift",
    "PILLOW_LUMBAR_BOTH_TILT": "Tilt",
}


def load_model(model_id: str) -> Model | None:
    layout = app.LAYOUTS.get(model_id)
    if layout is None:
        return None
    controls = tuple(
        control
        for route in ("L", "C", "D")
        for control in _layout_controls(layout.surface(route), route)
    )
    return Model(
        app.APP,
        model_id,
        controls,
        _NO_FEATURES._replace(
            btn_led=layout.color_page,
            led=layout.rgb_page,
            aroma=layout.aroma,
            alarm=layout.alarm,
            alarm_call=(("Memory 1", 0x2E),) if layout.second else (),
            snore=layout.snore,
        ),
    )


def _layout_controls(surface: app.Surface, route: str):
    for group, up, down in surface.motors:
        if up is not None and down is not None:
            yield Control(route, "up", "motor", group, _MOTOR_LABELS[group], up, app.KEEP_MS)
            yield Control(route, "down", "motor", group, _MOTOR_LABELS[group], down, app.KEEP_MS)
    for name, group, label in (
        ("flat", "FLAT", "Flat"),
        ("light", "UBL", "Under-bed light"),
        ("led", "LED", "LED light"),
    ):
        if (code := surface.button(name)) is not None:
            yield Control(route, "press", "motor_btn", group, label, code, 0)
    for label, recall, save in surface.memories:
        if label == "Factory reset":
            continue
        group = f"{recall:02x}_{label}"
        yield Control(route, "recall", "memory", group, label, recall, 0)
        if save is not None:
            yield Control(route, "save", "memory", group, label, save, 0)
    for label, code in surface.massage:
        yield Control(route, "press", "massage", label, label, code, 0)


async def _reject_unconfirmed_reset(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _confirmed_reset(controller: BedController) -> None:
    await require_controller(controller, ThomasController).layout_action("factory_reset")


async def _synchronize(controller: BedController) -> None:
    await require_controller(controller, ThomasController).layout_action("synchronize")


async def _toggle_child_lock(controller: BedController) -> None:
    await require_controller(controller, ThomasController).toggle_child_lock()


async def _raise_head_and_foot(controller: BedController) -> None:
    await require_controller(controller, ThomasController).raise_head_and_foot()


async def _refresh_calendar(controller: BedController) -> None:
    await require_controller(controller, ThomasController).refresh_calendar()


async def _recall_earm_yoga(controller: BedController) -> None:
    thomas = require_controller(controller, ThomasController)
    if thomas.model is None or thomas.model.model_id != "earm" or thomas.route != "L":
        raise invalid("richmat_thomas_control")
    await thomas.tap(0x58)


@dataclass(frozen=True, slots=True)
class CalendarAlarm:
    bed: int
    hour: int
    minute: int
    mode: int
    week: int


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifiers: tuple[BleakGATTCharacteristic, ...]
    response: bool
    classifier: wire.Classifier = field(
        default_factory=lambda: wire.Classifier(
            "legacy",
            rx_type="INIT",
            report_waist_off=True,
        )
    )
    version: str = VER0
    version_fragment: bytes = b""
    extended_fragment: bytes = b""
    initializing: bool = True
    startup_task: asyncio.Task[None] | None = None
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)
    ready: bool = False
    waist_probe_sent: bool = False
    waist: bool = False
    dev: dict[str, bool] = field(default_factory=dict)
    angle_max: dict[int, int] = field(default_factory=dict)
    calendar: dict[int, CalendarAlarm] = field(default_factory=dict)
    calendar_writes: set[int] = field(default_factory=set)
    calendar_refreshed: bool = False
    detection: bool = False

    @property
    def version_pending(self) -> bool:
        return len(self.version_fragment) >= 2


def _roles(client: BleakClient) -> tuple[BleakGATTCharacteristic, tuple[BleakGATTCharacteristic, ...]]:
    """Resolve the first known tuple, then the first non-system service."""
    table = client.services
    services = tuple(table)
    write_properties = {"write", "write-without-response"}
    notify_properties = {"notify", "indicate"}
    for service_uuid, write_uuid, notify_uuid in wire.GATT_MAPS:
        matched = [service for service in services if service.uuid.lower() == service_uuid]
        if not matched:
            continue
        if len(matched) != 1:
            raise BedNotConnectedError("richmat_thomas_gatt")
        writers = [char for char in matched[0].characteristics if char.uuid.lower() == write_uuid]
        notifiers = [
            char for char in matched[0].characteristics if char.uuid.lower() == notify_uuid
        ]
        if len(writers) != 1 or len(notifiers) != 1:
            # The app dereferences both UUIDs before reaching fallback.
            raise BedNotConnectedError("richmat_thomas_gatt")
        writer, notifier = writers[0], notifiers[0]
        if (
            write_properties.intersection(writer.properties)
            and notify_properties.intersection(notifier.properties)
            and table.get_characteristic(writer.handle) is writer
            and table.get_characteristic(notifier.handle) is notifier
        ):
            return writer, (notifier,)
        break
    for service in services:
        if service.uuid.lower().startswith(("00001800", "00001801")):
            continue
        writer = None
        notifiers = []
        for characteristic in service.characteristics:
            if table.get_characteristic(characteristic.handle) is not characteristic:
                continue
            if write_properties.intersection(characteristic.properties):
                writer = characteristic
            elif notify_properties.intersection(characteristic.properties):
                notifiers.append(characteristic)
        if writer is not None and notifiers:
            return writer, tuple(notifiers)
        break
    raise BedNotConnectedError("richmat_thomas_gatt")


class _StartupBranchChanged(Exception):
    """A firmware reply replaced the current startup branch."""


class ThomasController(RichmatMhController):
    """Legacy and Idea bed gestures on the explicitly selected link."""

    _app_groups = {app.APP: "legacy"}

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, protocol_variant: str | None,
        device_name: str | None = None,
        motor_group: object = None,
    ) -> None:
        super().__init__(
            coordinator, app=app.APP, protocol_variant=protocol_variant, device_name=device_name
        )
        self._link: _Link | None = None
        # A release that never went out.
        self._unreleased: Callable[[], Awaitable[None]] | None = None
        self._motor_group = motor_group if isinstance(motor_group, str) and motor_group in app.MOTOR_GROUPS else "single"
        self._address = coordinator.address.casefold()
        if self._stored_snapshot.get("app") != app.APP:
            self._stored_snapshot.clear()
            self._version = VER0
            self._waist = False
            self._dev.clear()
            self._detection = self._call_page = False
        stored_mode = self._stored_snapshot.get("transmit_mode")
        self._transmit_mode = stored_mode if type(stored_mode) is int and stored_mode in (0, 1, 2) else 0

    def set_transmit_mode(self, option: str) -> None:
        """Set the mode for later ordinary key gestures on this receiver."""
        if option not in ("0", "1", "2") or not (self._layout and self._layout.standard.motors):
            raise invalid("richmat_thomas_control")
        self._transmit_mode = int(option)
        self._persist_snapshot()

    def capability_snapshot(self) -> dict[str, object] | None:
        snapshot = super().capability_snapshot()
        if snapshot is None:
            return None
        snapshot["app"] = app.APP
        if self._transmit_mode:
            snapshot["transmit_mode"] = self._transmit_mode
        if self.route == "D":
            snapshot["angle_max"] = {str(axis): high for axis, _, _, high, _ in self._angles()}
        return snapshot

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._axes())

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def _lock_code(self) -> int | None:
        return self._surface.button("lock_direct") or self._surface.button("lock_tap")

    @property
    def _layout(self) -> app.Layout | None:
        return app.LAYOUTS[self.model.model_id] if self.model is not None else None

    @property
    def _surface(self) -> app.Surface:
        return self._layout.surface(self.route) if self._layout else app.Surface()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        data = super().protocol_diagnostics
        if self._link and self._calendar_page():
            data["calendar_alarms"] = {
                str(slot): {
                    "bed": alarm.bed, "time": f"{alarm.hour:02}:{alarm.minute:02}",
                    "mode": alarm.mode, "week": alarm.week,
                }
                for slot, alarm in self._link.calendar.items()
            }
        return data

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        layout = self._layout
        if layout is None:
            return specs
        if self._calendar_page():
            specs = (*specs, ControllerButtonSpec(
                "richmat_thomas_refresh_alarms", "Refresh alarms", _refresh_calendar,
                translation_key="richmat_thomas_refresh_alarms", icon="mdi:alarm-check", diagnostic=True,
            ))
        if self._surface.combined_up is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_combined_up",
                    "Raise head and foot",
                    _raise_head_and_foot,
                    translation_key="richmat_thomas_combined_up",
                    icon="mdi:arrow-up",
                ),
            )
        if self.route == "L" and self.model is not None and self.model.model_id == "earm":
            yoga = catalog_button("richmat_thomas_yoga", "Yoga", _recall_earm_yoga, kind=Kind.PRESET)
            if yoga is not None:
                specs = (*specs, yoga)
        if self._surface.button("sync") is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_synchronize", "Synchronize", _synchronize,
                    translation_key="richmat_thomas_synchronize", icon="mdi:sync",
                ),
            )
        if self._factory_reset_code is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_factory_reset", "Factory reset", _reject_unconfirmed_reset,
                    translation_key="factory_reset", icon="mdi:restart-alert",
                    confirmed_press_fn=_confirmed_reset, requires_confirmation=True,
                    enforce_confirmation=True, combine_sides=False,
                    scheduler_resource="configuration", entity_registry_enabled_default=False,
                ),
            )
        if self._lock_code is not None:
            specs = (
                *specs,
                ControllerButtonSpec(
                    "richmat_thomas_child_lock", "Toggle child lock", _toggle_child_lock,
                    translation_key="richmat_thomas_child_lock", icon="mdi:lock",
                    requires_confirmation=True, enforce_confirmation=True, combine_confirmed=True,
                ),
            )
        return specs

    async def layout_action(self, action: Literal["factory_reset", "synchronize"]) -> None:
        code = self._factory_reset_code if action == "factory_reset" else self._surface.button("sync")
        if code is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._run_control(Control(self.route, "press", "motor_btn", action, action, code, 0), repeat_count=1)

    @property
    def _factory_reset_code(self) -> int | None:
        return self._surface.factory_reset

    def _light_page(self) -> Literal["btn_led", "led"] | None:
        f = self._features
        if not self._dev.get("led") or self.model is None or self.model.model_id == app.WAIST_ONLY:
            return None
        if self.route != "L" or (f and f.led):
            return "led"
        return "btn_led" if f and f.btn_led else None

    def _snore_options(self) -> tuple[str, ...]:
        f = self._features
        return (SNORE_OFF, "anti_snore") if self.route == "L" and f and f.snore else ()

    def _alarm_page(self) -> bool:
        if self._calendar_page():
            return True
        if self.route == "D":
            return bool(self._features and self._features.alarm_call and self._dev.get("alarm"))
        return self.route == "L" and super()._alarm_page()

    def _calendar_page(self) -> bool:
        return bool(self.route == "L" and self._layout and self._layout.calendar)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._calendar_page():
            return super().alarm_capability
        layout = self._layout
        assert layout is not None
        return AlarmCapability(
            wake_actions=tuple(_CALENDAR_ACTIONS[mode] for mode in layout.calendar),
            weekdays=True, slots=7, requires_wake_action=True, live_check=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not self._calendar_page():
            super().validate_alarm(alarm)
            return
        capability = self.alarm_capability
        assert capability is not None
        if (
            (not alarm.enabled and not alarm.slot_provided)
            or (alarm.slot_provided and not 1 <= alarm.slot <= 7)
            or (alarm.enabled and alarm.wake_action not in capability.wake_actions)
        ):
            raise invalid("richmat_thomas_control")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if not self._calendar_page():
            await super().check_alarm(alarm)
            return
        self.validate_alarm(alarm)
        link = self._ready_link()
        self._require_calendar(link)
        self._calendar_slot(link, alarm)

    @staticmethod
    def _calendar_slot(link: _Link, alarm: AlarmRequest) -> int:
        if alarm.slot_provided:
            return alarm.slot
        if not link.calendar_refreshed:
            raise invalid("alarm_refresh_needed")
        for slot in range(1, 8):
            if slot not in link.calendar and slot not in link.calendar_writes:
                return slot
        raise invalid("richmat_thomas_calendar_full")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self._calendar_page():
            await super().configure_alarm(alarm)
            return
        self.validate_alarm(alarm)
        link = self._ready_link()
        self._require_calendar(link)
        slot = self._calendar_slot(link, alarm)
        if alarm.enabled and alarm.slot_provided:
            await self._list_calendar(link)
            await asyncio.sleep(wire.ALARM_TASK_SLEEP_S)
        if alarm.enabled:
            layout = self._layout
            assert layout is not None
            mode = next(mode for mode in layout.calendar if _CALENDAR_ACTIONS[mode] == alarm.wake_action)
            week = 1 | sum(1 << (7 - day) for day in alarm.weekdays)
            current = link.calendar.get(slot)
            bed = current.bed if current is not None else 0
            frame = codec.record_20_len(5, 1, 1, (slot, bed, alarm.hour, alarm.minute, mode, week))
        else:
            frame = codec.record_20_len(5, 2, 1, (slot,))
        await self._write_on(
            link, frame, admit=lambda: self._require_calendar(link),
            on_submit=(lambda: link.calendar_writes.add(slot)) if alarm.enabled else None,
        )
        await asyncio.sleep(wire.ALARM_TASK_SLEEP_S)
        await self._list_calendar(link)

    def _require_calendar(self, link: _Link) -> None:
        self._require_branch(link, "L")
        if not self._calendar_page():
            note_frame_skipped()
            raise invalid("richmat_thomas_control")

    async def _list_calendar(self, link: _Link, *, count_write: bool = False) -> None:
        self._require_calendar(link)
        # No end marker means a missing row is not evidence that its slot was freed.
        await self._write_on(
            link, _CALENDAR_LIST, admit=lambda: self._require_calendar(link), count_write=count_write,
        )

    async def refresh_calendar(self) -> None:
        link = self._ready_link()
        await self._list_calendar(link, count_write=True)
        await asyncio.sleep(0.2)
        await self._sync_calendar(link, count_write=False)
        # AlarmNewFrag.onResume reads the list, then sends the two clock records
        # 200 ms apart. Require that flow and at least one received row.
        if link.calendar and not self._coordinator.cancel_command.is_set():
            self._require_calendar(link)
            link.calendar_refreshed = True

    async def raise_head_and_foot(self) -> None:
        code = self._surface.combined_up
        if code is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        control = Control(
            self.route, "up", "motor", "HEAD_FOOT_BOTH", "Head and foot", code, app.KEEP_MS
        )
        count, _ = self.motor_pulse_settings()
        await self._run_control(control, repeat_count=count)

    @property
    def supports_explicit_light_off_control(self) -> bool:
        # Keep off routed here across reconnects. The write requires a fresh LED reply.
        return self._surface.button("light_off") is not None or bool(
            self.route == "L" and self._layout and self._layout.color_page
        )

    async def lights_off(self) -> None:
        if not self.supports_explicit_light_off_control:
            await super().lights_off()
            return
        motor_off = self._surface.button("light_off")
        await self._run_control(
            Control(
                self.route, "press", "motor_btn", "UBL", "Under-bed light off",
                motor_off if motor_off is not None else wire.BTN_LED_OFF_CODE, 0,
            ),
            repeat_count=1,
            page=None if motor_off is not None else "led",
        )

    async def write_light_timer(self, seconds: int, shown: int) -> None:
        minutes = self._light_page() == "btn_led"
        if not 0 <= shown <= (15 if minutes else 300) or seconds != shown * (60 if minutes else 1):
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        with self.sent_state(LIGHT_TIMER_OPTION(self._timer_label(shown))):
            await self.write_command(wire.light_timer_frame(seconds))

    def _timer_label(self, value: int) -> str:
        if not value:
            return "Always on"
        return f"{value} min" if self._light_page() == "btn_led" else f"{value} s"

    @property
    def supports_light_timer(self) -> bool:
        return self._light_page() is not None

    @property
    def light_timer_options(self) -> list[str]:
        maximum = 15 if self._light_page() == "btn_led" else 300
        return [self._timer_label(value) for value in range(maximum + 1)] if self.supports_light_timer else []

    async def set_light_timer(self, timer_option: str) -> None:
        options = self.light_timer_options
        if timer_option not in options:
            raise invalid("richmat_thomas_control")
        value = options.index(timer_option)
        await self.write_light_timer(value * (60 if self._light_page() == "btn_led" else 1), value)

    @property
    def controller_number_specs(self):
        return tuple(
            spec for spec in super().controller_number_specs
            if spec.key not in (LIGHT_TIMER_KEY, LIGHT_TIMER_MINUTES_KEY)
        )

    async def toggle_child_lock(self) -> None:
        link = self._ready_link()
        code = self._lock_code
        if code is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        if self._surface.button("lock_direct") is not None:
            await self._write_on(
                link, wire.control_frame(code, self._transmit_mode),
                admit=lambda: self._require_branch(link, "L"),
            )
        else:
            await self._run_control(
                Control("L", "press", "motor_btn", "LOCK", "Child lock", code, 0), repeat_count=1,
            )

    async def _write_stop_key(self, code: int) -> None:
        link, mode = self._ready_link(), self._transmit_mode

        async def release() -> None:
            await self._write_on(
                link, wire.stop_frame(mode), cancel=asyncio.Event(), count_write=False
            )
            self._unreleased = None

        self._unreleased = release
        await self._write_on(
            link, wire.control_frame(code, mode), cancel=asyncio.Event(), count_write=False
        )

    @ends_position
    async def stop_all(self) -> None:
        # The coordinator cancels the current gesture, which owns its release.
        # This frame has no verified meaning as a free-standing global STOP, so
        # only a release that never went out is sent.
        if (release := self._unreleased) is None:
            note_frame_skipped()
            return
        await release()

    @property
    def route(self) -> str:
        return self._route_for_version(self.version)

    def _route_for_version(self, version: str) -> str:
        if version == VER0:
            return "L"
        return "D" if version == VER2 and self._layout and self._layout.second else "C"

    @property
    def motor_mode_options(self) -> tuple[str, ...]:
        layout = self._layout
        if layout is None or not self._surface.motors:
            return ()
        return next((options for group, options in layout.modes if group == self._motor_group), ())

    async def set_motor_mode(self, option: str) -> None:
        if option not in self.motor_mode_options:
            raise invalid("richmat_thomas_control")
        route = self.route
        numbered = option.startswith("mode")
        mode = wire.MOTOR_MODE_BITS[option.capitalize() if numbered else option.upper()]
        if route == "L":
            self.set_transmit_mode(str(mode - 1))
            self.forward_controller_state_updates(MOTOR_MODE_KEY(option))
            return
        frame = (
            codec.record_20_len(0x0B, 2, 1, (0, mode - 1 if numbered else mode))
            if route == "D" else wire.motor_mode_frame(mode)
        )
        link = self._ready_link()
        with self.sent_state(MOTOR_MODE_KEY(option)):
            await self._write_on(link, frame, admit=lambda: self._require_branch(link, route))

    def _supports_version(self, version: str) -> bool:
        layout = self._layout
        return layout is not None and (version != VER2 or layout.first is not None or layout.second is not None)

    def _angles(self) -> tuple[tuple[int, str, int, int, int], ...]:
        angles = self._surface.angles
        if self.route == "C":
            return tuple((axis, label, 0, maximum, 0) for axis, label, maximum, _ in angles)
        if self.route != "D":
            return ()
        if self._link is not None:
            maxima = self._link.angle_max
        else:
            stored = self._stored_snapshot.get("angle_max")
            maxima = {
                axis: value
                for axis, _, _, _ in angles
                if isinstance(stored, dict)
                and isinstance(value := stored.get(str(axis)), int)
                and 0 < value <= 0xFF
            }
        return tuple(
            (axis, label, 0, maxima.get(axis, default), 0) for axis, label, default, _ in angles
        )

    def _intensities(self) -> tuple[tuple[str, str | None, int, int], ...]:
        return (
            (("head", "Head", 0, 7), ("foot", "Foot", 0, 7))
            if self._surface.intensity
            else ()
        )

    async def set_angle(self, bits: int, angle: int) -> None:
        link = self._ready_link()
        route = self.route
        self._check_motion_backend(link)

        def admit() -> None:
            self._require_branch(link, route)
            if not any(
                axis == bits and low <= angle <= high for axis, _, low, high, _ in self._angles()
            ):
                note_frame_skipped()
                raise invalid("richmat_thomas_control")

        admit()
        await asyncio.sleep(wire.ANGLE_SEND_DELAY_S)
        if route == "D":
            frame = codec.record_20_len(1, 3, 1, (bits, 0, abs(angle)))
        else:
            mode = next(mode for axis, _label, _maximum, mode in self._surface.angles if axis == bits)
            frame = wire.angle_frame(mode, angle)
        await self._write_on(link, frame, admit=admit)
        await self.follow_autonomous_move()

    async def _ask_move_feedback(self) -> None:
        link = self._ready_link()
        if self.route == "D":
            await self._write_on(
                link,
                wire.EXTENDED_ANGLE_QUERY,
                admit=lambda: self._require_branch(link, "D"),
                count_write=False,
            )

    async def write_massage_intensity(self, zone: str, value: int) -> None:
        link = self._ready_link()
        route = self.route
        spec = next((entry for entry in self._intensities() if entry[0] == zone), None)
        if spec is None or not spec[2] <= value <= spec[3]:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        values = {**self._intensity, zone: value}
        frame = (
            codec.record_20_len(2, 1, 1, (1 if zone == "head" else 2, value))
            if route == "D" else wire.massage_intensity_frame(values["head"], values["foot"])
        )
        await asyncio.sleep(wire.ANGLE_SEND_DELAY_S)
        with self.sent_state(INTENSITY_KEYS[zone](value)):
            await self._write_on(link, frame, admit=lambda: self._require_branch(link, route))
        if self._is_current(link) and not self._coordinator.cancel_command.is_set():
            self._intensity[zone] = value

    async def set_snore(self, option: str) -> None:
        link = self._ready_link()
        if option not in self._snore_options():
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        with self.sent_state(SNORE_KEY(option)):
            await self._write_on(
                link,
                wire.snore_frame(0 if option == SNORE_OFF else 0x46, self._transmit_mode),
                admit=lambda: self._require_branch(link, "L"),
                on_submit=lambda: setattr(link.classifier, "rx_type", "SNORE"),
            )

    async def richmat_mh_aroma(
        self, mode2_startup_minutes: int, mode3_startup_minutes: int, mode3_pause_hours: int
    ) -> None:
        values = (mode2_startup_minutes, mode3_startup_minutes, mode3_pause_hours)
        if any(not 1 <= value <= high for value, high in zip(values, (60, 60, 12), strict=True)):
            raise invalid("richmat_thomas_control")
        link = self._ready_link()

        def admit() -> None:
            self._require_branch(link, "L")
            if not self._aroma_page() or not link.dev.get("aroma"):
                note_frame_skipped()
                raise invalid("richmat_thomas_control")

        for index, (function, value) in enumerate(zip(wire.AROMA_FUNCTIONS, values, strict=True)):
            if index:
                await asyncio.sleep(wire.AROMA_TASK_SLEEP_S)
            await self._write_on(link, wire.aroma_frame(function, value), admit=admit)

    @property
    def supports_clock_sync(self) -> bool:
        return self._calendar_page() or self.route == "D" and self._alarm_page()

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise NotImplementedError("The selected Thomas layout has no clock page")
        link = self._ready_link()
        if self._calendar_page():
            await self._sync_calendar(link)
        else:
            await self._write_alarm_clock(link)

    async def _sync_calendar(self, link: _Link, *, count_write: bool = True) -> None:
        now = dt_util.now()
        raw_offset = (now.utcoffset() or timedelta()) - (now.dst() or timedelta())
        standard_time = now.replace(tzinfo=timezone(raw_offset))
        for index, frame in enumerate(codec.time_sync(now, standard_time, build=codec.record_20_len)):
            if index:
                await asyncio.sleep(0.2)
            await self._write_on(
                link, frame, admit=lambda: self._require_calendar(link), count_write=count_write
            )

    async def _write_alarm_clock(self, link: _Link, *, count_write: bool = True) -> None:
        now = dt_util.now()
        for frame in wire.clock_frames(now.hour, now.minute, now.second):
            await self._write_on(
                link,
                frame,
                admit=lambda: self._require_alarm(link, "D"),
                count_write=count_write,
            )

    async def richmat_mh_alarm(
        self,
        *,
        enabled: bool,
        minutes: int,
        position: str | None,
        massage: Sequence[str],
        slot: int | None,
    ) -> None:
        if self._calendar_page():
            raise invalid("richmat_thomas_control")
        link = self._ready_link()
        route = self.route
        action = self._alarm_request(enabled=enabled, position=position, massage=massage, slot=slot)
        frames = wire.TX_ALARM_CANCEL if action is None else wire.alarm_frames(minutes, action)
        if route == "D":
            await self._write_alarm_clock(link, count_write=False)
        for index, frame in enumerate(frames):
            if index:
                await asyncio.sleep(wire.ALARM_TASK_SLEEP_S)
            await self._write_on(
                link, frame, admit=lambda: self._require_alarm(link, route),
                on_submit=lambda: setattr(link.classifier, "rx_type", "ALARM"),
            )

    def _require_alarm(self, link: _Link, route: str) -> None:
        self._require_branch(link, route)
        if not self._alarm_page() or not link.dev.get("alarm"):
            note_frame_skipped()
            raise invalid("richmat_thomas_control")

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
            and self._coordinator.address.casefold()
            == self._address
            == link.client.address.casefold()
        )

    def _require_current(self, link: _Link) -> None:
        if (
            not self._is_current(link)
            or not link.subscribed
            or link.client.services.get_characteristic(link.writer.handle) is not link.writer
            or any(
                link.client.services.get_characteristic(char.handle) is not char
                for char in link.notifiers
            )
        ):
            note_frame_skipped()
            raise BedNotConnectedError

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if self.model is None:
            raise BedNotConnectedError("richmat_thomas_layout")
        if client is None or not client.is_connected or client.address.casefold() != self._address:
            raise BedNotConnectedError("richmat_thomas_gatt")
        self._write_char, notifiers = _roles(client)
        self._notify_chars = list(notifiers)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self.model is None:
            raise BedNotConnectedError("richmat_thomas_layout")
        async with self.ble_lock:
            if self._link is not None and self._is_current(self._link):
                return
            client = self.client
            if (
                client is None
                or not client.is_connected
                or client.address.casefold() != self._address
            ):
                raise BedNotConnectedError("richmat_thomas_gatt")
            writer, notifiers = _roles(client)
            self._write_char, self._notify_chars = writer, list(notifiers)
            link = self._link = _Link(
                client,
                self._coordinator.connection_generation,
                writer,
                notifiers,
                "write-without-response" not in writer.properties,
            )

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if any(sender is characteristic for characteristic in link.notifiers) and self._is_current(link):
                    self._receive(link, data, sender.uuid)

            try:
                for notifier in notifiers:
                    await client.start_notify(notifier, receive)
                    link.subscribed.append(notifier)
            except BaseException:
                if self._is_current(link):
                    for subscribed in link.subscribed:
                        with suppress(BleakError, OSError):
                            await client.stop_notify(subscribed)
                if self._link is link:
                    self.on_disconnect()
                raise
        try:
            await self._initialize(link)
        except BaseException:
            if self._link is link:
                with suppress(BleakError, OSError):
                    await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        async with self.ble_lock:
            try:
                if self._is_current(link):
                    for subscribed in link.subscribed:
                        await link.client.stop_notify(subscribed)
            finally:
                if self._link is link:
                    self.on_disconnect()

    def on_disconnect(self) -> None:
        if self._link is not None and self._link.startup_task is not None:
            self._link.startup_task.cancel()
        self._link = None

    def _receive(self, link: _Link, data: bytearray, uuid: str) -> None:
        payload = bytes(data)
        if not payload:
            return
        self.forward_raw_notification(uuid, payload)
        payload = self._receive_version(link, payload)
        if not payload:
            return
        if self._receive_extended(link, payload):
            return
        if (
            not link.classifier.buffer and payload.startswith(b"\x6e")
            and link.classifier.rx_type not in ("ALARM", "SNORE")
        ):
            link.classifier.rx_type = "INIT"
        for event in link.classifier.feed(payload):
            if event.kind in ("init", "alarm", "snore"):
                self._receive_bed_status(link, event.data)
            elif event.kind == "motor_angle" and self._angles():
                axis = int(event.data, 2)
                if self.route == "D":
                    self._apply_angle(axis + 1, event.extra[0])
                elif self.model is not None and self.model.model_id in ("3i_2", "4i_2"):
                    # These older maps use "01"/"02"; a legacy reply can only match "01".
                    if axis == 1:
                        self._apply_angle(0, event.extra[0])
                else:
                    self._apply_angle(axis, event.extra[0])
            elif event.kind == "motor_mode":
                self._apply_motor_mode(event.data)
            elif event.kind == "massage" and self._intensities() and len(event.data) == 12:
                self._apply_intensity({"head": int(event.data[9:12], 2), "foot": int(event.data[6:9], 2)})
            elif event.kind == "memory_arrival":
                self._apply_memory_arrival(event.data)
            elif event.kind == "detection_available" and link.version == VER0:
                link.detection = True
                if link.ready:
                    self._publish(link)
            elif event.kind.startswith("detection_") and link.detection:
                self._apply(event)
            elif event.kind == "waist_init" and link.waist_probe_sent and link.version != VER2:
                link.waist = True
                self._apply_waist(wire.parse_waist_init(event.data, match_keys=True))
                if link.ready:
                    self._publish(link)
            elif event.kind == "waist_off" and link.waist:
                link.waist = False
                if link.ready:
                    self._publish(link)
            elif event.kind == "waist" and link.waist:
                self._apply_waist(wire.parse_waist_piece(event.data))

    def _receive_bed_status(self, link: _Link, reply: str) -> None:
        if reply == wire.RX_LED:
            link.dev["led"] = True
        elif reply == wire.RX_AROMA:
            link.dev["aroma"] = True
        elif reply == wire.RX_ALARM or (reply == wire.RX_ALARM_MULTI and link.version == VER0):
            link.dev["alarm"] = True
        elif reply == wire.RX_ALARM_SET_SUCCESS and self._alarm_page():
            self.forward_controller_state_update(ALARM_STATUS_KEY, "set")
        elif (
            reply == wire.RX_ALARM_DEL_SUCCESS and self._alarm_page() and not self._snore_options()
        ):
            # GARM also uses this reply to confirm clearing its anti-snore position.
            self.forward_controller_state_update(ALARM_STATUS_KEY, "cancelled")
        elif reply.startswith(wire.RX_CALLBACK_PREFIX):
            self._apply_snore(reply)
        if link.ready:
            self._publish(link)

    def _receive_extended(self, link: _Link, payload: bytes) -> bool:
        if payload.startswith(b"\x6e\x20"):
            link.extended_fragment = b""
        elif not link.extended_fragment or payload.startswith((b"\x6e", b"\x5e")):
            link.extended_fragment = b""
            return False
        frame = link.extended_fragment + payload
        if len(frame) < 3 or (len(frame) < frame[2] <= 17):
            link.extended_fragment = frame
            return True
        link.extended_fragment = b""
        if len(frame) != frame[2] or len(frame) < 8 or not codec.is_valid(frame):
            return True
        if frame[3:5] == b"\x05\x01" and len(frame) == 13 and frame[5] in (2, 3):
            slot, bed, hour, minute, mode, week = frame[6:12]
            if self._calendar_page() and 1 <= slot <= 7 and bed <= 9 and hour < 24 and minute < 60:
                link.calendar[slot] = CalendarAlarm(bed, hour, minute, mode, week)
            return True
        if self._route_for_version(link.version) != "D":
            return True
        if frame[3:5] == b"\x01\x03" and len(frame) in (10, 13):
            for offset in range(6, len(frame) - 1, 3):
                self._apply_angle(frame[offset], str(frame[offset + 2]))
        elif frame[3:5] == b"\x01\x05" and len(frame) == 17:
            for offset in (6, 11):
                axis, maximum = frame[offset], frame[offset + 4]
                if axis in (1, 2) and maximum > 0:
                    link.angle_max[axis] = maximum
                    if axis in self._measured_angles:
                        self._apply_angle(axis, self._measured_angles[axis])
            if link.ready:
                self._publish(link)
        elif frame[3:5] == b"\x02\x01" and len(frame) in (9, 11) and self._intensities():
            values = dict(self._intensity)
            for offset in range(6, len(frame) - 1, 2):
                zone = {1: "head", 2: "foot"}.get(frame[offset])
                if zone is not None:
                    value = frame[offset + 1]
                    values[zone] = min(value, 7)
            self._apply_intensity(values)
        elif frame[3:5] == b"\x01\x04":
            self._apply_motor_mode(format(frame[6] & 3, "02b"))
        elif frame[3] == 0x0B and len(frame) > 8 and frame[7] <= 2:
            self._apply_motor_mode(format(frame[7] + 1, "02b"))
        return True

    def _receive_version(self, link: _Link, payload: bytes) -> bytes:
        if payload.startswith(_VERSION_HEADER) or (
            len(payload) >= 2 and _VERSION_HEADER.startswith(payload)
        ):
            candidate = payload
            link.classifier.buffer = ""
        elif link.version_fragment and not payload.startswith((b"\x6e", b"\x5e")):
            candidate = link.version_fragment + payload
        elif not link.version_fragment and _VERSION_HEADER.startswith(payload):
            link.version_fragment = payload
            return b""
        else:
            if not link.version_pending:
                link.version_fragment = b""
            return payload
        if not candidate.startswith(_VERSION_HEADER) and not _VERSION_HEADER.startswith(candidate):
            link.version_fragment = b""
            self._queue_startup(link)
            return candidate
        if len(candidate) < 5:
            link.version_fragment = candidate
            return b""
        link.version_fragment = b""
        version = wire.reported_version(candidate.hex())
        if version is not None and version != link.version:
            link.version = version
            link.ready = False
            link.waist_probe_sent = link.waist = False
            link.dev.clear()
            link.angle_max.clear()
            link.calendar.clear()
            link.detection = False
            link.classifier.rx_type = "INIT"
            link.extended_fragment = b""
            self._measured_angles.clear()
            self._intensity = {"head": 0, "foot": 0}
            self._publish(link)
        self._queue_startup(link)
        return b""

    def _queue_startup(self, link: _Link) -> None:
        if not link.ready and not link.initializing and self._supports_version(link.version):
            link.initializing = True
            link.startup_task = asyncio.create_task(self._resume_startup(link), context=Context())

    async def _resume_startup(self, link: _Link) -> None:
        async def startup(controller: BedController) -> None:
            if controller is self:
                await self._initialize_branch(link)

        try:
            await self._coordinator.async_execute_controller_query(
                startup,
                preemptible=False,
                run_if=lambda: self._is_current(link),
                preserve_idle_deadline=True,
            )
        except BedNotConnectedError, BleakError, TimeoutError, OSError:
            _LOGGER.debug("Thomas Cole Sleep firmware startup failed", exc_info=True)
        finally:
            link.initializing = False
            link.startup_task = None

    def _publish(self, link: _Link) -> None:
        self._version = link.version
        self._dev = dict(link.dev)
        self._detection = link.detection
        self._waist = link.waist and link.version in INIT
        self._persist_snapshot()

    async def _initialize(self, link: _Link) -> None:
        try:
            await asyncio.sleep(app.VERSION_PROBE_DELAY)
            await self._write_on(link, wire.TX_VERSION, cancel=asyncio.Event(), count_write=False)
            await asyncio.sleep(app.VERSION_WAIT)
            await self._initialize_branch(link)
        finally:
            link.initializing = False

    async def _initialize_branch(self, link: _Link) -> None:
        while not link.version_pending:
            version = link.version
            frames = INIT.get(version)
            if frames is None or not self._supports_version(version):
                raise BedNotConnectedError("richmat_thomas_version")

            def require_branch(version: str = version) -> None:
                if link.version != version or link.version_pending:
                    raise _StartupBranchChanged

            def mark_waist_probe() -> None:
                link.waist_probe_sent = True

            try:
                for frame in frames:
                    await self._write_on(
                        link,
                        frame,
                        cancel=asyncio.Event(),
                        count_write=False,
                        admit=require_branch,
                        on_submit=mark_waist_probe if frame == wire.TX_WAIST_MATTRESS else None,
                    )
                    await asyncio.sleep(app.INIT_INTERVALS[version])
                require_branch()
            except _StartupBranchChanged:
                continue
            self._require_current(link)
            if not link.waist and self.model is not None and self.model.model_id == app.WAIST_ONLY:
                raise BedNotConnectedError("richmat_thomas_waist")
            if not link.waist and version == VER1 and not (
                self._controls() or self._angles() or (self._layout and link.dev.get("led"))
                or self.motor_mode_options
            ):
                raise BedNotConnectedError("richmat_thomas_version")
            link.ready = True
            self._publish(link)
            return

    async def _write_on(
        self,
        link: _Link,
        frame: bytes,
        *,
        cancel: asyncio.Event | None = None,
        count_write: bool = True,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.KEEP_MS,
        admit: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        retry_in_progress: bool = False,
    ) -> None:
        event = cancel if cancel is not None else self._coordinator.cancel_command

        def check() -> None:
            self._require_current(link)
            if admit is not None:
                admit()

        backend = native_bluez_backend(link.client)

        async def write_bluez(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client,
                backend,
                link.writer,
                outbound,
                response=link.response,
                admit=check,
                on_submit=self._submits(frame, on_submit),
                retry_in_progress=retry_in_progress,
            )

        self._require_current(link)
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            characteristic=link.writer,
            response=link.response,
            expected_client=link.client,
            cancel_event=event,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            wall_clock_pacing=True,
            before_write=check,
            on_submit=on_submit if backend is None else None,
            write_operation=write_bluez if backend is not None else None,
            track_command_write=count_write,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
        )

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready or link.version_pending:
            note_frame_skipped()
            raise BedNotConnectedError
        self._require_current(link)
        return link

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.KEEP_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._ready_link()

        def require_page() -> None:
            if command[:2] == bytes((codec.MATTRESS, wire.WAIST)):
                if link.ready and not link.version_pending and link.version in INIT and link.waist:
                    return
                note_frame_skipped()
                raise invalid("richmat_thomas_waist")
            match command[:2]:
                case b"\x6e\x0b" | b"\x6e\x0c" if self._light_page() and link.dev.get("led"):
                    self._require_branch(link, self.route)
                    return
                case b"\x6e\x88" if command in (wire.TX_START_DETECTION, wire.TX_STOP_DETECTION) and link.detection:
                    self._require_branch(link, "L")
                    return
            note_frame_skipped()
            raise invalid("richmat_thomas_control")

        if repeat_count != 1:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._write_on(link, command, cancel=cancel_event, admit=require_page)

    async def tap(self, code: int) -> None:
        control = next((item for item in self._controls() if item.code == code), None)
        if control is None:
            note_frame_skipped()
            raise invalid("richmat_thomas_control")
        await self._run_control(control, repeat_count=1)

    def _require_branch(self, link: _Link, route: str) -> None:
        if not link.ready or link.version_pending or self._route_for_version(link.version) != route:
            note_frame_skipped()
            raise invalid("richmat_thomas_version")

    def _check_motion_backend(self, link: _Link) -> None:
        if link.response and client_uses_hci_management(link.client):
            note_frame_skipped()
            raise invalid("richmat_thomas_backend")

    async def _run_control(
        self, control: Control, *, repeat_count: int, page: str | None = None
    ) -> None:
        link = self._ready_link()
        moving = control.area == "motor" or control.kind == "recall" or control.group == "FLAT"
        if moving:
            self._check_motion_backend(link)
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        submitted = False
        mode = self._transmit_mode

        def admit() -> None:
            self._require_branch(link, control.route)
            if page is not None and (not self._light_page() or not link.dev.get(page)):
                note_frame_skipped()
                raise invalid("richmat_thomas_control")
            if cancel.is_set() or (
                context is not None
                and (
                    (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                    or (
                        context.hold_deadline is not None
                        and asyncio.get_running_loop().time() >= context.hold_deadline
                    )
                )
            ):
                note_frame_skipped()
                raise asyncio.CancelledError

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not self._is_current(link):
                self._unreleased = None
                return
            self._unreleased = release
            await self._write_on(
                link,
                wire.stop_frame(mode),
                cancel=asyncio.Event(),
                count_write=False,
                retry_in_progress=True,
            )
            self._unreleased = None
            if context is not None:
                context.cleanup_stop_sent = True

        try:
            await self._write_on(
                link,
                wire.control_frame(control.code, mode),
                cancel=cancel,
                repeat_count=repeat_count,
                repeat_delay_ms=control.keep_ms or app.KEEP_MS,
                admit=admit,
                on_submit=mark_submitted,
            )
        finally:
            if submitted:
                await self._release_after(wire.STOP_DELAY_S, release)
