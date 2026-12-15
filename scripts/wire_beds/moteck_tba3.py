"""BLE Adapter com.moteck.MoteckTBA3 1.2.3 (A150 P1) and UMEC BLE Adapter
com.moteck.UmecTBA3 1.21 (A151 P1).

Both reports' class tables and configured vectors give the same motor
masks, reversal by physical motor and memory keys. Their refresh targets
differ. The addresses, GATT properties, exact timing and loss are synthetic.
Only the address request is parsed. Release ends refresh without a frame.
"""

from . import Recipe, Route
from .moteck_tba5 import adapter_recipe, has_uart

BED_TYPES = ("moteck_tba3", "umec_tba3")
_LOW = ((1, 2), (4, 8), (0x10, 0x20))
_HIGH = ((0x2000, 0x1000), (0x0800, 0x0400), (0x8000, 0x4000))


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None or not has_uart(route):
        return None
    settings = route.entry_data
    layout = settings.get("product_type", "3")
    if layout not in ("2", "3", "4", "5"):
        return None
    axes = ("back", "foot") if layout in ("2", "4") else ("head", "back", "foot")
    high = layout in ("4", "5")
    pairs = _HIGH if high else _LOW
    directions = {}
    all_up = all_down = 0
    for default, axis in enumerate(axes, 1):
        motor = settings.get(f"moteck_{axis}_motor", default)
        if type(motor) is not int or not 1 <= motor <= 3:
            return None
        up, down = pairs[motor - 1]
        if settings.get(f"reverse_motor_{motor}") is True:
            up, down = down, up
        directions[axis] = up, down
        all_up |= up
        all_down |= down

    keys = {word for pair in directions.values() for word in pair}
    keys.update((0x10, 8) if high else (all_up, all_down))
    absent = {"head_up", "head_down"} if "head" not in axes else set()
    if layout == "4":
        keys.update((2, 1, 4))  # Memory 1, Memory 2 and the separate Store key.
    else:
        absent.add("memory_recall_1")
    interval = 120 if route.bed_type == "umec_tba3" and not high else 80
    return adapter_recipe(route, keys, interval, directions["back"][1], absent)
