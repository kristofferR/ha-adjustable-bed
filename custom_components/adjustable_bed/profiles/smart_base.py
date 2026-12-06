"""Smart Base, Bedtech Bed Control and Richmat Easy Rest panels.

Accepted frozen report: com.richmat.smartbase-1.3.1-2026-11-27-queueA139-inputs01.
Motor numbers do not establish physical geometry or a side selector.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import richmat as codec
from ..const import BED_TYPE_BEDTECH_BED_CONTROL, BED_TYPE_RICHMAT_EASY_REST
from ..execution import STREAM_HOLD
from .richmat import RichmatProfile

PRODUCT: Final = "200iv2_a8rm"
NAME: Final = "200IV2"
SERVICE: Final = "0000fee9-0000-1000-8000-00805f9b34fb"
TX: Final = "d44bc439-abfd-45a2-b575-925416129600"
RX: Final = "d44bc439-abfd-45a2-b575-925416129601"
TICK_MS: Final = 150
HELD_RELEASE_MS: Final = 50
TAP_RELEASE_MS: Final = 150
SAVE_MS: Final = 3000
STARTUP_MS: Final = 300
QUERY_MS: Final = 500
ALARM_MS: Final = 300


@dataclass(frozen=True, slots=True)
class A8rmApp:
    """App-specific admission and settings for the shared A8RM controls."""

    key: str
    product_error: str
    gatt_error: str
    zero_timeout: int
    alarm: bool
    product: str = PRODUCT
    receiver_name: str = ""
    receiver_error: str = "bed_not_connected"
    timeout_translation_key: str = "smart_base_lamp_seconds"

    @property
    def requires_verified_receiver(self) -> bool:
        return bool(self.receiver_name)


SMART_BASE: Final = A8rmApp("smart_base", "smart_base_product", "smart_base_gatt", 0xFFFF, True)
BEDTECH: Final = A8rmApp(
    BED_TYPE_BEDTECH_BED_CONTROL, "bedtech_a8rm_product", "bedtech_a8rm_gatt", 0, False,
    receiver_name=NAME, receiver_error="bedtech_a8rm_receiver",
)
EASY_REST: Final = A8rmApp(
    BED_TYPE_RICHMAT_EASY_REST, "richmat_easy_rest_product", "richmat_easy_rest_gatt", 0, False,
    product="a8rm", receiver_name="A8RM", receiver_error="richmat_easy_rest_receiver",
    timeout_translation_key="richmat_easy_rest_light_timeout",
)
VERIFIED_APPS: Final[Mapping[str, A8rmApp]] = {app.key: app for app in (BEDTECH, EASY_REST)}
PROFILE: Final = RichmatProfile(
    key="smart_base",
    execution=STREAM_HOLD,
    transports=("w1",),
    codes={"flat": 0x31, "zero_g": 0x45, "save_zero_g": 0x66, "light_toggle": 0x3C},
    stop=0x6E,
    motor_repeat_ms=TICK_MS,
)
MOTORS: Final = ((0x24, 0x25), (0x26, 0x27))
INITIALIZE: Final = codec.frame(0x6E, 2, 1, 0)
ALARM_QUERY: Final = codec.frame(0x6E, 8, 1, 1)
QUERIES: Final = (codec.frame(0x6E, 0x0A, 0, 1), codec.frame(0x6E, 0x1A, 0, 0))
# Capability flags are carried in checksummed five-byte records.
FLAGS: Final = {
    codec.frame(0x6E, 9, 1, 0): "alarm",
    codec.frame(0x6E, 0x0E, 0, 3): "led_on",
    codec.frame(0x6E, 0x0E, 0, 1): "led_off",
    codec.frame(0x6E, 0x1A, 0, 1): "aroma",
}

# Bedtech 2.2.11 and Easy Rest 1.1.1 independently resolve these names.
NAME_LAYOUTS: Final = {
    "200IV2": "A8RM", "200I": "A8RM", "208A14": "A8RM", "FC200": "A8RM",
    "200U&I": "A0RM", "400I": "A0RM", "800I": "A1RM",
    "MPE_HJ001": "ZRA2", "MPE_HJ002": "TWRM", "MPE_HJ003": "WPRM",
    "MPE_HJ005": "WPRM", "MPE_HJ006": "BNRM", "MPE_HJ008": "BLRM",
    "MPE_HJ010": "ZRA2", "MPE_HJ011": "ZRA2", "MPE_HJ012": "ZRA2",
}
SMART_BASE_SCAN_PREFIXES: Final = (*NAME_LAYOUTS, "209A05", "COOL TOUCH")
SMART_BASE_ALIASES: Final = {
    **NAME_LAYOUTS, "B6RU": "B6RM", "COOL": "QRRM", "ZR90": "S9RM",
    "L&P ADJBED": "ZRS3", "L&P-ADJBED": "ZRS3",
}
SMART_BASE_ALTERNATIVES: Final = {
    "ZRS0": ("B8TT", "B9TT"),
    "ZRS1": ("ZRI0", "I4RM", "I5RM", "D7RM"),
    "ZRS2": ("ZR00", "ZR01"),
    "ZRS3": ("APRM", "AQRM"),
}
EASY_REST_LAYOUTS: Final = frozenset({"A0RM", "A1RM"})
EASY_REST_ALARM_SHORTCUTS: Final = frozenset({"BCRM", "O0RM", "OTRM", "P1RM"})
EASY_REST_TIMER_OPTIONS: Final = ("0", "2", "3", "5")
EASY_REST_TIMER_CODES: Final = {"2": 0x5F, "3": 0x63, "5": 0x61}
EASY_REST_TIMER_OFF: Final = {"D1RM": 0x5E, "D9RM": 0x8B}
EASY_REST_NAMES: Final = (*sorted(EASY_REST_LAYOUTS), *(name for name, layout in NAME_LAYOUTS.items() if layout in EASY_REST_LAYOUTS))
BEDTECH_NAMES: Final = (*EASY_REST_NAMES, *(name for name, layout in NAME_LAYOUTS.items() if layout not in (*EASY_REST_LAYOUTS, "A8RM")))


@dataclass(frozen=True, slots=True)
class Binding:
    """One resource action with its independent framed and raw operands."""

    framed: int | None
    raw: int | None
    delay_ms: int
    held: bool
    raw_release: bool


@dataclass(frozen=True, slots=True)
class Layout:
    highest_mode: int
    alarm_actions: tuple[str, ...]
    bindings: Mapping[str, Binding]

    @property
    def motors(self) -> tuple[int, ...]:
        return tuple(
            index for index in range(1, 8)
            if all(f"motor_{index}_{direction}" in self.bindings for direction in ("up", "down"))
        )

    @property
    def massage(self) -> bool:
        return any(key.startswith("massage_") for key in self.bindings)


def bedtech_layouts() -> Mapping[str, Layout]:
    """Return the layouts imported by setup or controller creation."""

    from .smart_base_layouts import LAYOUTS

    return LAYOUTS


def app_layout(app: A8rmApp, product: object) -> Layout | None:
    """The shipped A8RM product retains its original entity layout."""
    if not isinstance(product, str) or product == app.product:
        return None
    if app is SMART_BASE:
        from .smart_base_layouts import SMART_BASE_LAYOUTS

        return SMART_BASE_LAYOUTS.get(product)
    if app is EASY_REST and product not in EASY_REST_LAYOUTS:
        from .smart_base_layouts import EASY_REST_SETTINGS_LAYOUTS

        return EASY_REST_SETTINGS_LAYOUTS.get(product)
    if app is BEDTECH or app is EASY_REST and product in EASY_REST_LAYOUTS:
        return bedtech_layouts().get(product)
    return None


def layout_choices(app: A8rmApp) -> dict[str, str]:
    label = "A8RM" if app is EASY_REST else "200IV2 / A8RM"
    if app is SMART_BASE:
        from .smart_base_layouts import SMART_BASE_LAYOUTS

        aliases = {
            name: target for name, target in SMART_BASE_ALIASES.items()
            if not name.startswith("L&P")
        }
        names = {
            key: tuple(name for name, target in aliases.items() if target == key)
            + tuple(panel for panel, targets in SMART_BASE_ALTERNATIVES.items() if key in targets)
            for key in SMART_BASE_LAYOUTS
        }
        return {
            app.product: "A8RM (200IV2, 200I, 208A14, FC200)",
            **{
                key: f"{key} ({', '.join(names[key])})" if names[key] else key
                for key in names if key != "A8RM"
            },
        }
    if app is EASY_REST:
        from .smart_base_layouts import EASY_REST_SETTINGS_LAYOUTS

        keys = sorted(EASY_REST_LAYOUTS | EASY_REST_SETTINGS_LAYOUTS.keys())
    else:
        keys = bedtech_layouts()
    choices = {app.product: label}
    for key in keys:
        aliases = [name for name, layout in NAME_LAYOUTS.items() if layout == key]
        choices[key] = f"{key} ({', '.join(aliases)})" if aliases else key
    return choices


def receiver_layout(name: str) -> str | None:
    upper = name.upper()
    if "209A05" in upper or upper.startswith(("COOL TOUCH", "QRRM")):
        return None  # The app opens its manual layout picker for these names.
    for width in (9, 8, 7, 6, 5, 4):
        if (layout := NAME_LAYOUTS.get(upper[:width])) is not None:
            return layout
    return upper.strip()[:4]


def smart_base_receiver_layout(name: str) -> str | None:
    """Resolve the app's original name or a manually entered panel alias."""
    upper = name.upper()
    if "209A05" in upper:
        return None
    for width in (9, 8, 7, 6, 5, 4):
        if (layout := SMART_BASE_ALIASES.get(upper[:width])) is not None:
            return None if layout == "QRRM" else layout
    panel = SMART_BASE_ALIASES.get(upper, upper.strip()[:4])
    return None if panel == "QRRM" else panel


def receiver_matches(raw_name: bytes, app: A8rmApp, product: object) -> bool:
    name = raw_name.decode(errors="replace")
    if product is None or product == app.product:
        return name == app.receiver_name
    if app_layout(app, product) is None:
        return False
    if app is EASY_REST and receiver_layout(name) in {"OTRM", "O0RM"}:
        return product in {"OTRM", "O0RM"}
    layout = receiver_layout(name)
    # All three apps' ZRS panels only open their child panels on the same connection.
    return layout in (product, None) or product in SMART_BASE_ALTERNATIVES.get(layout or "", ())
