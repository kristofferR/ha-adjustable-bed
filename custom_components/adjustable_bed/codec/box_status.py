"""BOX15 and BOX24 notifications shared by Restonic and Sleeptone.

Keep the whole timer byte here. Only Restonic masks it to the low nibble.
The apps also interpret the alarm marker separately.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Alarm:
    hour: int
    minute: int
    marker: int
    mode: int


@dataclass(frozen=True, slots=True)
class Massage:
    timer: int
    wave: int
    head: int
    foot: int


class Box15Parser:
    """Each connection retains one short prefix, even after a continuation."""

    def __init__(self) -> None:
        self.pending = b""

    def feed(self, data: bytes) -> Alarm | Massage | None:
        if not data:
            return None
        if len(data) <= 20:
            if len(data) > 3 and data.startswith(b"\xf4\xfe\x16"):
                self.pending = data
                return None
            if len(data) not in (10, 16):
                data = self.pending + data
        if len(data) > 3 and data.startswith(b"\xed\x80"):
            return Alarm(data[3], data[4], data[5], data[6]) if len(data) >= 7 else None
        if len(data) == 23:
            timer, wave, head, foot = data[19], data[21], data[11] & 7, data[12]
        elif len(data) == 16:
            timer, wave, head, foot = data[14], data[14] >> 4, data[7], data[8]
        elif len(data) == 10:
            return Massage(data[8], 1, 0, 0)
        else:
            return Massage(0, 1, 0, 0)
        level = {3: 2, 6: 3}
        return Massage(timer, wave, level.get(head, head), level.get(foot, foot))


def parse_box24(data: bytes) -> Alarm | Massage | None:
    """Decode the two recognized status prefixes, ignoring truncated records."""
    if data.startswith(b"\xa5\x0c") and len(data) >= 8:
        return Alarm(data[6], data[7], data[4], {5: 17, 6: 19}.get(data[5], 9))
    if data.startswith(b"\xa5\x0b\x0e") and len(data) >= 9:

        def strength(value: int) -> int:
            return value % 3 + value // 3 + int(value > 1)

        return Massage((data[4] & 15) // 2, data[6] - 1, strength(data[7] & 15), strength(data[8]))
    return None
