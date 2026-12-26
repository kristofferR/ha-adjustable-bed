"""Gardaflex movement and one-shot controls for a confirmed receiver."""

from ...codec import keeson as codec
from ...const import BED_TYPE_GARDAFLEX
from ...execution import ExecutionCapabilities
from ...profiles import gardaflex as app
from ...profiles.keeson_qualified import RECEIVERS
from ..base import BedController
from ..catalog_buttons import massage_button
from ..entity_specs import ControllerButtonSpec
from .qualified import QualifiedPresetStopController


class GardaflexController(QualifiedPresetStopController):
    """Expose the five fixed actions and two axes in the Gardaflex remote."""

    receiver = RECEIVERS[BED_TYPE_GARDAFLEX]
    moves = app.MOVES
    presets = app.PRESETS
    _stop_on_idle = True

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            massage_button("massage_all_on", "All massage on", _all_massage_on),
        )


async def _all_massage_on(controller: BedController) -> None:
    await controller.write_command(codec.frame(app.ALL_MASSAGE_ON))
