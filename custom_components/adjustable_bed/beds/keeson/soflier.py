"""Soflier controls bound to one qualified BLE connection."""

from __future__ import annotations

from ...const import BED_TYPE_SOFLIER
from ...execution import ExecutionCapabilities
from ...profiles import soflier as app
from ...profiles.keeson_qualified import RECEIVERS
from .qualified import QualifiedPresetStopController


class SoflierController(QualifiedPresetStopController):
    """Expose two single-axis holds and seven fixed recalls."""

    receiver = RECEIVERS[BED_TYPE_SOFLIER]
    moves = app.MOVES
    presets = app.PRESETS

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_reading(self) -> None:
        await self._preset("reading")
