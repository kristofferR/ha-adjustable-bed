"""Checksum-validated Settings replies on the ordinary MLILY link."""

from ...codec import richmat

# Fixed Settings replies only. Desk and partial accessory records have separate
# layouts in the app and cannot establish bed position or an applied setting.
_REPLIES = {
    bytes.fromhex("6e 09 01 00"): "alarm_capable",
    bytes.fromhex("6e 0e 00 01"): "led_off",
    bytes.fromhex("6e 0e 00 03"): "led_on",
    bytes.fromhex("6e 1a 00 01"): "aroma_capable",
    bytes.fromhex("6e 07 01 01"): "alarm_set_ack",
    bytes.fromhex("6e 07 01 02"): "alarm_cancel_ack",
}


class SettingsReplies:
    """Reassemble selected five-byte replies within one connection."""

    def __init__(self) -> None:
        self._pending = bytearray()

    def feed(self, data: bytes) -> list[str]:
        self._pending.extend(data)
        replies: list[str] = []
        while len(self._pending) >= 5:
            frame = bytes(self._pending[:5])
            reply = _REPLIES.get(frame[:4])
            if reply is not None and richmat.is_valid(frame):
                replies.append(reply)
                del self._pending[:5]
            else:
                del self._pending[0]
        return replies
