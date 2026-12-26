"""SHERWOOD BEDDING controls on an owner-confirmed, qualified BLE link."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError

from ...card import CARD_MASSAGE_TIMER
from ...const import BED_TYPE_SHERWOOD
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import sherwood as app
from ...profiles.keeson_qualified import RECEIVERS, TAP_MS
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerStateSensorSpec,
    massage_timer_sensor_spec,
)
from .layout_app import APP_TIMER_STATUS, name_frame
from .qualified import QualifiedPresetStopController

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_NOTIFY_TIMEOUT: Final = 3.0


class SherwoodController(QualifiedPresetStopController):
    """Stream holds on one link and consume only the optional massage timer."""

    receiver = RECEIVERS[BED_TYPE_SHERWOOD]
    moves = app.MOVES
    presets = app.PRESETS
    _timer_handler: Callable[[BleakGATTCharacteristic, bytearray], None] | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def has_tilt_support(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_device_rename(self) -> bool:
        return True

    def _device_name_frame(self, name: str) -> bytes:
        # The app's editor takes 14 UTF-16 units; Done trims Java whitespace
        # (code points up to U+0020) and refuses an empty name.
        trimmed = name.strip("".join(chr(value) for value in range(33)))
        try:
            return name_frame(trimmed, max_units=app.RENAME_UNITS)
        except ValueError as err:
            raise invalid("enso_name_invalid") from err

    def validate_device_rename(self, name: str) -> None:
        self._device_name_frame(name)

    async def rename_device(self, name: str) -> None:
        await self.write_command(self._device_name_frame(name))

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command.startswith(b"\xef\x02"):
            # The whole record holds the typed name, including its checksum.
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    async def move_tilt_up(self) -> None:
        await self.hold_control("tilt_up", TAP_MS)

    async def move_tilt_down(self) -> None:
        await self.hold_control("tilt_down", TAP_MS)

    async def move_lumbar_up(self) -> None:
        await self.hold_control("lumbar_up", TAP_MS)

    async def move_lumbar_down(self) -> None:
        await self.hold_control("lumbar_down", TAP_MS)

    move_tilt_stop = QualifiedPresetStopController.stop_all
    move_lumbar_stop = QualifiedPresetStopController.stop_all

    async def preset_tv(self) -> None:
        await self.hold_control("tv", TAP_MS)

    async def preset_lounge(self) -> None:
        await self.hold_control("lounge", TAP_MS)

    async def _press_reset(self) -> None:
        await self._hold_word(app.RESET, TAP_MS)

    async def _await_hold_refresh(
        self, refresh: Coroutine[object, object, None], cancel: asyncio.Event, deadline: float,
    ) -> None:
        # Admission ends at the hold deadline. A submitted write still owns
        # the wire until it settles, and its I/O error belongs to this command.
        operation = asyncio.create_task(refresh)
        stop = asyncio.create_task(cancel.wait())

        async def drain() -> None:
            await asyncio.wait((operation, stop))
            if not operation.cancelled():
                operation.result()

        try:
            await asyncio.wait(
                (operation, stop), return_when=asyncio.FIRST_COMPLETED,
                timeout=max(0, deadline - asyncio.get_running_loop().time()),
            )
        finally:
            operation.cancel()
            stop.cancel()
            await settled(drain())

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return super().replaced_standard_button_keys | {
            f"preset_{key}" for key in app.HELD_PRESETS
        }

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            *super().controller_button_specs,
            *(
                catalog_button(
                    f"preset_{key}", label,
                    lambda c, key=key: c.hold_control(key, TAP_MS),
                    kind=Kind.PRESET, hold=ControllerHoldSpec(key), invalidates_position=True,
                )
                for key, label in app.HELD_PRESETS.items()
            ),
            *(
                catalog_button(
                    key, label,
                    lambda c, word=word: cast(SherwoodController, c)._send_word(word),
                    kind=Kind.MASSAGE,
                )
                for key, (word, label) in app.MASSAGE.items()
            ),
            catalog_button(
                "sherwood_light", app.LIGHT_LABEL,
                lambda c: cast(SherwoodController, c)._send_word(app.LIGHT),
                kind=Kind.LIGHT,
            ),
            catalog_button(
                "sherwood_reset", "Reset", lambda c: cast(SherwoodController, c)._press_reset(),
                kind=Kind.EXTRA, requires_confirmation=True, enforce_confirmation=True,
                invalidates_position=True,
            ),
        ))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "app_timer_status", "app_timer_status", APP_TIMER_STATUS, card=CARD_MASSAGE_TIMER,
            ),
        )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._timer_handler = None
        await super().async_on_connect(session)
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._connection()
        receiver = link.roles.receiver
        if (
            self._timer_handler is not None
            or receiver is None
            or not {"notify", "indicate"}.intersection(receiver.properties)
        ):
            return

        def on_timer(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._timer_handler is not on_timer or sender is not receiver:
                return
            try:
                self._require_current(link)
            except BedNotConnectedError:
                return
            payload = bytes(data)
            self.forward_raw_notification(receiver.uuid, payload)
            if (minutes := app.timer_minutes(payload)) is not None:
                self.forward_controller_state_updates(APP_TIMER_STATUS(minutes))

        self._timer_handler = on_timer
        subscribed = False
        try:
            async with asyncio.timeout(_NOTIFY_TIMEOUT):
                await link.client.start_notify(receiver, on_timer)
            subscribed = True
        except (BleakError, OSError):
            _LOGGER.debug("Sherwood massage timer subscription unavailable", exc_info=True)
        finally:
            if not subscribed and self._timer_handler is on_timer:
                self._timer_handler = None

    async def stop_notify(self) -> None:
        if self._timer_handler is None:
            return
        self._timer_handler = None
        link = self._connection()
        if (receiver := link.roles.receiver) is not None:
            async with asyncio.timeout(_NOTIFY_TIMEOUT):
                await link.client.stop_notify(receiver)

    def on_disconnect(self) -> None:
        self._timer_handler = None
        super().on_disconnect()
