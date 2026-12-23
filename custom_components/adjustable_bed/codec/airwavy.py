"""AirWavy: bare ASCII text without a length, terminator, counter or checksum."""

from __future__ import annotations

from typing import Final

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"

HELLO: Final = b"BTCON"
PUMP_ON: Final = b"PON"
PUMP_OFF: Final = b"POFF"
AMPLIFIER_ON: Final = b"AON"
AMPLIFIER_OFF: Final = b"AOFF"
SOURCE_USB: Final = b"USBON"
SOURCE_BLUETOOTH: Final = b"BTON"
PLAY: Final = b"UPLAY"
PAUSE: Final = b"UPAUSE"
NEXT: Final = b"UFOR"
PREVIOUS: Final = b"UBACK"

VOLUME: Final = "VOL"
VIBRATION: Final = "VIB"
PRESSURE: Final = "BAR"
TRACK: Final = "TR"
LIMITS: Final = {VOLUME: 20, VIBRATION: 20, PRESSURE: 10}

# Whole-text reports. The app reads both spellings of an audio source alike.
EVENTS: Final = {
    "AMPON": "amplifier_on",
    "AMPOFF": "amplifier_off",
    "USBACC": "usb_available",
    "AUSBACC": "usb_available",
    "USBUACC": "usb_unavailable",
    "BTACC": "bluetooth_available",
    "ABTACC": "bluetooth_available",
    "ABTUACC": "bluetooth_unavailable",
    "PUMPOK": "pump_running",
    "PUMPEND": "pump_idle",
    "PUMPOFF": "pump_stopped",
}


def level(kind: str, value: int) -> bytes:
    if not 0 <= value <= LIMITS[kind]:
        raise ValueError
    return f"{kind}={value}".encode()


def report(data: bytes) -> tuple[str, int | str | None] | None:
    """One notification as its kind and value, or None when it is not one of the app's."""
    text = data.decode("utf-8", errors="replace")
    if (event := EVENTS.get(text)) is not None:
        return event, None
    if "TR=" in text or "TR:" in text:
        # The app looks anywhere in the text, but always cuts three characters.
        return TRACK, text[3:]
    kind = text[:3]
    if kind in LIMITS and text[3:4] in ("=", ":"):
        try:
            value = int(text[4:])
        except ValueError:
            return None
        return (kind, value) if 0 <= value <= LIMITS[kind] else None
    return None
