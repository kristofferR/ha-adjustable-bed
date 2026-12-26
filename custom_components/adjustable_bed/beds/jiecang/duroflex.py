"""Duroflex Wave controls on an isolated Jiecang G1 or G3 receiver."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import jiecang as codec
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError
from ...profiles.jiecang import DUROFLEX_NAME_NOTIFY_MS, DUROFLEX_STANDARD, DUROFLEX_WAVE, Layout
from .accessories import AccessoryController, AccessorySession
from .qualified import Receiver, qualify_receiver

if TYPE_CHECKING:
    import asyncio

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec


_WAKE_ACTIONS: Final[tuple[codec.Wake, ...]] = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2")


def select_receiver(client: BleakClient, address: str, variant: str | None) -> Receiver:
    if variant not in DUROFLEX_WAVE.layouts:
        raise BedNotConnectedError("duroflex_layout")
    return qualify_receiver(
        client, address, address_error="duroflex_address", gatt_error="duroflex_gatt",
        transports=DUROFLEX_WAVE.transports,
    )


@dataclass(slots=True)
class _DuroflexSession(AccessorySession):
    alarm_visible: bool = False
    alarm: codec.AlarmState | None = None


class DuroflexWaveController(AccessoryController[_DuroflexSession]):
    address_error = "duroflex_address"
    gatt_error = "duroflex_gatt"
    layout_error = "duroflex_layout"
    readiness_error = "duroflex_layout_report"
    name_notify_ms = DUROFLEX_NAME_NOTIFY_MS
    tap_to_stop_recall = True

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout = DUROFLEX_STANDARD, *,
        has_light: bool = False, has_massage: bool = False,
    ) -> None:
        self._split = layout in {"standard_3_split_upper", "split_series"}
        super().__init__(
            coordinator, DUROFLEX_WAVE, layout, _DuroflexSession, has_light=has_light, has_massage=has_massage,
            massage_zones={"head": "back", "right": "right"} if self._split else {"head": "back", "foot": "legs"},
        )
        self._alarm_seen = False
        self._clock_seen = False

    def _on_report(self, session: _DuroflexSession, report: codec.Notification) -> None:
        super()._on_report(session, report)
        self._clock_seen |= report.clock_requested
        if report.alarm_visible:
            self._alarm_seen = session.alarm_visible = True
        if report.alarm is not None:
            session.alarm = report.alarm

    async def _finish_startup(self, session: _DuroflexSession, cancel: asyncio.Event) -> None:
        if session.clock_requested and not await self._write(
            session, codec.clock(dt_util.now()), cancel, command_frame=False,
        ):
            raise BedNotConnectedError(self.readiness_error)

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
    def supports_clock_sync(self) -> bool:
        return self._clock_seen

    async def sync_clock(self) -> None:
        if not self._live().clock_requested:
            raise self.not_supported("clock")
        await super().sync_clock()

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
