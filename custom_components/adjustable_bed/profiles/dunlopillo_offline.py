"""Dunlopillo 2.2 (8) built-in layout and ordinary BLE receiver roles."""

from typing import Final

from ..beds.furnimove.profiles import FurniMoveAction, FurniMoveProfile

WRITE: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
FEEDBACK: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MODEL: Final = "00002a24-0000-1000-8000-00805f9b34fb"
NAME: Final = "00002a00-0000-1000-8000-00805f9b34fb"

REFRESH_MS: Final = 100
MODEL_READ_SECONDS: Final = 0.4
FEEDBACK_READ_SECONDS: Final = 0.6

OFFLINE: Final = FurniMoveProfile(
    handset_id="00000",
    description="Offline remote",
    brand_id=0,
    product_type="bed",
    actions=(
        FurniMoveAction("M3In", "actuator", "0x00000008"),
        FurniMoveAction("M3Out", "actuator", "0x00000004"),
        FurniMoveAction("M2In", "actuator", "0x00000002"),
        FurniMoveAction("M2Out", "actuator", "0x00000001"),
        FurniMoveAction("Flat", "memory-preset", "0x10000000"),
    ),
    object_sha256="",
    button_sha256="",
    source="Dunlopillo 2.2 (8) built-in",
)
