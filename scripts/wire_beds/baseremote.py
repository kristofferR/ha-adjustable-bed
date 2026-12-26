"""Base Remote 1.0.1, corrected inputs02 catalog, analysis and parser constants.

6BRM uses the loaded old keys on Nordic. BURM has three numbered modes and
a separate alarm menu. The advertised properties, accessory presence, reply
timing, persistence and link failure are synthetic. No motor telemetry.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF, Link, endpoint

BED_TYPES = ("richmat_classic_apps",)

_INIT = bytes.fromhex("6e02010071")
_ALARM = bytes.fromhex("6e08010178")
_LED = bytes.fromhex("6e0a000179")
_AROMA = bytes.fromhex("6e1a000088")
_MOTORS = bytes.fromhex("24 25 26 27 29 2a")
_OLD = bytes.fromhex("34 37 36 41 38 39")
_BURM_TAPS = bytes.fromhex("58 64 59 65 45 66 2e 2b 2f 2c 31 4c 3c 4e 5f 48 63 61")


def _checked(data: bytes) -> bool:
    return data[0] == 0x6E and sum(data[:-1]) & 255 == data[-1]


class BaseRemote:
    """Require release on the same control mode, unless the link is lost."""

    def __init__(self, link: Link, *, burm: bool, led: bool) -> None:
        self.link = link
        self.burm = burm
        self.led = led
        self.raw = link.name == "n1"
        self.subscribed = False
        self.startup: list[bytes] = []
        self.active: tuple[int, int] | None = None
        self.all_off: set[int] = set()
        self.low: int | None = None
        self.alarm: tuple[int, int] | None = None
        self.lamp_on = False
        self.lamp_word: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.active = self.low = None
            self.all_off.clear()
            self.startup.clear()
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            if not self.raw:
                self.startup.append(_INIT)
            if self.burm:
                self.startup.append(_ALARM)
            self.startup.extend((_LED, _AROMA))
        elif action == "before":
            if self.startup or self.active or self.all_off or self.low is not None:
                raise ValueError("Missing Base Remote query, release or alarm high frame")
        elif action == "write" and uuid == self.link.tx and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Unexpected Base Remote GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.startup:
            if self.startup[0] != data:
                raise ValueError("Unexpected Base Remote startup order")
            self.startup.pop(0)
            if data == _ALARM:
                notify(self.link.rx, bytes.fromhex("6e09"))
                notify(self.link.rx, bytes.fromhex("010078"))
            elif data == _LED and self.led:
                notify(self.link.rx, bytes.fromhex("6e0e00037f" if self.lamp_on else "6e0e00017d"))
            elif data == _AROMA:
                notify(self.link.rx, bytes.fromhex("6e1a000189"))
            return

        if self.low is not None:
            if len(data) != 5 or data[1] != 6 or not _checked(data):
                raise ValueError("Missing Base Remote alarm high frame")
            minutes, code = (data[2] << 8) | self.low, data[3]
            if minutes == code == 0:
                self.alarm = None
            elif 1 <= minutes <= 1440 and code in (0x2E, 0x81):  # M1 alone or with both zones
                self.alarm = minutes, code
            else:
                raise ValueError("Invalid Base Remote alarm")
            self.low = None
            notify(self.link.rx, bytes.fromhex("6e07010177" if self.alarm else "6e07010278"))
        elif self.raw and len(data) == 1:
            self._key(0, data[0])
        elif not self.raw and len(data) == 5 and data[1] == 1 and _checked(data):
            self._key(data[2], data[3])
        elif self.active:
            raise ValueError("Missing Base Remote release before settings")
        elif self.led and len(data) == 10 and data[:3] == b"\x6e\x0c\xff":
            if data[5:7] != b"\x6e\x0d" or not _checked(data[:5]) or not _checked(data[5:]):
                raise ValueError("Invalid Base Remote RGB pair")
        elif len(data) == 5 and _checked(data):
            op, high, low = data[1:4]
            if op == 5 and self.burm and not low:
                self.low = high
            elif op == 11 and self.led:
                word = int.from_bytes(data[2:4])
                if word > 300:
                    raise ValueError("Invalid Base Remote lamp duration")
                self.lamp_word = word
            elif op not in (27, 28, 29) or high or not 1 <= low <= (12 if op == 29 else 60):
                raise ValueError("Invalid Base Remote setting")
        else:
            raise ValueError("Unexpected Base Remote frame or checksum")

    def _key(self, mode: int, key: int) -> None:
        if mode > (2 if self.burm else 0):
            raise ValueError("Unknown Base Remote mode")
        if key == ALL_OFF:
            self.all_off.add(mode)  # Stop presses it for every mode, then lets each go.
            return
        if key == 0x6E and mode in self.all_off:
            self.all_off.remove(mode)
            return
        if key == 0x6E:
            if self.active and self.active[0] != mode:
                raise ValueError("Base Remote release on another mode")
            self.active = None
            return
        motor = key in (_OLD if self.raw else _MOTORS)
        if not motor and not (self.burm and key in _BURM_TAPS):
            raise ValueError("Key absent from Base Remote menu")
        if self.active and (not motor or self.active != (mode, key)):
            raise ValueError("Missing Base Remote release between keys")
        self.active = mode, key
        if key == 0x3C:
            self.lamp_on = not self.lamp_on

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if (
            declared
            and not self.burm
            and name == "alarm:memory"
            and detail
            == "Choose an alarm action and massage combination offered by this bed layout."
        ):
            return "6BRM has no alarm resources"
        if (
            not declared
            and detail == "Choose a control available on this bed layout and Bluetooth connection."
        ):
            if name == "lights_toggle":
                return "BURM requires a numbered light mode" if self.burm else "No 6BRM toggle key"
            if name == "light_color" and not self.led:
                return "The receiver did not announce LED support"
        return None


def _alarm(enabled: bool, **fields: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **fields,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant != "baseremote":
        return None
    link = endpoint(route)
    product = route.entry_data.get("product_type")
    if not link or (product, link.name) not in {("6BRM", "w4"), ("6BRM", "n1"), ("BURM", "w1")}:
        return None
    burm = product == "BURM"
    control = "baseremote_m2_n9_53" if burm else "baseremote_m0_n1_53"
    extra = {"alarm:memory": _alarm(True, hour=3, minute=4, wake_action="memory_1")}
    if burm:
        extra.update(
            {
                "alarm:massage": _alarm(
                    True,
                    hour=8,
                    minute=4,
                    wake_action="memory_1",
                    massage=True,
                    massage_zone="both",
                ),
                "alarm:cancel": _alarm(False),
                "fault:link_loss": method("hold_control", control, 1000),
                "light:green": method("set_light_color", (0x98, 0xCB, 0)),
            }
        )
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        BaseRemote(link, burm=burm, led=route.receiver_options.get("led") is True),
        observe_after_notify=("state",),
        lease_control=control,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=60 if burm else None,
    )
