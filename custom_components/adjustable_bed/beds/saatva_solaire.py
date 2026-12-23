"""Saatva Solaire and Digital Sleep one-shot mattress controls over PV20."""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Final

from ..card import CARD_FIRMNESS
from ..codec import smart_zone_bed as codec
from ..const import CONF_PRODUCT_TYPE
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, invalid
from ..profiles import smart_zone_bed as app
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from .entity_specs import ControllerButtonSpec, ControllerStateSensorSpec, ControllerSwitchSpec
from .smart_zone_bed import PUMP_ACTIVITY, PV20Controller, _pump_activity

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .entity_specs import MotorCommandCallable

AUTO_FILL: Final = StateKey[bool | None]("solaire_auto_fill")
ACTIVE_SIDE: Final = StateKey[str | None]("solaire_active_side")
MAXIMUM: Final = StateKey[int | None]("solaire_maximum")
READINGS: Final = {
    zone.key: (
        StateKey[int | None](f"solaire_{zone.key}_pressure"),
        StateKey[int | None](f"solaire_{zone.key}_memory_1"),
        StateKey[int | None](f"solaire_{zone.key}_memory_2"),
    )
    for layout in app.SOLAIRE_LAYOUTS.values() for zone in layout.zones
}


def _press(frame: bytes) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await require_controller(controller, SolaireController).send_control(frame)

    return press


async def _refresh_pressure(controller: BedController) -> None:
    solaire = require_controller(controller, SolaireController)
    await solaire.send_control(solaire.pressure_query)


async def _require_confirmation(_: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _set_auto_fill(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, SolaireController).send_control(codec.AUTO_FILL[enabled])


def _level(value: int) -> int:
    return value * 50 // 66


class SolaireController(PV20Controller):
    """Use the app's side numbers without assuming a physical orientation."""

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: app.SolaireLayout) -> None:
        super().__init__(coordinator, app.SOLAIRE)
        self.layout = layout
        self.pressure_query = self._poll = codec.EXTENDED_QUERY
        self._second_memory: tuple[int, ...] | None = None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = []
        for zone in self.layout.zones:
            side = zone.label.lower()
            channel = zone.channel
            for key, label, command in (
                ("check", "Check", codec.ChannelCommand.SELECT),
                ("increase", "Increase", codec.ChannelCommand.FILL),
                ("decrease", "Decrease", codec.ChannelCommand.DEFLATE),
            ):
                if command == codec.ChannelCommand.SELECT and len(self.layout.zones) == 1:
                    continue
                button = catalog_button(
                    f"solaire_{key}_{zone.key}", f"{label} {side} pressure",
                    _press(codec.channel_frame(command, channel)), kind=Kind.EXTRA,
                    combine_sides=False,
                )
                if button is not None:
                    buttons.append(replace(button, entity_registry_enabled_default=True))
            selector = "1" if channel == 1 else "0"
            for slot, recall, save in (
                (1, codec.SideCommand.RECALL, codec.SideCommand.SAVE),
                (2, codec.SideCommand.RECALL_SECOND, codec.SideCommand.SAVE_SECOND),
            ):
                name = f"{side} pressure memory {slot}"
                buttons.append(catalog_button(
                    f"solaire_recall_{slot}_{zone.key}", f"Recall {name}",
                    _press(codec.side_frame(recall, selector)), kind=Kind.PRESET,
                    combine_sides=False,
                ))
                buttons.append(save_button(
                    f"solaire_save_{slot}_{zone.key}", f"Save {name}", _require_confirmation,
                    enforce_confirmation=True, confirmed_press_fn=_press(codec.side_frame(save, selector)),
                    combine_sides=False,
                ))
        for key, label, refresh in (
            ("pressure", "Refresh mattress pressure", _refresh_pressure),
            ("settings", "Refresh automatic fill", _press(codec.STATUS_QUERY)),
        ):
            buttons.append(catalog_button(
                f"solaire_refresh_{key}", label, refresh, kind=Kind.EXTRA,
                diagnostic=True, inspection=True, combine_sides=False,
            ))
        return unique_buttons(buttons)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (ControllerSwitchSpec(str(AUTO_FILL), str(AUTO_FILL), _set_auto_fill, AUTO_FILL),)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        active_side = ControllerStateSensorSpec(
            str(ACTIVE_SIDE), str(ACTIVE_SIDE), ACTIVE_SIDE, "mdi:bed-king-outline",
            entity_registry_enabled_default=True, entity_category=None,
        )
        return (
            *super().controller_state_sensor_specs,
            *((active_side,) if len(self.layout.zones) == 2 else ()),
            ControllerStateSensorSpec(str(MAXIMUM), str(MAXIMUM), MAXIMUM, "mdi:gauge-full"),
            *(
                ControllerStateSensorSpec(
                    str(key), str(key), key, "mdi:gauge" if index == 0 else "mdi:target",
                    entity_registry_enabled_default=True, entity_category=None, card=CARD_FIRMNESS,
                )
                for zone in self.layout.zones
                for index, key in enumerate(READINGS[zone.key])
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            **super().protocol_diagnostics, "layout": self.layout.label,
            "extended_rbd_status": asdict(self._extended_rbd) if self._extended_rbd else None,
        }

    def _publish_pressure_state(self, status: codec.PressureStatus | None) -> None:
        if status is None:
            self._second_memory = None
        elif self._extended_ret and self._extended_ret.ordinary is status and self._extended_ret.second_memory:
            self._second_memory = self._extended_ret.second_memory
        updates: list[StateUpdate] = [
            AUTO_FILL(bool(status.flags[1] & 0x80) if status else None),
            MAXIMUM(_level(status.maximum) if status else None),
            PUMP_ACTIVITY(_pump_activity(status.flags[1]) if status else None),
        ]
        if len(self.layout.zones) == 2:
            active = None
            if status:
                active = "idle"
                if status.flags[1] & 0x0F:
                    active = next(zone.key for zone in self.layout.zones if zone.channel == (status.flags[0] & 1))
            updates.append(ACTIVE_SIDE(active))
        for zone in self.layout.zones:
            pressure, first, second = READINGS[zone.key]
            ch = zone.channel
            updates.extend((
                pressure(_level(min(99, status.pressures[ch])) if status else None),
                first(_level(status.memory[ch]) if status else None),
                second(_level(self._second_memory[ch]) if self._second_memory else None),
            ))
        self.forward_controller_state_updates(*updates)

    async def send_control(self, frame: bytes, *, track: bool = True) -> None:
        link = self._ready_link()

        def select_next_poll() -> None:
            if not self._is_current(link):
                return
            # Only a successful settings query consumes a pending SST readback.
            if frame in codec.AUTO_FILL.values():
                self._poll = codec.STATUS_QUERY
            elif frame == codec.STATUS_QUERY:
                self._poll = self.pressure_query

        await self._send(link, frame, self._coordinator.cancel_command, track=track, on_write=select_next_poll)

    async def async_refresh_diagnostics(self) -> None:
        await self.send_control(self._poll, track=False)

    def _on_unreadable_status(self) -> None:
        # A 2618BD pump answers the settings query with readable pressures.
        self.pressure_query = self._poll = codec.STATUS_QUERY

    def on_disconnect(self) -> None:
        self.pressure_query = self._poll = codec.EXTENDED_QUERY
        super().on_disconnect()


async def build_controller(ctx: BuildContext) -> SolaireController:
    key = ctx.data.get(CONF_PRODUCT_TYPE)
    layout = app.SOLAIRE_LAYOUTS.get(key) if isinstance(key, str) else None
    if layout is None or (ctx.client is not None and not app.solaire_name(ctx.live_device_name)):
        raise BedNotConnectedError(app.SOLAIRE.receiver_error)
    return SolaireController(ctx.coordinator, layout)
