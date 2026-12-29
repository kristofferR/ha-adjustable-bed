"""The fresh and restored product routes in Jerome's Adjustable Base."""

from dataclasses import dataclass
from typing import Final

from ..codec.richmat import TransportKey
from ..execution import STREAM_HOLD, ExecutionCapabilities

TRANSPORTS: Final[tuple[TransportKey, ...]] = ("n1", "w1", "w2", "w3", "w4", "w5")
SCAN_TERMS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")
TICK_MS: Final = 100
CONNECT_TIMEOUT_S: Final = 5
NOTIFY_ENABLE_TIMEOUT_S: Final = 15
PROBE_DELAY_S: Final = 1.0
PRESET_SAVE_S: Final = 3.0
FLAT_LONG_PRESS_S: Final = 3.0
RECEIVE_EXPIRY_S: Final = 0.5

MOTORS: Final = {
    "head": (0x24, 0x25),
    "feet": (0x26, 0x27),
    "head_feet": (0x29, 0x2A),
    "lumbar": (0x3F, 0x40),
}
FLAT: Final = 0x31
FLAT_LONG_PRESS: Final = 0x00
PRESETS: Final = {
    "tv": (0x58, 0x64),
    "anti_snore": (0x46, 0x69),
    "zero_g": (0x45, 0x66),
    "memory_1": (0x2E, 0x2B),
    "lounge": (0x59, 0x65),
    "memory_2": (0x2F, 0x2C),
    "memory_3": (0x30, 0x2D),
}
ELEVATE_PRESETS: Final = ("tv", "anti_snore", "zero_g", "memory_1")
WAVE_PRESETS: Final = (*ELEVATE_PRESETS, "lounge", "memory_2")
RESTORED_PRESETS: Final = (*WAVE_PRESETS, "memory_3")
MASSAGE: Final = {
    "Head massage intensity up": 0x4C,
    "Foot massage intensity up": 0x4E,
    "Next massage pattern": 0x48,
}
MASSAGE_TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}
LIGHT_TOGGLE: Final = 0x50
LIGHT_OFF: Final = 0x75
LIGHT_TIMERS: Final = {"Always On": 0, "5 min": 300, "10 min": 600, "15 min": 900}

EXIT_MODE: Final = ("deviceFunctionItemExitLimit", 0)
PROBES: Final = (
    ("deviceFunctionItemCheckClock", 1),
    ("deviceFunctionItemCheckLight", 1),
    ("deviceFunctionItemCheckMusic", 1),
)


@dataclass(frozen=True, slots=True)
class Product:
    name: str
    preset_names: tuple[str, ...] = ELEVATE_PRESETS
    side_selector: bool = False
    alarm: bool = True
    light: bool = False
    massage_off: int | None = None
    lumbar: bool = False
    execution: ExecutionCapabilities = STREAM_HOLD

    @property
    def memory_slots(self) -> int:
        return sum(name.startswith("memory_") for name in self.preset_names)

    @property
    def motors(self) -> tuple[str, ...]:
        return ("head", "feet", "lumbar" if self.lumbar else "head_feet")

    @property
    def massage(self) -> dict[str, int]:
        if self.massage_off is None:
            return {}
        return {**MASSAGE, "Massage off": self.massage_off}


PRODUCTS: Final = {
    "HARN": Product("ELEVATE 2.0"),
    "HERN": Product("ELEVATE 2.0 SH", side_selector=True),
    "HDRN": Product("WAVE", WAVE_PRESETS, light=True, massage_off=0x5E),
    "JERN": Product("WAVE SH", WAVE_PRESETS, side_selector=True, light=True, massage_off=0x5E),
}
RESTORED_PRODUCTS: Final = {
    "restored_l300sh": Product("Hush L300 SH", RESTORED_PRESETS, side_selector=True, alarm=False, massage_off=0x5E),
    "restored_s175": Product("Hush S175", RESTORED_PRESETS, alarm=False),
    "restored_s175sh": Product("Hush S175 SH", RESTORED_PRESETS, side_selector=True, alarm=False),
    "restored_s375": Product("Hush S375", RESTORED_PRESETS, alarm=False, massage_off=0x47, lumbar=True),
}
ALL_PRODUCTS: Final = PRODUCTS | RESTORED_PRODUCTS
PRODUCT_CHOICES: Final = {
    **{code: f"{model.name} ({code})" for code, model in PRODUCTS.items()},
    **{code: f"{model.name} (restored app model)" for code, model in RESTORED_PRODUCTS.items()},
}
