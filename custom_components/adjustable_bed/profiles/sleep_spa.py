"""Sleep Spa Technology's saved S5000 and S9000 receiver routes."""

from dataclasses import dataclass
from typing import Final, Literal

from ..codec import okin_5a, okin_nframe

TRANSPORT = okin_5a.TRANSPORTS["nus"]
RECEIVER_PREFIXES = ("STAR254255", "STAR254256", "STAR254257")
PRODUCTS = {"s5000": "S5000", "s9000": "S9000"}

type Receiver = Literal["j47", "cb25star"]


def saved_receiver(name: object) -> Receiver | None:
    """Identify a receiver eligible for the stock app's saved reconnect."""
    if isinstance(name, str):
        normalized = name.strip().upper()
        if normalized.startswith(RECEIVER_PREFIXES[:2]):
            return "cb25star"
        if normalized.startswith(RECEIVER_PREFIXES[2]):
            return "j47"
    return None


@dataclass(frozen=True, slots=True)
class Key:
    bitmap: int
    star: int

    def frame(self, star: bool) -> bytes:
        return okin_5a.command(self.star) if star else okin_nframe.frame40(self.bitmap)


MOTORS: Final = {
    "back": (Key(1, 0x00), Key(2, 0x01)),
    "legs": (Key(4, 0x02), Key(8, 0x03)),
    "lumbar": (Key(0x10, 0x04), Key(0x20, 0x05)),
    "pillow": (Key(0x40, 0x08), Key(0x80, 0x09)),
}
STOP = Key(0, 0x0F)
PRESETS: Final = {
    "flat": Key(0x08000000, 0x10),
    "zero_g": Key(0x00001000, 0x13),
    "anti_snore": Key(0x00008000, 0x16),
    "reading": Key(0x00002000, 0x17),
    "tv": Key(0x00004000, 0x11),
    "memory_1": Key(0x00010000, 0x1A),
    "memory_2": Key(0x00040000, 0x1B),
}
SAVE: Final = {
    "zero_g": Key(0x08001000, 0x90),
    "reading": Key(0x08002000, 0x91),
    "tv": Key(0x08004000, 0x92),
    "memory_1": Key(0x08010000, 0x94),
    "memory_2": Key(0x08040000, 0x95),
    "reset": Key(0x88000000, 0x96),
}
MASSAGE_POWER = {True: Key(0x00080000, 0x58), False: Key(0x02000000, 0x6F)}
CYCLE = Key(0x00040000, 0x70)
VOLUME_KEYS = {"volume_up": 0x16, "volume_down": 0x17}
SONIC_STATUS = (okin_5a.request(0xB0), okin_5a.request(0xE0))
SONIC_ENTRY = (*SONIC_STATUS, okin_5a.request(0xE0))
USB_SELECTION = (okin_5a.normal(0x03105003), okin_5a.STOP, *SONIC_STATUS)
MODEL_INFO = {1: ("USDMQAH", 4), 2: ("XBUQ", 3), 3: ("M26-965A", 3)}
NOISE_KEYS = {"off": 0x23, "pink": 0x20, "white": 0x21, "brown": 0x22}
EQ_PRESET_KEYS = {
    "pop": 0x33,
    "classical": 0x3A,
    "rock": 0x32,
    "jazz": 0x34,
    "relax": 0x3B,
    "game": 0x3C,
}
