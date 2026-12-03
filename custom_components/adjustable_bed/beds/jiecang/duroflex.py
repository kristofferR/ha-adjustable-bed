"""Duroflex Wave controls on an isolated Jiecang G1 or G3 receiver."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import jiecang as codec
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError
from ...profiles.jiecang import DUROFLEX_NAME_NOTIFY_MS, DUROFLEX_STANDARD, DUROFLEX_WAVE, Layout
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from .qualified import QualifiedJiecangController, Receiver, _Session, qualify_receiver

if TYPE_CHECKING:
    import asyncio

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec


_WAKE_ACTIONS: Final[tuple[codec.Wake, ...]] = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2")
_MASSAGE_ZONES: Final[dict[str, codec.MassageZone]] = {"head": "back", "foot": "legs", "right": "right"}


def select_receiver(client: BleakClient, address: str, variant: str | None) -> Receiver:
    if variant not in DUROFLEX_WAVE.layouts:
        raise BedNotConnectedError("duroflex_layout")
    return qualify_receiver(
        client, address, address_error="duroflex_address", gatt_error="duroflex_gatt",
        transports=DUROFLEX_WAVE.transports,
    )


@dataclass(slots=True)
class _DuroflexSession(_Session):
    light: bool | None = None
    massage_reports: dict[str, int] = field(default_factory=dict)
    alarm_visible: bool = False
    alarm: codec.AlarmState | None = None
    clock_requested: bool = False


class DuroflexWaveController(QualifiedJiecangController[_DuroflexSession]):
    address_error = "duroflex_address"
    gatt_error = "duroflex_gatt"
    layout_error = "duroflex_layout"
    readiness_error = "duroflex_layout_report"
    name_notify_ms = DUROFLEX_NAME_NOTIFY_MS

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout = DUROFLEX_STANDARD, *,
        has_light: bool = False, has_massage: bool = False,
    ) -> None:
        super().__init__(coordinator, DUROFLEX_WAVE, layout, _DuroflexSession)
        self._split = layout in {"standard_3_split_upper", "split_series"}
        self._has_light = has_light
        self._has_massage = has_massage
        self._alarm_seen = False
        self._clock_seen = False

    def _on_report(self, session: _DuroflexSession, report: codec.Notification) -> None:
        if report.clock_requested:
            self._clock_seen = session.clock_requested = True
            if session.admitted:
                self._coordinator.hass.async_create_task(self._answer_clock(session))
        if report.alarm_visible:
            self._alarm_seen = session.alarm_visible = True
        if report.alarm is not None:
            session.alarm = report.alarm
        if self._has_light and report.legacy_light is not None:
            session.light = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(session.light))
        if self._has_massage:
            values = (("head", report.massage_back), ("right" if self._split else "foot", report.massage_legs))
            for zone, value in values:
                if value is not None:
                    session.massage_reports[zone] = session.massage_reports.get(zone, 0) + 1
                    self.forward_controller_state_updates(
                        massage_intensity(zone)(self.profile.massage_levels.index(value))
                    )

    async def _answer_clock(self, session: _DuroflexSession) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._current(session):
                await self.sync_clock()

        await self._coordinator.async_execute_controller_command(
            send, cancel_running=False, read_positions_after_operation=False,
            admit_if=lambda: self._current(session),
        )

    async def _finish_startup(self, session: _DuroflexSession, cancel: asyncio.Event) -> None:
        if session.clock_requested and not await self._write(
            session, codec.clock(dt_util.now()), cancel, command_frame=False,
        ):
            raise BedNotConnectedError(self.readiness_error)

    async def move_head_up(self) -> None:
        await self._move_axis("head" if "head" in self.profile.layouts[self._configured_layout] else "back", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head" if "head" in self.profile.layouts[self._configured_layout] else "back", False)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if not specs:
            return ()
        labels = {"head": "neck"}
        if self._split:
            labels["back"] = "back_left"
        return tuple(
            replace(spec, translation_key=labels.get(axis, spec.translation_key))
            for axis, spec in zip(self.profile.layouts[self._configured_layout], specs, strict=True)
        )

    @property
    def supports_lights(self) -> bool:
        return self._layout_verified and self._has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        session = self._live()
        target = None if session.light is None else not session.light
        # On/off needs a fresh report before another relative write.
        session.light = None
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(target),
            is_current=lambda: self._current(session) and session.light is None,
        ):
            await self._tap(codec.light_toggle(), self.profile.recall)

    async def _set_light(self, enabled: bool) -> None:
        light = self._live().light
        if light is None:
            raise self.not_supported("light on/off without receiver state")
        if light != enabled:
            await self.lights_toggle()

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    @property
    def supports_massage(self) -> bool:
        return self._layout_verified and self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    supports_massage_off_control = supports_massage_mode_step_control = supports_massage_intensity_control

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "right" if self._split else "foot"]

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage or zone not in self.massage_intensity_zones:
            raise self.not_supported("massage zone")
        if not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage level")
        frame = codec.massage(_MASSAGE_ZONES[zone], self.profile.massage_levels[level])
        await self._write_massage_levels(frame, {zone: level})

    async def _write_massage_levels(self, frame: bytes, levels: dict[str, int]) -> None:
        session = self._live()
        with ExitStack() as updates:
            for zone, level in levels.items():
                reports = session.massage_reports.get(zone, 0)
                updates.enter_context(self.sent_state(
                    massage_intensity(zone)(level),
                    is_current=lambda zone=zone, reports=reports: (
                        self._current(session) and session.massage_reports.get(zone, 0) == reports
                    ),
                ))
            await self.write_command(frame)

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self.write_command(codec.massage_mode())

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self._write_massage_levels(
            codec.massage_stop(), dict.fromkeys(self.massage_intensity_zones, 0),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return self._clock_seen

    async def sync_clock(self) -> None:
        if not self._live().clock_requested:
            raise self.not_supported("clock")
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._alarm_seen:
            return None
        return AlarmCapability(
            wake_actions=_WAKE_ACTIONS, weekdays=True,
            massage_levels=3 if self.supports_massage else 0,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self._live().alarm_visible:
            raise self.not_supported("wake alarm")
        wake = next((action for action in _WAKE_ACTIONS if action == alarm.wake_action), None)
        if wake is None:
            raise self.not_supported("wake action")
        await self.write_command(codec.alarm(
            alarm.enabled, tuple(day in alarm.weekdays for day in range(7)), alarm.hour, alarm.minute,
            wake, alarm.head_massage_level, alarm.foot_massage_level,
        ))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        alarm = self._session.alarm if self._session is not None else None
        return {"alarm": asdict(alarm)} if alarm is not None else {}


async def build_controller(ctx: BuildContext) -> BedController:
    layout = next((layout for layout in DUROFLEX_WAVE.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("duroflex_layout")
    return DuroflexWaveController(
        ctx.coordinator, layout,
        has_light=ctx.data.get(CONF_HAS_LIGHT) is True,
        has_massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
