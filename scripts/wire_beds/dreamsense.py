"""DreamSense-family receivers, independently from the frozen mobile reports.

Dream Sense Bed 1.0.4 (variant bindings and December 5 corrections), Flexx
Motion 2.0.1 (accepted full contract), AW MOTION 1.0.1 and Likimio 1.0.2.
Use only the covered routes of the partial MUUEGM 1.0.2 and FLEXX LINK
1.0.0 reports with their December 5 addenda, and Nordic-Ergo 1.0.0's
rechecked candidate. +XP BASE 1.0.1 supplies two remotes. The bed guide supplements the speaker controls.

The selected GATT properties, capability availability, stored slot 3,
initial mode, motor samples, immediate delivery and loss are synthetic.
A motor number is a reported channel, with no inferred physical axis.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_beds._richmat_layouts import ALL_OFF
from scripts.wire_calls import Description, method, press, steps

BED_TYPES = (
    "dreamsense",
    "flexx_motion",
    "awmotion",
    "likimio",
    "muuegm",
    "flexx_link",
    "nordic_ergo",
    "xpbase",
)

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
# The service and its two roles must match as a unit.
_ENDPOINTS = {
    _NORDIC: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    "0000fee9-0000-1000-8000-00805f9b34fb": (
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    "0000fee9-0000-1000-8000-00805f9b34bb": (
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    "0000ffe0-0000-1000-8000-00805f9b34fb": (
        "0000ffe2-0000-1000-8000-00805f9b34fb",
        "0000ffe1-0000-1000-8000-00805f9b34fb",
    ),
    "0000fff0-0000-1000-8000-00805f9b34fb": (
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": (
        "00000002-3c17-d293-8e48-14fe2e4da212",
        "00000003-3c17-d293-8e48-14fe2e4da212",
    ),
}

# Motor, massage and recall/save columns from the two 34-product catalogs.
# AW MOTION, Likimio and MUUEGM have much smaller selections. Equal rows
# below are shared only where the respective product tables agree.
_MENUS = {
    "HC800": "24252627313c3f4050       484c4e5e5f6163 2b2e45466669",
    "SN300": "24252627292a313c50       484c4e5e5f6163 2b2e454658646669",
    "SN500": "24252627313c3f40414250   484c4e5e5f6163 45466669",
    "blue": "24252627313f404142       484c4e5e5f6163 2b2c2e2f4546585964656669",
    "green": "24252627292a31           34485f61636f   2b2e454658646669",
    "orange": "24252627292a31           34485f61636f   2b2e454658646669",
    "yellow": "24252627313f40           484c4e5f61636f 2b2c2e2f454658646669",
    "AFEG300": "24252627292a313c         484c4e5e5f6163 2b2e45585964656686",
    "AFEG300-SH": "24252627292a313cbc       484c4e5e5f6163 2b2e45585964656686",
    "PB250": "2425262731                              2b2e",
    "PB300": "24252627292a313c         484c4e5e5f6163 2b2c2e2f455859646566",
    "PB325": "24252627292a313c         484c4e5e5f6163 2b2e454658646669",
    "PB450": "2425262731414250         484c4e5e5f6163 2b2e45466669",
    "PB450-SH": "24252627313f4050         484c4e5e5f6163 2b2e45466669",
    "BJRN": "24252627292a313c3f404142                2b2c2d2e2f30",
    "BYRN": "2425",
    "E3RM": "24252627292a3c5b5cbcbd                  2b2c2d2e2f30b2b3",
    "FARM": "24252627292a313c         484c4e5e5f6163 2b2c2e2f455859646566",
    "HZRM": "24252627313c             484c4e5e5f6163 2b2c2d2e2f304558",
    "JGRM": "24252627313c             484c4e5e5f6163 2b2c2e2f454658",
    "JHRM": "2425262731                              454658",
    "JJRM": "242531                                  58",
    "KZRM": "24252627313c             484c4e5e5f6163 2b2c2d2e2f304558",
    "L2RM": "242526272931                            4558",
    "VJRM": "2425262731                              2b2e",
    "ABM10": "24252627292a313c         484c4e5e5f6163 2b2c2e2f45466669",
    "Series 1": "24252627292a31                          2b2e4546585964656669",
    "Series 2": "24252627292a313c         484c4e5e5f6163 2b2c2e2f45466669",
    "Series 3": "24252627313f404142       484c4e5e5f6163 2b2e45466669",
    "ABF03": "24252627292a313c         484c4e5e5f6163 2b2e4546585964656669",
    "ABF07": "24252627292a31           484c4e5e5f6163 2b2e4546585964656669",
    "NUPG400": "24252627313f40           484c4e5e5f6163 2b2c2e2f454658646669",
    "VIP 3.0": "24252627292a313c         484c4e5e5f6163 2b2c2e2f455859646566",
    "VIP 3.0-SH": "24252627292a313c         484c4e5e5f6163 2b2c2e2f455859646566",
}
_LINK = {
    "RFRN": "24252627313c3f40   484c4e5e5f6163 2b2e4546666986",
    "S5RN": "24252627292a313c   484c4e5e5f6163 2b2e45585964656686",
    "QSRN": "24252627313c3f4050 484c4e5e5f6163 2b2e456686",
    "QSRN-SH": "24252627313c3f4050 484c4e5e5f6163 2b2e456686",
}
_ERGO = {
    "AFEG200": "24252627292a31                  2b2e4546585964656669",
    "AFEG300": "24252627292a313c 484c4e5e5f6163 2b2e454658646669",
}
_CATALOGS = {
    "dreamsense": _MENUS,
    "flexx_motion": _MENUS,
    "awmotion": {key: _MENUS[key] for key in ("HC800", "SN300", "SN500")},
    "likimio": {"ABM10": _MENUS["ABM10"], "no_product": ""},
    "muuegm": {
        "ABF03": _MENUS["ABF03"],
        "ABF07": _MENUS["ABF07"],
        "NUPG400": _MENUS["NUPG400"],
    },
    "flexx_link": _LINK,
    "nordic_ergo": _ERGO,
    "xpbase": {
        "FMRM": "24252627313c 484c4e5e5f6163 2b2e45466669 d984 d2d3d4d5d6d7d8",
        "FNRM": "24252627313c 484c4e5e5f6163 2b2e45466669 d984 d2d3d4d5d6d7d8c4",
    },
}
_SINGLE = {"HC800", "SN300", "SN500", "blue", "green", "orange", "yellow", "PB450", "ABF03"}
_REPEAT = {"ABF07", "AFEG300", "PB325", "Series 3", "VIP 3.0", "VIP 3.0-SH"}
_MOTION = bytes.fromhex("24 25 26 27 29 2a 3f 40 41 42 5b 5c")
_MASSAGE = bytes.fromhex("34 48 4c 4e 5e 5f 61 63 6f")
_STOP = 0x6E
_LIST = bytes.fromhex("6e2008050100009c")
_SPLIT = bytes.fromhex("6e20080b020000a3")
_EPOCH = bytes.fromhex("6e200c080201")
_WAKE_MODES = bytes.fromhex("2e2f45465859")
_LONG_RESET = {"BJRN", "HZRM", "JGRM", "JHRM", "JJRM", "KZRM", "L2RM"}
_CAPABILITY = "The bed must report support for this feature on the current connection first."
_PRODUCT = "Choose a control or setting offered by this bed product."
_ALARM_NUMBER = "Refresh the bed alarm list and choose a current alarm number."
_REFUSED = {
    "error": "ServiceValidationError",
    "detail": "This product and connection do not offer that side.",
}
_RAW_SPLIT_PROBES = {
    "preset_flat",
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "legs", "feet")
        for action in ("up", "down", "stop")
    ),
}
_RAW_SPLIT_CONTROLS = {
    "stop_all",
    "memory_recall_1",
    "memory_program_1",
    "sync_clock",
    "massage_timer_10",
    "massage_timer_20",
    "massage_timer_30",
    *(
        f"{prefix}{axis}{direction}"
        for prefix in ("hold_", "button:")
        for axis in ("Head", "Foot", "Lumber")
        for direction in ("Up", "Down")
    ),
    "button:MotorReset",
    "button:BedLight",
    "button:LightBoard",
    "button:ZeroGravity",
    "button:save_ZeroGravity",
    "button:MemoryPosition1",
    "button:save_MemoryPosition1",
    "button:CoaxingSleepMode",
    "button:MassageHeadInstensityStrengthen",
    "button:MassageFootInstensityStrengthen",
    "button:MassageModeChange",
    "button:MassageModeAllOff",
    "button:dreamsense_release",
}


@dataclass(frozen=True)
class _Features:
    sync: bool = False
    single: bool = False
    repeat: bool = False
    light: bool = False
    music: bool = False
    split: bool = False
    side: bool = False


def _features(app: str, product: str) -> _Features:
    if app == "xpbase":
        dual = product == "FNRM"
        return _Features(sync=dual, single=dual, side=dual, light=True)
    if app == "nordic_ergo":
        return _Features(sync=product == "AFEG200", single=product == "AFEG200")
    if app == "flexx_link":
        # `tbnz w0, #4` at 0x6d921c skips the clock when product field 0x38 is
        # false, and the same test at 0x6ddcc4 picks the weekday alarm page.
        # Both fields are true for RFRN alone. The other products open the
        # countdown page with no wake positions, which refuses every save.
        repeat = product == "RFRN"
        return _Features(
            sync=repeat,
            repeat=repeat,
            light=product in {"QSRN", "QSRN-SH"},
            music=product in {"QSRN", "QSRN-SH"},
            side=product == "QSRN-SH",
        )
    if app == "likimio":
        return _Features(light=product == "ABM10")
    if app == "awmotion":
        return _Features(single=True, light=True, music=product == "HC800")
    if app == "muuegm":
        clock = product != "NUPG400"
        return _Features(
            sync=clock, single=product == "ABF03", repeat=product == "ABF07", light=clock
        )
    return _Features(
        sync=product in _SINGLE | _REPEAT,
        single=product in _SINGLE,
        repeat=product in _REPEAT,
        light=product in (_SINGLE | _REPEAT | {"PB450-SH", "ABM10"}) - {"AFEG300"},
        music=product in {"HC800", "blue", "PB450", "PB450-SH", "Series 3"},
        split=product in {"green", "orange", "blue"},
        side=product in {"orange", "AFEG300-SH", "PB450-SH", "VIP 3.0-SH"},
    )


def _frame(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


def _valid(data: bytes) -> bool:
    return data[:1] == b"\x6e" and len(data) >= 4 and sum(data[:-1]) & 255 == data[-1]


class _Bed:
    def __init__(
        self,
        app: str,
        product: str,
        service: str,
        *,
        silent: bool = False,
        lose_clock: bool = False,
    ) -> None:
        self.app = app
        self.product = product
        self.keys = bytes.fromhex(_CATALOGS[app][product])
        self.feature = _features(app, product)
        self.tx, self.rx = _ENDPOINTS[service]
        # The later MUUEGM route correction (product startup tests) reverses
        # the partial report's service labels. Its literal frames still apply.
        self.framed = service != _NORDIC
        self.refusal = _REFUSED if product == "QSRN-SH" and not self.framed else None
        self.silent = silent
        self.lose_clock = lose_clock
        self.connected = False
        self.lost = False
        self.probe = 0
        self.probe_count = 3 if app in {"nordic_ergo", "xpbase"} else 4
        self.synced = False
        self.followup: bytes | None = None
        self.capabilities: set[str] = set()
        self.active: tuple[int, int] | None = None
        self.started = 0
        self.last_tick = 0
        self.last_sample = 0
        self.angle = 25
        self.calendar: bytes | None = None
        self.low: int | None = None
        self.split = 2
        self.light_seconds = 0
        self.rgb: bytes | None = None
        self.bluetooth = False
        self.zen = False
        # The alarm list is persistent, unlike the session's capability replies.
        self.records = {3: bytes.fromhex("0300071e4511")}

    def _music_status(self) -> bytes:
        if self.app == "awmotion":
            return _frame(bytes((0x6E, 0x90, 0xB0 | self.zen, 0x20 if self.bluetooth else 0)))
        return _frame(bytes.fromhex("6e200909030300") + bytes([self.bluetooth]))

    def _startup(self, data: bytes, notify: Notify) -> None:
        if self.probe == 1 and self.feature.sync and not self.synced:
            self._clock(data)
            return
        # Three identical raw 01 requests mean clock, light and music, in order.
        # Nordic-Ergo has only two, and lacks the fourth byte on framed requests.
        short = self.app == "nordic_ergo"
        queries = (
            ("6e020171", "6e080177", "6e0a0078")
            if short
            else ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
        )
        expected = (
            bytes.fromhex(queries[self.probe]) if self.framed else bytes([int(self.probe != 0)])
        )
        if data != expected:
            raise ValueError(f"expected setup {expected.hex()}, got {data.hex()}")
        self.probe += 1
        if self.probe == self.probe_count:
            if self.feature.split:
                self.followup = _SPLIT
            if self.app == "flexx_link" and self.feature.repeat and "clock" in self.capabilities:
                self.followup = _LIST
        if self.probe == 1 or self.silent:
            return
        name, reply, available = (
            (
                "clock",
                "6e09010078",
                self.feature.single or self.feature.repeat or self.product == "no_product" or short,
            ),
            ("light", "6e0e00037f", self.feature.light),
            ("music", "6e16010186", self.feature.music),
        )[self.probe - 2]
        if name == "clock" and self.lost and self.lose_clock:
            return
        # The original receivers can advertise features the selected
        # product does not offer. These reports must not unlock the page.
        if available:
            self.capabilities.add(name)
        elif self.app != "flexx_link" and not (
            self.app in {"muuegm", "flexx_motion"} and name in {"clock", "light"}
        ):
            return
        notify(self.rx, bytes.fromhex(reply))
        if name == "music" and self.app != "flexx_link":
            notify(self.rx, self._music_status())

    def _clock(self, data: bytes) -> None:
        if (
            not self.feature.sync
            or not data.startswith(_EPOCH)
            or not _valid(data)
            or len(data) != 12
            or data[10] not in (0, 5)
        ):
            raise ValueError("invalid clock epoch or offset")
        # The two capture zones are UTC and Kathmandu. Only whole hours
        # travel in the offset byte, but the calendar keeps the local minutes.
        zone = timezone(timedelta(minutes=345 if data[10] else 0))
        wall = datetime.fromtimestamp(int.from_bytes(data[6:10]), zone)
        self.calendar = _frame(
            bytes.fromhex("6e200d080301")
            + bytes(
                (
                    wall.year - 1970,
                    wall.month,
                    wall.day,
                    wall.hour,
                    wall.minute,
                    wall.second,
                )
            )
        )

    def _countdown(self, data: bytes, notify: Notify) -> None:
        if (
            not (self.feature.single or self.product == "no_product")
            or "clock" not in self.capabilities
        ):
            raise ValueError("countdown unavailable")
        if data[1] == 5 and data[3] == 0 and self.low is None:
            self.low = data[2]
            return
        if data[1] != 6 or self.low is None:
            raise ValueError("expected countdown low byte then high byte")
        minutes = self.low + (data[2] << 8)
        self.low = None
        if minutes == data[3] == 0:
            notify(self.rx, bytes.fromhex("6e07010278"))
        elif 1 <= minutes <= 1440 and data[3] in self.keys and data[3] in _WAKE_MODES:
            notify(self.rx, bytes.fromhex("6e07010177"))
        else:
            raise ValueError("invalid countdown duration or wake mode")

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if not self.feature.repeat or "clock" not in self.capabilities:
            raise ValueError("alarm list unavailable")
        if data == _LIST:
            for row in self.records.values():
                notify(self.rx, _frame(bytes.fromhex("6e200d050102") + row))
            return
        if len(data) != 13 or data[:6] != bytes.fromhex("6e200d050101"):
            raise ValueError("invalid repeat alarm operation")
        row = data[6:12]
        slot, reserved, hour, minute, mode, _ = row
        if self.app in {"dreamsense", "flexx_link"} and slot not in self.records and any(
            n not in self.records for n in range(1, slot)
        ):
            raise ValueError("expected the lowest free alarm slot")
        if reserved:
            raise ValueError("invalid repeat alarm reserved byte")
        if not (
            1 <= slot <= 7
            and hour < 24
            and minute < 60
            and mode in self.keys
            and mode in _WAKE_MODES
        ):
            raise ValueError("invalid repeat alarm fields")
        self.records[slot] = row

    def _extended(self, data: bytes, notify: Notify) -> None:
        if data[2] != len(data):
            raise ValueError("bad extended length")
        if data.startswith(_EPOCH):
            self._clock(data)
        elif data[3] == 5:
            self._alarm(data, notify)
        elif self.feature.split and data == _SPLIT:
            notify(self.rx, _frame(bytes.fromhex("6e20090b020200") + bytes([self.split])))
        elif self.feature.split and data in (
            bytes.fromhex("6e20090b02010000a5"),
            bytes.fromhex("6e20090b02010002a7"),
        ):
            self.split = data[7]
            notify(self.rx, _frame(bytes.fromhex("6e20090b020300") + bytes([self.split])))
        else:
            raise ValueError(f"unknown extended frame {data.hex()}")

    def _sample(self, code: int, now: int, notify: Notify) -> None:
        # Sample longer holds during motion. These apps can consume reports
        # without first asking for positions. No per-key ACK is implied.
        if code not in (0x24, 0x25) or now - self.started < 900 or now - self.last_sample < 300:
            return
        self.last_sample = now
        self.angle += 1 if code == 0x24 else -1
        if self.app == "flexx_link":
            notify(self.rx, _frame(bytes.fromhex("6e200a0103030100") + bytes([self.angle])))
        elif self.app in ("awmotion", "muuegm", "flexx_motion"):
            notify(self.rx, _frame(bytes((0x6E, 0x90, 0x35, self.angle))))

    def _ordinary(self, side: int, code: int, now: int, notify: Notify) -> None:
        if side and (side != 1 or not self.feature.side):
            raise ValueError("invalid side")
        if self.active is not None:
            if code == _STOP and side == self.active[0]:
                self.active = None
                return
            held_reset = code == 0x31 and self.product in _LONG_RESET
            if self.active != (side, code) or code not in _MOTION and not held_reset:
                raise ValueError("expected same-side STOP")
            if now - self.last_tick != 100:
                raise ValueError("expected 100 ms movement refresh")
            self.last_tick = now
            self._sample(code, now, notify)
            return
        if code == _STOP:
            return  # Explicit independent STOP is also a public operation.
        if (
            code == 0x75
            and "light" in self.capabilities
            and self.app not in {"flexx_link", "xpbase"}
            and not (self.app == "muuegm" and self.product != "ABF03")
            and not side
        ):
            return
        if (
            "music" in self.capabilities
            and not side
            and (0xD2 <= code <= 0xD8 or code == 0xC4 and self.app != "flexx_link")
        ):
            if code == 0xD8:
                self.bluetooth = not self.bluetooth
            elif code == 0xC4:
                self.zen = not self.zen
            if self.app != "flexx_link" and code in (0xD8, 0xC4):
                notify(self.rx, self._music_status())
            return
        if code == ALL_OFF and self.app == "xpbase":
            self.active = side, code
            return
        if code not in self.keys:
            raise ValueError(f"unknown {self.app} {self.product} key {code:02x}")
        if (
            code in _MOTION
            or (self.app == "xpbase" and (0xD2 <= code <= 0xD8 or code == 0xC4))
            or (code in _MASSAGE and self.app != "nordic_ergo")
            or (code in (0x31, 0x3C, 0x50) and self.app not in ("flexx_link", "nordic_ergo"))
        ):
            self.active = side, code
            self.started = self.last_tick = now

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.product == "no_product" and self.low == 0:
                # An interrupted Likimio cancel has no effect without the high byte.
                self.low = None
            if self.active is not None or self.calendar is not None or self.low is not None:
                raise ValueError("command ended before release or second frame")
            if self.connected and (self.probe != self.probe_count or self.followup):
                raise ValueError("missing menu query")
            return b""
        if action == "disconnect":
            self.connected = False
            self.lost = True
            self.active = None
            self.calendar = None
            self.synced = False
            self.followup = None
            self.low = None
            self.capabilities.clear()
            self.probe = 0
            return b""
        if action == "subscribe" and uuid == self.rx and not self.connected and not self.refusal:
            self.connected = True
            return b""
        if action != "write" or uuid != self.tx or not self.connected:
            raise ValueError(f"unexpected operation {action} on {uuid}")
        if self.calendar is not None:
            if data != self.calendar:
                raise ValueError(
                    f"calendar {data.hex()} disagrees with epoch, expected {self.calendar.hex()}"
                )
            self.calendar = None
            self.synced = True
        elif self.probe < self.probe_count:
            self._startup(data, notify)
        elif self.followup is not None:
            if data != self.followup:
                raise ValueError("missing split mode or alarm list query")
            self.followup = None
            self._extended(data, notify)
        elif self.low is not None and (len(data) != 5 or data[1] != 6):
            raise ValueError("incomplete countdown")
        elif not self.framed and len(data) == 1:
            self._ordinary(0, data[0], now_ms, notify)
        elif data.startswith(b"\x6e\x0c"):
            if (
                self.active
                or "light" not in self.capabilities
                or len(data) != 10
                or data[2] != 255
                or data[5:7] != b"\x6e\x0d"
                or not _valid(data[:5])
                or not _valid(data[5:])
            ):
                raise ValueError("invalid paired RGB write")
            self.rgb = data[3:4] + data[7:9]
            if self.app in {"awmotion", "flexx_link", "flexx_motion"}:
                notify(self.rx, _frame(bytes.fromhex("6e200b04010200") + self.rgb))
        elif not _valid(data):
            raise ValueError(f"bad frame {data.hex()}")
        elif self.framed and len(data) == 5 and data[1] == 1:
            self._ordinary(data[2], data[3], now_ms, notify)
        elif self.active is not None:
            raise ValueError("control interleaved before STOP")
        elif data[1] == 0x20:
            self._extended(data, notify)
        elif len(data) == 5 and data[1] in (5, 6):
            self._countdown(data, notify)
        elif data[1] == 0x0B and len(data) == 5 and "light" in self.capabilities:
            seconds = int.from_bytes(data[2:4])
            if seconds == 0xFFFF:
                self.light_seconds = 0
            elif (
                self.product == "blue"
                and seconds in range(1800, 28801, 2700)
                or 1 <= seconds <= 900
                and (seconds % 60 == 0 or self.app in {"dreamsense", "awmotion", "likimio"})
            ):
                self.light_seconds = seconds
            else:
                raise ValueError("invalid light duration")
        else:
            raise ValueError(f"unexpected write {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if self.refusal:
            if name == "connect" and detail == _REFUSED["detail"]:
                return "Split Head requires a side byte, absent on the raw Nordic route"
            if declared and name == "button:dreamsense_refresh_alarms" and detail == _CAPABILITY:
                return "A refused connection cannot report clock support"
            if name == "sync_clock" and detail == _PRODUCT:
                return "Clock support is only known on an accepted connection"
            if (
                detail == "The bed connection or selected product changed. Try the action again."
                and (name in (_RAW_SPLIT_CONTROLS if declared else _RAW_SPLIT_PROBES))
            ):
                return "Split Head controls require a connected side-aware writer"
            return None
        if (
            self.lose_clock
            and self.lost
            and "clock" not in self.capabilities
            and name == "alarm:without_clock"
            and declared
            and detail == _CAPABILITY
        ):
            return "The new connection has not reported clock support"
        if (
            self.app == "likimio"
            and self.product == "ABM10"
            and self.silent
            and declared
            and name == "light:without_reply"
            and detail == _CAPABILITY
        ):
            return "ABM10 requires a light capability reply for the dedicated off command"
        if (
            self.app == "flexx_link"
            and name in {"set_alarm:True", "set_alarm:False"}
            and detail == _ALARM_NUMBER
        ):
            return "The app only changes an alarm that is in the bed's own list"
        if declared:
            return None
        if name == "sync_clock" and not self.feature.sync:
            if detail == (_CAPABILITY if self.app == "muuegm" else _PRODUCT):
                return "No clock sync on this product"
        if detail != _PRODUCT:
            return None
        if name in {"head_up", "head_down", "back_up", "back_down"} and self.product in {
            "BYRN",
            "no_product",
        }:
            return "No head movement on this product"
        if name in {"legs_up", "legs_down", "feet_up", "feet_down"} and 0x26 not in self.keys:
            return "No foot movement on this product"
        if name == "preset_flat" and 0x31 not in self.keys:
            return "No reset key on this product"
        if name in {"memory_recall_1", "memory_program_1"} and 0x2E not in self.keys:
            return "No memory 1 on this product"
        if (
            name == "lights_toggle"
            and self.app in {"flexx_motion", "muuegm", "nordic_ergo"}
            and 0x3C not in self.keys
        ):
            return "No bed light toggle on this product"
        return None


def _alarm_call(
    bed: _Bed,
    enabled: bool,
    *,
    hour: int = 0,
    minute: int = 0,
    wake: str = "none",
    weekdays: bool = False,
) -> Description:
    repeat = bed.feature.repeat
    request = {
        "alarm": {
            "reference_time": "local_start",
            "record_identity": None,
            "enabled": enabled,
            "hour": hour,
            "minute": minute,
            "wake_action": wake,
            "confirm_custom_position": wake == "memory_1",
            "weekdays": [0, 1, 2, 3, 4] if weekdays else [],
            "slot": 1,
            "slot_provided": not (
                enabled and repeat and bed.app in {"dreamsense", "flexx_link"}
            ),
        }
    }
    save = method("configure_alarm", request)
    if repeat:
        save["bind"] = "alarm_record_identity"
    return steps(method("check_alarm", request), save)


def _alarms(bed: _Bed) -> dict[str, Description]:
    if bed.feature.repeat:
        extra = {
            "alarm:enable": _alarm_call(
                bed, True, hour=7, minute=30, wake="zero_g", weekdays=bed.app != "dreamsense"
            )
        }
        if bed.app == "dreamsense" and bed.product == "ABF07":
            extra["alarm:next_slot"] = _alarm_call(
                bed, True, hour=22, minute=45, wake="memory_1", weekdays=True
            )
        if bed.app == "flexx_motion":
            extra["alarm:enable:read"] = method("query_alarms")
        extra["alarm:disable"] = _alarm_call(bed, False)
        if bed.app == "flexx_motion":
            extra["alarm:disable:read"] = method("query_alarms")
        return extra
    if not bed.feature.single:
        return {}
    # Preserve the shared plan's naive wall-time calls on AFEG200.
    # Repeat those same targets with the aware local start used by the service.
    hour, minute, wake = {
        "AFEG200": (8, 4, "memory_1"),
        "blue": (8, 4, "zero_g"),
        "HC800": (4, 4, "zero_g"),
        "SN300": (8, 4, "tv"),
    }.get(bed.product, (2, 30, "zero_g"))  # Tomorrow in UTC, today in Kathmandu.
    return {
        "alarm:enable": _alarm_call(bed, True, hour=hour, minute=minute, wake=wake),
        "alarm:disable": _alarm_call(bed, False),
    }


def _right_side(bed: _Bed) -> dict[str, Description]:
    # The existing selector ends on right. Exercise each available direction
    # and distinguish side-addressed keys from the physical light controls.
    if not (bed.framed and bed.feature.side):
        return {}
    buttons = {
        0x25: "HeadDown",
        0x26: "FootUp",
        0x27: "FootDown",
        0x29: "HeadAndFootUp",
        0x2A: "HeadAndFootDown",
        0x3F: "LumberUp",
        0x40: "LumberDown",
    }
    if bed.app != "flexx_link":
        buttons.update(
            {
                0x31: "MotorReset",
                0x3C: "BedLight",
                0x50: "LightBoard",
                0xBC: "SyncOn",
                0x34: "MassageInstensityStrengthen",
                0x48: "MassageModeChange",
                0x4C: "MassageHeadInstensityStrengthen",
                0x4E: "MassageFootInstensityStrengthen",
                0x5E: "MassageModeAllOff",
                0x6F: "MassageSwitch",
                0x2E: "MemoryPosition1",
                0x2B: "save_MemoryPosition1",
                0x2F: "MemoryPosition2",
                0x2C: "save_MemoryPosition2",
                0x45: "ZeroGravity",
                0x66: "save_ZeroGravity",
                0x46: "AntiSnoring",
                0x69: "save_AntiSnoring",
                0x58: "TVPosition",
                0x64: "save_TVPosition",
                0x59: "LoungePosition",
                0x65: "save_LoungePosition",
                0x86: "CoaxingSleepMode",
            }
        )
    if bed.app == "xpbase":
        del buttons[0x2E]  # Shared memory recall, not a catalog button.
        buttons.update({
            0xD9: "ControlBoxLock", 0x84: "xpbase_lock_long",
            0xD2: "MusicPreviousSong", 0xD3: "MusicNextSong",
            0xD4: "MusicVolumuUp", 0xD5: "MusicVolumuDown",
            0xD6: "MusicShakeMode", 0xD7: "MusicPausePlay",
            0xD8: "MusicBlueToothSwitch", 0xC4: "MusicSwitchSoundTrack",
        })
    extra = {f"right:{name}": press(name) for code, name in buttons.items() if code in bed.keys}
    if bed.app == "xpbase":
        extra["right:memory"] = method("preset_memory", 1)
    if bed.app != "flexx_link":
        for minutes in (10, 20, 30):
            extra[f"right:timer:{minutes}"] = method("set_massage_timer", minutes)
        if bed.feature.light and bed.app != "xpbase":
            extra["right:close_light"] = method("close_light")
    return extra


def build(route: Route) -> Recipe | None:
    app, product = route.bed_type, route.variant
    if not product or product not in _CATALOGS.get(app, {}):
        return None
    if (
        route.entry_data.get("bed_type", app) != app
        or route.entry_data.get("protocol_variant", product) != product
        or (app == "dreamsense" and route.entry_data.get("product_type", product) != product)
    ):
        return None
    services = route.layout.get("services", {})
    if len(services) != 1 or (service := next(iter(services))) not in _ENDPOINTS:
        return None
    tx, rx = _ENDPOINTS[service]
    props = route.layout.get("properties", {})
    if (
        services[service] != [tx, rx]
        or "write" not in props.get(tx, ())
        or "notify" not in props.get(rx, ())
    ):
        return None
    options = route.receiver_options
    bed = _Bed(
        app,
        product,
        service,
        silent=options.get("silent", False),
        lose_clock=options.get("lose_clock", False),
    )
    if bed.refusal:
        return Recipe(bed)
    if product == "no_product":
        return Recipe(
            bed, finite=FiniteProbe(press("likimio_cancel_alarm"), 120, 45, cancel_only=True)
        )
    extra = _right_side(bed)
    if app == "likimio" and bed.silent:
        extra["light:without_reply"] = method("close_light")
    elif bed.feature.light and app != "flexx_motion":
        color = {"likimio": (255, 0, 17), "dreamsense": (1, 2, 3)}.get(app, (18, 52, 86))
        extra["light:rgb"] = method(
            "light_settings", seconds=60 if app == "awmotion" else 300, color=color
        )
    if bed.feature.music and app != "flexx_link":
        extra["speaker:controls"] = steps(
            *(
                method("music", "music_" + key)
                for key in ("previous", "next", "volume_down", "volume_up")
            ),
            method("set_music_bluetooth", False),
            method("set_music_bluetooth", True),
        )
    extra.update(_alarms(bed))
    control = "FootBoxUp" if product == "BYRN" else "HeadUp"
    loss = bed.lose_clock or options.get("link_loss", False)
    if loss:
        extra["fault:link_loss"] = method("hold_control", control, 1000)
        extra["motion:reconnected"] = method("hold_control", control, 1200)
        if bed.lose_clock:
            extra["alarm:without_clock"] = press("dreamsense_refresh_alarms")
    observe: dict[str, tuple[str, ...]] = {}
    monitor = app == "flexx_link" and options.get("monitor_motion", False)
    if app == "flexx_link":
        if bed.feature.light:
            observe["light:rgb"] = ("observations",)
        if not monitor:
            observe["lease:expire"] = observe["lease:stop"] = ("motor_feedback",)
        if loss:
            observe["motion:reconnected"] = ("motor_feedback",)
    return Recipe(
        bed,
        lease_control=control,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=150 if loss else None,
        observe_after_notify=("motor_feedback",) if monitor else (),
        observe_after=observe,
    )
