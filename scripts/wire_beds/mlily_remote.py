"""MLILY Remote 1.0.1 (com.richmat.mlilyremote, 10103).

GATT_ROUTES, COMMANDS, VARIANT_INVENTORY and the send/receive vectors
describe five product lists on six transports. These examples use one
unambiguous service each. A clock reply alone does not supply alarm modes.

GATT properties, reply timing, link loss, preset positions and samples are synthetic.
A delivered movement tick advances each selected motor by one unit. The
simulation uses raw indices 0/1/2/3 for pillow/head/foot/lumbar and samples
on the first and each fifth tick. A common angle parser establishes neither
this mapping nor hardware calibration, support or independent side feedback.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route
from ._richmat_layouts import Link, endpoint

# MS300-SH's additional phone-triggered bed effect uses ordinary anti-snore.
# PowerCool labels 4c/4e as fans and 5f/63/61 as 2/3/5 hours.
_STANDARD = "24 25 26 27 31 45 66 46 69 2e 2b 2f 2c"
_ZONES = "3c 4c 4e 48 5e 5f 63 61"
_KEYS = {
    "ms200": f"{_STANDARD} 59 65",
    "ms300": f"{_STANDARD} 29 2a {_ZONES}",
    "ms300_sh": f"{_STANDARD} 29 2a {_ZONES}",
    "powercool": f"{_STANDARD} {_ZONES}",
    "ms600": f"{_STANDARD} 3f 40 41 42 58 64 30 2d e0 {_ZONES}",
}
_MOTORS = {
    0x24: ((1,), 1),
    0x25: ((1,), -1),
    0x26: ((2,), 1),
    0x27: ((2,), -1),
    0x29: ((1, 2), 1),
    0x2A: ((1, 2), -1),
    0x3F: ((3,), 1),
    0x40: ((3,), -1),
    0x41: ((0,), 1),
    0x42: ((0,), -1),
}
_SAVE = {0x66: 0x45, 0x69: 0x46, 0x64: 0x58, 0x65: 0x59, 0x2B: 0x2E, 0x2C: 0x2F, 0x2D: 0x30}
_WAKE = bytes.fromhex("45 46 58 2e 2f 30")
_CLOCK = bytes.fromhex("6e200d080301")


class Remote:
    loss_deadline_ms = 200

    def __init__(self, product: str, link: Link, *, double: bool) -> None:
        self.product = product
        self.keys = bytes.fromhex(_KEYS[product])
        self.link = link
        self.raw = link.name == "n1"
        self.sided = double and not self.raw
        self.startup = ("00", "01") if self.raw else ("6e02010071", "6e08010178")
        self.subscribed = False
        self.stage = 0
        self.last_ms = 0
        self.low: int | None = None
        self.active: tuple[int, int] | None = None
        self.ticks = 0
        self.dropped = False
        self.angles = [[9, 37, 20, 15] for _ in range(2 if self.sided else 1)]
        self.presets = {
            (side, code): [8, 27 + 3 * i, 10 + 2 * i, 5]
            for side in range(len(self.angles))
            for i, code in enumerate(_SAVE.values())
            if code in self.keys
        }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active is not None:
                raise ValueError("Missing MLILY STOP before next control")
            if self.stage != 3 or self.low is not None:
                raise ValueError("Incomplete MLILY startup or countdown")
        elif action == "disconnect":
            self.dropped = self.active == (1, 0x24) and self.ticks == 1
            self.active = None
            self.low = None
            self.stage = 0
            self.subscribed = False
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.last_ms = now_ms
        elif action == "write" and self.subscribed and uuid == self.link.tx:
            if now_ms - self.last_ms < 100:
                raise ValueError("Write before the MLILY queue tick")
            self._write(data, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected MLILY Remote GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.stage < 2:
            if data.hex() != self.startup[self.stage]:
                raise ValueError("Wrong MLILY startup order")
            if self.stage == 1:
                notify(self.link.rx, bytes.fromhex("6e09010078"))
            self.stage += 1
            return
        if self.raw and len(data) == 1 and self.stage == 3 and self.low is None:
            self._key(0, data[0], notify)
            return
        if not data.startswith(b"\x6e") or sum(data[:-1]) & 255 != data[-1]:
            raise ValueError("Invalid MLILY checksum")
        if self.low is not None:
            if len(data) != 5 or data[1] != 6:
                raise ValueError("Expected MLILY high countdown byte")
            minutes = self.low + 256 * data[2]
            if minutes == data[3] == 0:
                reply = "6e07010278"
            elif 1 <= minutes <= 1440 and data[3] in _WAKE:
                reply = "6e07010177"
            else:
                raise ValueError("Invalid MLILY countdown or wake position")
            self.low = None
            notify(self.link.rx, bytes.fromhex(reply))
        elif self.stage == 3 and not self.raw and len(data) == 5 and data[1] == 1:
            self._key(data[2], data[3], notify)
        elif self.active is not None:
            raise ValueError("Setting before MLILY STOP")
        elif len(data) == 13 and data.startswith(_CLOCK):
            year, month, day, hour, minute, second = data[6:-1]
            datetime(1970 + year, month, day, hour, minute, second)
            self.stage = 3
        elif (
            self.stage == 3
            and self.product == "ms600"
            and len(data) == 5
            and data[1] == 5
            and data[3] == 0
        ):
            self.low = data[2]
        else:
            raise ValueError("Unexpected MLILY record")

    def _key(self, side: int, code: int, notify: Notify) -> None:
        if side not in range(len(self.angles)):
            raise ValueError("Unavailable MLILY side")
        if code == 0x6E:
            if self.active and self.active[0] != side:
                raise ValueError("MLILY STOP addressed the other side")
            self.active = None
            return
        if self.active and self.active != (side, code):
            raise ValueError("MLILY movement changed before STOP")
        if code not in self.keys:
            raise ValueError(f"Key {code:02x} unavailable on {self.product}")
        angles = self.angles[side]
        if code in _MOTORS:
            axes, delta = _MOTORS[code]
            if self.active is None:
                self.active = (side, code)
                self.ticks = 0
            self.ticks += 1
            for axis in axes:
                angles[axis] = min(90, max(0, angles[axis] + delta))
            if self.ticks == 1 or self.ticks % 5 == 0:
                for axis in axes:
                    self._sample(axis, angles[axis], notify)
        elif code in _SAVE:
            self.presets[side, _SAVE[code]] = angles.copy()
        elif code == 0x31 or code in _SAVE.values():
            self.angles[side] = [0] * 4 if code == 0x31 else self.presets[side, code].copy()
            for axis in (1, 2):
                self._sample(axis, self.angles[side][axis], notify)

    def _sample(self, axis: int, angle: int, notify: Notify) -> None:
        # The common 6e90 motor example carries a zero trailer.
        notify(self.link.rx, bytes((0x6E, 0x90, 0x31 | axis << 2, angle, 0)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and self.product != "ms600"
            and name in ("head_up", "head_down")
            and (error, detail)
            == ("ValueError", "Action unavailable for this MLILY Remote product")
        ):
            return "This method probes the separate pillow present only on MS600"
        if not declared:
            return None
        if self.product != "ms600" and (name, error, detail) == (
            "alarm:set",
            "ValueError",
            "This product has no alarm mode choices",
        ):
            return "Only MS600 has wake choices, even when the clock is announced"
        if self.product == "ms300" and (name, error, detail) == (
            "snore:trigger",
            "ValueError",
            "Only the MS300-SH model has this snore setting",
        ):
            return "MS300 lacks the MS300-SH trigger for the left anti-snore preset"
        if (
            self.product == "ms600"
            and not self.sided
            and self.link.name in ("n1", "w1")
            and (name, error, detail)
            == ("right:head", "ValueError", "This bed has no sides. Leave out the side")
        ):
            return "Right addressing requires both the double layout and a framed control"
        if (
            self.dropped
            and self.sided
            and self.product == "ms600"
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "MLILY Remote BLE session changed")
        ):
            return "The right head movement lost its physical link between refreshes"
        return None


def _request(operation: str, **data: object) -> Description:
    return {"service": "mlily_remote.request", "data": {"operation": operation, **data}}


def _alarm(hour: int, minute: int, mode: str) -> Description:
    return _request("alarm", enabled=True, hour=hour, minute=minute, mode=mode)


def _right(action: str, *, save: bool = False) -> Description:
    return {**method("async_perform_casper_base_action", action, save=save), "side": "right"}


def build(route: Route) -> Recipe | None:
    product = route.variant
    layout = route.entry_data.get("product_type", "single")
    if (
        route.bed_type != "mlily_remote"
        or not product
        or product not in _KEYS
        or layout not in ("single", "double")
    ):
        return None
    link = endpoint(route)
    if (
        link is None
        or len(route.layout["services"]) != 1
        or "write" not in route.layout["properties"][link.tx]
    ):
        return None
    bed = Remote(product, link, double=layout == "double")
    extra = {"alarm:set": _alarm(8, 5, "MemoryPosition1")}
    if product == "ms600":
        if link.name in ("w1", "n1"):
            extra["right:head"] = _right("HeadUp")
        if bed.sided:
            extra["fault:link_loss"] = _right("HeadUp")
            extra["after_reconnect:right"] = _right("HeadDown")
            extra["alarm:next"] = _alarm(3, 6, "ZeroGravity")
            extra["alarm:equal"] = _alarm(3, 5, "MemoryPosition2")
            extra["alarm:previous"] = _alarm(3, 4, "TVPosition")
            extra["right:save"] = _right("MemoryPosition3", save=True)
            extra["right:flat"] = _right("MotorReset")
            extra["right:recall"] = _right("MemoryPosition3")
            extra["right:light"] = _right("BedLight")
            extra["right:zone"] = _right("MassageLumbarInstensityStrengthen")
            extra["left:head"] = {**method("move_back_up"), "side": "left"}
        extra["alarm:cancel"] = _request("alarm_cancel", enabled=False)
    if product in ("ms300", "ms300_sh"):
        extra["snore:trigger"] = _request("anti_snore")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        extra=extra,
        lease_control="mlily_remote_HeadUp",
        renew=(1200, 800),
        loss_after_ms=150 if "fault:link_loss" in extra else None,
    )
