"""Duroflex Wave Standard on an isolated Jiecang G1 or G3 receiver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...errors import BedNotConnectedError
from ...profiles.jiecang import DUROFLEX_NAME_NOTIFY_MS, DUROFLEX_STANDARD, DUROFLEX_WAVE
from .qualified import QualifiedJiecangController, Receiver, qualify_receiver

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext


def select_receiver(client: BleakClient, address: str, variant: str | None) -> Receiver:
    if variant != DUROFLEX_STANDARD:
        raise BedNotConnectedError("duroflex_layout")
    return qualify_receiver(
        client, address, address_error="duroflex_address", gatt_error="duroflex_gatt",
    )


class DuroflexWaveController(QualifiedJiecangController):
    address_error = "duroflex_address"
    gatt_error = "duroflex_gatt"
    layout_error = "duroflex_layout"
    readiness_error = "duroflex_layout_report"
    name_notify_ms = DUROFLEX_NAME_NOTIFY_MS

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, DUROFLEX_WAVE, DUROFLEX_STANDARD)

    async def move_head_up(self) -> None:
        await self.move_back_up()

    async def move_head_down(self) -> None:
        await self.move_back_down()


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant != DUROFLEX_STANDARD:
        raise BedNotConnectedError("duroflex_layout")
    return DuroflexWaveController(ctx.coordinator)
