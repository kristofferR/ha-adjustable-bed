"""BedTech 8.1.0 and Bed Tech Classic 2.8.3, including A1-A3.

The five-byte app models are write-only. The old unselected route follows the separate
BedTech compatibility table in docs/beds/richmat.md. Classic uses the frozen
startup sequences, model maps, parser and command templates. Classic GATT
properties, reply timing, initial state and travel are synthetic.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from scripts.wire_calls import Description, cover, method, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("bedtech", "bedtech_classic")
_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_W1 = "d44bc439-abfd-45a2-b575-925416129600"
_P2 = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_P2_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_P2_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_R1 = "d44bc439-abfd-45a2-b575-925416129601"
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_G6_SERVICE = "2320567c-05cf-6eb4-c341-772851827e1b"
_G6 = "26f66991-68ee-c2be-444d-b95c3f2dc38a"


def _sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 0xFF])


# The second FH bank is for head motion and head massage.
_PRESETS = "31 45 46"
_MASSAGE = "3c 48 4c 4d 4e 4f 5d 5f 63"
_PRIMARY = {
    "bt2000": _PRESETS,
    "bt2500": f"{_PRESETS} 4c 4d 5d 5e",
    "bt3000": f"{_PRESETS} {_MASSAGE} 58",
    "bt3000fh": f"{_PRESETS} {_MASSAGE} 58 5e",
    "bt6500": f"{_PRESETS} {_MASSAGE} 3f 40 41 42 5e",
    "btx4": "31 45",
    "btx4fh": "31 45",
    "btx5": f"{_PRESETS} {_MASSAGE}",
    "btx5fh": f"{_PRESETS} {_MASSAGE}",
    "auto": "29 2a 31 3c 45 46 48 4c 4e 58 5d 5e 65 75",
}
_SECONDARY = {"bt3000fh": "24 25 4c 4d", "btx4fh": "24 25", "btx5fh": "24 25 4c 4d"}
_REPEATING = bytes.fromhex("24 25 26 27 29 2a 3f 40 41 42")


class BedTech:
    loss_deadline_ms = 7

    def __init__(self, model: str) -> None:
        self.model = model
        self.banks = (
            bytes.fromhex("24 25 26 27 2b 2c 2e 2f " + _PRIMARY[model]),
            bytes.fromhex(_SECONDARY.get(model, "")),
        )
        self.refresh: dict[int, tuple[bytes, int]] = {}

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        legacy = self.model == "auto"
        if action in ("before", "disconnect"):
            if legacy and self.refresh and action == "before":
                raise ValueError("unreleased legacy BedTech movement")
            self.refresh.clear()
            return b""
        if (
            action != "write"
            or uuid != _W1
            or len(data) != 5
            or data[:2] != b"\x6e\x01"
            or data[2] > 1
            # 6E lets go of the key that ended a position. The app sends none.
            or data[3] not in self.banks[data[2]] and (legacy or data[3] != 0x6E)
            or _sum(data[:4]) != data
        ):
            raise ValueError(f"bad BedTech {self.model} command {data.hex()}")
        if data[3] == (0x5E if legacy else 0x6E):
            self.refresh.clear()
        elif data[3] in _REPEATING:
            bank = data[2]
            previous = self.refresh.get(bank)
            if previous and (data != previous[0] or now_ms - previous[1] not in (100, 107)):
                raise ValueError("BedTech refresh changed key or cadence")
            self.refresh[bank] = (data, now_ms)
        elif self.refresh:
            raise ValueError("BedTech changed key while refreshing")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if (
            self.model == "bt3000fh"
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GATT link lost during write")
        ):
            return "The link dropped during the right head command"
        if (
            self.model in _SECONDARY
            and name == "app:connectionTest:right"
            and error == "ValueError"
            and detail
            == "The connection test raises the left head. Target the left side or the whole bed"
        ):
            return "A right-only request cannot run the first-head connection test"
        if error == "unsupported" and not detail:
            if self.model == "bt2500" and name == "app:lightToggle":
                return "The BT2500 light button has no command"
        return None


class BT9000:
    """Model the status request and independently validate the observed command shapes."""

    _MOVEMENT = frozenset(bytes.fromhex(key) for key in (
        "00000001", "00000002", "00000004", "00000008", "00000400", "00000800",
        "00000010", "00000020", "00000040", "00000080", "00000100", "00000200",
        "00000140", "00000280", "00000c0c",
    ))
    _KEYS = frozenset(bytes.fromhex(key) for key in (
        "08000000", "00001000", "00008000", "0000003c", "00000303", "00000c03",
        "00080000", "00020000", "0000000f", "000000c3", "00000033",
    ))

    def __init__(self) -> None:
        self.subscribed = False
        self.last_motion: tuple[bytes, int] | None = None
        # Minimum-length status with unequal levels and color channels.
        self.status = bytearray.fromhex("ee d0 01 00 06 07 08 64 03 2d 17 5a 00 00 00 00 01")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.last_motion = None
            return b""
        if action == "disconnect":
            self.subscribed = False
            self.last_motion = None
            return b""
        if action == "subscribe" and uuid == _P2_NOTIFY:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _P2_WRITE:
            raise ValueError("invalid BT9000 endpoint")
        if data == b"\xee\xd0\x01\x00\xc0":
            if self.subscribed:
                notify(_P2_NOTIFY, bytes(self.status[:16]))
                notify(_P2_NOTIFY, bytes(self.status))
            return b""
        if len(data) != 9 or data[0] != 0xEE or data[2] != 5 or data[7:] != b"\x00\xc0":
            raise ValueError("invalid BT9000 frame")
        if data[1] == 1 and (key := data[3:7]) in self._MOVEMENT:
            previous = self.last_motion
            if previous and (key != previous[0] or now_ms - previous[1] not in (100, 107)):
                raise ValueError("invalid BT9000 refresh")
            self.last_motion = (key, now_ms)
        elif data[1] == 1 and data[3:7] in self._KEYS:
            pass
        elif data[1:4] == b"\x02\x05\x05":
            self.status[4:7] = data[4:7]
        elif data[1:4] == b"\x02\x05\x0a" and data[5:7] == b"\x00\x00":
            self.status[7], self.status[16] = data[4], int(data[4] > 0)
        elif data[1:4] == b"\x02\x05\x0b" and data[4] in (1, 2, 3) and data[6] == 0:
            self.status[8 + data[4]] = data[5]
        elif not (data[1] == 2 and data[3] in (6, 8) and data[4] in (5, 6) and data[5:7] == b"\x00\x00"):
            raise ValueError("invalid BT9000 key")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def _bt9000() -> Recipe:
    return Recipe(
        BT9000(),
        extra={
            "app:connectionTest": method("app_action", "connectionTest"),
            **{
                f"speaker:{action}": {"entity": "media_player", "key": "speaker", "action": action}
                for action in ("previous", "next")
            },
            "speaker:set_volume": {
                "entity": "media_player", "key": "speaker", "action": "set_volume", "value": 50,
            },
        },
        renew=(1200, 800),
        stop_ms=1375,
    )


def _side(side: str, action: str) -> Description:
    return {**method("app_action", action), "side": side}


def _app(model: str) -> Recipe:
    bed = BedTech(model)
    if model == "auto":
        return Recipe(bed, finite=FiniteProbe(cover("back", "open"), 375, 245))
    extra = {"app:connectionTest": method("app_action", "connectionTest")}
    if model == "bt2500":
        extra["app:lightToggle"] = method("app_action", "lightToggle")
    if model in _SECONDARY:
        extra["app:connectionTest:right"] = _side("right", "connectionTest")
        for action in ("headUp", "headDown"):
            extra[f"left:{action}"] = _side("left", action)
        right = [
            "headUp",
            "headDown",
            "footUp",
            "memory1Save",
            "memory1",
            "presetFlat",
            "presetZeroG",
        ]
        if model != "btx4fh":
            right += [
                "headMassageUp",
                "headMassageDown",
                "lightToggle",
                "presetTV" if model == "bt3000fh" else "presetAntiSnore",
            ]
        extra.update({f"right:{action}": _side("right", action) for action in right})
        extra["both:headDown"] = _side("both", "headDown")
        extra["both:stopAfterFlat"] = steps(
            method("preset_flat"), {**method("stop_all"), "side": "both"},
        )
        extra["unscoped:stopAfterFlat"] = steps(method("preset_flat"), method("stop_all"))
    if model == "bt3000fh":
        extra["fault:link_loss"] = _side("right", "headUp")
        extra["probe:after_reconnect"] = _side("right", "headUp")
    return Recipe(
        bed,
        extra=extra,
        renew=(1200, 800),
        loss_after_ms=3 if model == "bt3000fh" else None,
    )


# Classic additional KEEP and ONCE keys. GARM includes the four speaker keys.
# CFRM's reported light lock has no corresponding c0 writer.
_KEYS = {
    "3i": ("", "31 45 66 2e 2b 2f 2c 30 2d b2 b3 f4 f5 62"),
    "aerm": ("3f 40", "23 31 3c 58 64 45 66 46 69 2e 2b 2f 2c 91 92 5f 63 61 5e"),
    "cerm": ("29 2a 31", "58 64 45 66 46 2e 2b 2f 2c"),
    "cfrm": ("3f 40 41 42 71 72", "31 3c 46 69 45 66 2e 2b 4c 4e 48 5f 63 61 5e 84"),
    "garm": ("3f 40 41 42 71 72", "31 3c 2e 2b 4c 4e 48 5f 63 61 5e d4 d5 d6 d8 84 75"),
    "kjrm": ("", "31 3c 45 66 46 69 58 64 2e 2b 2f 2c"),
    "ktrm": ("", ""),
}
_INIT = (
    "6e9a000008",
    "6e02010071",
    "6e08010178",
    "6e0a000179",
    "6e1a000088",
    "5e1a000179",
    "5e1b00017a",
    "6e2100008f",
)
_VERSION_1 = (
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
)
_COUNTDOWN = ("garm", "cfrm", "3i")
_QUERY = "6e2008050100009c"


class Classic:
    loss_deadline_ms = 127  # 7 ms interrupted write, then the 120 ms release delay.

    def __init__(self, model: str, mode: int, options: Mapping[str, Any]) -> None:
        self.model = model
        self.mode = mode
        self.options = options
        self.advanced = options.get("version") == 1
        self.tx, self.rx = (_W1, _R1) if model == "kjrm" else (_TX, _RX)
        keep, once = _KEYS[model]
        self.keep = bytes.fromhex("24 25 26 27 " + keep)
        self.keys = self.keep + bytes.fromhex(once)
        self.init = _INIT + (_VERSION_1 if self.advanced else ("6e9ac000c8",))
        self.record: bytes | None = None
        if model == "kjrm":
            # No startup records. The first explicit refresh supplies the live slot.
            self.init += (_QUERY,)
            self.record = bytes.fromhex(options.get("calendar_record", "")) or None
        self.stage = -1
        self.lock_due = False
        self.pressed: int | None = None
        self.last_ms = 0
        self.angles = (
            dict(zip((0x30, 0x34), options.get("angles", (0, 0)), strict=True))
            if self.advanced
            else {}
        )
        self.led = True
        self.low: int | None = None
        self.await_seconds = False
        self.await_calendar = False

    def _setup(self, frame: str, notify: Notify) -> None:
        if self.init[self.stage] != frame:
            raise ValueError(f"expected {self.init[self.stage]} at Classic startup, got {frame}")
        self.stage += 1
        if frame == "6e9a000008" and self.advanced:
            notify(self.rx, bytes.fromhex("6e900001ff"))
        elif frame == "6e08010178":
            notify(self.rx, bytes.fromhex("6e09010078"))
        elif frame == "6e0a000179" and self.led:
            notify(self.rx, bytes.fromhex("6e0e00037f"))
            self.lock_due = self.model == "cfrm" and "light_lock" in self.options
        elif frame == "6e2100008f" and self.model == "cfrm":
            notify(self.rx, bytes.fromhex("6e214500d4"))
        elif frame == "6e9ac000c8":
            notify(self.rx, bytes.fromhex("6e90c101c0"))
        elif frame in ("6e9a300139", "6e9a30023a"):
            self._angle(0x30 if frame == "6e9a300139" else 0x34, notify)

    def _angle(self, axis: int, notify: Notify) -> None:
        notify(self.rx, _sum(bytes((0x6E, 0x90, axis, self.angles[axis]))))

    def _key(self, mode: int, key: int, now: int, notify: Notify) -> None:
        if mode != self.mode or (key != 0x6E and key not in self.keys):
            raise ValueError("wrong Classic key or transmit mode")
        if self.pressed is not None:
            if key == 0x6E and now - self.last_ms < 120:
                raise ValueError("early Classic END")
            if key != 0x6E and (
                key not in self.keep or self.pressed != key or now - self.last_ms != 100
            ):
                raise ValueError("changed Classic key or cadence before END")
            if self.advanced:
                # Synthetic 10 degrees/s during a press. Sample on release.
                for axis, up, limit in ((0x30, 0x24, 58), (0x34, 0x26, 42)):
                    if self.pressed in (up, up + 1, 0x29, 0x2A, 0x31):
                        step = (now - self.last_ms) // 100
                        delta = step if self.pressed in (up, 0x29) else -step
                        self.angles[axis] = min(limit, max(0, self.angles[axis] + delta))
                        if key == 0x6E:
                            self._angle(axis, notify)
        self.last_ms = now
        self.pressed = None if key in (0x6E, 0x84) else key

    def _calendar(self, data: bytes, notify: Notify) -> None:
        if len(data) != data[2]:
            raise ValueError("bad calendar length")
        if self.await_calendar:
            if data[2:6] != b"\x0d\x08\x03\x01":
                raise ValueError("calendar must follow epoch")
            self.await_calendar = False
        elif data.hex() == _QUERY:
            if self.record is not None:
                notify(self.rx, bytes.fromhex("6e2000050102") + self.record)
        elif data[2:6] == b"\x0c\x08\x02\x01":
            self.await_calendar = True
        elif data[2:6] == b"\x0d\x05\x01\x01" and self.record and data[6:8] == self.record[:2]:
            self.record = data[6:-1]
        elif data[2:6] == b"\x08\x05\x02\x01" and self.record and data[6] == self.record[0]:
            self.record = None
        else:
            raise ValueError("unknown Classic calendar operation or slot")

    def _control(self, data: bytes, now: int, notify: Notify) -> None:
        frame = data.hex()
        if self.model == "kjrm" and data.startswith(b"\x6e\x20"):
            self._calendar(data, notify)
            return
        if len(data) != 5 or data[0] != 0x6E:
            raise ValueError(f"unexpected Classic control {frame}")
        _, kind, a, b, _ = data
        if self.low is not None:
            minutes = a << 8 | self.low
            if kind != 6 or minutes > 1440 or b != (0x2E if minutes else 0):
                raise ValueError("invalid countdown completion")
            self.low = None
            notify(self.rx, bytes.fromhex("6e07010177" if b else "6e07010278"))
        elif self.await_seconds:
            if kind != 0x14 or a >= 60 or b != 0xFF:
                raise ValueError("bad Classic clock seconds")
            self.await_seconds = False
        elif kind == 1:
            self._key(a, b, now, notify)
        elif kind == 5 and not b and (self.model in _COUNTDOWN or self.advanced and not self.led):
            self.low = a
        elif self.advanced and not self.led and kind == 0x13 and a < 24 and b < 60:
            self.await_seconds = True
        elif self.advanced and kind == 0x88 and a in self.angles and b <= (58 if a == 0x30 else 42):
            self.angles[a] = b
            self._angle(a, notify)
        elif frame in ("6e88c210c8", "6e88c220d8") and not self.advanced:
            notify(self.rx, _sum(bytes((0x6E, 0x90, 0xC2, b))))
        elif kind == 0x13 and a == self.mode and b in (0, 0x45, 0x46):
            if self.model == "cfrm":
                reply = _sum(bytes((0x6E, 0x23, b, 0x21)))
                if b == 0x46 and self.options.get("fragment_snore"):
                    notify(self.rx, reply[:2])
                    reply = reply[2:]
                notify(self.rx, reply)
            elif self.model == "garm" and b != 0x45:
                notify(self.rx, bytes.fromhex("6e07010177" if b else "6e07010278"))
            else:
                raise ValueError("unsupported Classic snore position")
        elif kind == 0x0B and self.led and self.model in ("garm", "cfrm", "cerm"):
            if frame not in ("6e0bffff77", "6e0b038400" if self.model == "garm" else "6e0b012ca6"):
                raise ValueError("unsupported Classic timer")
        else:
            raise ValueError(f"unexpected Classic control {frame}")

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.stage = -1
            self.lock_due = False
            self.low = self.pressed = None
            self.await_seconds = self.await_calendar = False
            self.led = self.options.get("led_on_reconnect", True)
        elif action == "subscribe" and uuid == self.rx and self.stage == -1:
            self.stage = 0
        elif action == "before":
            if (
                self.stage != len(self.init)
                or self.pressed is not None
                or self.low is not None
                or self.await_calendar
                or self.await_seconds
            ):
                raise ValueError("unfinished Classic exchange")
            if self.lock_due:
                # The light page starts consuming these reports after discovery.
                self.lock_due = False
                notify(
                    self.rx,
                    bytes.fromhex("6e23000a9b" if self.options["light_lock"] else "6e23010a9c"),
                )
        elif action != "write" or uuid != self.tx or self.stage < 0:
            raise ValueError("unexpected Classic endpoint or missing subscription")
        elif self.stage < len(self.init):
            self._setup(data.hex(), notify)
        elif self.pressed is not None and not data.startswith(b"\x6e\x01"):
            raise ValueError("missing Classic END")
        elif self.await_calendar and not data.startswith(b"\x6e\x20"):
            raise ValueError("missing Classic calendar")
        elif (
            self.led and data.startswith(b"\x6e\x0c\xff") and self.model in ("garm", "cfrm", "cerm")
        ):
            if (
                len(data) != 10
                or data[5:7] != b"\x6e\x0d"
                or (data != _sum(data[:4]) + _sum(data[5:9]))
            ):
                raise ValueError("invalid Classic RGB pair")
        elif len(data) < 5 or data != _sum(data[:-1]):
            raise ValueError("invalid Classic checksum")
        else:
            self._control(data, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "sync_clock"
            and not declared
            and self.model != "kjrm"
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed has no clock to set."
        ):
            return "This Classic page offers no clock synchronization"
        if (
            name == "fault:link_loss"
            and declared
            and self.advanced
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The link dropped before the first press was delivered"
        return None


def _alarm(enabled: bool, *, calendar: bool) -> Description:
    request = {
        "alarm": {
            "enabled": enabled,
            "hour": 7 if enabled else 0,
            "minute": 30 if enabled else 0,
            "weekdays": [0, 6] if calendar and enabled else [],
            "slot": 2 if calendar else 1,
            "wake_action": "memory_1" if enabled else "none",
            "record_identity": None,
            "reference_time": "local_start",
        }
    }
    write = method("configure_alarm", request)
    if calendar:
        return steps(method("check_alarm", request), {**write, "bind": "alarm_record_identity"})
    return write


def _classic(bed: Classic) -> Recipe:
    model = bed.model
    extra: dict[str, Description] = {}
    if model == "garm":
        extra["light:rgb"] = method("set_light_color", (0x12, 0x34, 0x56))
    if model in _COUNTDOWN or model == "kjrm":
        extra["alarm:enable"] = _alarm(True, calendar=model == "kjrm")
        extra["alarm:disable"] = _alarm(False, calendar=model == "kjrm")
    if model == "kjrm":
        extra["alarm:delete"] = method("delete_alarm", 2)
    if bed.advanced:
        extra["angle:back_30"] = method("set_angle", 0, 30)
        extra["fault:link_loss"] = method("move_head_up")
        extra["probe:after_reconnect"] = method("move_head_up")
        # VER1 keeps the last capability reply. Without LED the alarm page survives.
        if not bed.options.get("led_on_reconnect", True):
            extra["clock:after_reconnect"] = method("sync_clock")
            extra["alarm:enable"] = _alarm(True, calendar=False)
            extra["alarm:disable"] = _alarm(False, calendar=False)
    return Recipe(
        bed,
        extra=extra,
        renew=(1200, 800),
        lease_control="mh_25" if bed.advanced else "mh_24",
        loss_after_ms=3 if bed.advanced else None,
    )


def _fa(body: bytes) -> bytes:
    crc = 0
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    return bytes((0xFA, len(body) + 1, crc)) + body


class _Compatibility:
    """Only the existing G6 clock, attributes and intervention settings."""

    def __init__(self, selected: bool) -> None:
        self.selected = selected
        self.subscribed = False

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "before":
            return b""
        if action == "subscribe" and uuid == _G6:
            self.subscribed = True
            notify(uuid, _fa(b'\x12{"SDMode":2,"SDModeSet":2,"LI":1,"RI":0}'))
        elif action != "write" or uuid != _G6 or not self.subscribed or data != _fa(data[3:]):
            raise ValueError("bad G6 exchange")
        elif data.hex() in ("fa0330a512", "fa025e01") or (len(data) == 8 and data[3] == 5):
            pass
        elif (
            self.selected
            and len(data) == 7
            and data[3:5] == b"\x14\x01"
            and ((data[5] in (1, 2) and data[6] in (0, 1)) or (data[5] == 3 and data[6] in (1, 2)))
        ):
            notify(uuid, _fa(b"\xa5\x14" + data[5:]))
        else:
            raise ValueError("unexpected G6 operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "head_up" and not declared and error == "unsupported" and not detail:
            return "This compatibility route has no motor"
        if (
            not self.selected
            and declared
            and error == "ValueError"
            and detail == "Select the physical sleep receiver before changing its settings"
            and name
            in {
                "select:ruf_richmat_sleep_mode=single",
                "select:ruf_richmat_sleep_mode=double",
                "switch:ruf_richmat_sleep_left_intervention=on",
                "switch:ruf_richmat_sleep_left_intervention=off",
                "switch:ruf_richmat_sleep_right_intervention=on",
                "switch:ruf_richmat_sleep_right_intervention=off",
            }
        ):
            return "No physical receiver selected for this setting"
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services")
    properties = route.layout.get("properties")
    if route.bed_type == "bedtech":
        model = route.variant or "auto"
        if (
            model == "bt9000"
            and services == {_P2: [_P2_WRITE, _P2_NOTIFY]}
            and properties == {_P2_WRITE: ["write", "write-without-response"], _P2_NOTIFY: ["notify"]}
        ):
            return _bt9000()
        states = ["write"] if model == "auto" else ["write", "write-without-response"]
        if model in _PRIMARY and services == {_FEE9: [_W1]} and properties == {_W1: states}:
            return _app(model)
        return None
    if route.bed_type != "bedtech_classic":
        return None
    if route.variant == "sleep":
        if services == {_G6_SERVICE: [_G6]} and properties == {_G6: ["write", "notify"]}:
            return Recipe(_Compatibility(bool(route.entry_data.get("address"))), blocked_hold=True)
        return None
    selection = route.entry_data.get("capabilities", {}).get("richmat_mh", {})
    model, mode = selection.get("model"), selection.get("transmit_mode")
    if (
        model not in _KEYS
        or selection.get("app") != "bedtech_classic"
        or route.variant != f"model_{model}"
        or mode not in ((0, 2) if model == "cfrm" else (0,))
        or selection.get("group_type") != ("GROUP_SYNC" if model == "3i" else None)
    ):
        return None
    if model == "kjrm":
        if services != {_FEE9: [_W1, _R1]} or properties != {
            _W1: ["write-without-response"],
            _R1: ["notify"],
        }:
            return None
    elif services != {_UART: [_TX, _RX]} or properties != {_TX: ["write"], _RX: ["notify"]}:
        return None
    advanced = route.receiver_options.get("version") == 1
    if advanced != (model == "cerm"):
        return None
    return _classic(Classic(model, mode, route.receiver_options))
