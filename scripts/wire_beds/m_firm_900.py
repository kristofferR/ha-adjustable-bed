"""M-Firm 900 (com.customatic.mf900 2.2 / 16), one P1 receiver.

The frozen report pins session and NUS writes (E05–E07, E14), the 200 ms
lift and massage cadence (E08, E10), and the discrete keys (E09–E12).
E13 shows no app-initiated reads or subscriptions. The fixture's GATT
properties, lease timing, link loss and bookkeeping are synthetic. The app
does not establish receiver travel, hold timeouts or accessory state.
"""

from . import Notify, Recipe, Route

_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_OPEN = bytes.fromhex("5a0b00a5")
_CLOSE = bytes.fromhex("5a0d00a5")
_DIRECTIONS = {0x00, 0x01, 0x02, 0x03, 0x06, 0x07}
_PRESETS = {0x10, 0x13, 0x16, 0x17, 0x18}
_SAVES = {0x23, 0x27, 0x28}
_MASSAGE_PROGRAMS = {0x51, 0x52, 0x53, 0x54}


class _Receiver:
    loss_deadline_ms = 7

    def __init__(self) -> None:
        self.session_open = False
        self.refresh: bytes | None = None
        self.lift: bytes | None = None
        self.saved_presets: set[int] = set()
        self.massage_program: int | None = None
        self.massage_adjustment = 0
        self.light_cycles = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            # The scenario boundary ends the gesture without fabricating a release write.
            if self.refresh == self.lift:
                self.lift = None
            self.refresh = None
        elif action == "disconnect":
            self._close()
        elif action == "write" and uuid == _RX:
            self._write(data)
        else:
            raise ValueError("unexpected M-Firm 900 GATT operation")
        return b""

    def _close(self) -> None:
        self.session_open = False
        self.refresh = None
        self.lift = None

    def _write(self, frame: bytes) -> None:
        if not self.session_open:
            if frame != _OPEN:
                raise ValueError("M-Firm 900 session open required")
            self.session_open = True
            return
        if frame == _CLOSE:
            self._close()
            return
        if len(frame) != 7 or frame[:4] != bytes.fromhex("5a010310") or frame[-1] != 0xA5:
            raise ValueError("invalid M-Firm 900 control frame")
        key = frame[4:6]
        selector, code = key
        if (selector == 0x30 and code in _DIRECTIONS) or (
            selector == 0x40 and code in (0x62, 0x63)
        ):
            self.refresh = key
        if selector == 0x40 and code in (0x60, 0x61, 0x62, 0x63):
            self.massage_adjustment += 1 if code in (0x60, 0x62) else -1
        elif selector == 0x40 and code in _DIRECTIONS:
            self.lift = key
        elif selector == 0x30:
            self._write_discrete(key)
        else:
            raise ValueError(f"unknown M-Firm 900 key {key.hex()}")

    def _write_discrete(self, key: bytes) -> None:
        code = key[1]
        if code in _DIRECTIONS or code in _PRESETS:
            self.lift = key
        elif code == 0x0F:
            if self.refresh is not None and self.refresh[0] == 0x30:
                self.refresh = None
            self.lift = None
        elif code in _SAVES:
            self.saved_presets.add(code)
        elif code in _MASSAGE_PROGRAMS:
            self.massage_program = code
        elif code == 0x6F:
            if self.refresh is not None and self.refresh[0] == 0x40:
                self.refresh = None
            self.massage_program = None
        elif code == 0x70:
            self.light_cycles += 1
        elif code == 0x74:
            self.light_cycles = 0
        else:
            raise ValueError(f"unknown M-Firm 900 key {key.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The injected disconnect interrupted the initial hold write before delivery."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "m_firm_900" or route.variant is not None:
        return None
    if _RX not in route.layout.get("services", {}).get(_NUS, ()):
        return None
    # Renew the native named hold before expiry, then sample both ways to end it.
    return Recipe(
        _Receiver(),
        lease_control="head_up",
        renew=(1250, 750),
        loss_after_ms=3,
        extra={
            "fault:link_loss": {"method": "hold_control", "args": ["head_up", 1000], "kwargs": {}},
            "after_reconnect:hold": {
                "method": "hold_control",
                "args": ["head_up", 500],
                "kwargs": {},
            },
        },
    )
