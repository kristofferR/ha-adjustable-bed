"""Create the explicitly selected Luna Bluetooth route."""

from typing import Final

from ...errors import BedNotConnectedError
from ...profiles.luna import Route
from ..builder import BuildContext
from .aidi import LunaAidiController
from .jinyatu import LunaJinyatuController
from .meimeng import LunaMeimengController
from .okin import LunaOkinController
from .sino_frame import LunaSinoFrameController
from .sino_mattress import LunaSinoMattressController
from .transport import LunaController
from .xiaomeng import LunaXiaomengController

_CONTROLLERS: Final[dict[Route, type[LunaController]]] = {
    Route.AIDI: LunaAidiController,
    Route.JINYATU: LunaJinyatuController,
    Route.MEIMENG: LunaMeimengController,
    Route.OKIN: LunaOkinController,
    Route.SINO_FRAME: LunaSinoFrameController,
    Route.SINO_MATTRESS: LunaSinoMattressController,
    Route.XIAOMENG: LunaXiaomengController,
}


async def build_controller(ctx: BuildContext) -> LunaController:
    if ctx.variant not in Route:
        raise BedNotConnectedError("luna_route_required")
    route = Route(ctx.variant)
    return _CONTROLLERS[route](ctx.coordinator, route)
