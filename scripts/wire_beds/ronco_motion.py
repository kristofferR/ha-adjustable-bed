"""Ronco Motion 1.2 (com.richmat.ronco_motion, 3), per the reconciled
ECONOMY and PREMIUM report and its app vectors.

Even Nordic carries five-byte packets. KEEP ends with silence. END belongs
only to SHORT. Alarm ACKs and the music parser examples are app literals,
but their delivery, ordering and the interruption of KEEP are synthetic.
There is no measured motion or light state. The original set_alarm probes
use a naive local wall time. Only the local_start companions model a local
countdown across time zones.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_LINKS = (
    ("6e400001" + _UART, "6e400002" + _UART, "6e400003" + _UART),
    (
        "0000fee9" + _SIG,
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    (
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    ("0000ffe0" + _SIG, "0000ffe2" + _SIG, "0000ffe1" + _SIG),
    ("0000fff0" + _SIG, "0000fff2" + _SIG, "0000fff1" + _SIG),
)
_QUERIES = tuple(map(bytes.fromhex, ("6e08010178", "6e0a000179", "6e15010185")))
_MUSIC = tuple(map(bytes.fromhex, ("6e90b1e000", "6e90d18000", "6e90d2ff00")))
_ADDED = bytes.fromhex("6e07010177")
_DELETED = bytes.fromhex("6e07010278")
_END = bytes.fromhex("6e01006edd")


class RoncoMotion:
    def __init__(self, tx: str, rx: str, *, premium: bool, parser_examples: bool) -> None:
        self.tx, self.rx = tx, rx
        self.keep = bytes.fromhex("24 25 26 27") + (b"\x3f\x40" if premium else b"")
        self.short = bytes.fromhex("31 45 66 46 69 2e 2b") + (b"\x3c" if premium else b"")
        self.parser_examples = parser_examples
        self.step = -1
        self.pending_end = False
        self.low: int | None = None
        self.refresh: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.step = -1
            self.low = self.refresh = None
            self.pending_end = False
        elif action == "subscribe" and uuid == self.rx and self.step == -1:
            self.step = 0
        elif action == "before":
            if self.step != len(_QUERIES) or self.pending_end or self.low is not None:
                raise ValueError("incomplete Ronco Motion transaction")
            self.refresh = None
        elif action == "write" and uuid == self.tx and self.step >= 0:
            if self.step == len(_QUERIES):
                self._control(data, notify)
            else:
                if data != _QUERIES[self.step]:
                    raise ValueError("unexpected Ronco Motion query")
                self.step += 1
                if self.step == len(_QUERIES) and self.parser_examples:
                    for packet in _MUSIC:
                        notify(self.rx, packet)
        else:
            raise ValueError("unexpected Ronco Motion GATT operation")
        return b""

    def _control(self, data: bytes, notify: Notify) -> None:
        if len(data) != 5 or data[0] != 0x6E or sum(data[:4]) & 0xFF != data[4]:
            raise ValueError("invalid Ronco Motion frame")
        kind, value, key = data[1:4]
        if self.pending_end:
            if data != _END:
                raise ValueError("missing Ronco Motion SHORT trailer")
            self.pending_end = False
        elif self.low is not None:
            minutes = self.low + (value << 8)
            delete = minutes == key == 0
            if kind != 6 or not (delete or (1 <= minutes <= 1440 and key in (0x45, 0x46, 0x2E))):
                raise ValueError("invalid Ronco Motion alarm pair")
            self.low = None
            if delete and self.parser_examples:
                # The parser must ignore coalesced and partial ACK callbacks.
                notify(self.rx, _ADDED + _DELETED)
                notify(self.rx, _ADDED[:3])
            notify(self.rx, _DELETED if delete else _ADDED)
        elif self.refresh is not None and (kind, value, key) != (1, 0, self.refresh):
            raise ValueError("unexpected Ronco Motion KEEP continuation")
        elif kind == 5 and key == 0:
            self.low = value
        elif kind == 1 and value == 0 and key in self.keep:
            self.refresh = key
        elif kind == 1 and value == 0 and key in self.short:
            self.pending_end = True
        else:
            raise ValueError("unknown Ronco Motion control")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def _alarm(wake: str, hour: int = 7, minute: int = 15) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": wake != "none",
                "hour": hour,
                "minute": minute,
                "wake_action": wake,
                "reference_time": "local_start",
                "weekdays": [],
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ronco_motion" or route.variant not in ("economy", "premium"):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "notify"))
    for service, tx, rx in _LINKS:
        chars = services.get(service, ())
        if (
            chars.count(tx) == chars.count(rx) == 1
            and {"write", "write-without-response"}.intersection(props.get(tx, default))
            and {"notify", "indicate"}.intersection(props.get(rx, default))
        ):
            break
    else:
        return None

    examples = route.receiver_options.get("parser_examples", False)
    drop = route.receiver_options.get("drop_motion", False)
    extra = {
        f"local_alarm:{wake}": _alarm(wake) for wake in ("zero_g", "anti_snore", "memory_1", "none")
    }
    if examples:
        # At the first instant these reproduce the report's 525, 1440 and 1 minute pairs.
        extra.update(
            {
                "alarm:525": _alarm("zero_g", 11, 49),
                "alarm:tomorrow": _alarm("memory_1", 3, 4),
                "alarm:one_minute": _alarm("anti_snore", 3, 5),
            }
        )
    if drop:
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:flat"] = method("preset_flat")
    return Recipe(
        RoncoMotion(tx, rx, premium=route.variant == "premium", parser_examples=examples),
        observe_after_notify=("received",) if examples else (),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=155 if drop else None,
    )
