"""The AI air mattress.

Every control frame carries the whole state, so each one starts from a report that
was just asked for. The app builds it on two pages. The main page keeps the sleep aid
and sends every zone at level 5. The manual page keeps the zones and sends the sleep
aid as off, so it is only used while no sleep aid runs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass

from ...card import CARD_FIRMNESS
from ...codec import mianchong as codec
from ...command_scheduler import note_frame_skipped
from ...errors import invalid
from ...profiles import mianchong as app
from ..aireloom_adapt.mattress import MattressController
from ..base import require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from . import state
from .base_bed import firmware_sensor
from .link import Link, MianchongController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController


def _mattress(controller: BedController) -> MianchongMattress:
    return require_controller(controller, MianchongMattress)


async def _set_zone(controller: BedController, value: float, *, zone: int) -> None:
    await _mattress(controller).set_zone(zone, int(value))


class MianchongMattress(MianchongController, MattressController):
    live_keys = (
        state.MODE, state.ADAPTIVE, state.ADJUSTING, state.FIRMNESS, state.SLEEP_AID,
        state.SLEEP_AID_LEFT, *state.ZONES, *state.PRESSURES.values(), *state.FAULTS.values(),
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._timer = "none"
        # What the last main page frame sent. The reported time left is never sent back.
        self._seconds = 0

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            **super().persisted_app_state, "timer": self._timer, "seconds": self._seconds,
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        super().restore_persisted_app_state(state)
        timer, seconds = state.get("timer"), state.get("seconds")
        self._timer = timer if isinstance(timer, str) and timer in app.TIMERS else "none"
        self._seconds = seconds if type(seconds) is int and seconds in app.TIMERS.values() else 0

    # Reports

    def handle(self, message: codec.Message) -> None:
        if message.command != codec.MATTRESS_STATUS:
            return
        status = codec.mattress_status(message.payload)
        if status is None:
            return
        now = status.state
        work = app.WORK.get(now.work)
        self.forward_controller_state_updates(
            state.MODE(None if work is None else app.MODES[work]),
            state.ADAPTIVE(None if work is None else work == app.ADAPTIVE),
            state.ADJUSTING(None if work is None else now.work in app.ADJUSTING),
            state.FIRMNESS(_choice(app.FIRMNESS, now.firmness)),
            state.SLEEP_AID(_choice(app.SLEEP_AIDS, now.sleep_aid)),
            state.SLEEP_AID_LEFT(-(-now.seconds // 60) if now.sleep_aid else 0),
            state.SLEEP_AID_TIMER(self._timer),
            *(key(level) for key, level in zip(state.ZONES, now.zones, strict=True)),
            *(
                key(value)
                for key, value in zip(state.PRESSURES.values(), status.pressures, strict=True)
            ),
            *(key(bool(status.faults & app.FAULTS[fault])) for fault, key in state.FAULTS.items()),
        )

    async def _read(self, link: Link, attempts: int = 1) -> codec.MattressState | None:
        reply = await self.ask(
            link, codec.frame(codec.MATTRESS_STATUS), (codec.MATTRESS_STATUS, None),
            attempts=attempts,
        )
        status = codec.mattress_status(reply.payload) if reply else None
        return status.state if status else None

    async def async_refresh_diagnostics(self) -> None:
        link = self.live()
        await self._introduce(link)
        await self._read(link)

    async def refresh(self) -> None:
        await self._known(self.live())

    async def _known(self, link: Link) -> codec.MattressState | None:
        """The state every command starts from, with the mode it sends back.

        ``None`` means the command was cancelled.
        """
        now = await self._read(link, app.STOP_ATTEMPTS)
        if self._coordinator.cancel_command.is_set():
            note_frame_skipped()
            return None
        if (
            now is None
            or now.work not in app.WORK
            or now.firmness >= len(app.FIRMNESS)
            or now.sleep_aid >= len(app.SLEEP_AIDS)
        ):
            note_frame_skipped()
            raise self.silent()
        return replace(now, work=app.WORK[now.work])

    # Commands

    async def _main_page(
        self, link: Link, now: codec.MattressState, **changes: int
    ) -> None:
        sent = replace(
            now, **({"seconds": self._seconds} | changes), zones=app.NEUTRAL_ZONES
        )

        def submitted() -> None:
            self._seconds = sent.seconds
            self._coordinator.save_app_state(self)

        await self.send(link, codec.control_mattress(sent), on_submit=submitted)
        await self._read(link)

    async def _manual_page(
        self, link: Link, now: codec.MattressState, **changes: Any
    ) -> None:
        sent = replace(now, work=app.MANUAL, sleep_aid=0, seconds=0, **changes)
        await self.send(link, codec.control_mattress(sent))
        await self._read(link)

    async def set_firmness(self, option: str) -> None:
        link = self.live()
        if (now := await self._known(link)) is None:
            return
        firmness = app.FIRMNESS.index(option)
        if now.work == app.MANUAL and not now.sleep_aid:
            await self._manual_page(link, now, firmness=firmness)
        else:
            await self._main_page(link, now, firmness=firmness)

    async def set_adaptive(self, on: bool) -> None:
        link = self.live()
        if (now := await self._known(link)) is None:
            return
        if on == (now.work == app.ADAPTIVE):
            return
        await self._main_page(link, now, work=app.ADAPTIVE if on else app.STANDBY, sleep_aid=0)

    async def set_sleep_aid(self, option: str) -> None:
        link = self.live()
        if (now := await self._known(link)) is None:
            return
        aid = app.SLEEP_AIDS.index(option)
        if aid:
            await self._main_page(
                link, now, work=app.STANDBY, sleep_aid=aid, seconds=app.TIMERS[self._timer]
            )
        elif now.sleep_aid:
            await self._main_page(link, now, sleep_aid=0, seconds=0)

    async def set_timer(self, option: str) -> None:
        """Choose the time for the next sleep aid, and start it over for a running one."""
        link = self.live()
        if (now := await self._known(link)) is None:
            return
        self._timer = option
        self.forward_controller_state_updates(state.SLEEP_AID_TIMER(option))
        if now.sleep_aid:
            await self._main_page(link, now, work=app.STANDBY, seconds=app.TIMERS[option])

    async def set_zone(self, zone: int, level: int) -> None:
        link = self.live()
        if (now := await self._known(link)) is None:
            return
        if now.sleep_aid:
            note_frame_skipped()
            raise invalid("mianchong_sleep_aid_on")
        if now.work == app.ADAPTIVE:
            # The app leaves adaptive mode before it shows the zones.
            await self._main_page(link, now, work=app.STANDBY)
            if (now := await self._known(link)) is None:
                return
            if now.sleep_aid:
                note_frame_skipped()
                raise invalid("mianchong_sleep_aid_on")
        zones = list(now.zones)
        zones[zone] = level
        await self._manual_page(link, now, zones=tuple(zones))

    # Entities

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "mattress_refresh", "Refresh mattress", lambda c: _mattress(c).refresh(),
                translation_key="mattress_refresh", diagnostic=True, inspection=True,
                cancel_movement=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                state.ADAPTIVE, state.ADAPTIVE, lambda c, on: _mattress(c).set_adaptive(on),
                state.ADAPTIVE, icon="mdi:auto-mode", cancel_running=False, card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                state.FIRMNESS, state.FIRMNESS, state.FIRMNESS, app.FIRMNESS,
                lambda c, option: _mattress(c).set_firmness(option),
                cancel_running=False, card=CARD_FIRMNESS,
            ),
            ControllerSelectSpec(
                state.SLEEP_AID, state.SLEEP_AID, state.SLEEP_AID, app.SLEEP_AIDS,
                lambda c, option: _mattress(c).set_sleep_aid(option), cancel_running=False,
            ),
            ControllerSelectSpec(
                state.SLEEP_AID_TIMER, state.SLEEP_AID_TIMER, state.SLEEP_AID_TIMER,
                tuple(app.TIMERS),
                lambda c, option: _mattress(c).set_timer(option), cancel_running=False,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key, key, key, 1, 10, 1, partial(_set_zone, zone=zone),
                cancel_running=False, card=CARD_FIRMNESS,
            )
            for zone, key in enumerate(state.ZONES)
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                state.MODE, state.MODE, state.MODE, "mdi:bed",
                entity_registry_enabled_default=True, entity_category=None, card=CARD_FIRMNESS,
            ),
            ControllerStateSensorSpec(
                state.SLEEP_AID_LEFT, state.SLEEP_AID_LEFT, state.SLEEP_AID_LEFT,
                "mdi:timer-outline", native_unit_of_measurement="min",
                entity_registry_enabled_default=True, entity_category=None,
                device_class=SensorDeviceClass.DURATION,
            ),
            *(
                ControllerStateSensorSpec(
                    key, key, key, "mdi:gauge", entity_registry_enabled_default=True,
                    entity_category=None, card=CARD_FIRMNESS,
                )
                for key in state.PRESSURES.values()
            ),
            firmware_sensor(),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                state.ADJUSTING, state.ADJUSTING, state.ADJUSTING, None,
                entity_registry_enabled_default=True, entity_category=None, card=CARD_FIRMNESS,
                device_class=BinarySensorDeviceClass.RUNNING,
            ),
            *(
                ControllerStateBinarySensorSpec(
                    key, key, key, None, entity_registry_enabled_default=True,
                    device_class=BinarySensorDeviceClass.PROBLEM,
                )
                for key in state.FAULTS.values()
            ),
        )


def _choice(options: tuple[str, ...], index: int) -> str | None:
    return options[index] if index < len(options) else None
