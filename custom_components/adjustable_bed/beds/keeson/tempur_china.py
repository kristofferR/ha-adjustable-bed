"""Tempur China controls for an owner-confirmed receiver."""

import asyncio
from collections.abc import Coroutine

from ...codec import keeson as codec
from ...execution import ExecutionCapabilities
from ...profiles import tempur_china as app
from ...profiles.keeson_qualified import TEMPUR_CHINA_RECEIVER
from ..base import BedController
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, MotorCommandCallable
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .qualified import QualifiedKeesonController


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
        ))
