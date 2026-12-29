"""SUTA P1 text and P2 additive-sum frames."""

from __future__ import annotations


def text(command: str) -> bytes:
    """Encode a complete application command, without escaping or segmentation."""
    return (command + "\r\n").encode("utf-8")


def alarm_command(operation: str, weekday: int, hhmm: str, loop: str) -> str:
    """Format the weekday and time fields. Delete always sends loop 01."""
    return f"AT+{operation}=0{weekday}{hhmm}{'01' if operation == 'DA' else loop}"


def fan_timer(minutes: int) -> str:
    """A fan timer is entered in minutes and sent as three ASCII digits."""
    if not 1 <= minutes <= 120:
        raise ValueError("Choose a fan timer from 1 to 120 minutes")
    return f"{minutes:03d}"


def binary(group: int, operation: int, payload: bytes) -> bytes:
    """Build the proven 53 59 / length / payload / sum8 / 54 43 format."""
    if len(payload) > 255:
        raise ValueError("SUTA's accepted payload length is one byte")
    prefix = bytes((0x53, 0x59, group, operation, 0, len(payload))) + payload
    return prefix + bytes((sum(prefix) & 255, 0x54, 0x43))


def from_prefix(prefix: bytes) -> bytes:
    """Encode a frozen constructor prefix through the common builder."""
    if len(prefix) < 6 or prefix[:2] != b"\x53\x59" or prefix[4:6] != bytes((0, len(prefix) - 6)):
        raise ValueError("Invalid SUTA constructor prefix")
    return binary(prefix[2], prefix[3], prefix[6:])


def private_notification(packet: bytes) -> bool:
    """MOON pressure charts describe a user's distribution on the mattress."""
    return len(packet) >= 7 and packet.startswith(b"SY") and packet[3] in (0x08, 0x88)
