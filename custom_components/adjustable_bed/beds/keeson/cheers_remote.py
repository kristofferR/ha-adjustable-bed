"""芝华仕 (CHEERS Bluetooth Bed Remote) controls on the selected receiver."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar

from ...card import CARD_PRESET_SAVE
from ...codec import keeson as codec
from ...const import (
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
    KEESON_VARIANT_CHEERS_REMOTE,
)
from ...errors import BedNotConnectedError
from ...profiles import cheers_remote as app
from ..base import require_controller
from ..cancellation import settled
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec
from ..ore_comfort_bed import (
    MASSAGE_BASE,
    MASSAGE_TIMER,
    SAVE_MEMORY,
    START_MASSAGE,
    STATE_LEVEL,
    STATE_TIMER,
)
from .sialiy import SialiyController, _Link, writer_response

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..lifecycle import ControllerSession


def select_writer(client: BleakClient, address: str) -> tuple[BleakGATTCharacteristic, bool]:
    """The app writes only to FFE9 under FFE5 and works without FFE4."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError
    writers = [
        char
        for service in client.services
        if service.uuid.lower() == KEESON_BASE_SERVICE_UUID
        for char in service.characteristics
        if char.uuid.lower() == KEESON_BASE_WRITE_CHAR_UUID
    ]
    if len(writers) != 1:
        raise BedNotConnectedError("bed_missing_service")
    return writers[0], writer_response(writers[0])


class CheersRemoteController(SialiyController):
    """The two-motor ORE screen with this app's stops, massage order and reset."""

    app_variant: ClassVar[str] = KEESON_VARIANT_CHEERS_REMOTE
    select_writer = staticmethod(select_writer)
    default_massage_level: ClassVar[int] = app.DEFAULT_LEVEL
    _timer_minutes = app.DEFAULT_TIMER_MINUTES

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        # Start sends these choices, so show them before the first change.
        self.forward_controller_state_updates(
            STATE_TIMER(self._timer_minutes),
            *(STATE_LEVEL[zone](level) for zone, level in self._levels.items()),
        )

    # ------------------------------------------------------ movement and stop
    async def _hold(self, word: int) -> None:
        """A long press clears the previous key, then refreshes its own until release."""
        repeat_count, repeat_delay_ms = self.motor_pulse_settings()
        repeat_count = self.leased_hold_refreshes(repeat_delay_ms) or repeat_count
        await self._hold_word(word, repeat_count, repeat_delay_ms)

    async def _hold_word(self, word: int, repeat_count: int, repeat_delay_ms: int) -> None:
        link = self._require_link()
        async with self.releasing(lambda: self._release_link(link)):
            await self._write_on_link(link, self._frame(codec.RELEASE))
            await self._write_on_link(link, self._frame(word), repeat_count, repeat_delay_ms)

    async def _stop_link(self, link: _Link) -> None:
        try:
            await self._write_on_link(
                link, self._frame(app.PRESET_STOP), cancel_event=asyncio.Event()
            )
        finally:
            await self._release_link(link, explicit_stop=True)

    async def stop_all(self) -> None:
        """Stop a running preset with its own word, then release the motors."""
        await settled(self._stop_link(self._require_link()))

    # --------------------------------------------------------------- memory
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(SAVE_MEMORY)

    async def reset_memory(self) -> None:
        """Send the order the app sends while both down buttons are held."""
        _count, refresh_ms = self.motor_pulse_settings()
        await self._hold_word(app.RESET_MEMORY, app.RESET_REFRESHES, refresh_ms)

    # -------------------------------------------------------------- massage
    async def _send_massage(self, *words: int) -> None:
        link = self._require_link()
        for index, word in enumerate(words):
            if index:
                await asyncio.sleep(app.MASSAGE_GAP_MS / 1000)
            await self._write_on_link(link, self._frame(word))

    @property
    def _timer_word(self) -> int:
        return MASSAGE_TIMER[str(self._timer_minutes)]

    async def set_massage_level(self, zone: str, level: int) -> None:
        """A released slider sends the timer, then its own level."""
        self.keep_massage_level(zone, level)
        await self._send_massage(self._timer_word, MASSAGE_BASE[zone] + level)

    async def massage_start(self) -> None:
        await self._send_massage(
            self._timer_word,
            *(MASSAGE_BASE[zone] + self._levels[zone] for zone in ("wave", "head", "foot")),
        )

    async def massage_off(self) -> None:
        """Head and foot go to zero; the app keeps its sliders and timer."""
        await self._send_massage(MASSAGE_BASE["head"], MASSAGE_BASE["foot"])

    async def set_massage_timer_option(self, option: str) -> None:
        """The timer button keeps its choice for Start and sends it."""
        if option not in MASSAGE_TIMER:
            raise ValueError(f"Invalid massage timer {option}")
        self._timer_minutes = int(option)
        self.forward_controller_state_updates(STATE_TIMER(self._timer_minutes))
        await self._send_massage(self._timer_word)

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {**self._levels, "timer": self._timer_minutes}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        timer = state.get("timer", app.DEFAULT_TIMER_MINUTES)
        if type(timer) is not int or str(timer) not in MASSAGE_TIMER:
            raise ValueError("Invalid massage timer preference")
        super().restore_persisted_app_state(
            {key: value for key, value in state.items() if key != "timer"}
        )
        self._timer_minutes = timer
        self.forward_controller_state_updates(STATE_TIMER(timer))

    # ------------------------------------------------------------- entities
    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                save_button(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    lambda c, slot=slot: c.program_memory(slot),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
                for slot in SAVE_MEMORY
            ),
            *(spec for spec in super().controller_button_specs if spec.key == START_MASSAGE),
            ControllerButtonSpec(
                "cheers_remote_reset_memory",
                "Reset saved positions",
                lambda c: require_controller(c, CheersRemoteController).reset_memory(),
                "mdi:restore",
                translation_key="cheers_remote_reset_memory",
                scheduler_resource="*",
                requires_confirmation=True,
                enforce_confirmation=True,
                entity_registry_enabled_default=False,
                combine_sides=False,
                card=CARD_PRESET_SAVE,
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {"app": self._app.name, "app_package": f"{self._app.package} {self._app.version}"}
