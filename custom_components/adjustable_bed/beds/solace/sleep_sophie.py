"""The Sleep Sophie 4.0 control panel and per-link state queries."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...codec import ff_frame as codec
from ...controller_state import AnyStateKey, StateKey
from ...profiles import sleep_sophie as app
from ...profiles.ff_frame import SOLACE_PROFILES, SolaceProfile
from ...profiles.ff_frame import SolaceCommands as C
from ...state_keys import LIGHT_TIMER_OPTION
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec
from .sleep_sophie_feedback import SavedPositionFeedback, massage_feedback, timer_expired
from .sophie import SophieControls
from .sophie_state import FOOT_LEVEL, HEAD_LEVEL, WAVE

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_LIGHT_TIMER_SELECTED: Final = StateKey[str | None]("sleep_sophie_light_timer_selected")


class SleepSophieController(SophieControls):
    """Use the original app's seven query schedules and reply dispatch."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._saved_positions = SavedPositionFeedback()
        self._query_replies: list[bytes] | None = None
        self._next_query_at = 0.0
        self._light_timer_resets = 0
        self._massage_reports: dict[AnyStateKey, int] = {}

    @property
    def profile(self) -> SolaceProfile:
        return SOLACE_PROFILES["sleep_sophie"]

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            ControllerButtonSpec(
                "sleep_sophie_refresh",
                "Refresh bed status",
                lambda c: require_controller(c, SleepSophieController).refresh(),
                translation_key="sleep_sophie_refresh",
                diagnostic=True,
            ),
        )

    async def refresh(self) -> None:
        await self.write_command(codec.BACKGROUND_TAP)

    async def _step_massage(
        self, key: StateKey[int], change: int, maximum: int, frame: bytes
    ) -> None:
        current = self._coordinator.controller_state.get(key) or 0
        generation, report = self._generation, self._massage_reports.get(key)
        with self.sent_state(
            key(max(0, min(maximum, current + change))),
            is_current=lambda: (
                self._generation == generation and self._massage_reports.get(key) == report
            ),
        ):
            await self.write_command(frame)

    async def massage_head_up(self) -> None:
        await self._step_massage(HEAD_LEVEL, 1, 3, C.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        await self._step_massage(HEAD_LEVEL, -1, 3, C.MASSAGE_HEAD_DOWN)

    async def massage_foot_up(self) -> None:
        await self._step_massage(FOOT_LEVEL, 1, 3, C.MASSAGE_FOOT_UP)

    async def massage_foot_down(self) -> None:
        await self._step_massage(FOOT_LEVEL, -1, 3, C.MASSAGE_FOOT_DOWN)

    async def massage_wave_frequency_up(self) -> None:
        await self._step_massage(WAVE, 1, 4, C.MASSAGE_FREQUENCY_UP)

    async def massage_wave_frequency_down(self) -> None:
        await self._step_massage(WAVE, -1, 4, C.MASSAGE_FREQUENCY_DOWN)

    @contextmanager
    def _light_timer_state(self, timer_option: str) -> Generator[None]:
        active = self._coordinator.controller_state.get(_LIGHT_TIMER_SELECTED)
        selected = None if active == timer_option else timer_option
        generation, resets = self._generation, self._light_timer_resets
        with (
            self.sent_state(
                _LIGHT_TIMER_SELECTED(selected), is_current=lambda: generation == self._generation
            ),
            self.sent_state(
                LIGHT_TIMER_OPTION(selected),
                is_current=lambda: (
                    generation == self._generation and resets == self._light_timer_resets
                ),
            ),
        ):
            yield

    async def _move_with_stop(self, command: bytes) -> None:
        if command not in app.FRAMES:
            raise NotImplementedError("Sleep Sophie does not expose this motor")
        await super()._move_with_stop(command)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._saved_positions = SavedPositionFeedback()
        self._query_replies = None
        self._next_query_at = 0.0
        await super().start_notify(callback)

    def _notification_targets(
        self, client: BleakClient, default: BleakGATTCharacteristic
    ) -> tuple[BleakGATTCharacteristic, ...]:
        return tuple(char for char in self._characteristics(client) if "notify" in char.properties)

    async def _write_payload(
        self,
        client: BleakClient,
        char: BleakGATTCharacteristic,
        command: bytes,
        generation: int,
        cancel_event: asyncio.Event | None,
        *,
        response: bool | None = None,
    ) -> None:
        if command not in app.FRAMES:
            raise NotImplementedError("Sleep Sophie does not expose this command")
        # Android defaults to no response when the characteristic offers it.
        response = "write-without-response" not in char.properties
        # Backend callbacks can arrive while the write is awaiting completion.
        # The app sees the query's echo before replies that use its context.
        replies: list[bytes] | None = [] if command.startswith(codec.HEADER + b"\x03") else None
        self._query_replies = replies
        try:
            await super()._write_payload(
                client, char, command, generation, cancel_event, response=response
            )
            if generation == self._generation and client is self.client and client.is_connected:
                self._publish_reply(command)
        finally:
            if generation == self._generation:
                self._query_replies = None
                if replies and client is self.client and client.is_connected:
                    for reply in replies:
                        self._publish_reply(reply)

    def _startup_schedule(self) -> list[tuple[int, bytes | None]]:
        name = self._coordinator.ble_device_name
        return [
            (app.READ_DELAY_MS, None),
            *(
                (app.QUERY_DELAY_MS + index * app.QUERY_SPACING_MS, frame)
                for index, frame in enumerate(app.QUERIES[app.query_group(name)])
            ),
        ]

    async def _startup_step(self, frame: bytes | None, generation: int) -> None:
        if frame is not None:
            loop = asyncio.get_running_loop()
            if (remaining := self._next_query_at - loop.time()) > 0:
                await asyncio.sleep(remaining)
            if generation != self._generation:
                return
            try:
                await self.write_command(frame)
            except BleakError as err:
                _LOGGER.debug("Sleep Sophie status query failed: %s", err)
            finally:
                if generation == self._generation:
                    self._next_query_at = loop.time() + app.QUERY_SPACING_MS / 1000
            return

        client, _ = self._link()
        async with self._ble_lock:
            for char in self._characteristics(client):
                if generation != self._generation or client is not self.client or not client.is_connected:
                    return
                if "read" not in char.properties:
                    continue
                try:
                    value = await client.read_gatt_char(char)
                except BleakError as err:
                    _LOGGER.debug("Sleep Sophie status read failed: %s", err)
                    continue
                if generation == self._generation and client is self.client:
                    self._parse_notification(bytes(value))

    def _parse_notification(self, data: bytes) -> None:
        if self._query_replies is not None:
            self._query_replies.append(data)
            return
        self._publish_reply(data)

    def _publish_reply(self, data: bytes) -> None:
        updates = self._saved_positions.consume(data)
        massage = massage_feedback(data)
        for update in massage:
            self._massage_reports[update.key] = self._massage_reports.get(update.key, 0) + 1
        updates.extend(massage)
        if timer_expired(data):
            self._light_timer_resets += 1
            updates.append(LIGHT_TIMER_OPTION(None))
        if updates:
            self.forward_controller_state_updates(*updates)
