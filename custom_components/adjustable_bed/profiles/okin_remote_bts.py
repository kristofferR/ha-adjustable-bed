"""Handset layouts and control words for DewertOkin's OKIN smart remote 2.1."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

REFRESH_MS: Final = 90
RELEASE_TICKS: Final = 10
CSS_SERVICE: Final = "90311623-25fa-3346-12ef-3cfb7a2556ac"
NAME_SERVICE: Final = "92111420-72ab-4564-62ef-2a881286a6b0"
NAME_WRITE: Final = "92111422-72ab-4564-62ef-2a881286a6b0"
DIS_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
DIS_ROLES: Final = {
    "ffffffff-ffff-ffff-ffff-ffffffffffff": "range_display",
    **{
    f"{short}-0000-1000-8000-00805f9b34fb": name
    for short, name in (
        ("00002a29", "manufacturer"), ("00002a24", "model"), ("00002a25", "serial"),
        ("00002a27", "hardware"), ("00002a26", "firmware"), ("00002a28", "software"),
    )
    },
}

MOTORS: Final = {
    "back": (0x01, 0x02), "legs": (0x04, 0x08), "head": (0x10, 0x20), "feet": (0x40, 0x80),
    "neck": (0x10, 0x20), "rise": (0x40, 0x80), "combined": (0x55, 0xAA),
}
PRESETS: Final = {"flat": 0x10000000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000}
SAVE_MEMORY: Final = 0x10000
MASSAGE: Final = {
    "massage_mode_1": 0x20000000, "massage_mode_2": 0x40000000, "massage_mode_3": 0x80000000,
    "massage_off": 0x400, "massage_head_up": 0x800, "massage_head_down": 0x800000,
    "massage_foot_up": 0x400000, "massage_foot_down": 0x1000000,
    "massage_toggle": 0x200000, "massage_wave": 0x4000000,
}
ACCESSORIES: Final = {"light": 0x20000, "sync": 0x100, "outlet": 0x200, "lock": 0x8000000}
# The app's drawable masks, which can differ from the corresponding key word.
LED_MASKS: Final = {
    "movement": 0x04000000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000,
    "save_memory": 0x10000, "massage_mode_1": 0x20000000, "massage_mode_2": 0x40000000,
    "massage_mode_3": 0x08000000, "massage_off": 0x68180000, "light": 0x20000,
    "sync": 0x10000000, "outlet": 0x200, "lock": 0x04000000,
}


@dataclass(frozen=True, slots=True)
class Layout:
    axes: tuple[str, ...]
    slots: int = 0
    combined: bool = False
    flat: bool = False
    save: bool = False
    massage: bool = False
    light: bool = False
    sync: bool = False
    outlet: bool = False
    lock: bool = False

    @property
    def motors(self) -> tuple[str, ...]:
        return (*self.axes, "combined") if self.combined else self.axes

    @property
    def controls(self) -> dict[str, int]:
        return {
            **{
                f"{axis}_{direction}": mask
                for axis in self.motors
                for direction, mask in zip(("up", "down"), MOTORS[axis], strict=True)
            },
            **({"flat": PRESETS["flat"]} if self.flat else {}),
            **{f"memory_{slot}": PRESETS[f"memory_{slot}"] for slot in range(1, self.slots + 1)},
            **(MASSAGE if self.massage else {}),
            **{name: mask for name, mask in ACCESSORIES.items() if getattr(self, name)},
        }


# Item IDs with identical controls share the layout. Seating uses the app's
# settled portrait page, including the numbered items that use that page.
_LAYOUT_GROUPS: Final = (
    (Layout(("back", "legs", "head", "feet"), slots=3, combined=True, flat=True, save=True, massage=True, light=True, sync=True, outlet=True, lock=True),
     "bedding-all 84173"),
    (Layout(("back", "legs"), combined=True, flat=True, light=True, outlet=True, lock=True),
     "bedding-2"),
    (Layout(("back",)),
     "seating-1"),
    (Layout(("back", "legs"), combined=True),
     "seating-2 84562 84563"),
    (Layout(("back", "legs", "neck"), combined=True),
     "seating-3 84564"),
    (Layout(("back", "legs", "neck", "rise"), combined=True),
     "seating-4"),
    (Layout(("back", "legs", "head"), slots=3, combined=True, flat=True, save=True, light=True),
     "62211 63365 65418"),
    (Layout(("back", "legs", "head", "feet"), slots=3, combined=True, flat=True, save=True, light=True),
     "62612 89476"),
    (Layout(("back", "legs"), combined=True, flat=True),
     "63293 68036 71852 71853 73591 73593 75225 75267 75268 76688 77008 77010 77011 77560 77561 78031 78033 78237 78238 78281 78283 78375 78378 78386 80354 80355 80599 80602 80608 80616 80673 80674 80675 80676 80683 80685 80714 80716 81611 81613 82417 82620 82757 82760 82764 82767 82770 83358 83462 83489 83603 84148 84149 84150 84151 84931 84963 85124 85126 93025 92461"),
    (Layout(("back", "legs"), combined=True, flat=True, light=True),
     "63338 80593 80595 80597 81183 81186 81194"),
    (Layout(("back", "legs"), slots=3, combined=True, flat=True, save=True, light=True),
     "65433"),
    (Layout(("back", "legs", "head", "feet"), slots=3, combined=True, flat=True, save=True, massage=True, light=True),
     "65567"),
    (Layout(("head",)),
     "74130 74131 80358 80360 81619 81620 82755"),
    (Layout(("back", "legs"), slots=3, combined=True, flat=True, save=True, massage=True, light=True),
     "76208"),
    (Layout(("back", "legs"), slots=1, combined=True, flat=True, save=True, light=True),
     "76691 78379 78381 80601 80603 80604"),
    (Layout(("back", "legs"), slots=3, combined=True, flat=True, save=True, light=True, sync=True, outlet=True, lock=True),
     "77839 77991 78080 78081 78105 81185 81196"),
    (Layout(("back", "legs", "head", "feet"), slots=3, combined=True, flat=True, save=True, light=True, sync=True, outlet=True, lock=True),
     "77994 78103 78111 78773 78785 78791 80035 81191 81197 81205 82295"),
    (Layout(("back", "legs", "feet"), slots=3, combined=True, flat=True, save=True, light=True, sync=True, outlet=True, lock=True),
     "77995 78109 80036 81193 81204"),
    (Layout(("back", "legs", "head"), slots=3, combined=True, flat=True, save=True, light=True, sync=True, outlet=True, lock=True),
     "77996 78102 78110 81187 81192 81202"),
    (Layout(("back", "legs", "head"), slots=3, combined=True, flat=True, save=True, lock=True),
     "78737"),
    (Layout(("back", "legs"), slots=2, combined=True, flat=True, save=True, light=True, sync=True, outlet=True, lock=True),
     "78847 78854 78860 80027 82292 83060"),
    (Layout(("back", "legs"), slots=2, combined=True, flat=True, save=True, light=True, sync=True, lock=True),
     "80903 92113"),
    (Layout(("back", "legs"), slots=2, combined=True, flat=True, save=True, light=True),
     "82418 85058"),
    (Layout(("back", "legs", "head"), combined=True, flat=True, outlet=True, lock=True),
     "82634 82635"),
    (Layout(("back", "legs", "head"), combined=True, flat=True, light=True, sync=True),
     "82785 82786 82790"),
    (Layout(("back", "legs", "head", "feet"), combined=True, flat=True, sync=True),
     "82794 82795 82796 82797 82799"),
    (Layout(("back", "legs"), slots=3, combined=True, flat=True, save=True, massage=True, light=True, sync=True, outlet=True, lock=True),
     "83126"),
    (Layout(("back", "legs", "head", "feet"), slots=3, save=True, massage=True, light=True, sync=True, outlet=True, lock=True),
     "83219"),
    (Layout(("neck",), combined=True),
     "84582"),
    (Layout(("back", "legs", "head", "feet"), slots=3, save=True, light=True),
     "85057"),
)
LAYOUTS: Final = {
    item: layout for layout, items in _LAYOUT_GROUPS for item in items.split()
}
_COMMON_LABELS: Final = {
    "bedding-all": "Bedding, all functions",
    "bedding-2": "Bedding, two motors",
    "seating-1": "Seating, one motor",
    "seating-2": "Seating, two motors",
    "seating-3": "Seating, three motors",
    "seating-4": "Seating, four motors",
}
LAYOUT_CHOICES: Final = {
    **_COMMON_LABELS,
    **{item: f"Handset {item}" for item in sorted(LAYOUTS) if item not in _COMMON_LABELS},
}
