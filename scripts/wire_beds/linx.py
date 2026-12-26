"""Linx 1.0.7 (27), com.keeson.connectedbed, P1–P4 and repair audit001.

A01 keeps ordinary events on the running transport, even JSON over UART.
Only stored recalls and interventions select a separate carrier. The name,
properties, loss, changed mode on reconnect and parser samples are synthetic.
No acceptance ACK, measured position or populated alarm catalog is assumed.
"""

from __future__ import annotations

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_B002, _B004 = "0000b002" + _BT, "0000b004" + _BT
_TX, _RX = "6e400002" + _NUS, "6e400003" + _NUS
_NAME = "KSWF07D00000000"
_QUERY = b"7D0E0000000000AB5475"
_STATUS = b'{"dvid":"KSWF07D00000000","code":4,"cmd":{"sw":1}}'
_MODE = b'{"dvid":"KSWF07D00000000","code":7,"cmd":{"bedmd":100}}'
_CHECK = b'{"dvid":"KSWF07D00000000","code":6,"cmd":{"key":"80000000","km":2}}'
_CLEARS = {
    b'{"dvid":"KSWF07D00000000","code":15,"cmd":{"nm":%d,"blmd":0,"blpt":0,"blat":0,"blsw":0}}'
    % slot
    for slot in range(1, 7)
}
_SETUP = {
    "version": bytes.fromhex("8e00000002123400"),
    "invalid_version": bytes.fromhex("8e000000020a3400"),
    "failure": bytes.fromhex("8e00000001000000"),
}
_AA_ZERO = bytes.fromhex("aa03000a0004010000000000faf355")
_RECALLS = {
    0x1000: bytes.fromhex("aa03000a0004010010000000eaf355"),
    0x8000: bytes.fromhex("aa03000a00040100800000007af355"),
    0x10000: bytes.fromhex("aa03000a0004010000010000f9f355"),
    0x2000: bytes.fromhex("aa03000a0004010020000800d2f355"),
    0x4000: bytes.fromhex("aa03000a0004010040000800b2f355"),
}
_SNORE = b'{"dvid":"KSWF07D00000000","code":3,"cmd":{"key":"00008000","pwm":10,"pwmt":10,"pwkt":%d,"ctrm":0,"pwsw":1}}'
_BINARY = (
    bytes.fromhex("ab03000b0a070100008000000a0a7af355"),
    bytes.fromhex("ab03000b000701000080000080ff7af355"),
)
_FOLLOW_UP = bytes.fromhex("ab03020b1d0701000080000080ca55")


def _key(word: int, *, km: int = 1, alarm: bool = False) -> bytes:
    return (
        b'{"cmd":{"ctrm":%d,"key":"%08x","keykt":%d,"km":%d},"code":2,"dvid":"KSWF07D00000000"}'
        % (alarm, word, km != 1, km)
    )


_ZERO = _key(0)
_HELD = {km: {_key(word, km=km): word for word in (1, 2, 4, 8, 5, 10)} for km in (6, 10)}


class Linx:
    loss_deadline_ms = 160

    def __init__(self, *, quest: bool, uart: bool, binary: bool, silent: bool, setup: str) -> None:
        self.quest = quest
        self.writer, self.reader = (_TX, _RX) if uart else (_B002, _B004)
        self.stored = _TX if binary else self.writer
        self.snore = _BINARY if binary else (_SNORE % 600, _SNORE % 0)
        self.silent = silent
        self.setup = _SETUP[setup]
        positions = set(_RECALLS) if quest else {0x1000, 0x8000}
        self.recalls = {_RECALLS[key] if binary else _key(key, alarm=True) for key in positions}
        self.taps = {_key(key) for key in positions | {0x8000000, 0x20000}}
        if quest:
            self.taps.update(_key(key) for key in (0x800, 0x400, 0x200, 0x4000000))
        self.km = 6 if quest else 10
        self.held: bytes | None = None
        self.release = _ZERO
        self.interrupted = False
        self.follow_up = False
        self.startup: tuple[bytes, ...] = ()
        self.subscribed = False

    def _query(self, data: bytes, notify: Notify) -> None:
        if data != self.startup[0]:
            raise ValueError("wrong Linx query order")
        self.startup = self.startup[1:]
        if self.silent:
            return
        if data == _QUERY:
            notify(_RX, self.setup)
        elif data == _STATUS:
            notify(_B004, b'{"data":{"apld":2,"mgmd":3,"blsw":1}}')
        elif self.reader == _B004:
            self.km = 6 if self.quest != self.interrupted else 10
            notify(_B004, b'{"bedmd":2}' if self.km == 6 else b'{"bedmd":0}')

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held == _key(1, km=self.km)
            self.held = None
            self.subscribed = self.follow_up = False
        elif action == "before":
            if self.held or self.startup:
                raise ValueError("unfinished Linx gesture or startup")
        elif action == "subscribe" and uuid == self.reader and not self.subscribed:
            self.subscribed = True
            self.startup = (_QUERY if uuid == _RX else _STATUS, _MODE)
        elif action != "write" or not self.subscribed:
            raise ValueError("missing Linx subscription")
        elif self.held:
            if uuid != self.writer or data not in (self.held, self.release):
                raise ValueError("wrong Linx refresh or release")
            if data == self.release:
                self.held = None
                if self.quest:
                    self.km = 6  # Quest consumes the cached bedmd on touch.
        elif self.startup and uuid == self.writer:
            self._query(data, notify)
        elif self.startup:
            raise ValueError("wrong Linx query endpoint")
        elif self.follow_up and uuid == _B002 and data == _FOLLOW_UP:
            self.follow_up = False
        elif uuid == self.stored and data in self.snore:
            self.follow_up = data == self.snore[1]
        elif uuid == self.stored and data in self.recalls:
            pass
        elif uuid != self.writer:
            raise ValueError("wrong Linx event endpoint")
        elif data == _CHECK:
            if self.reader == _B004 and not self.silent:
                notify(_B004, b'{"chkStatu":230,"headPlus":17,"footPlus":9}')
        elif word := _HELD[self.km].get(data):
            self.held = data
            self.release = _AA_ZERO if not self.quest and word in {1, 2, 4, 8} else _ZERO
        elif data in self.taps:
            if self.quest:
                self.km = 6
        elif data != _ZERO and data not in _CLEARS:
            raise ValueError("unknown Linx key or request")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and self.interrupted
            and declared
            and error == "ConnectionError"
            and detail == "Linx operation belongs to an ended BLE session"
        ):
            return "The link ended while holding head up, before its release."
        if (
            name == "alarm:reject_enable"
            and declared
            and error == "AlarmError"
            and detail == "This bed's alarms can only be turned off from Home Assistant"
        ):
            return "Only the six resident slot clears are available."
        if not self.quest and not declared and error == "ValueError":
            if name == "memory_recall_1" and detail == "This memory slot is unavailable":
                return "Orbes uses the sleep key instead of a memory slot."
            if (
                name == "massage_mode_step"
                and detail == "This Linx model has no such massage control"
            ):
                return "Only Quest has the massage keys."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    services = route.layout.get("services", {})
    a00a = services.get("0000a00a" + _BT, ())
    nus = services.get("6e400001" + _NUS, ())
    model = route.entry_data.get("product_type")
    uart = route.variant in {"uart", "uart_json"}
    binary = route.variant in {"uart", "a00a_uart"}
    if (
        route.bed_type != "linx"
        or route.variant not in {"a00a", "a00a_uart", "uart", "uart_json"}
        or model not in {"quest", "orbes"}
        or route.entry_data.get("ble_device_name") != _NAME
        or _B002 not in a00a  # P4 status always returns here, including on UART.
        or "write" not in props.get(_B002, ())
        or ((uart or binary) and (_TX not in nus or "write" not in props.get(_TX, ())))
        or (uart and (_RX not in nus or "notify" not in props.get(_RX, ())))
        or (not uart and (_B004 not in a00a or "indicate" not in props.get(_B004, ())))
    ):
        return None
    options = route.receiver_options
    loss = options.get("link_loss", False)
    alarm = {"weekdays": [], "record_identity": None, "reference_time": "local_start"}
    extra = {
        "alarm:reject_enable": method(
            "validate_alarm",
            {"alarm": {**alarm, "slot": 1, "enabled": True, "hour": 7, "minute": 30}},
        )
    }
    for slot in range(1, 7):
        extra[f"alarm:clear_{slot}"] = method(
            "configure_alarm",
            {"alarm": {**alarm, "slot": slot, "enabled": False, "time_provided": False}},
        )
    if loss:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:head"] = method("hold_control", "head_down", 100)
        extra["after_reconnect:feet"] = method("hold_control", "feet_up", 100)
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    extra["snore:default"] = method("snore_intervention")
    # Zero minutes makes the P4 follow-up due immediately. The two positive
    # parameters narrow to the report's 80 ff without a negative service input.
    extra["snore:immediate"] = method(
        "snore_intervention", keep=0, speed=384 if binary else 10, lift=511 if binary else 10
    )
    return Recipe(
        Linx(
            quest=model == "quest",
            uart=uart,
            binary=binary,
            silent=options.get("silent", False),
            setup=options.get("setup", "version"),
        ),
        lease_control="head_up",
        renew=(1200, 800),
        stop_ms=1378,
        extra=extra,
        loss_after_ms=Linx.loss_deadline_ms if loss else None,
    )
