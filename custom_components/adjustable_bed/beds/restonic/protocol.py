"""Restonic's raw offset fields, without invented units or state semantics."""

from ...codec.box_status import Alarm, Box15Parser, Massage, parse_box24


class Parser:
    """Apply Restonic's assembly bound and diagnostic field names per link."""

    def __init__(self, branch: str) -> None:
        self.branch = branch
        self._box15 = Box15Parser()

    def feed(self, data: bytes) -> dict[str, int]:
        if self.branch == "box15" and len(data) <= 40:
            record = self._box15.feed(data)
        elif self.branch == "box24":
            record = parse_box24(data)
        else:
            return {}
        if isinstance(record, Alarm):
            return {"2b": record.hour, "43": record.marker, "33": record.minute, "3b": record.mode}
        if isinstance(record, Massage):
            return {"b": record.timer & 15, "23": record.wave, "13": record.head, "1b": record.foot}
        return {}
