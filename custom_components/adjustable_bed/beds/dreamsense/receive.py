"""The app's receive framing and bed-consumed events, with bounded malformed input."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Final

from ...codec import richmat as codec

SIGNALS: Final = {
    bytes.fromhex("6e09010078"): "clock",
    bytes.fromhex("6e0e00037f"): "light",
    bytes.fromhex("6e16010186"): "music",
    bytes.fromhex("6e07010177"): "alarm_added",
    bytes.fromhex("6e07010278"): "alarm_cancelled",
}


def music_bluetooth(frame: bytes) -> bool | None:
    """The bed speaker's Bluetooth audio, from either report the music page reads."""
    # The library reads byte 3 as an 8-character binary string, Bluetooth audio at
    # character 2: bit 5. Characters 0 and 1 are play and music follow.
    if len(frame) == 5 and frame[:2] == b"\x6e\x90" and frame[2] >> 4 == 0x0B:
        return bool(frame[3] & 0x20)
    # The music handler reads its subtype from byte 4 and the operation from byte 5.
    if len(frame) > 8 and frame[1] == 0x20 and frame[3] == 9 and frame[4] == 3 and frame[5] in (2, 3):
        return frame[7] == 1
    return None


@dataclass(frozen=True, slots=True)
class Alarm:
    """The app's alarm bean, in wire order."""

    number: int
    reserved: int
    hour: int
    minute: int
    mode: int
    repeat: int


@dataclass(slots=True)
class Receive:
    _extended_types: ClassVar[tuple[int, ...]] = (0x20, 0x21, 0x40)
    pending: bytearray = field(default_factory=bytearray)
    capabilities: set[str] = field(default_factory=set)
    alarms: dict[int, Alarm] = field(default_factory=dict)
    alarm_revision: int = 0
    occupied_alarm_slots: dict[int, int] = field(default_factory=dict)
    alarm_list_read: bool = False
    alarm_record_revisions: dict[int, int] = field(default_factory=dict)
    split: bool | None = None
    # The bed speaker's Bluetooth audio, from its music record.
    music_bluetooth: bool | None = None
    music_bluetooth_reports: int = 0
    last_ack: str | None = None

    def expire(self) -> None:
        self.pending.clear()

    def feed(self, data: bytes) -> None:
        self.pending.extend(data)
        while self.pending:
            try:
                start = self.pending.index(0x6E)
            except ValueError:
                self.pending.clear()
                return
            del self.pending[:start]
            if len(self.pending) < 3:
                return
            kind = self.pending[1]
            if kind in self._extended_types:
                if kind == 0x40 and len(self.pending) < 4:
                    return
                size = int.from_bytes(self.pending[2:4], "big") if kind == 0x40 else self.pending[2]
                if size < (6 if kind == 0x40 else 7):
                    # Reject the source's non-advancing zero-length loop.
                    self.pending.clear()
                    return
                if len(self.pending) < size:
                    return
                frame = bytes(self.pending[:size])
                del self.pending[:size]
                if kind == 0x20 and codec.is_valid(frame):
                    self._record(frame)
            else:
                end = self.pending.find(0x6E, 1)
                end = len(self.pending) if end < 0 else end
                frame = bytes(self.pending[:end])
                del self.pending[:end]
                self._common(frame)

    def _music_bluetooth(self, frame: bytes) -> None:
        if (value := music_bluetooth(frame)) is not None:
            self.music_bluetooth = value
            self.music_bluetooth_reports += 1

    def _common(self, frame: bytes) -> None:
        self._music_bluetooth(frame)
        if signal := SIGNALS.get(frame):
            if signal in ("clock", "light", "music"):
                self.capabilities.add(signal)
            else:
                self.last_ack = signal

    def _record(self, frame: bytes) -> None:
        # Operation 2 answers a query, 3 is sent unasked.
        domain, sub, operation = frame[3:6]
        if domain == 5 and sub == 1 and operation in (2, 3):
            # Each source event reads one record at bytes 6..11. A list may
            # arrive as several notifications; it is not a packed record array.
            if len(frame) < 13:
                return
            self._remember_alarm(Alarm(*frame[6:12]))
        elif domain == 0x0B and operation in (2, 3) and sub == 2 and len(frame) > 8:
            self.split = frame[7] != 2
        else:
            self._music_bluetooth(frame)

    def clear_alarms(self) -> None:
        """Drop the read records; their slots stay taken."""
        self.alarms.clear()
        self.alarm_record_revisions.clear()
        self.alarm_revision += 1

    def _remember_alarm(self, record: Alarm) -> bool:
        self.alarm_revision += 1
        self.occupied_alarm_slots[record.number] = self.alarm_revision
        if self.alarms.get(record.number) == record:
            return False
        self.alarms[record.number] = record
        self.alarm_record_revisions[record.number] = self.alarm_revision
        return True
