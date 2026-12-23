"""ZXA sequence-numbered air, dual mattress and frame messages."""

from __future__ import annotations

import struct
from datetime import date
from enum import IntEnum, StrEnum
from typing import Final

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"


class Path(StrEnum):
    AIR = "P1"
    HEATED = "P2"
    MONITOR = "P3"
    DUAL = "P4"
    FRAME = "P5"


class Command(IntEnum):
    MANUAL = 0x02A1
    MANUAL_SIDE = 0x01A1
    STOP = 0x03A1
    FLAT = 0x01A2
    FIT = 0x02A2
    TRACTION = 0x03A2
    ACTIVITY = 0x05A2
    MASSAGE = 0x06A2
    SORE = 0x07A2
    QUICK = 0x09A2
    CLOCK = 0x01A3
    CALIBRATE = 0x02A3
    AUTO = 0x04A3
    AUTO_FLAT = 0x05A3
    FLAT_TIME = 0x06A3
    WAIST = 0x0BA3
    BODY = 0x0CA3
    GET_UP = 0x0DA3
    BEFORE_SLEEP = 0x0EA3
    BODY_TIME = 0x0FA3
    KEEP = 0x16A3
    SORE_INTERVAL = 0x14A3
    HEAT = 0x19A3
    RESET = 0x05A4
    HISTORY = 0x01A5
    ARCHIVE = 0x03A5
    REALTIME = 0x0BA5
    ZONE = 0x0183
    PARTITION = 0x0283
    REPORT = 0x0383
    PACKAGE = 0x0483
    READ_CLOCK = 0x0683
    READ_PARTITION = 0x0783
    SUMMARY = 0x0983
    FRAME_RESET = 0x0980
    WAKE = 0x0C80
    READ_WAKE = 0x0D80
    CANCEL_WAKE = 0x0E80
    ANGLES = 0x0181
    SCENE = 0x0281
    FRAME_MASSAGE = 0x0581
    LIGHT = 0x0681
    MOTOR_STOP = 0x0781
    ANTI_SNORE = 0x0881
    MATTRESS_FLAT = 0x0182
    MATTRESS_FIT = 0x0282
    MATTRESS_TIMER = 0x0682
    DEEP = 0x0782
    MATTRESS_KEEP = 0x0B82
    MATTRESS_STOP = 0x0C82
    MATTRESS_TRACTION = 0x0E82


PREFIX: Final = {Path.DUAL: 0xA521, Path.FRAME: 0xA601}
_SIZED = frozenset(
    {Command.READ_PARTITION, Command.READ_CLOCK, Command.REPORT, Command.PACKAGE, Command.SUMMARY}
)


def crc(data: bytes | bytearray) -> int:
    value = 0
    for octet in data:
        value ^= octet
        for _ in range(8):
            value = ((value << 1) ^ (7 if value & 128 else 0)) & 255
    return value ^ 0x55


def frame(path: Path, seq: int, command: Command, payload: bytes = b"") -> bytes:
    if not 1 <= seq <= 100:
        raise ValueError("Invalid sequence")
    size = len(payload) + 4
    if path == Path.DUAL:
        if command == Command.AUTO:
            if len(payload) != 2 or payload[1] not in range(1, 5):
                raise ValueError("Missing strength")
            size = 8
        elif command not in (Command.RESET, Command.CLOCK):
            if not payload or payload[0] not in (1, 2):
                raise ValueError("Missing numeric side")
            args = payload[1:]
            valid = False
            match command:
                case Command.ACTIVITY:
                    valid = args in (
                        b"\x01",
                        bytes((0, 1, 0)),
                        bytes((0, 1, 1)),
                        bytes((0, 2, 1)),
                        bytes((0, 2, 2)),
                    )
                case Command.STOP:
                    valid = args in (b"\0", b"\1")
                case Command.MANUAL_SIDE:
                    valid = (
                        len(args) == 8
                        and args[0] == 2
                        and args[1]
                        and args[1] % 2 == payload[0] % 2
                        and args[2:6] == bytes(4)
                        and args[6:] in (bytes((1, 5)), bytes((2, 5)))
                    )
                case Command.KEEP:
                    valid = args in (b"\1", b"\2")
                case Command.TRACTION:
                    valid = not args
                case Command.FIT | Command.FLAT:
                    valid = args == b"\1" or args in (bytes((0, 1, 0)), bytes((0, 1, 1)))
                    if len(args) == 3 and command == Command.FIT and args[0] == 0:
                        valid |= args[2] in {2: (1, 2, 3, 4), 3: (1, 3), 4: (1, 2)}.get(args[1], ())
                    if len(args) == 4 and command == Command.FLAT:
                        valid = args[:2] == bytes((0, 2)) and int.from_bytes(
                            args[2:], "little"
                        ) in (60, 600, 1800)
            if not valid:
                raise ValueError("Invalid dual mattress command")
    elif path != Path.FRAME and command not in _SIZED:
        if command == Command.MANUAL:
            size = 0x0800
        elif command != Command.ZONE or path != Path.HEATED:
            size = 8
    packet = bytearray(struct.pack(">HB", PREFIX.get(path, 0xA523), seq))
    packet.extend(struct.pack("<HBB", size, 0, 3))
    packet.extend(command.to_bytes(2))
    packet.append(0)
    packet.extend(payload)
    packet[5] = crc(packet) if path in PREFIX else 255 - (sum(packet) & 255)
    return bytes(packet)


def normalize(path: Path, raw: bytes) -> bytes:
    if path == Path.MONITOR:
        text = raw.hex()
        offset = min(
            (i for h in ("a511", "a513", "a521", "a523") if (i := text.find(h)) >= 0), default=-1
        )
        if offset >= 0:
            return b"" if offset % 2 else raw[offset // 2 :]
    if path not in PREFIX and len(raw) >= 11:
        return raw[11:]
    return raw


def manual(up: bool, waist: int, *, held: bool, side: int | None = None) -> bytes:
    if side is not None:
        if side not in (1, 2) or not 1 <= waist <= 127:
            raise ValueError("Invalid bag")
        return bytes((side, 2, waist * 2 - 2 + side, 0, 0, 0, 0, 1 if up else 2, 5))
    return bytes(
        (255 if held else 5, 3, 1 << (waist - 1) if 1 <= waist <= 4 else 0, 177 if up else 178)
    )


def heat(level: int) -> bytes:
    if level == 4:
        return bytes((255, 40, 30, 0, 1, 15))
    return bytes((level, 255 if level else 0, 30 if level else 0, 0, 0, 15))


def massage(duration: int, intensity: int, area: str, frequency: int) -> bytes:
    return bytes((1, duration, intensity * {"back": 1, "legs": 16, "both": 17}[area], frequency))


def wake(enabled: bool, hour: int, minute: int, weekdays: tuple[int, ...], choice: int) -> bytes:
    # HA is already Monday first, the result of the app's Sunday-first rotation.
    mask = sum(1 << day for day in set(weekdays))
    return bytes(
        (0, enabled, hour, minute, mask, bool(mask), *((15, 4), (5, 0), (15, 0))[choice], 30)
    )


def report(position: int, period: int, when: date) -> bytes:
    return bytes((position, period, when.year - 2000, when.month, 1 if period == 2 else when.day))


def clock(path: Path, epoch: int, zone: int | None = None) -> tuple[Command, bytes]:
    if zone is not None:
        return Command.ZONE, struct.pack("<IH", epoch, zone)
    return Command.CLOCK, epoch.to_bytes(4, "little" if path == Path.DUAL else "big")
