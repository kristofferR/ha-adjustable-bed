"""Independent receiver for OKIN motion Bed 1.1 (Coway)."""

from datetime import datetime

from . import Notify
from ._keeson_frames import FFE_STATUS, FFE_WRITE


class CowayBed:
    """No position reports. Alarm feedback is a direct, unverified 16-byte record."""

    subscribed = False
    reporting = False
    alarm = bytes.fromhex("ed8003061eaa0f000000000000000000")
    synced_at: int | None = None
    first: bytes | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if (service, uuid) not in {
            (FFE_WRITE.replace("ffe9", "ffe5"), FFE_WRITE),
            (FFE_STATUS.replace("ffe4", "ffe0"), FFE_STATUS),
        }:
            raise ValueError("Coway service mismatch")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.first:
                raise ValueError("Incomplete Coway alarm exchange")
        elif action == "disconnect":
            self.subscribed = self.reporting = False
            self.first = self.synced_at = None
        elif action == "subscribe" and uuid == FFE_STATUS:
            self.subscribed = True
        elif action != "write" or uuid != FFE_WRITE or sum(data) & 255 != 255:
            raise ValueError("Expected Coway FFE9 write with complement checksum")
        elif len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and data[7] == 0:
            if int.from_bytes(data[3:7], "little") not in {
                0, 1, 2, 4, 8, 16, 32, 0x1000, 0x4000, 0x10000, 0x40000, 0x8000000,
            }:
                raise ValueError("Unknown Coway remote key")
        elif data == bytes.fromhex("e180039b"):
            if self.subscribed:
                self.reporting = True
                notify(FFE_STATUS, self.alarm)
        elif data == bytes.fromhex("e180009e") and self.reporting:
            self.reporting = False
        elif len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, month + 1, day, hour, minute, second)
            self.synced_at = now_ms
        elif len(data) == 16 and data[:3] == b"\xed\x80\x03" and not any(data[7:15]):
            hour, minute, week, wake = data[3:7]
            if hour >= 24 or minute >= 60 or wake not in {0, 13, 15, 16, 17, 19, 27}:
                raise ValueError("Invalid Coway alarm")
            if self.first is None:
                if week and (self.synced_at is None or now_ms - self.synced_at < 120):
                    raise ValueError("Expected Coway clock 120 ms before alarm")
                if not week and any(data[3:7]):
                    raise ValueError("Coway disabled alarm must be empty")
                self.first = data
            elif self.first == data:
                self.alarm = data
                self.first = self.synced_at = None
            else:
                raise ValueError("Expected two consecutive identical Coway settings")
        else:
            raise ValueError("Unexpected Coway frame")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None
