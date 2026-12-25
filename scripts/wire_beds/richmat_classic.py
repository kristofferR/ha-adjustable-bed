"""Classic Richmat receivers from each app's frozen ANALYSIS and control tables.

LP2 2.3.25 (Aug 27 command_matrix) and SleepFunction 1.3.0 (Nov 19
catalog and SF-AUD-001/002) distinguish legacy short operands, modes and
gesture endings. Also based on AxisDrive (Hettich 3.3.6), BedSmart 1.0.7,
Dreamlab 5.1.8, Dynasty 1.0.4, Home Zone (Remedy 1.0.3), Innova 1.1.0,
Jerome 1.0.9, Luuna Rise 1.0.13, Maxprime 1.0.7, Power Cool 1.0.8,
TSS Remote 1.0.4 (rechecked full-contract), Lady Americana 1.0.2,
ACAA 1.0.4, STA 1.0.5, Zero Gravity 1.0.3, Forty Winks 1.0.1,
Milemont 1.0.4 and Superior 1.0.9 (command-bindings and RELEASE).
Dreamlab's PARTIAL seal covers the sampled paths only. Its remaining
short-press race and other layouts' selectors are outside these cases.
Avocado Eco Base 1.0.4 and CoasterSleep 1.0.10 have only proposed
replacement seals. Use the Classic Richmat apps guide and the per-app
literals in tests/fixtures/richmat_classic for those two.

Initial lamp state, installed accessories, immediate replies, Dynasty's
initial notification, link loss and travel speed are synthetic. Only
CoasterSleep FWRM reports height, in desk units. No bed angle report,
authentication handshake or clock readback is implied.
"""

from __future__ import annotations

from typing import NamedTuple

from scripts.wire_calls import Description, method, press, set_value

from . import Notify, Recipe, Route, _richmat_page_apps
from ._richmat_layouts import ALL_OFF

BED_TYPES = ("richmat_classic_apps",)


class _Link(NamedTuple):
    write: str
    notify: str
    raw: bool = False


_LP = "8ebd4f76-da9d-4b5a-a96e-8ebfbeb622e7"
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_W2 = "0000fee9-0000-1000-8000-00805f9b34bb"
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_W4 = "0000fff0-0000-1000-8000-00805f9b34fb"
_W = "d44bc439-abfd-45a2-b575-9254161296"
_LINKS = {
    _LP: _Link(_W + "00", _W + "01"),
    _W1: _Link(_W + "00", _W + "01"),
    _W2: _Link(_W + "22", _W + "11"),
    _N1: _Link(
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e", True
    ),
    _W4: _Link("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),
}
_INIT_FIRST = {"acaa", "lady_americana", "sta2", "zerogravity"}
_LEGACY = {"avocadoecobase", "fortywinks", "milemont", "superior"}
# Limit each catalog to the layouts checked against its own evidence.
# LP2 and SleepFunction also depend on the transport in _MOBILE_KEYS.
_PRODUCTS = {
    **{app: {"6BRM"} for app in _INIT_FIRST},
    "avocadoecobase": {"GORM"},
    "axisdrive": {"6BRM", "A3RM", "B6RM", "WLRM", "YGRM"},
    "bedsmart": {"6BRM", "DHRM"},
    "coastersleep": {"FWRM"},
    "dreamlab2": {"6BRM", "APRM", "D1RM", "F5RM"},
    "dynasty": {"6BRM", "U3RM"},
    "fortywinks": {"CORN"},
    "homezone": {"6BRM", "D9RM", "DHRM", "E3RM"},
    "innova2": {"6BRM", "BRRM", "BTRM", "D9RM", "E3RM", "U3RM", "Y6RM"},
    "jerome2": {"6BRM", "DXRM"},
    "luunarise2": {"AHRM", "HKRM"},
    "maxprime": {"6BRM", "AORM", "D9RM", "DHRM", "DXRM", "E3RM", "U3RM", "Y6RM"},
    "milemont": {"JDRM"},
    "powercool": {"AHRM", "E3RM"},
    "superior": {"YGRM"},
    "tss_remote": {
        "A9RM",
        "APRM",
        "AQRM",
        "D1RM",
        "D9RM",
        "DXRM",
        "E3RM",
        "FDRM",
        "FGRM",
        "FLRM",
        "FMRM",
        "FNRM",
        "GVRM",
        "OTRM",
        "Y6RM",
        "YFRM",
        "ZIRM",
        "ZWRM",
    },
}
# The Zero G checkbox is present in these alarm layouts.
# ZIRM has only the two massage zones, no wake preset.
_ZERO_G = {
    "axisdrive": {"WLRM", "YGRM"},
    "innova2": {"BRRM", "Y6RM"},
    "luunarise2": {"AHRM"},
    "maxprime": {"Y6RM"},
    "powercool": {"AHRM"},
    "sleepfunction": {"YGRM"},
    "superior": {"YGRM"},
    "tss_remote": {"A9RM", "FDRM", "OTRM", "Y6RM"},
}
_HOLD_SAVES = (9, 13, 18, 19, 20)
_DROP_LINK = {("lp2", "AQRM", _LP), ("sleepfunction", "YGRM", _W4)}
_INNOVA_PROBES = {
    *(
        f"{motor}_{action}"
        for motor in ("head", "back", "legs", "feet")
        for action in ("up", "down")
    ),
    *(
        f"{motor}_{action}"
        for motor in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
        for action in ("up", "down", "stop")
    ),
    "preset_flat",
    "preset_zero_g",
    "preset_anti_snore",
    "preset_tv",
    "memory_recall_1",
    "memory_program_1",
    "massage_toggle",
    "massage_off",
}
_INNOVA_NO_TOGGLE = {("6BRM", _W4), ("6BRM", _N1), ("BTRM", _W4)}
# None of these layouts has a usable UBL toggle on the selected transport.
# For instance A3RM's old Nordic operand changes intensity instead.
_NO_TOGGLE = {
    "axisdrive": (
        {("6BRM", _N1), ("A3RM", _N1), ("B6RM", _W1), ("B6RM", _W2), ("WLRM", _W4)},
        "Choose a control offered by this AxisDrive layout. For LED settings, read the bed settings first.",
    ),
    "bedsmart": (
        {("6BRM", _N1), ("6BRM", _W4)},
        "Choose an available BedSmart bed control.",
    ),
    "innova2": (
        _INNOVA_NO_TOGGLE,
        "This button does something else on this bed's Bluetooth connection, so nothing was sent. "
        "The bed's own buttons are listed now.",
    ),
    "sleepfunction": (
        {("6BRM", _N1), ("DXRM", _W4)},
        "Choose a control available for the current bed layout and connection.",
    ),
}
# LP2 command_matrix.json and SleepFunction's corrected catalog.json. The
# selected wire decides which 6BRM short operand is sent.
_MOBILE_KEYS = {
    ("lp2", "6BRM", True): "343637383941",
    ("lp2", "6BRM", False): "24252627292a",
    ("lp2", "APRM", False): "212223242526272b2c2e2f313c454647484c4d4e4f585d5f63646669",
    ("lp2", "AQRM", False): "212223242526272b2c2e2f313c",
    ("sleepfunction", "6BRM", True): "343637383941",
    ("sleepfunction", "DXRM", False): "2425262731bcbd",
    ("sleepfunction", "DHRM", False): "24252627292a2b2c2e2f313c4546484c4e585e5f616263646669",
    ("sleepfunction", "YGRM", False): "212223242526272b2c2e2f313c454647484c4d4e4f585d5f63646669",
}


def _unpack(data: bytes) -> tuple[int, int, int]:
    if len(data) != 5 or data[0] != 0x6E or sum(data[:-1]) & 0xFF != data[-1]:
        raise ValueError(f"invalid Richmat frame {data.hex()}")
    return data[1], data[2], data[3]


class Classic:
    """One receiver and its current, service-scoped subscription."""

    def __init__(self, route: Route, service: str) -> None:
        self.app = route.variant
        self.product = route.entry_data["product_type"]
        self.options = route.receiver_options
        self.service = service
        self.link = _LINKS[service]
        self.mobile_keys = bytes.fromhex(
            _MOBILE_KEYS.get((self.app, self.product, self.link.raw), "")
        )
        self.subscribed = self.initialized = False
        self.had_disconnect = False
        # The synthetic ATT write completes at 7 ms. SleepFunction also waits
        # out its 50 ms UP delay before observing the stale session.
        self.loss_deadline_ms = 57 if self.app == "sleepfunction" else 7
        self.active: tuple[int, int] | None = None
        self.all_off: set[int] = set()
        self.features: set[str] = set()
        self.lamp = True
        self.rgb: tuple[int, int, int] | None = None
        self.timer = 0
        self.aroma: dict[int, int] = {}
        self.alarm_low: int | None = None
        self.alarm: tuple[int, int] | None = None
        self.alarm_action = None
        if self.product in _ZERO_G.get(self.app, ()):
            self.alarm_action = 0x45
        elif (self.app, self.product) == ("tss_remote", "ZIRM"):
            self.alarm_action = 0x4C
        self.height = 1000  # tenths of a cm, CoasterSleep desk-init-response
        self.last_ms = 0

    def respond_gatt(
        self,
        action: str,
        service_uuid: str | None,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action in {"write", "subscribe"} and service_uuid != self.service:
            raise ValueError(f"unexpected Richmat service {service_uuid}")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.initialized = self.subscribed = False
            self.features.clear()
            self.active = self.alarm_low = None
            self.all_off.clear()
            self.had_disconnect = True
        elif action == "subscribe":
            if uuid != self.link.notify or self.subscribed:
                raise ValueError("wrong notification characteristic")
            if self.app in _INIT_FIRST and not self.link.raw and not self.initialized:
                raise ValueError("this app initializes before subscribing")
            self.subscribed = True
            if self.options.get("lamp_on_subscribe"):
                self._report_lamp(notify)
        elif action == "write":
            if uuid != self.link.write:
                raise ValueError("wrong command characteristic")
            if data == bytes.fromhex("6e02010071"):
                if self.link.raw or self.initialized or self.app == "coastersleep":
                    raise ValueError("unexpected framed startup")
                if not self.subscribed and self.app not in _INIT_FIRST:
                    raise ValueError("startup before subscription")
                self.initialized = True
            elif not self.subscribed:
                raise ValueError("missing subscription")
            elif (
                self.app == "coastersleep"
                and self.product == "FWRM"
                and data == bytes.fromhex("6e94000002")
            ):
                self.initialized = True
                notify(self.link.notify, bytes.fromhex("6e94000102030406000c32035a0a00b7"))
            elif not self.link.raw and not self.initialized:
                raise ValueError("missing framed startup")
            elif self.link.raw and len(data) == 1:
                self._control(0, data[0], now_ms, notify)
            else:
                self._frame(data, now_ms, notify)
        elif action == "before":
            if self.all_off or (self.app, self.product) == ("lp2", "AQRM") and self.active is not None:
                raise ValueError("LP2 AQRM gesture missing END")
        else:
            raise ValueError(f"unexpected Richmat operation {action}")
        return b""

    def _control(self, mode: int, key: int, now_ms: int, notify: Notify) -> None:
        if key == ALL_OFF:
            self.all_off.add(mode)  # Stop presses it for every base, then lets each go.
            return
        if key == 0x6E and mode in self.all_off:
            self.all_off.remove(mode)
            return
        if self.active is not None and self.active[0] != mode:
            raise ValueError("control or release changed mode")
        if self.app == "coastersleep" and self.product == "FWRM":
            if key not in (1, 2, 0x6E):
                raise ValueError("unexpected FWRM operation")
            if self.active is not None:
                distance = round((now_ms - self.last_ms) / 50)
                self.height = min(
                    1250, max(600, self.height + (distance if self.active[1] == 1 else -distance))
                )
                body = bytes((0x6E, 0x90, 0, 0, *divmod(self.height, 100)))
                notify(self.link.notify, body + bytes((sum(body) & 0xFF,)))
            self.last_ms = now_ms
        if key == 0x6E:
            self.active = None
            return
        if self.mobile_keys and key not in self.mobile_keys:
            raise ValueError("unknown mobile layout operand")
        if key == 0x3C and self.active != (mode, key):
            self.lamp = not self.lamp
        self.active = (mode, key)

    def _report_lamp(self, notify: Notify) -> None:
        if self.had_disconnect or not self.options.get("lamp_silent_until_reconnect"):
            self.features.add("lamp")
            notify(self.link.notify, bytes.fromhex("6e0e00037f" if self.lamp else "6e0e00017d"))

    def _frame(self, data: bytes, now_ms: int, notify: Notify) -> None:
        kind, a, b = _unpack(data[:5])
        if kind != 0x0C and len(data) != 5:
            raise ValueError("unexpected concatenation")
        if self.alarm_low is not None and kind != 6:
            raise ValueError("missing alarm high byte")
        if kind in (0x0B, 0x0C) and "lamp" not in self.features:
            raise ValueError("lamp setting before capability reply")
        if kind == 1:
            if self.link.raw:
                if (
                    self.app == "tss_remote"
                    and self.product == "D9RM"
                    and a == 0
                    and b in (0x5F, 0x61, 0x63)
                ):
                    return  # Direct slider writes bypass the raw worker.
                raise ValueError("ordinary Nordic controls use a single byte")
            if a > 2 or (self.mobile_keys and a > int(self.product == "DHRM")):
                raise ValueError("unavailable control mode")
            self._control(a, b, now_ms, notify)
        elif (kind, a, b) == (8, 1, 1) and self.alarm_action is not None:
            self.features.add("alarm")
            notify(self.link.notify, bytes.fromhex("6e09010078"))
        elif (kind, a, b) == (10, 0, 1):
            self._report_lamp(notify)
        elif (kind, a, b) == (0x1A, 0, 0):
            if self.app not in _INIT_FIRST:
                self.features.add("aroma")
                notify(self.link.notify, bytes.fromhex("6e1a000189"))
        elif kind == 5 and b == 0 and "alarm" in self.features:
            self.alarm_low = a
        elif kind == 6 and self.alarm_low is not None:
            minutes = a * 256 + self.alarm_low
            self.alarm_low = None
            if minutes > 1440 or b != (self.alarm_action if minutes else 0):
                raise ValueError("invalid alarm countdown")
            self.alarm = (minutes, b) if minutes else None
            notify(self.link.notify, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif kind == 0x0B and (
            a * 256 + b <= 300 or (self.app in {"luunarise2", "powercool"} and a == b == 0xFF)
        ):
            self.timer = a * 256 + b
        elif kind == 0x0C and a == 0xFF:
            tail, green, blue = _unpack(data[5:])
            if tail != 0x0D:
                raise ValueError("missing RGB tail")
            self.rgb = b, green, blue
            self.lamp = any(self.rgb)
        elif (
            kind in (0x1B, 0x1C, 0x1D)
            and "aroma" in self.features
            and a == 0
            and 1 <= b <= (12 if kind == 0x1D else 60)
        ):
            self.aroma[kind] = b
        else:
            raise ValueError(f"unknown or out-of-order {self.app} setting {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        route = self.product, self.service
        if declared:
            if (
                (self.app, *route) in _DROP_LINK
                and name == "fault:link_loss"
                and error == "ConnectionError"
                and detail == "GATT link lost during write"
            ):
                return "The synthetic link drops during the first held write, before its ATT completion."
            if (
                (self.app, *route) == ("lp2", "6BRM", _N1)
                and name == "settings:before_query"
                and error == "ValueError"
                and detail == "The bed must report lighting support before setting color"
            ):
                return "LP2 Nordic startup only subscribes. Color requires a successful lamp query."
            if (
                (self.app, *route) == ("superior", "YGRM", _W4)
                and name in {f"button:richmat_classic_{n}" for n in _HOLD_SAVES}
                and error == "ValueError"
                and detail == "This control is not available right now"
            ):
                return "Superior hides this save in Release mode. The Hold selector exposes it."
            if (
                self.app == "sleepfunction"
                and route in {("6BRM", _N1), ("DHRM", _W4), ("DXRM", _W4)}
                and name == "lights_on"
                and error == "unsupported"
                and not detail
            ):
                return "SleepFunction uses a nonblack RGB value to turn on the lamp. It has no explicit on action."
            return None
        if error == "unsupported" and not detail:
            if (
                (self.app, *route) == ("dynasty", "6BRM", _N1)
                and name == "head_up"
                and self.options.get("lamp_on_subscribe")
            ):
                return "Dynasty 6BRM exposes the head motor through its Nordic layout button."
            if self.app == "innova2" and (
                route in _INNOVA_NO_TOGGLE
                or (
                    self.service == _W4 and self.product in {"BRRM", "D9RM", "E3RM", "U3RM", "Y6RM"}
                )
            ):
                if name in _INNOVA_PROBES:
                    return "Innova uses the selected layout's own buttons for these generic probes."
                if route in _INNOVA_NO_TOGGLE and name in {"lights_on", "lights_off"}:
                    return "This Innova layout has RGB settings without a power button."
        if error != "ServiceValidationError":
            return None
        if name == "lights_toggle" and self.app in _NO_TOGGLE:
            layouts, message = _NO_TOGGLE[self.app]
            if route in layouts and detail == message:
                return "The selected layout and transport have no lamp toggle."
        if (
            (self.app, *route) == ("sleepfunction", "YGRM", _W4)
            and self.options.get("lamp_silent_until_reconnect")
            and name in {"lights_off", "light_color"}
            and detail == _NO_TOGGLE["sleepfunction"][1]
        ):
            return "The first SleepFunction session lacks the lamp reply needed for RGB and off."
        if (
            self.app == "jerome2"
            and route in {("6BRM", _W4), ("DXRM", _N1)}
            and name == "lights_off"
            and detail == "Choose an action offered by the selected bed layout."
        ):
            return "This Jerome layout has RGB settings but no action to switch the lamp off."
        if (
            self.app == "tss_remote"
            and route
            in {
                ("DXRM", _N1),
                ("DXRM", _W1),
                ("FDRM", _W1),
                ("FLRM", _W1),
                ("GVRM", _N1),
            }
            and name in {"lights_on", "lights_off"}
            and detail
            == "The receiver has not reported this bed feature or its current state on this connection."
        ):
            return "TSS Remote requires a 3C toggle on this wire for power, even with RGB feedback."
        return None


def _alarm(enabled: bool, wake: str) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 6,
                "minute": 45,
                "weekdays": [],
                "wake_action": wake if enabled else "none",
                "time_provided": True,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    app = route.variant
    product = route.entry_data.get("product_type")
    if route.bed_type not in BED_TYPES or not product:
        return None
    if app in _richmat_page_apps.APPS:
        return _richmat_page_apps.build(route)
    services = route.layout.get("services", {})
    for service, link in _LINKS.items():
        if service not in services or (service == _LP and app != "lp2"):
            continue
        if {link.write, link.notify}.issubset(services[service]):
            break
        if service != _LP:
            return None
    else:
        return None
    if (app, product, link.raw) not in _MOBILE_KEYS and product not in _PRODUCTS.get(app, ()):
        return None
    bed = Classic(route, service)
    extra: dict[str, Description] = {}
    if app == "lp2" and link.raw:
        extra["settings:before_query"] = method("settings", color={"tuple": [12, 34, 56]})
    if app in _LEGACY or app == "lp2":
        extra["settings:query"] = {
            "service": "richmat_classic.request",
            "data": {"operation": "query"},
        }
    if app in _INIT_FIRST or app == "homezone":
        extra["settings:query"] = {
            "service": "richmat_classic.resource",
            "data": {"operation": "query"},
        }
    if app == "superior" and product == "YGRM":
        for n in _HOLD_SAVES:
            extra[f"hold:save_{n}"] = press(f"richmat_classic_{n}")
        extra["alarm:enabled"] = {
            "service": "richmat_classic.request",
            "data": {"operation": "alarm", "action": "node_9", "local_time": [6, 45]},
        }
        extra["alarm:cancel"] = {
            "service": "richmat_classic.request",
            "data": {"operation": "cancel_alarm"},
        }
    elif bed.alarm_action is not None:
        wake = "head_massage" if product == "ZIRM" else "zero_g"
        extra["alarm:enabled"] = _alarm(True, wake)
        extra["alarm:cancel"] = _alarm(False, wake)
    if app == "lp2":
        extra["settings:rgb"] = method("settings", color={"tuple": [12, 34, 56]})
        extra["settings:timer"] = method("settings", seconds=300)
        extra["settings:aroma"] = method("settings", aroma_times={"tuple": [60, 1, 12]})
    fault = None
    if (app, product, service) in _DROP_LINK:
        fault = 3
        key = "richmat_classic_4" if app == "lp2" else "sleepfunction_7_0_53"
        extra["fault:link_loss"] = method("hold_control", key, 1000)
        extra["after_reconnect:hold"] = method("hold_control", key, 400)
        if app == "sleepfunction":
            extra["after_reconnect:color"] = method("set_light_color", {"tuple": [0, 255, 0]})
            extra["after_reconnect:light_off"] = method("lights_off")
    # The regular selector probes leave these controls armed or on the opposite end.
    setup = None
    if product == "E3RM" and app in {"homezone", "innova2", "powercool"}:
        setup = set_value("select", "richmat_classic_program", "recall")
    elif (app, product) == ("tss_remote", "GVRM"):
        setup = set_value("select", "dreamlab_head_foot", "head")
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=fault, lease_setup=setup)
