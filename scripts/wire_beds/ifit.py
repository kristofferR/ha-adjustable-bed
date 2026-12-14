"""iFit 1.1 (3), com.okin.ifit-1.1-2026-11-27-queueA25-inputs01, P1.

ANALYSIS.md, command-traces.json and vectors.json pin the 36_33_03a
writes. Startup models app ordering, without a firmware authentication
claim. Intent bookkeeping, lease deadlines and the link fault are synthetic.
Screen release ends refresh. Voice STOP is a separate command. No position,
accessory status or acknowledgement is available.
"""

from . import Notify, Recipe, Route

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_INIT = bytes.fromhex("5a0b00a5")
_DIRECTIONS = frozenset(range(6))
_SAVES = frozenset({0x23, 0x26, 0x27, 0x28})
_OTHER = frozenset(
    {
        0x10,
        0x13,
        0x14,
        0x16,
        0x17,
        0x18,
        0x19,
        0x52,
        0x53,
        0x54,
        0x60,
        0x61,
        0x62,
        0x63,
        0x6F,
        0x70,
        0x73,
        0x74,
    }
)


class Ifit:
    loss_deadline_ms = 7

    def __init__(self) -> None:
        self.initialized = False
        self.refresh: int | None = None
        self.maximum: int | None = None
        self.saved: set[int] = set()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            # A new independent capture call ends the preceding screen gesture.
            self.refresh = None
        elif action == "disconnect":
            self.initialized = False
            self.refresh = self.maximum = None
        elif action == "write" and uuid == _WRITE:
            self._write(data)
        else:
            raise ValueError("unexpected iFit GATT operation")
        return b""

    def _write(self, frame: bytes) -> None:
        if not self.initialized:
            if frame != _INIT:
                raise ValueError("iFit control before initialization")
            self.initialized = True
            return
        if len(frame) != 7 or frame[:4] != b"\x5a\x01\x03\x10" or frame[-1] != 0xA5:
            raise ValueError(f"unknown iFit control {frame.hex()}")
        group, code = frame[4:6]
        if group == 0x40 and code in _DIRECTIONS:
            self.maximum = code
        elif group == 0x30 and code in _DIRECTIONS:
            self.refresh = code
        elif group == 0x30 and code == 0x0F:
            self.refresh = self.maximum = None
        elif group == 0x30 and code in _SAVES:
            # The combination that triggers a save belongs to the app. Only
            # its literal save command reaches the receiver.
            self.saved.add(code)
        elif group != 0x30 or code not in _OTHER:
            raise ValueError(f"unknown iFit control {frame.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The injected disconnect interrupted the initial hold write before delivery."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ifit" or route.variant is not None:
        return None
    return Recipe(
        Ifit(),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=3,
        extra={
            **{
                f"probe:long_{control}": {
                    "method": "hold_control",
                    "args": [control, duration],
                    "kwargs": {},
                }
                for control, duration in (
                    ("light_massage", 1500),
                    ("light_position", 3500),
                    ("flat", 3500),
                )
            },
            "fault:link_loss": {"method": "hold_control", "args": ["head_up", 1000], "kwargs": {}},
            "after_reconnect:hold": {
                "method": "hold_control",
                "args": ["head_up", 500],
                "kwargs": {},
            },
        },
    )
