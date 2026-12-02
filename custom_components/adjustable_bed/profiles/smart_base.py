"""The fixed W1 A8RM panel for Smart Base, Bedtech Bed Control and Richmat Easy Rest.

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
QUERIES: Final = (codec.frame(0x6E, 0x0A, 0, 1), codec.frame(0x6E, 0x1A, 0, 0))
# Only whole, exact five-byte notifications have accepted parser evidence.
FLAGS: Final = {
    codec.frame(0x6E, 9, 1, 0): "alarm",
    codec.frame(0x6E, 0x0E, 0, 3): "led_on",
    codec.frame(0x6E, 0x0E, 0, 1): "led_off",
    codec.frame(0x6E, 0x1A, 0, 1): "aroma",
}
