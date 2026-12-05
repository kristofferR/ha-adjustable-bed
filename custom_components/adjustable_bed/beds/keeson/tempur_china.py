"""Tempur China controls for an owner-confirmed receiver."""

import asyncio
import logging
from collections.abc import Coroutine

from bleak.exc import BleakError

from ...codec import keeson as codec
from ...execution import ExecutionCapabilities
from ...profiles import tempur_china as app
from ...profiles.keeson_qualified import TEMPUR_CHINA_RECEIVER
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, MotorCommandCallable
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from ..lifecycle import ControllerSession
from .qualified import QualifiedKeesonController, _HoldEnded

_LOGGER = logging.getLogger(__name__)


def _press(word: int) -> MotorCommandCallable:
    async def send(controller: BedController) -> None:
        await controller.write_command(codec.frame(word))

    return send


class TempurChinaController(QualifiedKeesonController):
    """Use one original-link neutral for a submitted directional hold."""

    receiver = TEMPUR_CHINA_RECEIVER
    moves = app.MOVES
    presets = app.PRESETS
    _sync_clock_on_connect = False
    _skip_busy_refreshes = True

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        link = self._connection()
        await asyncio.sleep(app.CLOCK_STARTUP_DELAY_S)
        try:
            await self._write_clock(link, startup=True)
        except (BleakError, TimeoutError):
            _LOGGER.debug("Tempur China startup clock write failed", exc_info=True)
        self._require_current(link)

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._send_word(app.MEMORY)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def _restore_flat(self) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command
        flat = codec.frame(app.PRESETS["flat"][0])
        loop = asyncio.get_running_loop()
        repeat_at = None

        def submitted() -> None:
            nonlocal repeat_at
            repeat_at = loop.time() + app.FLAT_REPEAT_DELAY_S

        try:
            await self._write(link, flat, cancel, on_submit=submitted)
            if repeat_at is None:
                return
            try:
                async with asyncio.timeout_at(repeat_at):
                    await cancel.wait()
            except TimeoutError:
                await self._write(link, flat, cancel)
        except _HoldEnded:
            return

    def _movement_release_frame(self) -> bytes:
        return app.release_frame()

    async def _await_hold_refresh(
        self, refresh: Coroutine[object, object, None], cancel: asyncio.Event, deadline: float,
    ) -> None:
        try:
            async with gatt_write_deadline(deadline):
                await cancellable(refresh, cancel, preserve_error=True)
        except GattWriteDeadlineExpired:
            return
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if not cancel.is_set() or (task is not None and task.cancelling()):
                raise

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            *super().controller_button_specs,
            *(
                catalog_button(key, label, _press(word), kind=Kind.MASSAGE)
                for key, (word, label) in app.MASSAGE_BUTTONS.items()
            ),
            catalog_button("under_bed_light", "Under-bed light", _press(app.LIGHT), kind=Kind.LIGHT),
            catalog_button(
                "tempur_china_restore_flat", "Restore flat after anti-snore",
                lambda c: require_controller(c, TempurChinaController)._restore_flat(),
                kind=Kind.EXTRA, invalidates_position=True,
            ),
        ))
