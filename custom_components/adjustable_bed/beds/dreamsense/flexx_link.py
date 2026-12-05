"""FLEXX LINK controls on an explicitly selected Richmat receiver."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from functools import partial
from itertools import count
from typing import Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError

from ...card import CARD_LIGHTING
from ...codec import richmat as codec
from ...command_scheduler import Delivery, delivered
from ...const import BED_TYPE_FLEXX_LINK, CONF_BED_TYPE, CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles.flexx_link import (
    ALARM_SLOTS,
    COLORS,
    LIGHT_TIMER_SECONDS,
    MUSIC_BUTTONS,
    MUSIC_VARIANTS,
    PROFILES,
    TRANSPORTS,
)
from ...profiles.flexx_motion import IO_TIMEOUT_S
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    PositionNumberSpec,
)
from ..lifecycle import ControllerSession
from . import protocol
from .controller import ALARMS, DreamSenseController
from .flexx_receive import decode
from .muuegm_receive import Alarm as RepeatAlarm
from .receive import Alarm, Receive
from .transport import Session, select

ROUTES: Final = tuple(
    (
        codec.TRANSPORTS[key].service_uuid,
        codec.TRANSPORTS[key].write_uuid,
        codec.TRANSPORTS[key].single,
    )
    for key in TRANSPORTS
)
FIELDS: Final = frozenset(
    (
        "white_light",
        "rgb",
        "light_seconds",
        "light_motion",
        "light_power",
    )
)
TIMER_OPTIONS: Final = {
    "Always on" if seconds == 0 else f"{seconds // 60} min": seconds
    for seconds in LIGHT_TIMER_SECONDS
}
COLOR: Final = StateKey[str | None]("flexx_link_color")
_ALARM_RECORD_TOKENS: Final = count(1)
_LOGGER = logging.getLogger(__name__)


def _color_name(rgb: object) -> str | None:
    return next((name for name, value in COLORS.items() if value == rgb), None)


async def _select_color(controller: BedController, option: str) -> None:
    if option not in COLORS:
        raise invalid("dreamsense_action")
    await require_controller(controller, FlexxLinkController).light_settings(color=COLORS[option])


async def _press_music(controller: BedController, key: str) -> None:
    await require_controller(controller, FlexxLinkController).press_music(key)


def select_link(client: BleakClient, product: str | None, generation: int = 0) -> Session:
    """Inspect the chosen receiver's GATT roles without sending any writes."""
    if product not in PROFILES:
        raise invalid("dreamsense_product")
    session = select(client, generation, product, routes=ROUTES, require_coherent_write=True)
    if PROFILES[product].side and session.single:
        raise invalid("dreamsense_side")
    return session


@dataclass(slots=True)
class LinkReceive(Receive):
    """Decode only the proven Link record fields, keeping raw positions diagnostic."""

    observations: dict[str, object] = field(default_factory=dict)
    heights: dict[int, dict[str, object]] = field(default_factory=dict)
    positions: dict[int, dict[str, object]] = field(default_factory=dict)
    alarm_rows: list[RepeatAlarm] = field(default_factory=list)

    def clear_alarms(self) -> None:
        self.alarm_rows.clear()
        self.alarms.clear()
        self.alarm_record_revisions.clear()
        self.alarm_revision += 1

    def forget_alarm(self, number: int) -> None:
        self.alarm_rows[:] = [record for record in self.alarm_rows if record.id != number]
        del self.alarms[number]
        del self.alarm_record_revisions[number]
        self.alarm_revision += 1

    def _accept_alarm(self, event: str, row: RepeatAlarm) -> None:
        existing = next((i for i, record in enumerate(self.alarm_rows) if record.id == row.id), None)
        if event == "alarm_list":
            if row in self.alarm_rows:
                return
            self.alarm_rows.append(row)
        elif existing is None or self.alarm_rows[existing] == row:
            return
        else:
            self.alarm_rows[existing] = row
        # Keep the first row for an ID in the existing slot-indexed entity state.
        # Diagnostics retain every distinct row, including reserved bytes.
        if existing is None or event == "alarm_update":
            self.alarms[row.id] = Alarm(row.id, row.repeat_mask, row.mode, row.hour, row.minute, 0)
        self.alarm_record_revisions[row.id] = next(_ALARM_RECORD_TOKENS)
        self.alarm_revision += 1

    def _record(self, frame: bytes) -> None:
        if (event := decode(frame)) is None:
            return
        name, value = event
        if isinstance(value, RepeatAlarm):
            self._accept_alarm(name, value)
        elif name in FIELDS:
            self.observations[name] = value
        elif name == "height_record" and isinstance(value, dict):
            self.heights[frame[9]] = {**value, "operation": frame[5]}
        elif name == "position_record" and isinstance(value, dict):
            position = frame[6]
            # The stock app labels this axis in its log, without attributing a bed side.
            self.positions[position] = {
                **value,
                "operation": frame[5],
                "app_axis": "back" if position == 1 else "legs",
            }


class FlexxLinkController(DreamSenseController):
    _selection_namespace = "flexx_link_selection"
    _receive_type = LinkReceive
    _routes = ROUTES
    _cleanup_after_attempt = True
    _pace_all_writes = False
    _held_release_button_key = "richmat_classic_release"

    @property
    def _has_light_close(self) -> bool:
        return False

    @property
    def _io_timeout_s(self) -> float:
        return IO_TIMEOUT_S

    def _select_session(self, client: BleakClient, generation: int) -> Session:
        return select_link(client, self.profile.product, generation)

    def _matches_product(self, product: str) -> bool:
        data = self._coordinator.entry.data
        return (
            data.get(CONF_BED_TYPE) == BED_TYPE_FLEXX_LINK
            and data.get(CONF_PROTOCOL_VARIANT) == product
        )

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        # Both QSRN configurations share the app's music menu.
        if self.profile.product not in MUSIC_VARIANTS or "music" not in self._known:
            return specs
        return unique_buttons(
            (
                *specs,
                *(
                    catalog_button(
                        key,
                        label,
                        partial(_press_music, key=key),
                        kind=Kind.EXTRA,
                        requires_live_connection=True,
                        cancel_movement=False,
                    )
                    for key, (label, _) in MUSIC_BUTTONS.items()
                ),
            )
        )

    def _music_available(self) -> bool:
        return (
            self.profile.product in MUSIC_VARIANTS
            and self.command_side is None
            and "music" in self._receive.capabilities
        )

    def controller_button_available(self, key: str) -> bool:
        if key == "dreamsense_refresh_alarms":
            return self.profile.repeat and "clock" in self._known
        if key in MUSIC_BUTTONS:
            return self._music_available()
        return super().controller_button_available(key)

    async def press_music(self, key: str) -> None:
        if key not in MUSIC_BUTTONS or not self._music_available():
            raise invalid("dreamsense_capability")
        with self._transaction() as session:
            _, opcode = MUSIC_BUTTONS[key]
            # The app's music menu supplies no side argument, even in Split Head.
            await self._send(
                self.profile.frame(opcode, single=session.single),
                self._coordinator.cancel_command,
            )

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.repeat

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        # Preserve an existing RFRN registry entry for the old repeat-list button.
        return frozenset({("button", "dreamsense_refresh_alarms")})

    async def _start_session(self, selected: Session) -> None:
        await super()._start_session(selected)
        if self.profile.repeat and self._gate("clock"):
            await self._load_initial_alarms(selected)

    async def _load_initial_alarms(self, session: Session) -> None:
        if self._notify_session is not session or not self._current(session):
            return
        with self._transaction(startup=session):
            try:
                await self.query_alarms(own=False)
            except (BleakError, HomeAssistantError, TimeoutError):
                _LOGGER.debug("Could not request the FLEXX LINK repeat alarms", exc_info=True)

    async def query_alarms(self, *, own: bool = True, number: int | None = None) -> None:
        self._physical()
        if not self.profile.repeat or not self._gate("clock"):
            raise invalid("dreamsense_capability")
        receive = self._receive
        assert isinstance(receive, LinkReceive)

        def clear() -> None:
            receive.clear_alarms()
            self.forward_controller_state_update(ALARMS, {})

        # Each reply publishes independently. A silent receiver can have an empty list.
        with self._transaction():
            await self._send(
                protocol.alarm_list(), self._coordinator.cancel_command if own else None,
                own=own, on_attempt=clear,
            )

    async def delete_alarm(self, number: int, identity: tuple[int, int]) -> None:
        self.validate_record(number, identity)
        receive = self._receive
        assert isinstance(receive, LinkReceive)
        with self._transaction() as session:

            def retire(delivery: Delivery) -> None:
                if (
                    delivery is not Delivery.NONE
                    and self._current(session)
                    and receive.alarm_record_revisions.get(number) == identity[1]
                ):
                    receive.forget_alarm(number)
                    self.forward_controller_state_updates(
                        ALARMS({str(key): asdict(row) for key, row in receive.alarms.items()}),
                    )

            with delivered(retire):
                await self._send(
                    protocol.alarm_delete(number),
                    self._coordinator.cancel_command,
                    validate=partial(self.validate_record, number, identity),
                )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return ()

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = super().controller_select_specs
        if not self._has_light:
            return specs
        return (
            *specs,
            ControllerSelectSpec(
                "flexx_link_color",
                "flexx_motion_color",
                COLOR,
                tuple(COLORS),
                _select_color,
                card=CARD_LIGHTING,
            ),
        )

    def select_side(self, value: str) -> None:
        previous = self._selection.side
        super().select_side(value)
        if previous != self._selection.side:
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))

    def _light_color_updates(self, color: tuple[int, int, int]) -> tuple[StateUpdate, ...]:
        return (UNDER_BED_LIGHTS_RGB(color), COLOR(_color_name(color)))

    @property
    def supports_light_timer(self) -> bool:
        return self._has_light

    @property
    def light_timer_options(self) -> list[str]:
        return list(TIMER_OPTIONS) if self._has_light else []

    def _light_wire(self, seconds: int) -> tuple[int, str | None]:
        if type(seconds) is not int or seconds not in LIGHT_TIMER_SECONDS:
            raise invalid("dreamsense_action")
        return seconds, next(option for option, value in TIMER_OPTIONS.items() if value == seconds)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in TIMER_OPTIONS:
            raise invalid("dreamsense_action")
        await self.light_settings(seconds=TIMER_OPTIONS[timer_option])

    def _notification(
        self, session: Session, sender: BleakGATTCharacteristic, data: bytearray, /
    ) -> None:
        if self._notify_session is not session or not self._current(session):
            return
        supported_clock = self._gate("clock")
        super()._notification(session, sender, data)
        if (
            self.profile.repeat
            and self._ready is session
            and not supported_clock
            and self._gate("clock")
        ):
            self._coordinator.hass.async_create_background_task(
                self._load_initial_alarms(session), "FLEXX LINK repeat alarms",
            )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.forward_controller_state_updates(COLOR(None))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        receive = self._receive
        assert isinstance(receive, LinkReceive)
        return {
            "model": self.profile.product,
            "capabilities": sorted(receive.capabilities),
            "observations": dict(receive.observations),
            "motor_feedback": {
                "notify_characteristic": self._session.notify.uuid
                if self._session and self._session.notify is not None
                else None,
                "heights_by_type": {str(k): dict(value) for k, value in receive.heights.items()},
                "angles_by_position": {
                    str(k): dict(value) for k, value in receive.positions.items()
                },
            },
            "alarm_slots": sorted(receive.alarms) if self.profile.repeat else [],
            "alarm_rows": [asdict(row) for row in receive.alarm_rows] if self.profile.repeat else [],
            "next_alarm_number": next(
                (number for number in range(1, ALARM_SLOTS + 1) if number not in receive.alarms), None
            ) if self.profile.repeat else None,
        }


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant not in PROFILES:
        raise invalid("dreamsense_product")
    return FlexxLinkController(
        ctx.coordinator,
        product=PROFILES[ctx.variant],
        capability_snapshot=ctx.stored_capabilities(BED_TYPE_FLEXX_LINK),
    )
