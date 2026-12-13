"""iFit 1.1 (3), P1 asset 36_33_03a.

ANALYSIS.md (GATT, programming, timing and no parser), command-traces.json
and vectors.json describe the app's writes. Startup is an ordering check for
this session, with no implied firmware authentication. No feedback or actuator
state is available. The extra hold lengths are synthetic.
"""

from . import Notify, Recipe, Route

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_INIT = bytes.fromhex("5a0b00a5")
_CONTROLS = frozenset((
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x0F, 0x10, 0x13, 0x14, 0x16,
    0x17, 0x18, 0x19, 0x23, 0x26, 0x27, 0x28, 0x52, 0x53, 0x54, 0x60,
    0x61, 0x62, 0x63, 0x6F, 0x70, 0x73, 0x74,
))


class Ifit:
    def __init__(self) -> None:
        self.initialized = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.initialized = False
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError("unexpected iFit GATT operation")
        if not self.initialized:
            if data != _INIT:
                raise ValueError("iFit control before initialization")
            self.initialized = True
        elif not (
            len(data) == 7 and data[:4] == b"\x5a\x01\x03\x10" and data[-1] == 0xA5
            and ((data[4] == 0x30 and data[5] in _CONTROLS)
                 or (data[4] == 0x40 and data[5] < 6))
        ):
            raise ValueError(f"unknown iFit control {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ifit" or route.variant is not None or route.sid != "ifit":
        return None
    return Recipe(Ifit(), extra={
        f"probe:long_{control}": {"method": "hold_control", "args": [control, duration], "kwargs": {}}
        for control, duration in (("light_massage", 1500), ("light_position", 3500), ("flat", 3500))
    })
