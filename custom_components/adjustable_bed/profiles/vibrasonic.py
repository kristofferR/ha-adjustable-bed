"""vibrasonic 1.0.7. One audio controller, independent of the optional base."""

from dataclasses import dataclass
from typing import Final

from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from ..bluetooth_transport import advertised_local_name
from ..codec.vibra_sonic import SERVICE
from ..execution import ExecutionCapabilities

NAME_PREFIX: Final = "VibraSonic"
OPERATION_TIMEOUT_S: Final = 30
LONG_MS: Final = 2000
POWER_MS: Final = 1500


def matches(info: BluetoothServiceInfoBleak) -> bool:
    """Use the scan record before the device name, never the entry title."""
    if isinstance(raw := getattr(info, "raw", None), bytes):
        packet = parse_advertisement_data((raw,))
        services, name = packet.service_uuids, packet.local_name
    else:
        services, name = info.service_uuids, advertised_local_name(info)
    if not isinstance(name, str):
        name = info.device.name
    return (
        isinstance(name, str) and name.startswith(NAME_PREFIX)
        and any(uuid.lower() == SERVICE for uuid in services)
    )


@dataclass(frozen=True, slots=True)
class Key:
    word: int
    label: str
    massage: bool = False


KEYS: Final = {
    "power_off": Key(0x0001, "Power off"),
    "input": Key(0x0002, "Audio input"),
    "previous": Key(0x0004, "Reverse / previous"),
    "next": Key(0x0008, "Forward / next"),
    "volume_up": Key(0x0010, "Music volume up"),
    "volume_down": Key(0x0020, "Music volume down"),
    "play_pause": Key(0x0040, "Play or pause music"),
    "disconnect_audio": Key(0x0080, "Disconnect Bluetooth audio"),
    "vibration_down": Key(0x0100, "Decrease vibration", massage=True),
    "vibration_up": Key(0x0200, "Increase vibration", massage=True),
    "massage": Key(0x0400, "Massage mode", massage=True),
    "massage_long": Key(0x0800, "Massage mode (long press)", massage=True),
    "vibration_power": Key(0x1000, "Vibration power", massage=True),
    "sound_power": Key(0x2000, "Sound power"),
}
# A timer replaces the pending short key once. The Power timer only logs.
LONG_ACTIONS: Final[dict[str, str | None]] = {
    "power_off": None,
    "play_pause": "disconnect_audio",
    "massage": "massage_long",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
    "vibration_up": "vibration_up",
    "vibration_down": "vibration_down",
}
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(LONG_ACTIONS))
