"""Write-only iFlex P1 receivers, based on the frozen app reports.

Rize Contempo III 3.1 (9), corrected E-GATT/E-LIFT/E-MASSAGE/E-SPEECH;
Rize Clarity II 2.2 (7), E06–E13; Jerome's C3 1.8 (7), E06–E14;
Power Bob Ultra 1.1 (5), P1-01–P1-33; iFit Transformer 1.0 (4), E1–E12,
and its older package 1.0 (2), E01–E12.
Each app has its own command table.
The fixture's GATT properties and renewed lease times are synthetic. The
200 ms stream tracks refresh requests only. Receiver travel, watchdog
duration, preset contents and accessory feedback are unknown.
"""

from dataclasses import dataclass

from scripts import wire_calls

from . import Notify, Recipe, Route

_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_OPEN = bytes.fromhex("5a0b00a5")
_CLOSE = bytes.fromhex("5a0d00a5")
_LIFT_STOP = bytes.fromhex("300f")
_MASSAGE_OFF = bytes.fromhex("306f")

_HEAD_FEET = bytes.fromhex("00 01 02 03")
_WITH_LUMBAR = _HEAD_FEET + bytes.fromhex("06 07")
_WITH_LEGS = _HEAD_FEET + bytes.fromhex("04 05")
_RECALLS = bytes.fromhex("10 13 16 17")
_SAVES = bytes.fromhex("23 27")
_ACCESSORIES = bytes.fromhex("52 53 54 6f 70 74")


@dataclass(frozen=True)
class _Catalog:
    directions: bytes
    massage_group: int
    massage_taps: bytes
    massage_holds: bytes
    extra: bytes

    def refreshes(self, key: bytes) -> bool:
        group, code = key
        return (group == 0x30 and code in self.directions) or (
            group == self.massage_group and code in self.massage_holds
        )

    def accepts(self, key: bytes) -> bool:
        group, code = key
        return (
            self.refreshes(key)
            or (group == 0x40 and code in self.directions)
            or (group == self.massage_group and code in self.massage_taps)
            or (group == 0x30 and code in b"\x0f" + _RECALLS + _SAVES + _ACCESSORIES + self.extra)
        )


_CATALOGS = {
    "rize_contempo_iii": _Catalog(_WITH_LUMBAR, 0x40, b"\x60\x61", b"\x62\x63", b"\x18\x28"),
    "jerome_c3": _Catalog(_WITH_LUMBAR, 0x40, b"\x60\x61", b"\x62\x63", b"\x18\x28\x51"),
    "rize_clarity_ii": _Catalog(_HEAD_FEET, 0x30, b"\x60\x61", b"\x66\x67", b"\x18\x28"),
    "power_bob_ultra": _Catalog(
        _HEAD_FEET,
        0x30,
        b"\x60\x61\x62\x63",
        b"\x66\x67\x68\x69",
        b"\x51\x73",
    ),
    "ifit_transformer": _Catalog(
        _WITH_LEGS,
        0x30,
        b"\x60\x61\x62\x63",
        b"\x66\x67\x68\x69",
        b"\x14\x18\x19\x28\x73",
    ),
}
BED_TYPES = tuple(_CATALOGS)


class _Receiver:
    loss_deadline_ms = 200

    def __init__(self, catalog: _Catalog) -> None:
        self._catalog = catalog
        self._active = False
        self.refresh: tuple[bytes, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if not self._active:
                raise ValueError("iFlex action outside an open session")
            # A command boundary ends the synthetic gesture. There is no release packet.
            self.refresh = None
        elif action == "disconnect":
            self._active = False
            self.refresh = None
        elif action == "write" and uuid == _RX:
            self._write(data, now_ms)
        else:
            raise ValueError("unexpected iFlex GATT operation")
        return b""

    def _write(self, frame: bytes, now_ms: int) -> None:
        if not self._active:
            if frame != _OPEN:
                raise ValueError("expected iFlex session setup")
            self._active = True
            return
        if frame == _CLOSE:
            self._active = False
            self.refresh = None
            return
        key = frame[4:6]
        if len(frame) != 7 or frame[:4] != b"\x5a\x01\x03\x10" or frame[-1] != 0xA5:
            raise ValueError("invalid iFlex control frame")
        if not self._catalog.accepts(key):
            raise ValueError(f"unknown iFlex control {key.hex()}")
        if self._catalog.refreshes(key):
            if self.refresh and self.refresh != (key, now_ms - 200):
                raise ValueError("iFlex refresh changed key or missed its 200 ms cadence")
            self.refresh = (key, now_ms)
        elif key in (_LIFT_STOP, _MASSAGE_OFF) and self.refresh:
            is_lift = self.refresh[0][1] in self._catalog.directions
            if is_lift == (key == _LIFT_STOP):
                self.refresh = None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after the first press. The next refresh requires the same live session."
        return None


def build(route: Route) -> Recipe | None:
    catalog = _CATALOGS.get(route.bed_type)
    if catalog is None or route.variant is not None:
        return None
    if _RX not in route.layout.get("services", {}).get(_NUS, ()):
        return None
    # The native card leases the named hold. Renew it before the initial deadline.
    return Recipe(
        _Receiver(catalog),
        renew=(1200, 800),
        loss_after_ms=95,
        extra={
            "fault:link_loss": wire_calls.method("hold_control", "head_up", 1000),
            "after_reconnect:head_down": wire_calls.method("hold_control", "head_down", 400),
        },
    )
