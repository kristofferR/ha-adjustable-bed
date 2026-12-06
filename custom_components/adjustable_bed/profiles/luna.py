"""Route selection and transport data from Luna 1.0.12."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from ..codec import langjue
from ..execution import ExecutionCapabilities

SINO_SERVICE: Final = "00010203-0405-0607-0809-0a0b0c0d0808"
SINO_IO: Final = "00010203-0405-0607-0809-0a0b0c0d080a"
SINO_ADVERTISEMENT: Final = "0000fec5-0000-1000-8000-00805f9b34fb"
SINO_FRAME_PID: Final = bytes.fromhex("009bf1e5")
SINO_MATTRESS_PID: Final = bytes.fromhex("009bf1e1")
OKIN_SERVICE: Final = "5a020001-c591-e131-0eb8-a30e24fe1275"
OKIN_WRITE: Final = "5a020002-c591-e131-0eb8-a30e24fe1275"
OKIN_NOTIFY: Final = "5a020003-c591-e131-0eb8-a30e24fe1275"
MEIMENG_SERVICE: Final = "8653000a-43e6-47b7-9cb0-5fc21d4ae340"
MEIMENG_WRITE: Final = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
MEIMENG_NOTIFY: Final = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
AIDI_SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
AIDI_IO: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
AIDI_NAME: Final = "jdy-16"
JINYATU_SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
JINYATU_IO: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
JINYATU_NAME: Final = "rhythm"
XIAOMENG_ADVERTISEMENT: Final = "0000180d-0000-1000-8000-00805f9b34fb"
XIAOMENG_EXCLUDED_NAME: Final = "ck001"
MEIMENG_NAME_PREFIX: Final = "h12"
OKIN_NAME: Final = "smartbed"


class Route(StrEnum):
    AIDI = "aidi"
    JINYATU = "jinyatu"
    MEIMENG = "meimeng"
    OKIN = "okin"
    SINO_FRAME = "sino_frame"
    SINO_MATTRESS = "sino_mattress"
    XIAOMENG = "xiaomeng"


@dataclass(frozen=True, kw_only=True)
class Profile:
    label: str
    service: str
    write: str | None = None
    notify: str | None = None
    queue_ms: int = 120
    heartbeat_s: float = 15
    refresh_ms: int | None = None
    latched: bool = False
    chunked: bool = False
    axes: tuple[str, ...] = ("back", "legs")

    @property
    def execution(self) -> ExecutionCapabilities:
        if not self.axes:
            return ExecutionCapabilities()
        return ExecutionCapabilities(hold="latched" if self.latched else "stream")


PROFILES: Final = MappingProxyType({
    Route.AIDI: Profile(label="AiDi bed frame", service=AIDI_SERVICE, write=AIDI_IO, latched=True),
    Route.JINYATU: Profile(label="Jinyatu bed frame", service=JINYATU_SERVICE, write=JINYATU_IO, refresh_ms=400),
    Route.MEIMENG: Profile(
        label="Meimeng mattress", service=MEIMENG_SERVICE, write=MEIMENG_WRITE, notify=MEIMENG_NOTIFY,
        queue_ms=150, chunked=True, axes=(),
    ),
    Route.OKIN: Profile(
        label="Okin bed frame", service=OKIN_SERVICE, write=OKIN_WRITE, notify=OKIN_NOTIFY, refresh_ms=500,
    ),
    Route.SINO_FRAME: Profile(
        label="Sino bed frame", service=SINO_SERVICE, write=SINO_IO, notify=SINO_IO,
        queue_ms=400, latched=True, chunked=True,
    ),
    Route.SINO_MATTRESS: Profile(
        label="Sino mattress", service=SINO_SERVICE, write=SINO_IO, notify=SINO_IO,
        queue_ms=200, chunked=True, axes=(),
    ),
    Route.XIAOMENG: Profile(
        label="Xiaomeng bed frame", service=JINYATU_SERVICE,
        queue_ms=0, heartbeat_s=30, refresh_ms=400,
    ),
})
CHOICES: Final = MappingProxyType({route.value: profile.label for route, profile in PROFILES.items()})


def advertised_route(name: str, services: Collection[str], service_data: Mapping[str, bytes]) -> Route | None:
    """Match the original app's ordered candidates from normalized BLE fields."""
    services = {uuid.lower() for uuid in services}
    data = next((value for key, value in service_data.items() if key.lower() == SINO_ADVERTISEMENT), None)
    name = name.casefold()
    if data is not None and len(data) >= 21 and data[2:6] == SINO_FRAME_PID:
        return Route.SINO_FRAME
    if data is not None or SINO_SERVICE in services:
        return Route.SINO_MATTRESS
    if XIAOMENG_ADVERTISEMENT in services and XIAOMENG_EXCLUDED_NAME not in name:
        return Route.XIAOMENG
    if AIDI_SERVICE in services or AIDI_NAME in name:
        return Route.AIDI
    if JINYATU_NAME in name:
        return Route.JINYATU
    if MEIMENG_SERVICE in services or name.startswith(MEIMENG_NAME_PREFIX):
        return Route.MEIMENG
    if OKIN_SERVICE in services or OKIN_NAME in name:
        return Route.OKIN
    return None


OKIN_STARTUP: Final = (
    (0, langjue.payload_frame(langjue.Op.HANDSHAKE, bytes.fromhex("00030000e224b8c8"))),
    (200, langjue.payload_frame(langjue.Op.VERSION)),
    (150, langjue.payload_frame(langjue.Op.RELEASE_DATE)),
)
OKIN_MOTORS: Final = 2
OKIN_STOP_AFTER_MS: Final = 600
OKIN_PRESETS: Final = MappingProxyType({
    "zero_g": 1, "reading": 2, "movie": 3, "anti_snore": 4, "flat": 0x80,
})
OKIN_MEMORY: Final = (5, 6)

AIDI_RECALL: Final = ("flat", "movie", "zero_g", "anti_snore", "sleep_aid", "yoga")
AIDI_AXIS_LIMITS: Final = MappingProxyType({"head": (1, 45), "back": (2, 60), "legs": (3, 40), "lumbar": (4, 10)})
AIDI_PRESET_EXTRA_MS: Final = 300
# Built-in angle presets: (motor, target angle, speed) steps, clamped to the
# axis limits when sent. The app stores the angle as "interval" and the speed
# as "count".
AIDI_ANGLE_PRESETS: Final = MappingProxyType({
    "reading": (("back", 61, 85), ("legs", 19, 85)),
    "pregnancy": (("back", 23, 50), ("legs", 27, 50)),
})
# Flat while an angle preset is the active mode, instead of the flat key.
AIDI_ANGLE_FLAT: Final = (("back", 0, 85), ("legs", 0, 85))
# Each target is sent twice; delays are on top of the queue wait.
AIDI_ANGLE_START_MS: Final = 1000
AIDI_ANGLE_REPEAT_MS: Final = 600
AIDI_ANGLE_STEP_MS: Final = 1200
AIDI_ANGLE_SPEED: Final = 100


def aidi_axis(motor: str, angle: int) -> tuple[int, int]:
    """Return the motor's axis and the angle clamped to its range."""
    axis, maximum = AIDI_AXIS_LIMITS[motor]
    return axis, max(0, min(maximum, angle))

JINYATU_KEYS: Final = MappingProxyType({
    "back_up": 3, "back_down": 10, "legs_up": 4, "legs_down": 11,
})
JINYATU_PRESETS: Final = MappingProxyType({
    "lullaby": (17, 113), "flat": (18, None), "movie": (19, None),
    "circulation": (20, 115), "yoga": (21, 114), "anti_snore": (22, 116),
    "zero_g": (23, 117), "assist_rise": (29, 118), "pregnancy": (30, 119),
})
JINYATU_DEFAULT_MINUTES: Final = 15
JINYATU_RESET_MS: Final = 30000

XIAOMENG_KEYS: Final = MappingProxyType({
    "back_up": 0x0400, "back_down": 0x4000, "legs_up": 0x1000, "legs_down": 0x0080,
})
XIAOMENG_PRESETS: Final = MappingProxyType({
    "flat": 0x8000, "movie": 0x0002, "yoga": 0x0020, "zero_g": 0x0010,
    "game": 0x0200, "assist_rise": 0x0800, "cradle": 0x0100, "reading": 0x0008,
})
XIAOMENG_CRADLE_SECONDS: Final = 300
XIAOMENG_RESET_SECONDS: Final = 20

SINO_FRAME_PRESETS: Final = MappingProxyType({
    "zero_g": 1, "reading": 2, "movie": 3, "flat": 4,
    "anti_snore": 7, "lullaby": 10, "sleep": 17, "leisure": 18,
})
SINO_FRAME_MEMORY: Final = (14, 15)
SINO_PREGNANCY_POSITIONS: Final = MappingProxyType({"back": 42, "legs": 50})
