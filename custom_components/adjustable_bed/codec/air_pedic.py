"""ANM and RAS air chamber requests, stream framing and pressure replies."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from .myisense import PUMP_STATUS, PUMP_STOP, READ, WRITE, stop
from .personal_comfort import Side, anm_frame, bluetooth_uuid

ANM_WRITE: Final = bluetooth_uuid("ffe9")
ANM_NOTIFY: Final = bluetooth_uuid("ffe4")
PORTS: Final = 0x92
PRESSURE: Final = 0x83
RESERVE: Final = 0x69
TARGET: Final = 0x03
STOP: Final = 0x04
COMPLETE: Final = 0x85
BUSY: Final = 0x88
RUNNING: Final = 0x99
SIDES: Final[dict[Side, int]] = {"left": 3, "right": 2}


@dataclass(frozen=True, slots=True)
class Pressure:
    middle: int
    ends: int | None


def anm(ports: int, op: int, side: Side = "left", target: Pressure | None = None) -> bytes:
    two = ports == 2
    first = second = 0
    if target is not None:
        if two:
            second = target.middle
        else:
            if target.ends is None:
                raise ValueError("Missing head and foot pressure")
            first, second = target.middle, target.ends
    return anm_frame(2 if two else 4, op, first, second, 1 if op == PORTS else SIDES[side])


def anm_target(ports: int, side: Side, target: Pressure, current: Pressure) -> bytes:
    direction = 1 if target.middle > current.middle else 2
    return anm(ports, direction if ports == 2 else TARGET, side, target)


def packets(buffer: bytearray, chunk: bytes) -> Iterator[bytes]:
    """The stream checks its boundaries but does not check the incoming sum."""
    if not buffer and not chunk.startswith(b"\x55"):
        return
    buffer.extend(chunk)
    while len(buffer) >= 10:
        if buffer[0] != 0x55:
            del buffer[: buffer.index(0x55) if 0x55 in buffer else len(buffer)]
            continue
        packet = bytes(buffer[:10])
        del buffer[:10]
        if packet[-1] == 0xAA:
            yield packet


def pressure(packet: bytes, side: Side, ports: int) -> Pressure:
    if ports == 2:
        return Pressure(packet[4 if side == "right" else 5], None)
    offset = 3 if side == "right" else 5
    return Pressure(packet[offset], packet[offset + 1])


def ras_read(side: Side | None) -> str:
    return READ[side] if side is not None else PUMP_STATUS


def ras_target(side: Side, target: Pressure) -> tuple[str, bytes]:
    if target.ends is None:
        raise ValueError("Missing head and foot pressure")
    return WRITE[side], bytes((target.ends, target.middle, target.ends))


def ras_stop() -> tuple[str, bytes]:
    return PUMP_STOP, stop(disconnect=False)


def ras_pressure(packet: bytes) -> Pressure | None:
    if len(packet) != 3:
        return None
    return Pressure(min(packet[1], 99), min(packet[0], 99))
