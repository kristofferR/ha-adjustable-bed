"""Okimiki 1.0.1 (10101) P1/P2/P4, dispatch, lifecycle and ACK corrections.

Sources are the four product bindings, E-GATT, E-CALLBACKS, E-NOTIFY-ALARM
and the original and focused vectors. Properties, capability presence, the
reply schedule, saved alarm and link loss are synthetic. No angle parser
is active on these products. The two Nordic 01 probes are answered in order.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route, gatt_properties
from ._richmat_layouts import ALL_OFF

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_HELD = {0x24, 0x25, 0x26, 0x27, 0x29, 0x2A}
_PRESETS = {0x2B, 0x2C, 0x2E, 0x2F, 0x45, 0x59, 0x65, 0x66}
_EPOCH = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_QUERY = bytes.fromhex("6e2008050100009c")
_CLOCK = bytes.fromhex("6e09010078")
_LIGHT = bytes.fromhex("6e0e00037f")
_NO_LIGHT = "The bed has not reported light settings. Reconnect the bed and try again"


def _checked(data: bytes) -> bool:
    return data.startswith(b"\x6e") and sum(data[:-1]) & 255 == data[-1]


class Okimiki:
    loss_deadline_ms = 201  # The interrupted gesture reaches its second sustain tick.

    def __init__(
        self, product: str, tx: str, rx: str, *, nordic: bool, light: bool, saved: bool
    ) -> None:
        self.product, self.tx, self.rx = product, tx, rx
        self.nordic, self.light = nordic, light
        self.has_clock = product in ("IQRM", "KWRN")
        self.subscribed = self.lost_held = self.await_calendar = False
        self.startup: list[bytes] = []
        self.active: int | None = None
        self.low: int | None = None
        self.records = {1: bytes.fromhex("01a5062d4503")} if saved else {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.active == 0x24
            self.active = self.low = None
            self.subscribed = self.await_calendar = False
        elif (
            action == "subscribe"
            and self.rx
            and uuid == self.rx.rsplit("/", 1)[-1].lower()
            and not self.subscribed
        ):
            self.subscribed = True
            self.startup = [
                b"\x00" if self.nordic else bytes.fromhex("6e0100006f"),
                *([_EPOCH, _CALENDAR] if self.has_clock else []),
                b"\x01" if self.nordic else bytes.fromhex("6e08010178"),
                b"\x01" if self.nordic else bytes.fromhex("6e0a000179"),
            ]
        elif action == "before":
            if not self.subscribed or self.startup or self.await_calendar or self.low is not None:
                raise ValueError("Incomplete Okimiki setup or frame pair")
            if self.active is not None:
                raise ValueError("Missing Okimiki release")
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError(f"Unexpected Okimiki {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.startup:
            expected = self.startup[0]
            if expected in (_EPOCH, _CALENDAR):
                self._clock(data)
            elif data != expected:
                raise ValueError("Unexpected Okimiki startup frame")
            self.startup.pop(0)
            if len(self.startup) == 1:
                notify(self.rx, _CLOCK)
            elif not self.startup and self.light:
                notify(self.rx, _LIGHT)
            return
        if self.low is not None:
            self._finish_countdown(data, notify)
        elif self.await_calendar:
            self._clock(data)
        elif self.active is not None or len(data) == 1 or data[:2] == b"\x6e\x01":
            self._control(data)
        elif data.startswith(_EPOCH):
            self._clock(data)
        elif len(data) == 10 and self.light:
            if not (
                data[:3] == b"\x6e\x0c\xff"
                and data[5:7] == b"\x6e\x0d"
                and _checked(data[:5])
                and _checked(data[5:])
            ):
                raise ValueError("Invalid Okimiki RGB pair")
        elif not _checked(data):
            raise ValueError("Invalid Okimiki checksum")
        elif len(data) == 5 and data[1] == 11 and self.light:
            if data[2:4] == b"\0\0":
                raise ValueError("Okimiki always-on is encoded as ffff")
        elif len(data) == 5 and data[1] == 5 and data[3] == 0 and self.product == "IQRM":
            self.low = data[2]
        elif self.product == "KWRN":
            self._recurring(data, notify)
        else:
            raise ValueError(f"Unexpected {self.product} frame {data.hex()}")

    def _clock(self, data: bytes) -> None:
        if self.has_clock and _checked(data):
            if not self.await_calendar and len(data) == 12 and data.startswith(_EPOCH):
                self.await_calendar = True
                return
            if self.await_calendar and len(data) == 13 and data.startswith(_CALENDAR):
                year, month, day, hour, minute, second = data[6:12]
                datetime(1970 + year, month, day, hour, minute, second)
                self.await_calendar = False
                return
        raise ValueError("Expected Okimiki epoch/zone then calendar")

    def _control(self, data: bytes) -> None:
        if self.nordic and len(data) == 1:
            code = data[0]
        elif not self.nordic and len(data) == 5 and data[:3] == b"\x6e\x01\x00" and _checked(data):
            code = data[3]
        else:
            raise ValueError("Invalid Okimiki control or side")
        if code == 0x6E:
            self.active = None
        elif self.active is not None and (code != self.active or code not in _HELD):
            raise ValueError("Missing Okimiki release")
        elif code in _HELD or code in (0x31, ALL_OFF):
            self.active = code
        elif not (code in _PRESETS and self.product != "IPRM" or code == 0x75 and self.light):
            raise ValueError(f"Unsupported {self.product} control {code:02x}")

    def _finish_countdown(self, data: bytes, notify: Notify) -> None:
        assert self.low is not None
        if len(data) != 5 or data[1] != 6 or not _checked(data):
            raise ValueError("Expected IQRM countdown high byte")
        minutes = self.low + 256 * data[2]
        if data[3] != (0x59 if minutes else 0):
            raise ValueError("Invalid IQRM lounge countdown")
        self.low = None
        notify(self.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))

    def _recurring(self, data: bytes, notify: Notify) -> None:
        def report(operation: int, record: bytes) -> None:
            # The inbound length follows 20. Outbound builders put it first.
            body = bytes.fromhex("6e200d0501") + bytes((operation,)) + record
            notify(self.rx, body + bytes((sum(body) & 255,)))

        if data == _QUERY:
            for record in self.records.values():
                report(2, record)
        elif (
            len(data) == 8 and data[:6] == bytes.fromhex("6e2008050201") and data[6] in self.records
        ):
            del self.records[data[6]]
        elif len(data) == 13 and data[:6] == bytes.fromhex("6e200d050101"):
            slot, reserved, hour, minute, key, _ = data[6:12]
            old = self.records.get(slot)
            if not (
                1 <= slot <= 7
                and reserved == (old[1] if old else 0)
                and hour < 24
                and minute < 60
                and key in (0x59, 0x45, 0x2E, 0x2F)
            ):
                raise ValueError("Invalid KWRN alarm record")
            self.records[slot] = data[6:12]
            if old:
                report(3, self.records[slot])
        else:
            raise ValueError("Invalid KWRN alarm operation")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_held
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Okimiki session changed"
        ):
            return "The link was dropped during an active Okimiki head-up gesture."
        if error != "ValueError":
            return None
        if (
            not declared
            and not self.has_clock
            and name == "sync_clock"
            and detail == "This product has no clock"
        ):
            return "HCRN and IPRM have no clock setup even after the capability reply."
        if not declared and self.product == "IPRM":
            if (
                name in ("memory_recall_1", "memory_program_1")
                and detail == "This product does not offer that memory"
            ):
                return "IPRM has no memory slots."
            if (
                name in ("preset_zero_g", "preset_lounge")
                and detail == "Choose an available control and bounded duration"
            ):
                return "The seven IPRM buttons provide movement and flat only."
        if (
            not self.light
            and not declared
            and name in ("lights_on", "lights_off", "light_color")
            and detail == _NO_LIGHT
        ):
            return "The receiver withheld the capability reply required by the light menu."
        if (
            declared
            and self.product == "KWRN"
            and self.lost_held
            and name == "alarm:stale"
            and detail == "Read the bed's alarm list before changing or deleting an alarm"
        ):
            return "Editing a saved alarm requires reading the record again on the new link."
        return None


def _request(operation: str, **fields: object) -> Description:
    return {"service": "okimiki.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.bed_type != "okimiki" or route.variant not in ("HCRN", "IPRM", "IQRM", "KWRN"):
        return None
    tx = rx = None
    nordic = False
    for service, chars in route.layout.get("services", {}).items():
        if (writer := _WRITERS.get(service.lower())) is None:
            continue
        nordic = service.lower() == _NORDIC
        for char in chars:
            flags = gatt_properties(route.layout, char)
            if tx is None and char.lower() == writer and "write" in flags:
                tx = writer
            if rx is None and "notify" in flags:
                rx = route.notification_target(service, char)
    if tx is None or rx is None:
        return None

    options = route.receiver_options
    bed = Okimiki(
        route.variant,
        tx,
        rx,
        nordic=nordic,
        light=options.get("light", True),
        saved=options.get("saved_alarm", False),
    )
    extra: dict[str, Description] = {}
    if route.variant == "HCRN" and not nordic and bed.light:
        extra["tap:before_first_tick"] = method("hold_control", "okimiki_head_up", 50)
        extra["light:300s"] = _request("light_duration", seconds=300)
        extra["light:rgb"] = _request("light_color", rgb={"tuple": [1, 2, 3]})
    if route.variant == "IQRM":
        extra["alarm:single"] = _request("single", local_time=[8, 5], mode="lounge", enabled=True)
        extra["alarm:cancel"] = _request("cancel_single")
    if route.variant == "KWRN":
        if bed.records:
            extra["alarm:initial"] = _request("alarms")
        extra["alarm:repeat"] = _request(
            "repeat", alarm_id=1, local_time=[7, 30], days=[0, 4], mode="lounge", enabled=True
        )
        extra["alarm:list"] = _request("alarms")
        extra["alarm:disable"] = _request("enable", alarm_id=1, enabled=False)
        if options.get("link_loss"):
            extra["fault:link_loss"] = method("hold_control", "okimiki_head_up", 1000)
            extra["alarm:stale"] = _request("enable", alarm_id=1, enabled=True)
            extra["alarm:reloaded"] = _request("alarms")
            extra["alarm:enable"] = _request("enable", alarm_id=1, enabled=True)
        extra["alarm:delete"] = _request("delete", alarm_id=1)
        extra["alarm:empty"] = _request("alarms")
    return Recipe(
        bed,
        extra=extra,
        observe_after_notify=("menus", "last_event"),
        renew=(1200, 800),
        loss_after_ms=150 if "fault:link_loss" in extra else None,
    )
