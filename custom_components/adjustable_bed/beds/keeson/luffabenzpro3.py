"""LUFFABENZPRO3 controls for an owner-confirmed Bluetooth receiver."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import keeson as codec
from ...command_scheduler import current_command_context
from ...controller_state import StateUpdate
from ...errors import BedNotConnectedError
from ...execution import ExecutionCapabilities
from ...profiles import luffabenzpro3 as app
from ...profiles.keeson_qualified import LUFFABENZPRO3_RECEIVER
from ...state_keys import UNDER_BED_LIGHTS_ON, StateKey
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
)
from .qualified import QualifiedKeesonController, _HoldEnded, _Link

MASSAGE_LEVEL: Final = StateKey[int | None]("luffabenzpro3_massage_level")
MASSAGE_TYPE: Final = StateKey[str | None]("luffabenzpro3_massage_type")
REGULAR_SLEEP: Final = StateKey[bool | None]("luffabenzpro3_regular_sleep")
SLEEP_DURATION: Final = StateKey[str | None]("luffabenzpro3_sleep_duration")
_MEMORY_NAMES: Final = ("A", "B", "C", "D")


class Luffabenzpro3Controller(QualifiedKeesonController):
    """Keep writes and both forms of STOP on the admitted receiver's link."""

    receiver = LUFFABENZPRO3_RECEIVER
    moves = app.MOVES
    presets = {}
    word_order = "big"
    _last_recall: int | None = None
    _preset_pending = False

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_clock_sync(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return False

    @property
    def supports_preset_tv(self) -> bool:
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY)

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return _MEMORY_NAMES

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(app.SAVE_MEMORY)

    def on_disconnect(self) -> None:
        self._last_recall = None
        self._preset_pending = False
        super().on_disconnect()

    def _is_current(self, link: _Link) -> bool:
        try:
            self._require_current(link)
        except BedNotConnectedError:
            return False
        return True

    async def _attempts(
        self,
        link: _Link,
        frame: bytes,
        count: int,
        cancel: asyncio.Event,
        *,
        cleanup: bool = False,
        track: bool = True,
        command_factory: Callable[[], bytes] | None = None,
    ) -> None:
        failure: BleakError | TimeoutError | None = None
        for _ in range(count):
            try:
                await self._write(
                    link, frame, cancel, cleanup=cleanup, track=track,
                    command_factory=command_factory,
                )
            except (BleakError, TimeoutError) as err:
                # The other attempt is still useful on the original link.
                failure = failure or err
        if failure is not None:
            raise failure

    async def _release_movement(self, link: _Link, *, track: bool) -> None:
        await self._attempts(
            link, codec.frame(codec.RELEASE, order=self.word_order), app.RELEASE_ATTEMPTS,
            asyncio.Event(), cleanup=True, track=track,
        )

    async def _stop_motor(self) -> None:
        context = current_command_context()
        if context is not None and any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            return
        await self._release_movement(self._connection(), track=True)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control in self.moves and self._preset_pending:
            # Clear an outstanding position recall before taking manual control.
            try:
                await self._stop_preset(
                    self._connection(), self._coordinator.cancel_command, track=False,
                )
            except _HoldEnded:
                return
        await super().hold_control(control, duration_ms)

    async def stop_all(self) -> None:
        if self._preset_pending:
            await self._stop_preset(self._connection(), asyncio.Event(), cleanup=True)
        else:
            await self._stop_motor()

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    async def _stop_preset(
        self, link: _Link, cancel: asyncio.Event, *, cleanup: bool = False, track: bool = True,
    ) -> None:
        await self._write(
            link, codec.frame(app.POSITION_STOP, order=self.word_order), cancel, cleanup=cleanup,
            track=track,
        )
        self._require_current(link)
        if not cancel.is_set():
            self._last_recall = None
            self._preset_pending = False

    async def _recall(self, word: int) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command

        def mark_recall() -> None:
            # A submitted recall can start motion even if the write times out.
            self._last_recall = word
            self._preset_pending = True

        try:
            if self._last_recall == word:
                await self._stop_preset(link, cancel)
            else:
                await self._write(
                    link, codec.frame(word, order=self.word_order), cancel, on_submit=mark_recall,
                )
        except _HoldEnded:
            return

    async def preset_flat(self) -> None:
        await self._recall(app.FLAT)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._recall(app.MEMORY[memory_num])

    async def _save(self, word: int) -> None:
        try:
            await self._attempts(
                self._connection(), codec.frame(word, order=self.word_order), app.SAVE_ATTEMPTS,
                self._coordinator.cancel_command,
            )
        except _HoldEnded:
            return

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save(app.SAVE_MEMORY[memory_num])

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def _state_word(self, word: int, state: StateUpdate) -> None:
        link = self._connection()
        with self.sent_state(state, is_current=lambda: self._is_current(link)):
            try:
                await self._write(
                    link, codec.frame(word, order=self.word_order), self._coordinator.cancel_command,
                )
            except _HoldEnded:
                return

    async def lights_on(self) -> None:
        if self._last_recall == app.FLAT:
            self._last_recall = None
        await self._state_word(app.LIGHT[True], UNDER_BED_LIGHTS_ON(True))

    async def lights_off(self) -> None:
        if self._last_recall == app.FLAT:
            self._last_recall = None
        await self._state_word(app.LIGHT[False], UNDER_BED_LIGHTS_ON(False))

    @property
    def supports_massage(self) -> bool:
        return True

    async def massage_off(self) -> None:
        await self._massage_level(0)

    async def _massage_level(self, level: float) -> None:
        if level not in app.MASSAGE_LEVEL:
            raise self.not_supported("massage intensity")
        await self._state_word(app.MASSAGE_LEVEL[int(level)], MASSAGE_LEVEL(int(level)))

    async def _massage_type(self, value: str) -> None:
        await self._state_word(app.MASSAGE_TYPE[value], MASSAGE_TYPE(value))

    async def _regular_sleep(self, enabled: bool) -> None:
        self._last_recall = None
        await self._state_word(app.REGULAR_SLEEP[enabled], REGULAR_SLEEP(enabled))

    async def _sleep_duration(self, value: str) -> None:
        self._last_recall = None
        await self._state_word(app.SLEEP_DURATION[value], SLEEP_DURATION(value))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(weekdays=True)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        mask = app.alarm_mask(alarm)
        try:
            await self._attempts(
                self._connection(), b"", app.ALARM_ATTEMPTS, self._coordinator.cancel_command,
                command_factory=lambda: app.alarm_frame(alarm, mask, dt_util.now()),
            )
        except _HoldEnded:
            return

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            *(
                save_button(
                    f"program_memory_{slot}", f"Save memory {slot}",
                    lambda c, slot=slot: c.program_memory(slot),
                    requires_confirmation=True, enforce_confirmation=True,
                )
                for slot in app.SAVE_MEMORY
            ),
            save_button(
                "program_flat", "Save flat position",
                lambda c: cast(Luffabenzpro3Controller, c)._save(app.SAVE_FLAT),
                enforce_confirmation=True,
            ),
            catalog_button(
                "luffabenzpro3_yoga", "Yoga", lambda c: cast(Luffabenzpro3Controller, c)._send_word(app.YOGA),
                kind=Kind.EXTRA,
            ),
        ))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (ControllerSwitchSpec(
            "luffabenzpro3_regular_sleep", "luffabenzpro3_regular_sleep",
            lambda c, on: cast(Luffabenzpro3Controller, c)._regular_sleep(on),
            state_key=REGULAR_SLEEP, assumed_state=True,
        ),)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (ControllerNumberSpec(
            "luffabenzpro3_massage_level", "luffabenzpro3_massage_level", MASSAGE_LEVEL,
            0, 3, 1, lambda c, value: cast(Luffabenzpro3Controller, c)._massage_level(value),
            assumed_state=True, card=CARD_MASSAGE,
        ),)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                "luffabenzpro3_massage_type", "luffabenzpro3_massage_type", MASSAGE_TYPE,
                tuple(app.MASSAGE_TYPE), lambda c, value: cast(Luffabenzpro3Controller, c)._massage_type(value),
                card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                "luffabenzpro3_sleep_duration", "luffabenzpro3_sleep_duration", SLEEP_DURATION,
                tuple(app.SLEEP_DURATION), lambda c, value: cast(Luffabenzpro3Controller, c)._sleep_duration(value),
            ),
        )
