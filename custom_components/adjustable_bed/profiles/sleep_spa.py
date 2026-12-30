"""Sleep Spa Technology receiver selection and command tables."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

from ..bluetooth_transport import advertised_local_name
from ..codec import okin_5a, okin_nframe
from .easy_rest import Receiver, identify

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

TRANSPORT = okin_5a.TRANSPORTS["nus"]
RECEIVER_PREFIXES = ("STAR25", "SMARTBED", "ELEVATE")
PRODUCTS = {"s5000": "S5000", "s9000": "S9000", "s9000ai": "S9000AI"}
HISTORICAL_PREFIXES = ("STAR254255", "STAR254256", "STAR254257")
HISTORICAL_VARIANT = "sleep_spa_f23"
CURRENT_LABEL = "Sleep Spa Technology (S5000 / S9000)"
HISTORICAL_LABEL = "Sleep Spa Technology (1.3.7)"
VARIANTS = {"auto": "Current receiver controls", HISTORICAL_VARIANT: HISTORICAL_LABEL}
F23_RECEIVERS = frozenset({Receiver.J47, Receiver.F23, Receiver.KNEADING})


def saved_receiver(
    name: object, manufacturer_data: Mapping[int, bytes] | None = None,
) -> Receiver | None:
    """Resolve the current receiver using the shared bedding selectors."""
    return identify(name.strip(), manufacturer_data or {}) if isinstance(name, str) else None


def scan_identity(info: BluetoothServiceInfoBleak) -> tuple[str | None, dict[int, bytes] | None]:
    """Use the DOT manufacturer selector only from a raw packet with a local name."""
    raw = getattr(info, "raw", None)
    if isinstance(raw, bytes):
        packet = parse_advertisement_data((raw,))
        if packet.local_name:
            return packet.local_name, packet.manufacturer_data
        return info.name, None
    # BlueZ can combine the name and manufacturer data from different updates.
    return advertised_local_name(info) or info.name, None


def motor_count(receiver: Receiver | None, product: str) -> int:
    return 2 if receiver == Receiver.ELEVATE else 3 if product == "s5000" else 4


def rgb_mode_frames(name: str, star: bool, palette: bool) -> tuple[bytes, ...]:
    """Choose the regular RGB correction or the model-specific sender repeat."""
    model = name[4:10] if len(name) > 14 else ""
    if model in {"252201", "254202", "352201"}:
        key = okin_5a.command(0x79 if palette else 0x7A) if star else okin_nframe.frame40(0x20004)
        return (key,) * 35
    return okin_5a.command(0x89 if palette else 0x8A), okin_5a.STOP


def sonic_bucket(level: int) -> int:
    return int(level > 0) + int(level > 2) + int(level > 5)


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
