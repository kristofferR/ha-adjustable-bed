"""Bounded current-product replies. Unclosed other-flavor parsers stay unsupported."""

from __future__ import annotations

import asyncio

from ...codec import richmat as codec
from ...profiles.thrivesleep import RESIDUAL_EXPIRY_S


def decode(b: bytes) -> dict[str, object]:
    if not codec.is_valid(b):
        return {}
    if b == bytes.fromhex("6e09010078"):
        return {"clock": True}
    if b == bytes.fromhex("6e0e00037f"):
        return {"light": True}
    if len(b) == 5 and b[:2] == b"\x6e\x90":
        high, low, value = b[2] >> 4, b[2] & 15, b[3]
        if high == 0:
            return {"protocolVersion": value, **({"bedMode": 1} if low == 1 else {})}
        if high == 3:
            return {"no": b[2] >> 2 & 3, "status": b[2] & 3, "angle": value}
        if high == 11:
            # The music status bits; the music page shows only Bluetooth.
            return {"musicBluetooth": bool(value & 0x20)}
        if high == 10:
            bits = low << 8 | value
            return dict(
                zip(
                    ("mode", "massage1", "massage2", "massage3"),
                    (bits >> shift & 7 for shift in (9, 6, 3, 0)),
                    strict=True,
                )
            )
    if len(b) < 8 or b[:2] != b"\x6e\x20" or b[2] != len(b) or b[5] not in (2, 3):
        return {}
    if b[3:5] == b"\x01\x02" and len(b) > 9:
        return {"firstTravel": int.from_bytes(b[7:9], "big") / 10}
    if b[3:5] == b"\x05\x01" and len(b) == 13:
        return dict(
            zip(("id", "reserved", "hour", "minute", "mode", "repeatCode"), b[6:12], strict=True)
        )
    if b[3:5] == b"\x06\x01" and len(b) > 8:
        return {"antiSnore": b[7] == 1}
    if b[3:5] == b"\x06\x03":
        # The app uses each byte as a character code point.
        return {"sleepAdvName": b[7:-1].decode("latin-1")}
    if b[3:5] == b"\x0e\x01" and len(b) > 8:
        return {"fanGear": b[7]}
    if b[3:5] in (b"\x09\x03", b"\x09\x04") and len(b) > 8:
        # Level 5's music page shows Bluetooth; its USB widget is hidden there.
        return {"musicBluetooth" if b[4] == 3 else "musicUsb": b[7] == 1}
    return {}


class Receiver(codec.NextHeaderBuffer):
    """Assemble bed records from the current physical subscription."""

    def __init__(self) -> None:
        super().__init__(resync_short_bed_records=True)
        self.expiry: asyncio.TimerHandle | None = None

    def close(self) -> None:
        if self.expiry is not None:
            self.expiry.cancel()
            self.expiry = None
        self.expire()

    def feed(self, data: bytes) -> list[bytes]:
        loop = asyncio.get_running_loop()
        if self.expiry is not None:
            if self.expiry.when() <= loop.time():
                self.expire()
            self.expiry.cancel()
            self.expiry = None
        if len(self.pending) + len(data) > 4096:
            self.close()
            return []
        records = super().feed(data)
        if self.pending:
            self.expiry = loop.call_later(RESIDUAL_EXPIRY_S, self.close)
        return records
