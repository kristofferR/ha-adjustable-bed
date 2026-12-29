"""Bed remotes in the RUF Motor2 1.1.9 P1 action and parser vectors,
AMERICANSTAR 1.0.0 V01/V06, TX 1.0.0 S000/S001/S008, Bailey 2.1.21 S01/S08
(revised waist reachability) and W.Silver 1.1.19 control and session tables
(including the scoped restoration correction).

Only Bailey and AMERICANSTAR 2i with a version 0002 reply expose Map2 controls.
RUF always uses its six-key remote, including on its 0001 and 0002 sessions.
Names, properties, capabilities, initial values, diagnostic results, feedback
timing and link loss are synthetic. Map2 samples advance one unit per delivered
KEEP refresh and reach absolute targets immediately. No normal-mattress
restoration or separate sleep receiver is involved.
"""

from __future__ import annotations

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import Description, cover, method, set_value

_RUF = "ruf_betten"
_BAILEY = "bailey_bed_control"
_STAR = "richmat_americanstar"
_TX = "richmat_tx"
_SILVER = "wsilver_products"
BED_TYPES = (_RUF, _BAILEY, _STAR, _TX, _SILVER)

# The two captured layouts expose N1 first or W1 alone.
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_ROLES = {
    _N1: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    _W1: ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),
}
_VERSION = "6e9a000008"
_EXIT = "6e02010071"
_ALARM = "6e08010178"
_WAIST = "5e1b00017a"
_DETECTION = "6e9ac000c8"
_MUSIC = "6e15010185"
_START = (
    _VERSION,
    _EXIT,
    _ALARM,
    "6e0a000179",
    "6e1a000088",
    "5e1a000179",
    _WAIST,
    "6e2100008f",
    "6e22000090",
    _DETECTION,
)
_ANGLES = "6e2008010300009a"
_MAP2 = (
    _VERSION,
    "6e9a100018",
    "6e9a300139",
    "6e9aa000a8",
    _ALARM,
    _ANGLES,
    "6e2008010500009c",
    "6e20080b020000a3",
    "6e20080201000099",
)
_RUF_VERSION_ONE = (
    *_START[:-1],
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
    _MUSIC,
)
_STARTUP = {
    _RUF: (*_START, _MUSIC),
    _BAILEY: (*_START, _MUSIC),
    _STAR: (*_START, _MUSIC),
    _TX: _START,
    _SILVER: (_VERSION, _EXIT, _DETECTION),
}

# KEEP interval (ms), KEEP and ONCE keys. Both 2i maps keep the same remote keys.
_HEAD_FEET = bytes.fromhex("24 25 26 27")
_BOTH = bytes.fromhex("24 25 26 27 29 2a")
_KEYS = {
    (_RUF, "bqrm"): (150, _BOTH, b""),
    (_BAILEY, "2i"): (80, _HEAD_FEET, bytes.fromhex("2b 2e 31")),
    (_BAILEY, "j2rm"): (
        80,
        _HEAD_FEET,
        bytes.fromhex("2b 2c 2e 2f 31 39 3c 45 46 48 4c 4e 58 59 5e 5f 61 63 64 65 66 69"),
    ),
    (_STAR, "2i"): (100, _HEAD_FEET, bytes.fromhex("2b 2e 31")),
    (_STAR, "karm"): (100, _HEAD_FEET, bytes.fromhex("2b 2e 31 3c 45 46 66 69")),
    (_TX, "3i"): (100, _HEAD_FEET, bytes.fromhex("2b 2c 2d 2e 2f 30 31 45 62 66 b2 b3 f4 f5")),
    (_TX, "ldrm"): (
        100,
        bytes.fromhex("24 25 26 27 3f 40 41 42"),
        bytes.fromhex("2b 2e 31 3c 46 48 4c 4e 50 5e 5f 61 63 69"),
    ),
    (_SILVER, "6brm"): (100, _BOTH, b""),
    (_SILVER, "l4rm"): (100, _HEAD_FEET, bytes.fromhex("31 3c 45 46 66 69")),
}
# Matrix of receiver states covered by the selected reports and test layouts.
_OPTIONS = {
    (_RUF, "bqrm"): {"waist", "diagnostics", "ver1", "ver2"},
    (_BAILEY, "2i"): {"ver2"},
    (_BAILEY, "j2rm"): {"waist", "diagnostics"},
    (_STAR, "2i"): {"countdown", "ver2"},
    (_STAR, "karm"): {"restoring_mode", "drop_during_head"},
    (_TX, "3i"): {"countdown"},
    (_TX, "ldrm"): {"diagnostics"},
    (_SILVER, "l4rm"): {"diagnostics"},
}
_MODE = "ruf_richmat_legacy_command_mode"
_NO_MODEL = "The app has no model for this Bluetooth name; choose the model explicitly"
_RESTORING = "Home Assistant is restoring the bed's command mode. Try again in a moment."
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)


def _sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


class UnknownModel:
    """Automatic selection failed before the controller resolved any GATT roles."""

    refusal = {"error": "ValueError", "detail": _NO_MODEL}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action != "before":
            raise ValueError("unselected model cannot exchange GATT traffic")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and name == "connect" and (error, detail) == ("ValueError", _NO_MODEL):
            return "The automatic four-character lookup has no STAR model for this app."
        if (
            not declared
            and name in {"head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all"}
            and (error, detail) == ("ConnectionError", "Richmat MH write role is not resolved")
        ):
            return "No STOP can be sent before selecting a model and resolving its writer."
        return None


class Remote:
    loss_deadline_ms = 220  # Next 100 ms KARM refresh, then the 120 ms END delay.

    def __init__(self, app: str, model: str, tx: str, rx: str, options: frozenset[str]) -> None:
        self.app, self.model = app, model
        self.tx, self.rx = tx, rx
        self.interval, self.keep, self.once = _KEYS[app, model]
        self._angles = {1: 35, 2: 30} if {"ver1", "ver2"} & options else {}
        self.startup = (
            _MAP2 if "ver2" in options else _RUF_VERSION_ONE if "ver1" in options else _STARTUP[app]
        )
        self.options = options
        self._stage = -1
        self._pressed: tuple[int, int] | None = None
        self._last_ms = 0
        self._low: int | None = None
        self._lost_right = False
        self._testing = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self._stage != len(self.startup):
                raise ValueError("incomplete initialization")
            if self._pressed is not None or self._low is not None:
                raise ValueError("missing END or second countdown frame")
        elif action == "disconnect":
            self._lost_right = self._pressed == (1, 0x24)
            self._stage = -1
            self._pressed = self._low = None
            self._testing = False
        elif action == "subscribe" and uuid == self.rx and self._stage == -1:
            self._stage = 0
        elif action == "write" and uuid == self.tx and self._stage >= 0:
            if self._stage < len(self.startup):
                self._query(data.hex(), notify)
            else:
                self._control(data, now_ms, notify)
        else:
            raise ValueError("unexpected GATT role or session")
        return b""

    def _query(self, frame: str, notify: Notify) -> None:
        if frame != self.startup[self._stage]:
            raise ValueError("unexpected query order")
        self._stage += 1
        if frame == _VERSION and "ver1" in self.options:
            notify(self.rx, bytes.fromhex("6e900001ff"))
        elif frame == _VERSION and "ver2" in self.options:
            notify(self.rx, bytes.fromhex("6e900002ff"))
        elif frame == _ANGLES:
            if self.app == _RUF:
                self._report_angle(1, self._angles[1], notify)
            else:
                notify(
                    self.rx,
                    _sum(
                        bytes.fromhex("6e200d010302")
                        + bytes([1, 0, self._angles[1], 2, 0, self._angles[2]])
                    ),
                )
        elif frame == _DETECTION and self.app != _RUF and "diagnostics" in self.options:
            notify(self.rx, bytes.fromhex("6e90c101c0"))
        elif frame == _MUSIC and self.app == _RUF and "diagnostics" in self.options:
            # The alarm and split diagnostic replies arrive after music. The
            # motor-mode report then leaves a queued volume reply out of context.
            for report in (
                "6e90b1e000", "6e09010078", "6e90d1", "6e90c1", "01c0",
                "6e2008010402009d", "6e90d10200",
            ):
                notify(self.rx, bytes.fromhex(report))
        elif frame == _ALARM and "countdown" in self.options:
            notify(self.rx, bytes.fromhex("6e09010078"))
        elif frame == _WAIST and "waist" in self.options:
            # Powered, with three heat, pressure and duration pairs. Bailey also
            # accepts zero as feedback for settings its dialog cannot send.
            settings = "0500060207030800" if self.app == _BAILEY else "0501060207030801"
            notify(
                self.rx,
                _sum(bytes.fromhex("5e1b00010102020103020403" + settings + "09020a030b020203061e")),
            )

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not data or data != _sum(data[:-1]):
            raise ValueError("bad command size or checksum")
        if len(data) == 5 and data[:2] == b"\x6e\x01" and self._low is None:
            self._key(data[2], data[3], now_ms, notify)
        elif self._pressed is not None:
            raise ValueError("expected END before another command")
        elif (
            "countdown" in self.options and len(data) == 5 and data[0] == 0x6E and data[1] in (5, 6)
        ):
            self._alarm(data, notify)
        elif self._angles and self.app != _RUF and data.startswith(b"\x6e\x20"):
            if data.hex() in {"6e20090b02010000a5", "6e20090b02010001a6", "6e20090b02010002a7"}:
                return
            if (
                len(data) != 10
                or data[:6].hex() != "6e200a010301"
                or data[6] not in self._angles
                or data[7] != 0
                or data[8] > 180
            ):
                raise ValueError("invalid Map2 angle or mode")
            self._report_angle(data[6], data[8], notify)
        elif "waist" in self.options and len(data) in (5, 11) and data[:2] == b"\x5e\x03":
            self._waist(data, notify)
        elif "diagnostics" in self.options and data.hex() == "6e88c210c8" and not self._testing:
            self._testing = True
            notify(self.rx, bytes.fromhex("6e90c210d0"))
            if self.app == _RUF:
                notify(self.rx, bytes.fromhex("6e90c331f2"))
        elif "diagnostics" in self.options and data.hex() == "6e88c220d8" and self._testing:
            self._testing = False
            notify(self.rx, bytes.fromhex("6e90c220e0"))
        else:
            raise ValueError("command unavailable on this page")

    def _report_angle(self, axis: int, angle: int, notify: Notify) -> None:
        self._angles[axis] = value = min(127 if self.app == _RUF else 180, max(0, angle))
        if "ver1" in self.options:
            body = bytes([0x6E, 0x90, 0x30 | (axis << 2), value])
        elif self.app == _RUF:
            body = bytes.fromhex("6e200a010302") + bytes([axis, value, 0])
        else:
            body = bytes.fromhex("6e200a010302") + bytes([axis, 0, value])
        notify(self.rx, _sum(body))

    def _key(self, mode: int, code: int, now_ms: int, notify: Notify) -> None:
        if mode and not (
            self.model == "karm" and mode == 1 and "restoring_mode" not in self.options
        ):
            raise ValueError("unsupported command mode")
        if code == 0x6E:
            if self._pressed and mode != self._pressed[0]:
                raise ValueError("END changed sides")
            self._pressed = None
            return
        if code not in self.keep and code not in self.once:
            raise ValueError("key not offered by this remote")
        if self._pressed is not None and (
            self._pressed != (mode, code)
            or code not in self.keep
            or now_ms - self._last_ms != self.interval
        ):
            raise ValueError("invalid KEEP refresh or missing END")
        if self._angles and code in self.keep:
            axes = (1, 2) if code in (0x29, 0x2A) else (1,) if code in (0x24, 0x25) else (2,)
            delta = 1 if code in (0x24, 0x26, 0x29) else -1
            for axis in axes:
                self._report_angle(axis, self._angles[axis] + (delta if self._pressed else 0), notify)
        self._pressed, self._last_ms = (mode, code), now_ms

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if data[1] == 5 and data[3] == 0 and self._low is None:
            self._low = data[2]
            return
        if data[1] != 6 or self._low is None:
            raise ValueError("expected low minutes then high minutes and action")
        minutes = data[2] * 256 + self._low
        if not (data[3] == 0x2E and 1 <= minutes <= 1440 or data[3] == minutes == 0):
            raise ValueError("expected memory 1 or cancellation")
        self._low = None
        if self.app == _TX:
            notify(self.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))

    def _waist(self, data: bytes, notify: Notify) -> None:
        key, value = data[2:4]
        if len(data) == 5 and (
            (key == 1 and value <= 9)
            or (2 <= key <= 4 and value <= 3)
            or (5 <= key <= 10 and 1 <= value <= 3)
            or (key == 11 and 16 <= value <= 18)
        ):
            notify(self.rx, data)
        elif (
            len(data) == 11
            and key == 11
            and value in (1, 2)
            and 1 <= data[4] <= 3
            and 1 <= data[5] <= 3
            and max(data[6], data[8]) < 24
            and max(data[7], data[9]) < 60
        ):
            notify(self.rx, _sum(data[:8]))
        else:
            raise ValueError("invalid waist setting or alarm")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            "restoring_mode" in self.options
            and declared
            and name in {f"select:{_MODE}=left", f"select:{_MODE}=right"}
            and (error, detail) == ("ServiceValidationError", _RESTORING)
        ):
            return "KARM mode selection waits for Home Assistant to restore the saved mode."
        if (
            "drop_during_head" in self.options
            and self._lost_right
            and declared
            and name == "fault:link_loss"
            and (error, detail) == ("BedNotConnectedError", _DISCONNECTED)
        ):
            return "The right KARM hold lost its session before the second refresh."
        return None


def _alarm_call(enabled: bool, side: str | None = None, *, daily: bool = True) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 6 if side else 8,
                "minute": 30,
                "reference_time": "local_start",
                "record_identity": None,
                "weekdays": list(range(7)) if enabled and side and daily else [],
                "wake_action": "none" if side or not enabled else "memory_1",
                "mattress_side": side,
                "massage_intensity": 3 if side else 1,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    app, variant = route.bed_type, route.variant
    if app not in BED_TYPES or route.entry_data.get("protocol_variant", variant) != variant:
        return None
    services = route.layout.get("services", {})
    service = next((key for key in _ROLES if key in services), None)
    if service is None:
        return None
    tx, rx = _ROLES[service]
    chars = services[service]
    props = route.layout.get("properties", {})
    if (
        tx not in chars
        or rx not in chars
        or "notify" not in props.get(rx, ())
        or not {"write", "write-without-response"}.intersection(props.get(tx, ()))
    ):
        return None
    name = route.entry_data.get("ble_device_name")
    if variant in (None, "auto"):
        if app == _RUF:
            model = "bqrm"
        elif name == "STAR252201123456" and not route.receiver_options:
            return Recipe(UnknownModel())
        elif isinstance(name, str) and len(name) >= 4:
            model = name[:4].lower()
        else:
            return None
    elif variant.startswith("model_"):
        model = variant[6:]
    else:
        return None
    options = frozenset(route.receiver_options)
    if (app, model) not in _KEYS or not options <= _OPTIONS.get((app, model), set()):
        return None
    if any(value is not True for value in route.receiver_options.values()):
        return None
    drop = "drop_during_head" in options
    if (drop and "restoring_mode" in options) or (
        "ver2" in options and {"ver1", "countdown", "diagnostics", "waist"} & options
    ):
        return None

    extra = {}
    if "waist" in options:
        extra["alarm:daily_right"] = _alarm_call(True, "right")
        if "ver1" in options:
            extra["alarm:once_left"] = _alarm_call(True, "left", daily=False)
        for side in ("left", "right", "both"):
            extra[f"alarm:cancel_{side}"] = _alarm_call(False, side)
    if "countdown" in options:
        extra["alarm:memory_1"] = _alarm_call(True)
        extra["alarm:cancel"] = _alarm_call(False)
    if drop:
        extra["mode:left"] = set_value("select", _MODE, "left")
        extra["left:head"] = cover("head", "open")
        extra["mode:right"] = set_value("select", _MODE, "right")
        extra["fault:link_loss"] = cover("head", "open")
        extra["after_reconnect:head"] = cover("head", "close")
    return Recipe(
        Remote(app, model, tx, rx, options),
        renew=(1200, 800),
        lease_up=True,
        lease_setup=(
            set_value("number", "richmat_mh_back_angle", 20)
            if app != _RUF and "ver2" in options else None
        ),
        extra=extra,
        loss_after_ms=50 if drop else None,
    )
