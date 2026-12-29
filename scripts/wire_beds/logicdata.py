"""LOGICDATA receivers for MOTIONrelax phone 1.1.2 (com.logicdata.app.android.bed),
tablet 1.0.4 (com.logicdata.app.android.pad.bed, corrected report) and Sleep Smart
1.0.0 (com.logicdata.app.mattress.bed, revision 005), including its separate pump.

The bare SimplicityFrame route uses the literal table in docs/beds/logicdata.md.
It has no app-envelope report or receive parser. Assume an already paired link.
Bed write properties, initial state, report triggers, padding, latency, pressure
changes, link loss and the replacement bed are synthetic. None report motor angles.
"""

from datetime import datetime
from typing import NamedTuple

from scripts.wire_calls import cover, method, press, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("logicdata", "logicdata_app", "logicdata_air_pump")


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


_BARE = "b9934c44-5c91-462b-80a1-30fccc29d758"
_BARE_SERVICE = "b9934c43-5c91-462b-80a1-30fccc29d758"
_MOVES = {
    "c00a85cbf95a9e86b85dc23ac0",
    "c00a0a7a3949a6bdd0bc0b26c0",
    "c00a96f67e0e434acc27dd7ac0",
    "c00a4ce5f36769437adbdde595c0",
}
_STOP = "c00ae052c414a78260de3146c0"
_ANY = "c00ac974bfa6146225417a24c0"
_RECALL = {"c00aa2add4f21c16c2724501c0", "c00aafa9f5cd82bf2d692f02c0", "c00a7ae878fa175c7f16a193c0"}
_FEATURES = {
    "c00ae7233151d5847280e94bc0",
    "c00a2b03ba941cb50e1b5796c0",
    "c00a90c860a0ab95fc566af0c0",
    "c00aac1ff2d98c52b21be701c0",
    "c00a2f16f4a47ac864b694cec0",
    "c00aca83b34d40eb2031c3fec0",
    "c00a8876d3afee50803f76b2c0",
}


class Bare:
    """The guide gives complete SLIP frames, including the escaped legs-down byte."""

    def __init__(self) -> None:
        self.motion: str | None = None
        self.preamble: int | None = None
        self.repeats = 0
        self.feature = ""

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion or self.preamble is not None or self.repeats:
                raise ValueError("missing bare STOP, recall or feature repeat")
            return b""
        if action != "write" or uuid != _BARE:
            raise ValueError("unexpected bare operation")
        key = data.hex()
        if self.repeats:
            if key != self.feature:
                raise ValueError("incomplete bare feature burst")
            self.repeats -= 1
            if not self.repeats and key == _ANY:
                self.preamble = now_ms
        elif self.preamble is not None:
            if key not in _RECALL or now_ms - self.preamble < 50:
                raise ValueError("expected recall after AnyKey and 50 ms")
            self.preamble = None
            self.feature, self.repeats = key, 2
        elif key == _STOP:
            self.motion = None
        elif self.motion is not None and self.motion != key:
            raise ValueError("missing bare STOP")
        elif key in _MOVES:
            self.motion = key
        elif key in _FEATURES or key == _ANY:
            self.feature, self.repeats = key, 2
        else:
            raise ValueError("unknown bare frame or missing AnyKey")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


_PUMP_TX, _PUMP_RX = _uuid("ffe1"), _uuid("ffe2")
_STOP_PUMP = b"C>STOPN\n"
_RENAME = (b"AT+ENAT\r\n", b"AT+LENABed\r\n", b"AT+REST\r\n")


class Pump:
    """Only pressure queries get synthetic notifications. One step per poll while running."""

    def __init__(self) -> None:
        self.subscribed = False
        self.pressure = 30
        self.memory = 20
        self.direction = 0
        self.rename = 0
        self.stop_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _PUMP_RX:
            self.subscribed = True
        elif action == "before":
            if self.rename:
                raise ValueError("incomplete pump rename")
        elif action != "write" or uuid != _PUMP_TX or not self.subscribed:
            raise ValueError("unexpected pump operation")
        elif data == b"R>SP>0\n":
            self.pressure = max(0, min(255, self.pressure + self.direction))
            notify(_PUMP_RX, f"RET>SP>000000{self.pressure:02X}".encode())
        elif self.rename or data.startswith(b"AT+"):
            if data != _RENAME[self.rename]:
                raise ValueError("wrong pump rename phase")
            self.rename = (self.rename + 1) % 3
        else:
            if data == b"C>FILL>0\n":
                self.direction = 1
            elif data == b"C>EXCAPE>0\n":
                self.direction = -1
            elif data == _STOP_PUMP:
                self.direction = 0
            elif data == b"C>MEM_S>0\n":
                if self.stop_ms is None or now_ms - self.stop_ms < 500:
                    raise ValueError("pump save requires STOPN and the 500 ms tap interval")
                self.memory = self.pressure
            elif data in (b"C>SETP>0>30\n", b"C>MEMORY>0\n"):
                self.pressure = self.memory if data == b"C>MEMORY>0\n" else 30
                self.direction = 0
            else:
                raise ValueError("unknown pump command")
            self.stop_ms = now_ms if data == _STOP_PUMP else None
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


class Link(NamedTuple):
    service: str
    tx: str
    rx: str
    name: str | None


_SHARED = "88121427-11e2-52a2-4615-ff00dec16801"
_T1 = Link(_uuid("ff12"), _uuid("ff01"), _uuid("ff02"), _uuid("ff06"))
_T2 = Link("88121427-11e2-52a2-4615-ff00dec16800", _SHARED, _SHARED, None)
_T3 = Link(_uuid("fe60"), _uuid("fe61"), _uuid("fe62"), _uuid("fe63"))
_LINKS = {"t1": _T1, "t2": _T2, "t3": _T3}
_SHORT = bytes.fromhex("f1f14e004e7e")
_LONG = bytes.fromhex("f1f14e020000507e")
_UNKNOWN_LIGHT = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


class App:
    """Packet family and physical GATT transport are independent selectors."""

    loss_deadline_ms = 200  # Next 100 ms refresh, then delayed release on the same lost link.

    def __init__(self, route: Route, link: Link, name: str | None) -> None:
        config = route.entry_data
        self.profile = config.get("logicdata_app_profile", "phone")
        self.middle = config.get("logicdata_app_family", "p1") == "p2"
        self.layout = config.get("logicdata_app_layout", "standard_2")
        self.massage = config.get("has_massage", False)
        self.sleep_smart = self.profile == "sleep_smart"
        self.silent = route.receiver_options.get("silent_status", False)
        self.replace = route.receiver_options.get("different_family_after_loss", False)
        self.link, self.name = link, name
        self.subscribed: set[str] = set()
        self.motion: bytes | None = None
        self.releases: tuple[bytes, ...] = ()
        self.lost_up = self.mismatch = False
        self.light = True
        self.levels = {"phone": [3, 4], "tablet": [2, 3], "sleep_smart": [2, 4]}[self.profile]
        self.mode = 1
        # The phone's TV-RX-ALARM is a parser example with a level of 4.
        self.alarm = (
            bytes.fromhex("f2f2510801017f061e030204007e")
            if self.profile == "phone" and not self.middle and link == _T3
            else None
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_up = self.motion == bytes.fromhex("f1f1010101037e")
            self.motion, self.releases = None, ()
            self.subscribed.clear()
            if self.replace:
                self.alarm = None
        elif action == "before":
            if self.releases:
                raise ValueError("missing LOGICDATA release before next command")
        elif action == "subscribe":
            receivers = {_T1.rx, _T2.rx, _T3.rx} if self.sleep_smart else {self.link.rx}
            if _T3.rx in self.subscribed and _T3.name:
                receivers.add(_T3.name)
            if uuid not in receivers or uuid in self.subscribed:
                raise ValueError("unexpected LOGICDATA subscription")
            self.subscribed.add(uuid)
        elif action != "write" or self.link.rx not in self.subscribed:
            raise ValueError("expected subscribed LOGICDATA writer")
        elif self.releases and data == self.releases[0] and uuid == self.link.tx:
            self.releases = self.releases[1:]
            self.motion = None
        elif self.releases and (data != self.motion or uuid != self.link.tx):
            raise ValueError("missing or out-of-order LOGICDATA release")
        elif uuid == self.name:
            raw = self.link == _T1 and not self.sleep_smart
            if data not in (
                (b"Bed", b"BED") if raw else (b"\x01\xfc\x07\x03Bed", b"\x01\xfc\x07\x03BED")
            ):
                raise ValueError("wrong LOGICDATA name encoding")
        elif uuid == self.link.tx:
            self._control(data, notify)
        else:
            raise ValueError("wrong LOGICDATA endpoint")
        return b""

    def _control(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) < 6
            or data[:2] != b"\xf1\xf1"
            or data[3] != len(data) - 6
            or data[-1] != 0x7E
            or sum(data[2:-2]) & 255 != data[-2]
        ):
            raise ValueError("invalid LOGICDATA framing or checksum")
        op, body = data[2], data[4:-2]
        rx = self.link.rx
        if data == _SHORT:
            return
        if op == 0:
            self._query(body, notify)
            return
        if op == 0x50 and self.profile != "tablet" and len(body) == 7:
            year, month, day, weekday, hour, minute, second = body
            local = datetime(1970 + year, month, day, hour, minute, second)
            if local.isoweekday() % 7 != weekday:
                raise ValueError("invalid LOGICDATA local weekday")
            return
        if self.mismatch:
            raise ValueError("control sent after packet-family mismatch")
        payload = b"\0\0" if self.middle else b"\x01"
        axes = {1, 2, 3, 4}
        if self.layout == "split_series":
            axes |= {0x20, 0x21}
        elif not self.middle and self.layout != "vienna_split":
            axes |= {5, 6}
        presets = {8, 11}
        if not self.sleep_smart:
            presets.add(13)
        if not self.middle:
            presets |= {7, 9}
        if op in axes | presets and body == payload:
            self.motion, self.releases = data, (_SHORT,)
        elif (op == 10 and self.sleep_smart and not body) or (
            op in (10, 12) and not self.sleep_smart and body == payload
        ):
            return
        elif op == 15 and body == (payload if self.middle else b""):
            self.light = not self.light
            self.releases = (_SHORT, _LONG, _SHORT)
            if not self.silent:
                notify(rx, bytes.fromhex("f2f2050000000000") + bytes([int(self.light) << 6]))
        elif op == 0x51 and self.profile == "phone" and not self.middle and len(body) == 8:
            if (
                body[0] > 1
                or body[1] != bool(body[2])
                or body[2] & 1
                or body[3] > 23
                or body[4] > 59
                or body[5] > 4
            ):
                raise ValueError("invalid phone alarm")
            self.alarm = b"\xf2\xf2\x51\x08" + body + b"\0\x7e"
            notify(rx, self.alarm)
        elif op == 0x1D and body == b"\0\0" and (
            self.sleep_smart
            or (self.profile == "phone" and self.layout in ("standard_2", "vienna_split", "middle"))
        ):
            return
        elif self.massage and op == 0x11 and body == b"\x08":
            self.levels = [0, 0]
            self._status(notify)
        elif self.massage and op == 0x16 and body == b"\x0a":
            if self.profile != "tablet":
                self.releases = (_LONG, _SHORT)
            if self.sleep_smart:
                self.mode = self.mode % 4 + 1
                notify(rx, bytes((0xF2, 0xF2, 13, 1, self.mode)))
        elif (
            self.massage
            and op in (0x12, 0x22 if self.layout in ("split_series", "vienna_split") else 0x14)
            and body in (b"\x08\0", b"\x08\x02", b"\x08\x03", b"\x08\x04")
        ):
            self.levels[int(op != 0x12)] = body[1]
            self._status(notify)
        else:
            raise ValueError(f"unexpected {self.profile} command {data.hex()}")

    def _status(self, notify: Notify) -> None:
        if self.silent:
            return
        header = {"phone": 2, "tablet": 0, "sleep_smart": 5}[self.profile]
        frame = bytes(
            (0xF2, 0xF2, 6, header, self.levels[0], 0, self.levels[1], 0, int(self.light) << 6)
        )
        notify(self.link.rx, frame + (b"\x7e" if self.profile == "phone" else b""))

    def _query(self, body: bytes, notify: Notify) -> None:
        rx = self.link.rx
        if self.sleep_smart and not {_T3.rx, _T3.name} <= self.subscribed:
            raise ValueError("Sleep Smart startup requires both T3 subscriptions")
        if body == b"\x08":
            self._status(notify)
        elif self.sleep_smart:
            if not body:
                notify(rx, b"\xf2\xf2\x50")
            elif body == b"\x08\0" and self.massage:
                self._status(notify)
                notify(rx, bytes((0xF2, 0xF2, 13, 1, self.mode)))
            elif body not in (b"\x40\0", b"\x40", b"\x50", b"\x01\0"):
                raise ValueError("unexpected Sleep Smart query")
        elif body == (b"\x40\0" if self.middle else b"\x40"):
            self.mismatch = self.replace and self.lost_up
            notify(rx, bytes((0xF2, 0xF2, 17, 0, int(self.middle != self.mismatch))))
            if self.profile == "phone" and not self.middle and self.alarm:
                notify(rx, self.alarm)
        elif body != (b"\x01" if self.profile == "tablet" else b"\x50"):
            raise ValueError("unexpected MOTIONrelax query")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and self.lost_up:
            if name == "fault:link_loss" and (error, detail) == (
                "ConnectionError",
                "Not connected to bed",
            ):
                return "Synthetic loss after back-up and before its next refresh."
            if (
                self.mismatch
                and name == "after_reconnect:back_up"
                and error == "ValueError"
                and detail == "MOTIONrelax bed reports a different packet family; reconfigure it"
            ):
                return "The replacement bed reported the middle family on a standard connection."
        if declared:
            return None
        if (
            error == "ValueError"
            and detail == "Motor axis is absent from the selected layout"
            and name
            in {
                "head_up",
                "head_down",
                "lumbar_up",
                "lumbar_down",
                "bed_height_up",
                "bed_height_down",
            }
        ):
            return "This layout has no separate neck, lumbar or height motor."
        if (
            self.middle
            and name in {"preset_zero_g", "preset_anti_snore"}
            and error == "ValueError"
            and detail == "P2 exposes only the flat preset"
        ):
            return "The MOTIONrelax middle layout exposes flat and its two memory recalls."
        if (
            self.silent
            and name in {"lights_on", "lights_off"}
            and error == "ServiceValidationError"
            and detail == _UNKNOWN_LIGHT
        ):
            return "No light report on this link. Only a toggle can be sent without known state."
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if route.bed_type == "logicdata":
        if services != {_BARE_SERVICE: [_BARE]} or props.get(_BARE) != ["write-without-response"]:
            return None
        return Recipe(Bare(), finite=FiniteProbe(cover("back", "open"), 160, 90))
    if route.bed_type == "logicdata_air_pump":
        if services != {_uuid("ffe0"): [_PUMP_TX, _PUMP_RX]} or props != {
            _PUMP_TX: ["write"],
            _PUMP_RX: ["notify"],
        }:
            return None
        poll = method("async_refresh_diagnostics")
        return Recipe(
            Pump(),
            finite=FiniteProbe(steps(press("logicdata_air_pump_inflate"), poll, poll), 750, 250),
            extra={
                "pressure:stopped": poll,
                "pressure:save": press("logicdata_air_pump_save_memory"),
                "pressure:firmness": steps(press("logicdata_air_pump_firmness_30"), poll),
                "pressure:recall": steps(press("logicdata_air_pump_recall_memory"), poll),
            },
        )
    config = route.entry_data
    profile = config.get("logicdata_app_profile", "phone")
    family = config.get("logicdata_app_family", "p1")
    layout = config.get("logicdata_app_layout", "standard_2")
    link = _LINKS.get(config.get("logicdata_app_transport", "t1"))
    if (
        route.bed_type != "logicdata_app"
        or not link
        or not config.get("has_light", True)
        or family not in ("p1", "p2")
        or profile not in ("phone", "tablet", "sleep_smart")
        or (family == "p2") != (layout == "middle")
        or layout not in ("standard_2", "middle", "split_series", "vienna_split")
        or (layout == "vienna_split" and profile != "phone")
        or (layout == "split_series" and profile == "sleep_smart")
        or (profile == "sleep_smart" and family != "p1")
        or (family == "p2" and config.get("has_massage"))
    ):
        return None
    # Sleep Smart's data and name handles are assigned independently in service order.
    links = {role.service: role for role in _LINKS.values()}
    expected = links.keys() if profile == "sleep_smart" else {link.service}
    if services.keys() != expected or links[next(reversed(services))] != link:
        return None
    name = None
    for service, chars in services.items():
        role = links[service]
        endpoints = {c for c in (role.tx, role.rx, role.name) if c}
        if set(chars) != endpoints or len(chars) != len(endpoints):
            return None
        if "write" not in props.get(role.tx, ()) or "notify" not in props.get(role.rx, ()):
            return None
        if role.name:
            if "write" not in props.get(role.name, ()) or (
                role == _T3 and "notify" not in props.get(role.name, ())
            ):
                return None
            name = role.name
    bed = App(route, link, name)
    extra = {}
    if profile == "phone" and not bed.middle:
        extra["alarm:weekdays"] = method(
            "configure_clock_alarm",
            enabled=True,
            weekdays=[0, 2, 4],
            hour=6,
            minute=30,
            preset="memory_1",
            head_level=2,
            foot_level=3,
        )
    if profile in ("phone", "tablet") and link == _T3:
        extra["rename:uppercase"] = method("rename_device", "BED")
    fault = bed.replace or profile == "phone" and link == _T3
    if fault:
        extra["fault:link_loss"] = cover("back", "open")
        extra["after_reconnect:back_up"] = cover("back", "open")
    if profile in ("phone", "tablet") and not bed.replace:
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        bed,
        # Let the final requested clock write finish before measuring the first user command.
        startup=({"wait_ms": 7},) if bed.sleep_smart else (),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=50 if fault else None,
    )
