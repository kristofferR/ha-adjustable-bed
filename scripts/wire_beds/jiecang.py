"""Jiecang BLE receivers built from the app command tables and parser vectors.

ERGOBALANCE 1.0.8 and 2.0.0 (Dreamask), Dream Motion 1.0.5 and 1.0.8, and Dream Motion HD 1.0.4
(F001 correction), Beyosa 1.0.0, Duroflex Wave 1.0.2, NeomotionF 1.0.1
(light correction) and Progressive Sleep 1.4.8 (alarm correction). Dreamotion
Smart 1.1.8 uses the corrected direct-control subset. Its later bed audio
records come from the Jiecang guide and tests/test_dreamotion_smart.py only.
The legacy remote has only that guide and the pre-v5 literals in
tests/jiecang_vectors.py. No LOGICDATA app profiles are modeled.

Characteristic properties, report values, reply timing and associations with
requests, persistence, and link loss are synthetic. The apps parse individual
callbacks. No route decodes moving positions. Drift's queried motor tokens
remain opaque. A settings report does not imply an acknowledgment.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from scripts.wire_calls import Description, method, press, set_value, steps, timed_move

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = (
    "avanti_motion",
    "jiecang",
    "jiecang_app",
    "beyosa",
    "duroflex_wave",
    "neomotion",
    "progressive_sleep",
    "dreamotion_smart",
    "vitapur_risepro",
    "smart_bed_lea",
    "dream_motion",
    "dream_relax",
    "dream_comfort",
)


@dataclass(frozen=True)
class Link:
    service: str
    tx: str
    rx: str
    name: str | None = None

    def present(self, route: Route) -> bool:
        members = route.layout.get("services", {}).get(self.service, ())
        properties = route.layout.get("properties", {})
        return (
            self.tx in members
            and self.rx in members
            and (self.name is None or self.name in members)
            and bool({"write", "write-without-response"}.intersection(properties.get(self.tx, ())))
            and "notify" in properties.get(self.rx, ())
        )


_SUFFIX = "-0000-1000-8000-00805f9b34fb"
G1 = Link("0000ff12" + _SUFFIX, "0000ff01" + _SUFFIX, "0000ff02" + _SUFFIX, "0000ff06" + _SUFFIX)
G2 = Link(
    "88121427-11e2-52a2-4615-ff00dec16800",
    "88121427-11e2-52a2-4615-ff00dec16801",
    "88121427-11e2-52a2-4615-ff00dec16801",
)
G3 = Link("0000fe60" + _SUFFIX, "0000fe61" + _SUFFIX, "0000fe62" + _SUFFIX, "0000fe63" + _SUFFIX)


# Keys below are opcode + payload, after checking the envelope and payload length.
SHORT = b"\x4e"
LONG = b"\x4e\0\0"
STANDARD = {
    "standard_2": bytes.fromhex("01 02 03 04 05 06"),
    "standard_3_neck": bytes.fromhex("01 02 03 04 19 1a"),
    "standard_4_legacy": bytes.fromhex("01 02 03 04 19 1a 1b 1c"),
    "standard_4_bilateral": bytes.fromhex("01 02 03 04 20 21 23 24 2a 2b 2c 2d"),
}


def axis_refusal(layout: str, name: str, error: str, detail: str) -> str | None:
    axis, _, direction = name.rpartition("_")
    if axis == "neck":
        axis = "head"
    if direction not in ("up", "down") or error != "ValueError":
        return None
    if (
        axis not in {"head", "lumbar", "bed_height"}
        or detail != f"{axis} is unavailable for {layout}"
    ):
        return None
    if (axis == "head" and 0x19 in STANDARD.get(layout, ())) or (
        axis == "lumbar" and 0x1B in STANDARD.get(layout, ())
    ):
        return None
    return f"The {layout} layout has no {axis} control."


class Receiver:
    """Enforce the selected GATT roles and complete a press before the next action."""

    def __init__(
        self,
        link: Link,
        moves: bytes,
        payload: bytes,
        releases: tuple[bytes, ...],
    ) -> None:
        self.link = link
        self.moves = {bytes([op]) + payload for op in moves}
        self.releases = releases
        self.subscribed = False
        self.pressed: bytes | None = None
        self.pending: tuple[bytes, ...] = ()
        self.lost: bytes | None = None
        self.startup: tuple[bytes, ...] = ()
        self.remaining: tuple[bytes, ...] = ()
        self.started_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.remaining:
                raise ValueError("Incomplete startup queries")
            if self.pending:
                raise ValueError("Incomplete release before next command")
            self.started_ms = now_ms
        elif action == "disconnect":
            self.lost = self.pressed
            self.subscribed = False
            self.pressed = None
            self.pending = ()
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.remaining = self.startup
        elif action == "write" and self.subscribed:
            if uuid == self.link.name and not self.pending and not self.remaining:
                self.rename(data)
            elif uuid == self.link.tx:
                self._frame(data, now_ms, notify)
            else:
                raise ValueError("Wrong write characteristic or missing release")
        else:
            raise ValueError("Unexpected GATT operation or missing subscription")
        return b""

    def _frame(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) < 6
            or data[:2] != b"\xf1\xf1"
            or data[-1] != 0x7E
            or data[3] != len(data) - 6
            or data[-2] != sum(data[2:-2]) & 255
        ):
            raise ValueError("Invalid F1 length, checksum or framing")
        key = data[2:3] + data[4:-2]
        self.validate_next(key, now_ms)
        if self.remaining:
            if key != self.remaining[0] and not (self.remaining[0] == b"\x50" and key[0] == 0x50):
                raise ValueError("Unexpected startup query")
            self.remaining = self.remaining[1:]
            self.command(key, now_ms, notify)
        elif self.pending:
            if key == self.pressed:
                self.refresh(key)
                return
            if key != self.pending[0]:
                raise ValueError("Wrong or missing release")
            self.pending = self.pending[1:]
            self.pressed = None
        elif key in self.moves:
            self.pressed = key
            self.pending = self.releases
        elif key == self.releases[0]:
            self.pending = self.releases[1:]
        else:
            self.command(key, now_ms, notify)

    def status(self, notify: Notify, tag: int, back: int, foot: int, light: bool) -> None:
        # 05 and 06 are parsed by offset even under a non-F2 header.
        notify(self.link.rx, bytes((0, 0, tag, 0, back, 0, foot, 0, 0x40 if light else 0)))

    def rename(self, data: bytes) -> None:
        raise ValueError("No name channel")

    def validate_next(self, key: bytes, now_ms: int) -> None:
        """A profile may require a second record after a settings write."""

    def refresh(self, key: bytes) -> None:
        """An identical held key keeps the press active."""

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        raise ValueError(f"Unexpected command for this receiver: {key.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class Legacy(Receiver):
    """Pre-v5 remote. Only the command channel is used."""

    def __init__(self, link: Link) -> None:
        super().__init__(link, b"\x01\x02\x03\x04", b"\x01", (SHORT,))
        self.subscribed = True
        self.levels = {0x12: 0, 0x14: 0}

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        if key in (b"\x0f", b"\x16\x0a"):
            return
        if key == (b"\x11\x08" if any(self.levels.values()) else b"\x10\x08"):
            self.levels = {0x12: 0, 0x14: 0}
            return
        if key[0] in (*range(7, 14), 0x17, 0x18) and key[1:] == b"\x01":
            return
        if len(key) == 3 and key[:2] in (b"\x12\x08", b"\x14\x08") and key[2] <= 10:
            if key[2] and abs(key[2] - self.levels[key[0]]) > 1:
                raise ValueError("Legacy massage key skipped a level")
            self.levels[key[0]] = key[2]
            return
        super().command(key, now_ms, notify)


def _report(op: int, payload: bytes = b"") -> bytes:
    body = bytes((op, len(payload))) + payload
    return b"\xf2\xf2" + body + bytes((sum(body) & 255, 0x7E))


def _clock(fields: bytes, *, iso: bool = False) -> None:
    year, month, day, weekday, hour, minute, second = fields
    when = datetime(1970 + year, month, day, hour, minute, second)
    if weekday != (when.isoweekday() if iso else when.isoweekday() % 7):
        raise ValueError("Wrong clock weekday")


def _alarm(fields: bytes, *, slotted: bool = False, yoga: bool = False) -> None:
    enabled, repeat, days, hour, minute, preset, back, foot = fields
    if (
        enabled > 1
        or repeat != int(bool(days))
        or days & (0x80 if slotted else 1)
        or hour > 23
        or minute > 59
        or (preset > 4 and not (yoga and preset == 6))
        or back > 3
        or foot > 3
    ):
        raise ValueError("Invalid alarm fields")


_PHONE = (
    b"\x00\x40\x00",
    b"\x00\x01\x00",
    b"\x00\x50",
    b"\x00\x40",
    b"\x00\x08",
    b"\x00\x10",
    b"\x00\x40\x00",
)
_HD = (b"\x00", b"\x00\x01", b"\x00\x40", b"\x00\x08", b"\x00\x10", b"\x00\x40\x00")
_WAVE = (b"\x00\x50", b"\x00\x40", b"\x00\x08", b"\x00\x10")
_CURRENT_DREAM = "dreamotion_108"
_DREAM = ("dreamask", "dreamotion", "dreamhd", _CURRENT_DREAM)
_RELEASE = {
    "dreamask": (LONG, LONG),
    "dreamotion": (SHORT, LONG),
    _CURRENT_DREAM: (LONG, LONG),
    "dreamhd": (SHORT,),
    "beyosa": (LONG, LONG),
    "duroflex_wave": (SHORT,),
    "neomotion": (LONG, LONG),
}
_SPLIT = ("standard_3_split_upper", "split_after_bilateral")
_BILATERAL = "standard_4_bilateral"
_UNKNOWN_LIGHT = "No light state received; preserving unknown color and timer settings"
_AUTO = ("set_automatic_light_on", "set_automatic_light_off")
_CURRENT_MOVES = {
    **STANDARD,
    "standard_3_lumbar": bytes.fromhex("01 02 03 04 1b 1c"),
    "standard_3_hi_low": bytes.fromhex("01 02 03 04 19 1a"),
    "standard_3_split_upper": bytes.fromhex("01 02 03 04 20 21 23 24"),
    "split_series": bytes.fromhex("01 02 03 04 20 21 23 24"),
    "split_after_bilateral": bytes.fromhex("01 02 03 04 20 21 23 24"),
}


class DreamBed(Receiver):
    """The P1 apps differ in startup, layout gates, released keys and callbacks."""

    loss_deadline_ms = 450  # Failed fifth refresh plus the first release delay.

    def __init__(self, route: Route, app: str, layout: str, link: Link) -> None:
        if app == _CURRENT_DREAM:
            moves = _CURRENT_MOVES[layout]
        elif layout in _SPLIT:
            moves = bytes.fromhex("01 02 03 04 20 21 23 24")
        elif app == "duroflex_wave":
            moves = bytes.fromhex("01 02 03 04")
        else:
            moves = STANDARD[layout]
        super().__init__(link, moves, b"\0\0" if layout == _BILATERAL else b"\x01", _RELEASE[app])
        self.app = app
        self.layout = layout
        self.divided = layout in (_BILATERAL, "split_after_bilateral")
        self.short = app in ("dreamhd", "duroflex_wave")
        self.wrapped_name = link.name == G3.name
        self.can_rename = (
            app != "duroflex_wave"
            and link.name is not None
            and bool(
                {"write", "write-without-response"}.intersection(
                    route.layout["properties"].get(link.name, ())
                )
            )
        )
        self.light = route.entry_data.get("has_light", app in _DREAM)
        self.massage = route.entry_data.get("has_massage", app in _DREAM)
        self.silent = route.receiver_options.get("silent_settings") is True
        self.drop_motion = route.receiver_options.get("drop_motion") is True
        self.time = app in _DREAM or route.receiver_options.get("clock_and_alarm") is True
        self.software = b""
        if app in _DREAM and not self.silent:
            self.software = b"\x0a" if app == "dreamhd" else b"\x07"
        elif app == "beyosa" and route.receiver_options.get("software") is True:
            self.software = b"\xff\x24"
        elif app == "neomotion" and link != G2:
            self.software = b"\x0a" if self.light and not self.divided else b"\x06"
        flags = self.software[0] if self.software else 0
        self.yoga = bool(flags & 2)
        # Beyosa uses bit 2. The Dream and NeomotionF flags use significant bit
        # three from the left, including HD's corrected non-aligned case 0A.
        rgb = flags & 4 if app == "beyosa" else f"{flags:b}"[2:3] == "1"
        self.picker = self.light and (not self.divided or app == _CURRENT_DREAM) and bool(rgb)
        self.lamp = True
        self.rgb = bytes.fromhex("332211370258" if app == "beyosa" else "33221164012c")
        self.automatic = False
        self.levels = [2, 4]
        self.alarm = bytes.fromhex("0000000700000000")
        queries = {"dreamhd": _HD, "duroflex_wave": _WAVE}.get(app, _PHONE)
        if link.tx != G2.tx or link.name is not None:
            self.startup = tuple(q for q in queries for _ in range(2))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if (
            action == "subscribe"
            and self.link == G3
            and uuid == G3.name
            and self.subscribed
            and not self.remaining
        ):
            return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and self.link == G2:
            # The shared NeomotionF channel has no query train. It still needs a layout.
            notify(uuid, _report(0x0F, b"\0"))
        return result

    def rename(self, data: bytes) -> None:
        if self.wrapped_name:
            if len(data) < 4 or data[:3] != b"\x01\xfc\x07" or data[3] != len(data) - 4:
                raise ValueError("Invalid wrapped name")
            data = data[4:]
        pattern = rb"[ -~]{1,20}" if self.app == "dreamhd" else rb"[0-9A-Za-z]{1,20}"
        if (
            not self.can_rename
            or not re.fullmatch(pattern, data)
            or (self.app in ("neomotion", _CURRENT_DREAM) and self.wrapped_name and 10 <= len(data) <= 15)
        ):
            raise ValueError("Invalid name or name channel")

    def _settings(self, notify: Notify) -> None:
        notify(self.link.rx, _report(0x52, self.rgb + bytes([self.lamp])))

    def _automatic(self, notify: Notify) -> None:
        enabled = self.automatic if self.app == "dreamhd" else not self.automatic
        notify(self.link.rx, _report(0x53, bytes([enabled])))

    def _query(self, key: bytes, notify: Notify) -> None:
        rx = self.link.rx
        if key == b"\x00\x40" and self.app in ("dreamhd", "neomotion", "duroflex_wave", _CURRENT_DREAM):
            notify(rx, _report(0x0F, b"\0"))
        if key == b"\x00\x40\0" and self.software:
            notify(rx, _report(0x0E, self.software))
            if self.picker:
                self._automatic(notify)
        if key in (b"\x00\x01\x00", b"\x00") and self.light and not self.silent:
            self._settings(notify)
        if key == b"\x00\x08" and self.massage and not self.silent:
            self._levels(notify)
        if key == b"\x00\x10" and self.time:
            notify(rx, _report(0x51, self.alarm))
        if self.app in _DREAM and key == b"\x00\x10" and len(self.remaining) == 2:
            # Give an automatic clock reply a full query interval before the next pair.
            self.remaining = (b"\x50", *self.remaining)
            notify(rx, _report(0x50))
        elif (
            self.app not in _DREAM and not self.remaining and key == self.startup[-1] and self.time
        ):
            notify(rx, _report(0x50))

    def _levels(self, notify: Notify) -> None:
        if self.app == "beyosa":
            notify(self.link.rx, _report(6, bytes((self.levels[0], 0, self.levels[1], 0, 0))))
        else:
            self.status(notify, 6, self.levels[0], self.levels[1], self.lamp)

    def _massage(self, key: bytes, notify: Notify) -> bool:
        if key == (b"\x11\0\0" if self.divided else b"\x11\x08") or (
            self.app in _DREAM and key == b"\x11\x08"
        ):
            self.levels = [0, 0]
        elif key == (b"\x16\0\0" if self.divided else b"\x16\x0a"):
            if not self.short:
                self.pending = (LONG,)
            return True
        elif len(key) == 3 and key[2] in (0, 2, 3, 4):
            op, prefix, value = key
            other = 0x22 if self.divided or self.layout in (*_SPLIT, "split_series") else 0x14
            standard_wake = self.app == _CURRENT_DREAM and prefix == 8 and value > 0
            if op not in (0x12, other) and not (standard_wake and op == 0x14):
                return False
            if self.divided and prefix == 0:
                self.pending = (LONG,)
            elif prefix != 8 or (self.layout == _BILATERAL and not standard_wake):
                return False
            # A split receiver reports the two backs. Its foot wake (14)
            # has no slot in that report.
            if op in (0x12, other):
                self.levels[int(op == other)] = value
        else:
            return False
        if not self.silent:
            self._levels(notify)
        return True

    def refresh(self, key: bytes) -> None:
        # The two phone wake routines repeat a preset and end it with two long releases.
        if key not in self.moves and self.app in ("dreamask", "dreamotion"):
            self.pending = (LONG, LONG)

    def _preset(self, key: bytes) -> bool:
        op, payload = key[0], key[1:]
        if op in (7, 8, 9) and payload == (b"\0\0" if self.divided else b"\x01"):
            if op != 8 and self.app == "beyosa" and not self.software:
                return False
        elif op in (10, 11, 12, 13, 0x34, 0x35) and payload == (b"\x01" if self.short else b"\0\0"):
            if self.app == "beyosa" and not self.software or op >= 0x34 and self.app != "beyosa":
                return False
            if op % 2 == 0:
                return True
        elif not (
            self.yoga and (key == b"\x28\0\0" or self.app == "beyosa" and key == b"\x18\0\0")
        ):
            return False
        self.pressed = key
        self.pending = (SHORT,) if self.short else (LONG,)
        return True

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        if key in self.startup:
            self._query(key, notify)
        elif key[0] == 0x50 and self.time:
            _clock(key[1:])
        elif key[0] == 0x51 and self.time:
            _alarm(key[1:], yoga=self.yoga)
            self.alarm = key[1:]
            notify(self.link.rx, _report(0x51, self.alarm))
        elif self._preset(key) or self.massage and self._massage(key, notify):
            return
        elif self.light and key == (b"\x0f" if self.short else b"\x0f\0\0"):
            self.pending = (SHORT,) if self.short else (SHORT, LONG)
            if self.app == "duroflex_wave":
                self.lamp = not self.lamp
            if self.app != "beyosa" and not self.silent:
                self.status(notify, 5, 0, 0, self.lamp)
        elif (
            key[0] == 0x52
            and self.light
            and self.app != "duroflex_wave"
            and (not self.silent or self.app == "neomotion")
        ):
            if len(key) != 8 or key[4] > 100 or key[-1] > 1:
                raise ValueError("Invalid RGB settings")
            self.rgb = key[1:-1]
            self.lamp = bool(key[-1])
            if not self.silent:
                self._settings(notify)
        elif key == b"\x29\0\0" and self.picker:
            self.automatic = not self.automatic
            self._automatic(notify)
            if self.app == "dreamhd":
                self.pending = (SHORT,)
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.drop_motion
            and self.app == "dreamask"
            and self.link == G3
            and self.lost == b"\x01\x01"
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Not connected to bed")
        ):
            return "The G3 link dropped during back-up, before the next refresh and release."
        if self.app in _DREAM:
            if error != "ValueError":
                return None
            if (
                self.silent
                and name in ("lights_toggle", "lights_on", "lights_off")
                and declared == (name == "lights_toggle")
                and detail == _UNKNOWN_LIGHT
            ):
                return (
                    "Without a 52 report an RGB write would overwrite the unknown color and timer."
                )
            if declared:
                return None
            if (
                self.divided
                and name in ("massage_foot_up", "massage_foot_down")
                and detail == "This bed model has no such massage zone"
            ):
                return "On divided beds the second massage zone is the right back."
            if (
                not self.yoga
                and name == "preset_yoga"
                and detail
                == "The bed has not reported that it offers yoga. Reconnect it and try again"
            ):
                return "The receiver did not advertise Yoga in a software report."
            if not self.picker:
                feature = {"light_color": "Color", **dict.fromkeys(_AUTO, "Automatic")}.get(name)
                if (
                    feature
                    and detail == f"{feature} lighting requires the bed's reported capability"
                ):
                    return "The light picker needs a supported layout and software report."
            return axis_refusal(self.layout, name, error, detail)
        if declared or error != "ServiceValidationError":
            return None
        if self.app == "neomotion":
            missing = dict.fromkeys(
                ("head_up", "head_down"), "Select the motor layout shown in the NeomotionF app."
            )
            if not self.can_rename:
                missing["rename_device"] = (
                    "The selected bed does not support changing the Bluetooth name."
                )
            if not self.time:
                missing["sync_clock"] = "Contract Test Bed has no clock to set."
            if not self.yoga:
                missing["preset_yoga"] = (
                    "The receiver has not reported support for this preset, or the selected memory position is unavailable."
                )
            if not self.light:
                missing.update(
                    dict.fromkeys(
                        ("lights_toggle", "lights_on", "lights_off"),
                        "The selected bed does not support changing the under-bed light.",
                    )
                )
            if not self.picker:
                missing.update(
                    dict.fromkeys(
                        ("light_color", *_AUTO),
                        "Wait for the bed to report its light settings before changing them.",
                    )
                )
            if self.light and self.silent:
                missing.update(
                    dict.fromkeys(
                        ("lights_on", "lights_off"),
                        "Wait for the bed to report its light settings before changing them.",
                    )
                )
            if missing.get(name) == detail:
                return "NeomotionF does not offer this control on the selected layout, channel or reported features."
            return None
        unavailable: dict[str, str] = {}
        if not self.massage:
            unavailable.update(dict.fromkeys(("massage_mode_step", "massage_off"), "massage"))
        if not self.time:
            unavailable["sync_clock"] = "clock"
        if self.app == "beyosa":
            unavailable.update(head_up="head_up", head_down="head_down", head_stop="neck movement")
            unavailable.update(
                dict.fromkeys(("feet_up", "feet_down", "feet_stop"), "foot movement")
            )
            if not self.software:
                for key in ("zero_g", "anti_snore", "tv", "yoga"):
                    unavailable[f"preset_{key}"] = key
                unavailable.update(memory_recall_1="memory slot", memory_program_1="memory slot")
            if not self.light or self.picker:
                unavailable["lights_toggle"] = "under-bed light toggle"
            if not self.picker:
                unavailable.update(
                    lights_on="light settings",
                    lights_off="light settings",
                    light_color="light color",
                )
                unavailable.update(dict.fromkeys(_AUTO, "automatic light"))
        elif not self.light:
            unavailable["lights_toggle"] = "under-bed light"
            unavailable.update(
                dict.fromkeys(("lights_on", "lights_off"), "light on/off without receiver state")
            )
        if (
            name in unavailable
            and detail == f"Contract Test Bed does not support {unavailable[name]}."
        ):
            return f"The {self.app} layout and receiver reports do not enable {unavailable[name]}."
        return None


class Dreamotion108Bed(DreamBed):
    """Dream Motion 1.0.8, including split alarm and a G2 writer after a name family."""

    def __init__(self, route: Route, layout: str, link: Link, channels: tuple[Link, ...]) -> None:
        super().__init__(route, _CURRENT_DREAM, layout, link)
        # G1 selects the encoding even if G3 supplies the final name channel.
        self.wrapped_name = self.wrapped_name and G1 not in channels
        self.channels = channels
        self.flat_repeated = False
        self.last_preset_ms = 0
        self.current_ms = 0
        self.massage = route.entry_data.get("has_massage", False) or layout in ("split_series", "split_after_bilateral")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.flat_repeated:
            self.pending = ()
            self.pressed = None
            self.flat_repeated = False
        if action == "subscribe":
            if uuid in {link.rx for link in self.channels} and uuid != self.link.rx:
                return b""
            if uuid == self.link.name and self.subscribed:
                return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and uuid == G2.rx and not self.startup:
            # The app issues no readiness queries on G2 alone. Supply independent notifications.
            self._query(b"\x00\x40\x00", notify)
            self._query(b"\x00\x01\x00", notify)
            self._query(b"\x00\x08", notify)
            notify(uuid, _report(0x51, self.alarm))
        return result

    def validate_next(self, key: bytes, now_ms: int) -> None:
        self.current_ms = now_ms

    def refresh(self, key: bytes) -> None:
        if key in self.moves:
            return
        if key[0] == 8 and self.current_ms - self.last_preset_ms >= 100:
            self.flat_repeated = True
        if not self.flat_repeated:
            split = self.layout in ("split_series", "split_after_bilateral")
            self.pending = (LONG,) * (3 if key[0] == 0x0D and not split else 2)
        self.last_preset_ms = self.current_ms

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        if key in _PHONE and not self.startup:
            self._query(key, notify)
            return
        if key == SHORT:
            # The alarm worker ends each massage burst with the short release.
            return
        if key == b"\x11\x08" and not self.massage:
            # The alarm Stop action unconditionally sends the standard massage stop.
            return
        super().command(key, now_ms, notify)
        if self.pressed == key:
            self.last_preset_ms = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if reason := super().intended(name, error, detail, declared=declared):
            return reason
        if declared:
            return None
        if error == "ValueError" and name == "rename_device" and not self.can_rename and detail == "This bed cannot be renamed":
            return "This GATT route has no writable name channel."
        if error == "ValueError" and not self.light and name in ("lights_toggle", "lights_on", "lights_off") and detail == "Lighting was not configured":
            return "Lighting was disabled during setup."
        if error == "ValueError" and not self.massage and name.startswith("massage_") and detail == "This bed model has no such massage zone":
            return "Massage was disabled during setup."
        if error == "ValueError" and name in ("massage_foot_up", "massage_foot_down") and self.layout in (
            "standard_3_split_upper", "split_series", "split_after_bilateral",
        ) and detail == "This bed model has no such massage zone":
            return "The split layout exposes back massage. Foot massage is available in the alarm."
        axis, _, direction = name.rpartition("_")
        axis = "head" if axis == "neck" else axis
        if error == "ValueError" and direction in ("up", "down") and detail == f"{axis} is unavailable for {self.layout}":
            return "This axis is not on the selected motor layout."
        if error == "ServiceValidationError" and not self.massage and name.startswith("massage_"):
            return "Massage was disabled during setup."
        return None


def _alarm_call(app: str) -> Description:
    if app == "dreamhd":
        return method(
            "configure_clock_alarm", enabled=True, weekdays=[], hour=7, minute=0, preset="zero_g"
        )
    if app in _DREAM:
        return method(
            "configure_clock_alarm",
            enabled=True,
            weekdays=[0, 2, 4],
            hour=6,
            minute=30,
            preset="memory_1",
            head_level=2,
            foot_level=3,
        )
    days, action, back, foot = {
        "beyosa": ([0, 6], "memory_1", 2, 0),
        "duroflex_wave": ([0, 2, 6], "memory_2", 2, 3),
        "avanti_motion": ([0, 2, 6], "zero_g", 1, 3),
        "avanti_plain": ([0, 2, 6], "zero_g", 0, 0),
        "neomotion": ([0, 2, 6], "zero_g", 1, 3),
        "vitapur_risepro": ([0, 2, 6], "wake_up", 1, 3),
        "vitapur_plain": ([0, 2, 6], "sleep", 0, 0),
        "dream_motion": ([0, 2, 6], "yoga", 1, 3),
        "dream_motion_plain": ([0, 2, 6], "anti_snore", 0, 0),
        "dream_comfort": ([0, 2, 6], "yoga", 1, 3),
        "dream_comfort_plain": ([0, 2, 6], "anti_snore", 0, 0),
    }[app]
    return method(
        "configure_alarm",
        {
            "alarm": {
                "reference_time": "local_start",
                "record_identity": None,
                "enabled": True,
                "weekdays": days,
                "hour": 7,
                "minute": 30,
                "wake_action": action,
                "head_massage_level": back,
                "foot_massage_level": foot,
            }
        },
    )


def _dream_recipe(route: Route) -> Recipe | None:
    data = route.entry_data
    app = route.bed_type
    if app == "jiecang_app":
        app = data.get("jiecang_app_profile", "")
        if app == _CURRENT_DREAM:
            return _dreamotion_108_recipe(route)
        if app not in _DREAM:
            return None
        layout = data.get("jiecang_app_layout")
        if layout not in STANDARD or (app == "dreamhd" and layout == _BILATERAL):
            return None
        link = {"g1": G1, "g3": G3}.get(data.get("jiecang_app_transport", ""))
    elif app == "beyosa":
        layout = data.get("jiecang_app_layout", "standard_2")
        if layout not in ("standard_2", _BILATERAL):
            return None
        link = {"g1": G1, "g3": G3}.get(data.get("beyosa_receiver", ""))
    elif app in ("duroflex_wave", "neomotion"):
        layout = route.variant
        if app == "duroflex_wave":
            if layout not in ("standard_2", "standard_3_split_upper"):
                return None
            links = (G1, G3)
        else:
            if layout not in ("standard_2", "split_after_bilateral", _BILATERAL):
                return None
            links = (G1, G2, G3)
        available = [item for item in links if item.present(route)]
        if len(available) != 1:
            return None
        link = available[0]
    else:
        return None
    if link is None or not link.present(route):
        return None
    bed = DreamBed(route, app, layout, link)
    return Recipe(
        bed,
        renew=(1200, 800),
        stop_ms=1350,
        timed_lease=app in ("neomotion", "duroflex_wave"),
        lease_control="back_up" if app == "beyosa" else None,
        loss_after_ms=350 if bed.drop_motion else None,
        extra={
            **({"fault:link_loss": method("move_back_up")} if bed.drop_motion else {}),
            **({"alarm:enabled": _alarm_call(app)} if bed.time else {}),
            **({"stop_after_flat": steps(method("preset_flat"), method("stop_all"))}
               if app in (*_DREAM, "beyosa", "duroflex_wave", "neomotion") else {}),
        },
        observe_after={"alarm:enabled": ("alarm",)} if bed.time and app not in _DREAM else {},
    )


_DREAMASK_PARTS = {
    "standard_2": (0x003, "01 02 03 04 05 06"),
    "standard_3_neck": (0x043, "01 02 03 04 19 1a"),
    "standard_3_lumbar": (0x083, "01 02 03 04 1b 1c"),
    "standard_3_hi_low": (0x103, "01 02 03 04 19 1a"),
    "standard_3_split_upper": (0x00B, "01 02 03 04 20 21 23 24"),
    "standard_4_bilateral": (0x03C, "01 02 03 04 20 21 23 24 2a 2b 2c 2d"),
    "standard_4_legacy": (0x0C3, "01 02 03 04 19 1a 1b 1c"),
    "split_series": (0x00F, "01 02 03 04 20 21 23 24"),
    "split_after_bilateral": (0x00F, "01 02 03 04 20 21 23 24"),
}


class DreamaskV2Bed(DreamBed):
    """Reference receiver for the ERGOBALANCE 2.0 part and feature reports."""

    def __init__(self, route: Route, layout: str, link: Link) -> None:
        super().__init__(route, "dreamask", "standard_2", link)
        self.layout = layout
        self.parts, opcodes = _DREAMASK_PARTS[layout]
        payload = b"\0\0" if layout == _BILATERAL else b"\x01"
        self.moves = {bytes([op]) + payload for op in bytes.fromhex(opcodes)}
        self.divided = layout in (_BILATERAL, "split_after_bilateral")
        self.split = layout in ("split_series", "split_after_bilateral")
        self.right = self.divided or self.split or layout == "standard_3_split_upper"
        self.software = b"\x0e" if link == G2 else b"\xdf\x04"
        self.picker = self.light and not self.divided
        self.legacy_light_only = route.receiver_options.get("legacy_light_only") is True
        self.automatic_report = self.picker and not route.receiver_options.get("blind_automatic_light")
        self.alarm = bytes.fromhex("01012a061e060203")
        if route.receiver_options.get("wide_rgb"):
            self.rgb = bytes.fromhex("332211ffffff")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and self.link == G2:
            result = Receiver.respond(self, action, uuid, data, now_ms, notify)
            notify(uuid, _report(0x0E, self.software))
            notify(uuid, _report(0x51, self.alarm))
            return result
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and uuid == self.link.rx:
            if self.automatic_report:
                # Independent feedback. No command is known to solicit it.
                self._automatic(notify)
            if self.legacy_light_only:
                self.status(notify, 5, 0, 0, self.lamp)
        return result

    def _query(self, key: bytes, notify: Notify) -> None:
        if key == b"\x00\x40\0":
            notify(self.link.rx, _report(0x0E, self.software))
            return
        if key == b"\x00\x01\0" and self.legacy_light_only:
            return
        super()._query(key, notify)
        if key == b"\x00\x40":
            notify(self.link.rx, _report(0x0F, self.parts.to_bytes(2, "little")))
            # Synthetic association. The app does not tie 11 to a request.
            notify(self.link.rx, _report(0x11, bytes([8 if self.light else 0])))

    def rename(self, data: bytes) -> None:
        if self.link == G3 and 10 <= len(data) - 4 <= 15:
            raise ValueError("G3 has no valid name frame in this range")
        super().rename(data)

    def _massage(self, key: bytes, notify: Notify) -> bool:
        if len(key) == 3 and key[0] in (0x12, 0x14, 0x22) and key[2] in (0, 2, 3, 4):
            op, prefix, value = key
            if prefix == 0 and self.divided and op in (0x12, 0x22):
                self.pending = (LONG,)
            elif prefix != 8 or op == 0x22 and not self.right:
                return False
            self.levels[int(op != 0x12)] = value
            self._levels(notify)
            return True
        return super()._massage(key, notify)

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        if key == SHORT:
            return
        if key == b"\x11\x08":
            self.levels = [0, 0]
            if self.massage:
                self._levels(notify)
            return
        if key == b"\x29\0\0" and self.picker:
            self.automatic = not self.automatic
            return
        if self.light and key[0] == 0x52:
            if len(key) != 8 or key[-1] not in (0, 1):
                raise ValueError("Invalid under-bed light frame")
            self.rgb = key[1:-1]
            self.lamp = bool(key[-1])
            if not self.legacy_light_only:
                self._settings(notify)
            return
        if key in (b"\x0a\0\0", b"\x0c\0\0"):
            notify(self.link.rx, _report(0x10, b"\x03"))
        super().command(key, now_ms, notify)

    def refresh(self, key: bytes) -> None:
        if key == b"\x28\0\0" or key == b"\x0d\0\0" and not self.split:
            self.pending = (LONG, LONG, LONG)
        else:
            super().refresh(key)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError":
            if name in {"head_up", "head_down", "neck_up", "neck_down", "lumbar_up",
                        "lumbar_down", "bed_height_up", "bed_height_down"}:
                return "The selected layout does not expose that actuator."
            if name in {"massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down"}:
                return "The zone has a level control rather than a separate step control."
            if not self.light and name in {"lights_on", "lights_off", "lights_toggle"}:
                return "This receiver does not expose a light."
            if not self.massage and name in {"massage_off", "massage_mode_step"}:
                return "The receiver has no enabled massage zones."
            if not self.picker and name in {"light_color", *_AUTO}:
                return "This layout does not expose the light picker."
            if name in _AUTO and not self.automatic_report:
                return "Without a power report the automatic light is a toggle button."
            if not self.can_rename and name == "rename_device":
                return "The G2 receiver has no name channel."
        if declared and name == "fault:link_loss" and error in {"ConnectionError", "BedNotConnectedError"}:
            return "The active motion link dropped before the next write or release."
        return super().intended(name, error, detail, declared=declared)


def _dreamask_v2_recipe(route: Route) -> Recipe | None:
    layout = route.receiver_options["physical_layout"]
    if layout not in _DREAMASK_PARTS:
        return None
    link = next((link for link in (G1, G2, G3) if link.present(route)), None)
    if link is None:
        return None
    bed = DreamaskV2Bed(route, layout, link)
    alarm = {
        "reference_time": "local_start", "record_identity": None,
        "weekdays": [0, 2, 4], "hour": 6, "minute": 30, "wake_action": "yoga",
        "head_massage_level": 2 if bed.massage else 0,
        "foot_massage_level": 3 if bed.massage else 0,
    }
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350,
        loss_after_ms=350 if bed.drop_motion else None,
        observe_after_notify=("layout", "memory_completion"),
        extra={
            "alarm:enabled": method("configure_alarm", {"alarm": {**alarm, "enabled": True}}),
            "alarm:disabled": method("configure_alarm", {"alarm": {
                **alarm, "enabled": False, "wake_action": "flat",
                "head_massage_level": 0, "foot_massage_level": 0,
            }}),
            "wake:yoga": method("execute_wake_routine", preset="yoga", head_level=int(bed.massage)),
            "wake:memory_2": method("execute_wake_routine", preset="memory_2"),
            **({"fault:link_loss": method("move_back_up")} if bed.drop_motion else {}),
        },
    )


def _dreamotion_108_recipe(route: Route) -> Recipe | None:
    layout = route.entry_data.get("jiecang_app_layout")
    if layout not in _CURRENT_MOVES:
        return None
    selected = route.entry_data.get("jiecang_app_transport", "auto")
    links = {link.service: (key, link) for key, link in (("g1", G1), ("g2", G2), ("g3", G3))}
    channels = tuple(
        link for service in route.layout["services"]
        if service in links
        for key, link in (links[service],)
        if selected in ("auto", key) and link.present(route)
    )
    if not channels:
        return None
    writer = channels[-1]
    name = next((channel.name for channel in reversed(channels) if channel.name), None)
    bed = Dreamotion108Bed(route, layout, Link(writer.service, writer.tx, writer.rx, name), channels)
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350,
        extra={
            **({"timed:back_up": {**timed_move("back", True, 350), "keywords": True}}
               if route.sid == "jiecang_app:dreamotion_108:standard_2:g1" else {}),
            "alarm:enabled": method(
                "configure_clock_alarm", enabled=True, weekdays=[0, 2, 4], hour=6, minute=30,
                preset="memory_1", head_level=2 if bed.massage else 0, foot_level=3 if bed.massage else 0,
            ),
            "wake:memory_2": method(
                "execute_wake_routine", preset="memory_2",
                head_level=1 if bed.massage else 0, foot_level=3 if bed.massage else 0,
            ),
        },
        observe_after={"alarm:enabled": ("alarm",)},
    )


# Avanti Motion 1.2.9. Explicit picker layouts, plus the fresh direct-address screen.
_AVANTI = {
    "livposition": ("01 02 03 04", False, False),
    "livlt": ("01 02 03 04", True, True),
    "livwell": ("01 02 03 04 19 1a 1b 1c", True, True),
    "livposition_head_split": ("01 02 03 04 20 21 23 24", False, False),
    "livlt_head_split": ("01 02 03 04 20 21 23 24", True, True),
    "livposition_split": ("01 02 03 04 20 21 23 24 2a 2b 2c 2d", False, False),
    "livlt_split": ("01 02 03 04 20 21 23 24 2a 2b", True, True),
    "direct": ("01 02 03 04 19 1a 1b 1c", False, True),
}


class Avanti(Receiver):
    """No positions. The seven-byte layout reply admits the selected controls."""

    def __init__(self, link: Link, model: str) -> None:
        axes, self.light, self.massage = _AVANTI[model]
        self.model = model
        self.divided = model in ("livlt_split", "livposition_split")
        self.payload = b"\0\0" if self.divided else b"\x01"
        super().__init__(link, bytes.fromhex(axes), self.payload, (SHORT,))
        self.startup = () if link == G2 else tuple(q for q in _PHONE for _ in range(2))
        self.alarm = bytes.fromhex("010082061e030000")
        self.rgb = bytes.fromhex("33221164012c01")
        self.levels = [2, 4]
        self.human = 1
        self.clock_requested = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == G3.name and self.link == G3 and self.subscribed and not self.remaining:
            return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and self.link == G2:
            for op, payload in ((15, b"\0"), (14, b"\x02"), (81, self.alarm), (80, b"")):
                notify(uuid, _report(op, payload))
        return result

    def rename(self, data: bytes) -> None:
        if self.link == G3:
            if data[:3] != b"\x01\xfc\x07" or len(data) < 5 or data[3] != len(data) - 4 or 10 <= data[3] <= 15:
                raise ValueError("Invalid Avanti name envelope")
            data = data[4:]
        if self.link == G2 or not re.fullmatch(rb"[0-9A-Za-z]{1,20}", data):
            raise ValueError("Invalid Avanti name")

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        rx = self.link.rx
        if key == b"\x00\x40\x00":
            notify(rx, _report(14, b"\x02"))
            if self.model == "livwell":
                notify(rx, _report(0x53, bytes([self.human])))
            if not self.remaining and not self.clock_requested:
                self.clock_requested = True
                notify(rx, _report(0x50))
        elif key == b"\x00\x40":
            notify(rx, _report(15, b"\0"))
        elif key == b"\x00\x01\x00":
            if self.light:
                notify(rx, _report(0x52, self.rgb))
        elif key == b"\x00\x08":
            if self.massage:
                self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        elif key == b"\x00\x10":
            notify(rx, _report(0x51, self.alarm))
        elif key == b"\x00\x50":
            return
        elif key[0] == 0x50:
            _clock(key[1:])
        elif key[0] == 0x51:
            _alarm(key[1:], yoga=True)
            self.alarm = key[1:]
            notify(rx, _report(0x51, self.alarm))
        elif key[0] in (7, 8, 9) and key[1:] == self.payload or key[0] in (10, 11, 12, 13, 40) and key[1:] == b"\0\0":
            return
        elif key == b"\x29\0\0" and self.model == "livwell":
            self.human ^= 1
            notify(rx, _report(0x53, bytes([self.human])))
        elif key[0] == 0x52 and self.light and len(key) == 8 and key[4] <= 100 and key[-1] in (0, 1):
            self.rgb = key[1:]
            notify(rx, _report(0x52, self.rgb))
        elif self.light and key == b"\x0f\0\0":
            self.status(notify, 5, 0, 0, bool(self.rgb[-1]))
        elif key == b"\x11\x08" or (self.divided and self.massage and key == b"\x11\0\0"):
            self.levels = [0, 0]
            self.status(notify, 6, 0, 0, bool(self.rgb[-1]))
        elif self.massage and key == (b"\x16\0\0" if self.divided else b"\x16\x0a"):
            return
        elif len(key) == 3 and key[2] in (0, 2, 3, 4) and self.massage:
            second = 0x22 if "split" in self.model else 0x14
            if key[0] not in (0x12, second) or key[1] != (0 if self.divided else 8):
                raise ValueError("Wrong massage zone or layout")
            self.levels[int(key[0] == second)] = key[2]
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        unavailable = {}
        if self.model != "livwell":
            unavailable.update(dict.fromkeys(
                ("light_color", *_AUTO), "Wait for the bed to report its light settings before changing them.",
            ))
        if not self.light:
            unavailable.update(dict.fromkeys(
                ("lights_toggle", "lights_on", "lights_off"),
                "Contract Test Bed does not support changing the under-bed light.",
            ))
        if not self.massage:
            unavailable["massage_off"] = "The selected bed does not support stopping massage."
            unavailable["massage_mode_step"] = "Contract Test Bed does not support massage."
        if self.link == G2:
            unavailable["rename_device"] = "The selected bed does not support changing the Bluetooth name."
        if unavailable.get(name) == detail:
            return "The selected model, its current lighting reports or the shared channel omit this control."
        return None


def _avanti_recipe(route: Route) -> Recipe | None:
    link = next((candidate for candidate in (G1, G2, G3) if candidate.present(route)), None)
    if not link or route.variant not in _AVANTI:
        return None
    bed = Avanti(link, route.variant)
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350, timed_lease=True,
        extra={
            "alarm:enabled": _alarm_call("avanti_motion" if bed.massage else "avanti_plain"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        },
        observe_after={"alarm:enabled": ("alarm",)},
    )


# Vitapur RisePro 1.0.1: up and down opcodes per layout the owner can pick.
_VITAPUR = {
    "standard_2": "01 02 03 04",
    "standard_3_neck": "01 02 03 04 19 1a",
    "standard_3_lumbar": "01 02 03 04 1b 1c",
    "standard_3_hi_low": "01 02 03 04 19 1a",
    "standard_3_split_upper": "01 02 03 04 20 21 23 24",
    "standard_4_legacy": "01 02 03 04 19 1a 1b 1c",
    "standard_4_bilateral": "01 02 03 04 20 21 23 24 2a 2b 2c 2d",
}


class Vitapur(Receiver):
    """No positions. Opcode 0F opens the controls; reply timing is synthetic."""

    def __init__(self, link: Link, layout: str, *, light: bool, massage: bool, options: Mapping[str, object]) -> None:
        self.divided = layout == "standard_4_bilateral"
        self.payload = b"\0\0" if self.divided else b"\x01"
        super().__init__(link, bytes.fromhex(_VITAPUR[layout]), self.payload, (SHORT, LONG))
        self.startup = () if link == G2 else tuple(q for q in _PHONE for _ in range(2))
        self.light, self.massage = light, massage
        self.second = 0x22 if self.divided or layout == "standard_3_split_upper" else 0x14
        # 07 passes the app's light test and 06 fails it. Both carry the Yoga bit.
        self.features = 0x07 if options.get("light_test", True) else 0x06
        self.reports_automatic = light and not self.divided and options.get("automatic_report", True)
        self.alarm = bytes.fromhex("010082061e030003")
        self.rgb = bytes.fromhex("33221164012c01")
        self.levels = [2, 4]
        self.human = 1
        self.clock_requested = False
        self.last: tuple[bytes, int] = (b"", 0)
        self.repeated = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == G3.name and self.link == G3 and self.subscribed and not self.remaining:
            return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and self.link == G2:
            # The app sends this receiver no queries; it must report unasked.
            for op, payload in ((15, b"\0"), (14, bytes((self.features,))), (81, self.alarm), (80, b"")):
                notify(uuid, _report(op, payload))
        return result

    def rename(self, data: bytes) -> None:
        if self.link == G3:
            if data[:3] != b"\x01\xfc\x07" or len(data) < 5 or data[3] != len(data) - 4 or 10 <= data[3] <= 15:
                raise ValueError("Invalid Vitapur name envelope")
            data = data[4:]
        if self.link == G2 or not re.fullmatch(rb"[0-9A-Za-z]{1,20}", data):
            raise ValueError("Invalid Vitapur name")

    def _expect(self, key: bytes, *releases: bytes) -> None:
        self.pressed, self.pending = key, releases

    def validate_next(self, key: bytes, now_ms: int) -> None:
        self.repeated = key == self.last[0] and now_ms - self.last[1] <= 100
        self.last = key, now_ms
        if key == LONG and self.pending == self.releases and self.pressed in (b"\x2a\0\0", b"\x2b\0\0"):
            # Sleep and Wake up equal the right foot arrows here, but end with the long release alone.
            self.pending = (LONG,)

    def refresh(self, key: bytes) -> None:
        # A held Flat repeats every 100 ms and has no release of its own.
        if key[0] == 0x08:
            self.pending = ()

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        rx, op, fields = self.link.rx, key[0], key[1:]
        if key == b"\x00\x40\x00":
            notify(rx, _report(14, bytes((self.features,))))
            if self.reports_automatic:
                notify(rx, _report(0x53, bytes((self.human,))))
            if not self.remaining and not self.clock_requested:
                self.clock_requested = True
                notify(rx, _report(0x50))
        elif key == b"\x00\x40":
            notify(rx, _report(15, b"\0"))
        elif key == b"\x00\x01\x00":
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x00\x08":
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        elif key == b"\x00\x10":
            notify(rx, _report(0x51, self.alarm))
        elif key == b"\x00\x50":
            return
        elif op == 0x50:
            _clock(fields)
        elif op == 0x51:
            if fields[5] in (7, 8):
                _alarm(fields[:5] + b"\0" + fields[6:])
            else:
                _alarm(fields, yoga=True)
            self.alarm = fields
            notify(rx, _report(0x51, self.alarm))
        elif op == 0x08 and fields == self.payload:
            if not self.repeated:
                self._expect(key, LONG)
        elif op in (0x07, 0x09) and fields == self.payload or op in (0x0B, 0x0D, 0x28, 0x2A, 0x2B) and fields == b"\0\0":
            self._expect(key, LONG)
        elif op in (0x0A, 0x0C) and fields == b"\0\0":
            return
        elif key == b"\x29\0\0" and self.light and not self.divided:
            self.human ^= 1
            if self.reports_automatic:
                notify(rx, _report(0x53, bytes((self.human,))))
        elif op == 0x52 and self.light and len(fields) == 7 and fields[3] <= 100 and fields[-1] in (0, 1):
            self.rgb = fields
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x0f\0\0" and self.light:
            self.status(notify, 5, 0, 0, bool(self.rgb[-1]))
            self._expect(key, SHORT, LONG)
        elif self.massage and key == (b"\x11\0\0" if self.divided else b"\x11\x08"):
            self.levels = [0, 0]
            self.status(notify, 6, 0, 0, bool(self.rgb[-1]))
        elif self.massage and key == (b"\x16\0\0" if self.divided else b"\x16\x0a"):
            self._expect(key, LONG)
        elif (
            self.massage and op in (0x12, self.second) and len(fields) == 2
            and fields[0] == (0 if self.divided else 8) and fields[1] in (0, 2, 3, 4)
        ):
            self.levels[int(op == self.second)] = fields[1]
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
            if self.divided:
                self._expect(key, LONG)
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        light_state = "Wait for the bed to report its light settings before changing them."
        unavailable = dict.fromkeys(("light_color", *_AUTO), light_state)
        if not self.light:
            unavailable |= dict.fromkeys(
                ("lights_toggle", "lights_on", "lights_off"),
                "The selected bed does not support changing the under-bed light.",
            )
        if not self.massage:
            unavailable |= {
                "massage_off": "The selected bed does not support stopping massage.",
                "massage_mode_step": "The selected bed does not support changing massage mode.",
            }
        if self.link == G2:
            unavailable["rename_device"] = "The selected bed does not support changing the Bluetooth name."
        if unavailable.get(name) == detail:
            return "The owner's answers, the bed's light test or the shared channel omit this control."
        return None


def _vitapur_recipe(route: Route) -> Recipe | None:
    link = next((candidate for candidate in (G1, G2, G3) if candidate.present(route)), None)
    if not link or route.variant not in _VITAPUR:
        return None
    data = route.entry_data
    bed = Vitapur(
        link, route.variant, light=bool(data.get("has_light")), massage=bool(data.get("has_massage")),
        options=route.receiver_options,
    )
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350, timed_lease=True,
        extra={
            "alarm:enabled": _alarm_call("vitapur_risepro" if bed.massage else "vitapur_plain"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            # The four-motor new type has no buttons for these two.
            **({} if route.variant == "standard_4_bilateral" else {
                "stop_after_sleep": steps(press("vitapur_sleep"), method("stop_all")),
                "stop_after_wake_up": steps(press("vitapur_wake_up"), method("stop_all")),
            }),
        },
        observe_after={"alarm:enabled": ("alarm",)},
    )


# Dream Motion 2.4.3: up and down opcodes per layout the owner can pick.
_DREAM_MOTION = {
    "standard_2": "01 02 03 04",
    "standard_3_neck": "19 1a 01 02 03 04",
    "standard_3_lumbar": "01 02 1b 1c 03 04",
    "standard_3_hi_low": "01 02 03 04 19 1a",
    "standard_3_split_upper": "01 02 20 21 23 24 03 04",
    "standard_4_legacy": "19 1a 01 02 1b 1c 03 04",
}


class DreamMotion(Receiver):
    """No positions. Only a motor press has a release; reply contents and timing are synthetic."""

    def __init__(self, link: Link, layout: str, *, light: bool, massage: bool, options: Mapping[str, object]) -> None:
        super().__init__(link, bytes.fromhex(_DREAM_MOTION[layout]), b"\x01", (SHORT,))
        self.startup = () if link == G2 else tuple(q for q in _PHONE for _ in range(2))
        self.light, self.massage = light, massage
        self.second = 0x22 if layout == "standard_3_split_upper" else 0x14
        # A2 sets the Yoga bit and passes the app's color test; 02 has Yoga only.
        self.color = options.get("color", True) is True
        self.sensor_report = options.get("sensor_report", True) is True
        self.features = bytes((0xA2 if self.color else 0x02,))
        self.alarm = bytes.fromhex("0101820705040200")
        self.rgb = bytes.fromhex("9fab1249070801")
        self.levels = [3, 4]
        self.human = 1
        self.clock_requested = False

    def _unasked(self, notify: Notify) -> None:
        notify(self.link.rx, _report(14, self.features))
        if self.sensor_report:
            notify(self.link.rx, _report(0x53, bytes((self.human,))))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == G3.name and self.link == G3 and self.subscribed and not self.remaining:
            return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and self.link == G2:
            # The app sends this receiver no queries; it must report unasked.
            notify(uuid, _report(15, b"\0"))
            self._unasked(notify)
            notify(uuid, _report(0x51, self.alarm))
            notify(uuid, _report(0x50))
        return result

    def rename(self, data: bytes) -> None:
        if self.link == G3:
            if data[:3] != b"\x01\xfc\x07" or len(data) < 5 or data[3] != len(data) - 4 or 10 <= data[3] <= 15:
                raise ValueError("Invalid Dream Motion name envelope")
            data = data[4:]
        if self.link == G2 or not re.fullmatch(rb"[0-9A-Za-z]{1,20}", data):
            raise ValueError("Invalid Dream Motion name")

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        rx, op, fields = self.link.rx, key[0], key[1:]
        if key == b"\x00\x40\x00":
            self._unasked(notify)
            if not self.remaining and not self.clock_requested:
                self.clock_requested = True
                notify(rx, _report(0x50))
        elif key == b"\x00\x40":
            notify(rx, _report(15, b"\0"))
        elif key == b"\x00\x01\x00":
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x00\x08":
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        elif key == b"\x00\x10":
            notify(rx, _report(0x51, self.alarm))
        elif key == b"\x00\x50":
            return
        elif op == 0x50:
            _clock(fields)
        elif op == 0x51:
            _alarm(fields, yoga=True)
            if not self.massage and fields[6:] != self.alarm[6:]:
                raise ValueError("Without massage the app returns the stored alarm levels")
            self.alarm = fields
            notify(rx, _report(0x51, self.alarm))
        elif op in (7, 8, 9) and fields == b"\x01" or op in (10, 11, 12, 13, 0x28) and fields == b"\0\0":
            return
        elif key == b"\x29\0\0" and self.light:
            self.human ^= 1
            if self.sensor_report:
                notify(rx, _report(0x53, bytes((self.human,))))
        elif op == 0x52 and self.light and len(fields) == 7 and fields[3] <= 100 and fields[-1] in (0, 1):
            self.rgb = fields
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x0f\0\0" and self.light:
            self.status(notify, 5, 0, 0, bool(self.rgb[-1]))
        elif self.massage and key == b"\x11\x08":
            self.levels = [0, 0]
            self.status(notify, 6, 0, 0, bool(self.rgb[-1]))
        elif self.massage and key == b"\x16\x0a":
            return
        elif self.massage and op in (0x12, self.second) and len(fields) == 2 and fields[0] == 8 and fields[1] in (0, 2, 3, 4):
            self.levels[int(op == self.second)] = fields[1]
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        unavailable = dict.fromkeys(
            ("light_color", *_AUTO), "Wait for the bed to report its light settings before changing them.",
        )
        if not self.light:
            unavailable |= dict.fromkeys(
                ("lights_toggle", "lights_on", "lights_off"),
                "Contract Test Bed does not support changing the under-bed light.",
            )
        if not self.massage:
            unavailable |= {
                "massage_off": "The selected bed does not support stopping massage.",
                "massage_mode_step": "Contract Test Bed does not support massage.",
            }
        if self.link == G2:
            unavailable["rename_device"] = "The selected bed does not support changing the Bluetooth name."
        if unavailable.get(name) == detail:
            return "The owner's answers, the bed's reports or the shared channel omit this control."
        return None


def _dream_motion_recipe(route: Route) -> Recipe | None:
    link = next((candidate for candidate in (G1, G2, G3) if candidate.present(route)), None)
    if not link or route.variant not in _DREAM_MOTION:
        return None
    data = route.entry_data
    bed = DreamMotion(
        link, route.variant, light=bool(data.get("has_light")), massage=bool(data.get("has_massage")),
        options=route.receiver_options,
    )
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350, timed_lease=True,
        extra={
            "alarm:enabled": _alarm_call("dream_motion" if bed.massage else "dream_motion_plain"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        },
        observe_after={"alarm:enabled": ("alarm",)},
    )


# Dream Comfort 1.0.0: up and down opcodes per layout the owner can pick.
_DREAM_COMFORT = {
    "standard_2": "01 02 03 04",
    "standard_3_neck": "19 1a 01 02 03 04",
    "standard_3_lumbar": "1b 1c 01 02 03 04",
    "standard_3_hi_low": "19 1a 01 02 03 04",
    "standard_3_split_upper": "01 02 20 21 23 24 03 04",
    "standard_4_legacy": "19 1a 01 02 1b 1c 03 04",
    "standard_4_bilateral": "01 02 20 21 23 24 03 04 2a 2b 2c 2d",
}


class DreamComfort(Receiver):
    """No positions. Presets run while held; reply contents and timing are synthetic."""

    def __init__(self, link: Link, layout: str, *, light: bool, massage: bool, options: Mapping[str, object]) -> None:
        self.divided = layout == "standard_4_bilateral"
        self.payload = b"\0\0" if self.divided else b"\x01"
        super().__init__(link, bytes.fromhex(_DREAM_COMFORT[layout]), self.payload, (SHORT, LONG))
        self.startup = () if link == G2 else tuple(q for q in _PHONE for _ in range(2))
        self.light, self.massage = light, massage
        self.second = 0x22 if self.divided or layout == "standard_3_split_upper" else 0x14
        # Bit 1 is Yoga. A2 also passes the app's color test, 02 does not.
        self.yoga = options.get("yoga", True) is True
        self.features = (0xA0 if options.get("color", True) is True else 0) | (2 if self.yoga else 0)
        self.person_report = options.get("person_report") is True
        self.alarm = bytes.fromhex("0101820705040201")
        self.rgb = bytes.fromhex("9fab1249070801")
        self.levels = [3, 4]
        self.clock_requested = False
        self.recall: tuple[bytes, int] = (b"", 0)

    def _unasked(self, notify: Notify) -> None:
        notify(self.link.rx, _report(14, bytes((self.features, 0, 0))))
        if self.person_report:
            notify(self.link.rx, _report(0x53, b"\x01\0\0"))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == G3.name and self.link == G3 and self.subscribed and not self.remaining:
            return b""
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe" and self.link == G2:
            # The app sends this receiver no queries; it must report unasked.
            notify(uuid, _report(15, b"\0"))
            self._unasked(notify)
            notify(uuid, _report(0x51, self.alarm))
            notify(uuid, _report(0x50))
        return result

    def rename(self, data: bytes) -> None:
        if self.link == G3:
            if data[:3] != b"\x01\xfc\x07" or len(data) < 5 or data[3] != len(data) - 4 or 10 <= data[3] <= 15:
                raise ValueError("Invalid Dream Comfort name envelope")
            data = data[4:]
        if self.link == G2 or not re.fullmatch(rb"[0-9A-Za-z]{1,20}", data):
            raise ValueError("Invalid Dream Comfort name")

    def _expect(self, key: bytes, *releases: bytes) -> None:
        self.pressed, self.pending = key, releases

    def validate_next(self, key: bytes, now_ms: int) -> None:
        held, last = self.recall
        if key == held == self.pressed and key not in self.moves and now_ms - last != 200:
            raise ValueError("A held preset repeats every 200 ms")
        self.recall = key, now_ms

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        rx, op, fields = self.link.rx, key[0], key[1:]
        if key == b"\x00\x40\x00":
            self._unasked(notify)
            if not self.remaining and not self.clock_requested:
                self.clock_requested = True
                notify(rx, _report(0x50))
        elif key == b"\x00\x40":
            notify(rx, _report(15, b"\0"))
        elif key == b"\x00\x01\x00":
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x00\x08":
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
        elif key == b"\x00\x10":
            notify(rx, _report(0x51, self.alarm))
        elif key == b"\x00\x50":
            return
        elif op == 0x50:
            _clock(fields, iso=True)
        elif op == 0x51:
            _alarm(fields, yoga=self.yoga)
            if not self.massage and fields[6:] != self.alarm[6:]:
                raise ValueError("Without massage the app returns the stored alarm levels")
            self.alarm = fields
            notify(rx, _report(0x51, self.alarm))
        elif op in (0x07, 0x08, 0x09) and fields == self.payload or op in (0x0B, 0x0D) and fields == b"\0\0" or key == b"\x28\0\0" and self.yoga:
            self._expect(key, LONG)
        elif op in (0x0A, 0x0C) and fields == b"\0\0":
            return
        elif op == 0x52 and self.light and len(fields) == 7 and fields[3] <= 100 and fields[-1] in (0, 1):
            self.rgb = fields
            notify(rx, _report(0x52, self.rgb))
        elif key == b"\x0f\0\0" and self.light:
            self.status(notify, 5, 0, 0, bool(self.rgb[-1]))
            self._expect(key, SHORT, LONG)
        elif self.massage and key == (b"\x11\0\0" if self.divided else b"\x11\x08"):
            self.levels = [0, 0]
            self.status(notify, 6, 0, 0, bool(self.rgb[-1]))
        elif self.massage and key == (b"\x16\0\0" if self.divided else b"\x16\x0a"):
            self._expect(key, LONG)
        elif (
            self.massage and op in (0x12, self.second) and len(fields) == 2
            and fields[0] == (0 if self.divided else 8) and fields[1] in (0, 2, 3, 4)
        ):
            self.levels[int(op == self.second)] = fields[1]
            self.status(notify, 6, *self.levels, bool(self.rgb[-1]))
            if self.divided:
                self._expect(key, LONG)
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        waiting = "Wait for the bed to report its light settings before changing them."
        if name.startswith("light_") and detail == waiting and not (self.features & 0x80 or self.rgb[-1]):
            return "Without a passed color test, a report that the light is off hides the color controls."
        if declared:
            return None
        unavailable = dict.fromkeys(
            ("light_color", *_AUTO), waiting,
        )
        if not self.light:
            unavailable |= dict.fromkeys(
                ("lights_toggle", "lights_on", "lights_off"),
                "The selected bed does not support changing the under-bed light.",
            )
        if not self.massage:
            unavailable |= {
                "massage_off": "The selected bed does not support stopping massage.",
                "massage_mode_step": "The selected bed does not support changing massage mode.",
            }
        if not self.yoga:
            unavailable["preset_yoga"] = (
                "The receiver has not reported support for this preset, or the selected memory position is unavailable."
            )
        if self.link == G2:
            unavailable["rename_device"] = "The selected bed does not support changing the Bluetooth name."
        if unavailable.get(name) == detail:
            return "The owner's answers, the bed's reports or the shared channel omit this control."
        return None


def _dream_comfort_recipe(route: Route) -> Recipe | None:
    link = next((candidate for candidate in (G1, G2, G3) if candidate.present(route)), None)
    if not link or route.variant not in _DREAM_COMFORT:
        return None
    data = route.entry_data
    bed = DreamComfort(
        link, route.variant, light=bool(data.get("has_light")), massage=bool(data.get("has_massage")),
        options=route.receiver_options,
    )
    return Recipe(
        bed, renew=(1200, 800), stop_ms=1350, timed_lease=True,
        extra={"alarm:enabled": _alarm_call("dream_comfort" if bed.massage else "dream_comfort_plain")},
        observe_after={"alarm:enabled": ("alarm",)},
    )


# Whether each bed type of the two apps shows the massage page and the light button.
LEA_TYPES = {
    "ecstasy": (True, True), "opulence": (True, False),
    "base": (False, False), "base_massage": (True, False), "base_massage_lamp": (True, True),
}


class Lea(Receiver):
    """Smart Bed LEA 1.2 and Smart Bed 1.2: 11-byte status values with back and foot steps 1 to 4.

    The app has no stop frame. Its status query ends a hold or a memory save and
    comes before every tapped preset, memory or light frame. Reply timing, the
    step a refresh moves and the timer order are synthetic.
    """

    MOVES = {1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1), 5: (1, 1), 6: (-1, -1)}
    TOUCH_UP = b"\x00"
    TAPS = (7, 8, 9, 0x0B, 0x0D, 0x18)

    def __init__(self, name: str, *, massage: bool, light: bool) -> None:
        super().__init__(G1, bytes(self.MOVES), b"\x01", (self.TOUCH_UP,))
        actuators, timer, strength = b"\x00\x01", b"\x00\x02", b"\x00\x08"
        self.startup = (actuators,) * 3
        if massage:
            self.startup += (actuators,) * 2 + (strength,) * 3 + (timer,) * 2
        self.name = name
        self.massage, self.light, self.on = massage, light, False
        self.steps = [1, 1]
        self.levels = [2, 3]
        self.timer = 0
        self.tapped = False

    def _value(self, notify: Notify, op: int, first: int, second: int) -> None:
        notify(self.link.rx, _report(op, bytes((first, 0, second, 0, 0x08 if self.on else 0))))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.tapped:
            raise ValueError("Touch-up without its tapped command")
        if action == "disconnect":
            self.tapped = False
        return super().respond(action, uuid, data, now_ms, notify)

    def _frame(self, data: bytes, now_ms: int, notify: Notify) -> None:
        # Outside a hold or a save, the touch-up belongs to the tap that follows it.
        tap = data[2:-2] == b"\0\0" and not self.pending and not self.remaining
        super()._frame(data, now_ms, notify)
        if tap:
            self.tapped = True
        elif self.pressed is not None and data[2:3] == self.pressed[:1]:
            if self.tapped:
                raise ValueError("A hold has no touch-up before its first frame")
            moves = self.MOVES[data[2]]
            self.steps = [min(4, max(1, step + move)) for step, move in zip(self.steps, moves, strict=True)]
            self._value(notify, 1, *self.steps)

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        op, fields = key[0], key[1:]
        if self.tapped:
            self.tapped = False
            if op in self.TAPS and fields == b"\x01":
                return
            if key == b"\x0f\x01" and self.light:
                self.on = not self.on
                self._value(notify, 1, *self.steps)
                return
            raise ValueError("A touch-up must come before a preset, memory or light frame")
        if not self.massage and (key in (b"\x00\x02", b"\x00\x08") or op in (0x0E, 0x10, 0x11, 0x12, 0x14, 0x16)):
            raise ValueError("Base beds have no massage page")
        if key == b"\x00\x01":
            self._value(notify, 1, *self.steps)
        elif key == b"\x00\x02":
            self._value(notify, 2, self.timer, 0)
        elif key == b"\x00\x08":
            self._value(notify, 4, *self.levels)
        elif op in (0x0A, 0x0C, 0x17) and fields == b"\x01":
            self.pending = (self.TOUCH_UP,)
        elif key == b"\x0e":
            self.timer = (self.timer + 1) % 4
        elif key in (b"\x10\x08", b"\x16\x0a"):
            return
        elif key == b"\x11\x08":
            self.levels = [0, 0]
            self._value(notify, 4, 0, 0)
        elif op in (0x12, 0x14) and len(fields) == 2 and fields[0] == 8 and fields[1] <= 7:
            self.levels[int(op == 0x14)] = fields[1]
            self._value(notify, 4, *self.levels)
        else:
            super().command(key, now_ms, notify)

    def rename(self, data: bytes) -> None:
        if not re.fullmatch(rb"[._0-9A-Za-z]{1,28}", data):
            raise ValueError("Invalid LEA name")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if not self.light and name in ("lights_toggle", "lights_on", "lights_off"):
            return f"{self.name} beds have no light button."
        if not self.massage and name.startswith("massage"):
            return f"{self.name} beds have no massage page."
        return None


# Dream Relax 1.0.1: whether each bed shows the massage page and the light button.
DREAM_RELAX_BEDS = {"sydney": (False, True), "vienna": (True, True), "middle_rail": (False, False)}


class DreamRelax(Receiver):
    """No positions. The bed says whether it is a Middle Rail, then that it is ready.

    The app does not name its three queries. Which reply answers which query, the
    reply contents and their timing are synthetic, in the order the app needs.
    """

    def __init__(self, link: Link, model: str) -> None:
        self.massage, self.light = DREAM_RELAX_BEDS[model]
        self.middle = model == "middle_rail"
        self.payload = b"\0\0" if self.middle else b"\x01"
        super().__init__(link, b"\x01\x02\x03\x04", self.payload, (SHORT,))
        # Flat and memory recall repeat while held too, and end with the same release.
        self.moves |= {bytes((op,)) + self.payload for op in (8, 0x0B, 0x0D)}
        self.kind = b"\0\x40\0" if self.middle else b"\0\x40"
        clocks = (b"\x50", b"\x50")
        self.startup = tuple(q for q in (b"\0\x50", self.kind, b"\0\x08") for _ in range(2)) + clocks
        self.on = False
        self.levels = [2, 4]
        self.saves: tuple[bytes, ...] = ()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == G3.name and self.link == G3 and self.subscribed and len(self.remaining) == 2:
            return b""
        if action == "before" and self.saves:
            raise ValueError("A memory save takes three writes")
        return super().respond(action, uuid, data, now_ms, notify)

    def rename(self, data: bytes) -> None:
        if self.link == G3:
            if data[:3] != b"\x01\xfc\x07" or len(data) < 5 or data[3] != len(data) - 4:
                raise ValueError("Invalid Dream Relax name envelope")
            data = data[4:]
        if not re.fullmatch(rb"[0-9A-Za-z]{1,20}", data):
            raise ValueError("Invalid Dream Relax name")

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        rx, op, fields = self.link.rx, key[0], key[1:]
        if self.saves:
            if key != self.saves[0]:
                raise ValueError("A memory save repeats one frame three times")
            self.saves = self.saves[1:]
        elif key == b"\0\x50":
            if self.remaining and self.remaining[0] != key:
                notify(rx, _report(0x50))
        elif key == self.kind:
            notify(rx, _report(0x11, bytes((self.middle,))))
        elif key == b"\0\x08":
            notify(rx, _report(0x0F, b"\0"))
            self.status(notify, 6, *self.levels, self.on)
        elif op == 0x50:
            _clock(fields)
        elif op in (0x0A, 0x0C) and fields == self.payload:
            self.saves = (key, key)
        elif key == b"\x0f" and self.light:
            self.on = not self.on
            self.pending = (SHORT, LONG, SHORT)
            self.status(notify, 5, 0, 0, self.on)
        elif key == b"\x1d\0\0":
            return
        elif self.massage and key == b"\x11\x08":
            self.levels = [0, 0]
            self.status(notify, 6, 0, 0, self.on)
        elif self.massage and key == b"\x16\x0a":
            self.pending = (LONG, SHORT)
        elif self.massage and op in (0x12, 0x14) and len(fields) == 2 and fields[0] == 8 and fields[1] in (0, 2, 3, 4):
            self.levels[int(op == 0x14)] = fields[1]
            self.status(notify, 6, *self.levels, self.on)
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if not self.light and name in ("lights_toggle", "lights_on", "lights_off"):
            return "A Middle Rail has no light button."
        if not self.massage and name.startswith("massage"):
            return "Only the Cosmo Vienna Luxe has a massage page."
        if name in ("preset_zero_g", "preset_anti_snore"):
            return "The app hides these buttons on every bed."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type == "jiecang_app" and route.entry_data.get("jiecang_app_profile") == "dreamask_v2":
        return _dreamask_v2_recipe(route)
    if route.bed_type == "dream_relax":
        link = next((candidate for candidate in (G1, G3) if candidate.present(route)), None)
        if link is None or route.variant not in DREAM_RELAX_BEDS:
            return None
        return Recipe(DreamRelax(link, route.variant), renew=(1200, 800), stop_ms=1350, timed_lease=True)
    if route.bed_type == "avanti_motion":
        return _avanti_recipe(route)
    if route.bed_type == "vitapur_risepro":
        return _vitapur_recipe(route)
    if route.bed_type == "dream_comfort":
        return _dream_comfort_recipe(route)
    if route.bed_type == "dream_motion":
        return _dream_motion_recipe(route)
    if route.bed_type == "smart_bed_lea":
        if route.variant not in LEA_TYPES or not G1.present(route):
            return None
        massage, light = LEA_TYPES[route.variant]
        return Recipe(
            Lea(route.variant.split("_")[0].capitalize(), massage=massage, light=light),
            renew=(1200, 800), stop_ms=1350, timed_lease=True,
            extra={"stop_after_flat": steps(method("preset_flat"), method("stop_all"))},
        )
    if route.bed_type == "jiecang":
        for link in (G3, G1):
            if link.tx in route.layout.get("services", {}).get(link.service, ()):
                return Recipe(
                    Legacy(link),
                    finite=FiniteProbe(method("move_back_up"), 260, 140),
                    extra={
                        "massage:limits": steps(
                            method("massage_off"),
                            *(
                                method(f"massage_{zone}_up")
                                for zone in ("head", "foot")
                                for _ in range(11)
                            ),
                            method("massage_toggle"),
                        ),
                    },
                )
        return None
    if route.bed_type == "progressive_sleep":
        model = route.entry_data.get("product_type")
        if model not in ("elite", "classic"):
            return None
        # The first matching service supplies both roles, independently of model.
        links = {g.service: Link(g.service, g.tx, g.rx) for g in (G1, G3)}
        services = route.layout.get("services", {})
        link = next((links[uuid] for uuid in services if uuid in links), None)
        if link is None or not link.present(route):
            return None
        return Recipe(
            Progressive(link, elite=model == "elite"),
            renew=(1200, 800),
            stop_ms=1350,
            observe_after_notify=("lamp_on", "motor_tokens", "massage_tokens"),
            extra={"stop_after_flat": steps(method("preset_flat"), method("stop_all"))},
        )
    if route.bed_type == "dreamotion_smart" and _SMART.present(route):
        return Recipe(
            Smart(),
            renew=(1200, 800),
            stop_ms=1350,
            loss_after_ms=150,
            extra={
                "audio:level": set_value("number", "dreamotion_smart_acoustic_volume", 3),
                "audio:readback": press("dreamotion_smart_refresh"),
                "fault:link_loss": method("move_back_up"),
                "after_reconnect:light": method("lights_off"),
                "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            },
        )
    return _dream_recipe(route)


class Progressive(Receiver):
    """Drift Classic/Elite. Motor and massage tokens remain opaque diagnostics."""

    def __init__(self, link: Link, *, elite: bool) -> None:
        moves = b"\x01\x02\x03\x04" + (b"\x19\x1a" if elite else b"")
        super().__init__(link, moves, b"\0\0", (b"\x27\0\0",))
        self.elite = elite
        self.lamp = True
        self.clock_ms: int | None = None
        self.startup = (b"\x00\x01\0", b"\x00\x08\0") if elite else (b"\x00\x01\0",)

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        op = key[0]
        if key == b"\x00\x01\0":
            notify(self.link.rx, _report(1, bytes((10, 20, 30, 40, 0x40 if self.lamp else 0))))
        elif key == b"\x00\x08\0" and self.elite:
            notify(self.link.rx, _report(6, b"\x02\0\x04\0"))
        elif op == 0x50:
            _clock(key[1:], iso=True)
            self.clock_ms = now_ms
        elif op == 0x51 and self.elite:
            if self.clock_ms is None or now_ms - self.clock_ms < 1000:
                raise ValueError("Missing clock before alarm or early alarm")
            if len(key) != 11 or key[1] not in range(1, 6) or key[-1] > 1:
                raise ValueError("Invalid Drift alarm slot or lamp")
            _alarm(key[2:-1], slotted=True)
            self.clock_ms = None
        elif op in range(7, 14) and key[1:] == b"\0\0":
            if op in (11, 13):
                self.pending = (LONG,)
        elif self.elite and key == b"\x0f\0\0":
            self.lamp = not self.lamp
        elif self.elite and (
            key in (b"\x11\0\0", b"\x16\0\0")
            or (len(key) == 3 and key[:2] in (b"\x12\0", b"\x14\0") and key[2] in (2, 3, 4))
        ):
            return
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.elite or declared or error != "ServiceValidationError":
            return None
        if (
            name in ("head_up", "head_down")
            and detail == "This Drift model does not have the requested motor."
        ):
            return "Classic has no head motor."
        features = {
            "lights_toggle": "toggling the light",
            "lights_on": "switching the light",
            "lights_off": "switching the light",
            "massage_off": "stopping massage",
            "massage_mode_step": "changing massage mode",
        }
        if name in features and detail == f"The selected bed does not support {features[name]}.":
            return "Only the accessory models offer light and massage controls."
        return None


_SMART = Link(
    "6e40fe60-b5a3-f393-e0a9-e50e24dcca9e",
    "6e40fe61-b5a3-f393-e0a9-e50e24dcca9e",
    "6e40fe62-b5a3-f393-e0a9-e50e24dcca9e",
)


class Smart(Receiver):
    """Dreamotion Smart. A2 reads the current A1 settings, including bed audio."""

    loss_deadline_ms = 307  # The next refresh after the first write.

    def __init__(self) -> None:
        super().__init__(_SMART, bytes.fromhex("01 02 03 04 19 1a 1b 1c"), b"\0\0", (LONG,))
        self.follow_up: tuple[bytes, ...] = ()
        self.records = {
            0x43: b"\x01",
            0x40: b"\x01",
            0x80: b"\x32",
            0x81: bytes.fromhex("01020103"),
            0x82: b"\x05",
            0x45: bytes.fromhex("64ff0080012c"),
            0x44: bytes.fromhex("64ff00003200ff00190000ff"),
            0x87: bytes.fromhex("0305001e"),
            0x86: b"\x00\x05",
        }
        self.startup = (
            b"\0\0\0",
            *(bytes((op, 0xA2)) + bytes(len(value)) for op, value in self.records.items()),
            b"\x58\xa2",
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.follow_up:
            raise ValueError("Missing Smart follow-up")
        if action == "disconnect":
            self.follow_up = ()
        return super().respond(action, uuid, data, now_ms, notify)

    def validate_next(self, key: bytes, now_ms: int) -> None:
        if self.follow_up:
            if key not in self.follow_up:
                raise ValueError("Expected saved preview or inherent massage reset")
            self.follow_up = ()
        elif key[0] == 0x4C:
            raise ValueError("Preview before save")

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        op = key[0]
        if key in self.startup:
            if op == 0x58:
                notify(self.link.rx, bytes.fromhex("f2f25801a101fd7e"))
            elif op:
                notify(self.link.rx, _report(op, b"\xa1" + self.records[op]))
            return
        if op == 0x4C or (7 <= op <= 13 or op == 0x28) and key[1:] == b"\0\0":
            return
        if key[1:2] != b"\xa1" or op not in self.records or len(key) != len(self.records[op]) + 2:
            raise ValueError("Unexpected Smart record")
        fields = key[2:]
        if op in (0x40, 0x43):
            valid = fields[0] in (0, 1)
        elif op == 0x80:
            valid = fields[0] in (0, 0x32)
            if fields[0] == 0x32:
                self.follow_up = (b"\x81\xa1\0\0" + self.records[0x81][2:],)
        elif op == 0x81:
            valid = max(fields) <= 3
        elif op == 0x82:
            valid = fields[0] <= 10
        elif op == 0x87:
            valid = fields[0] in (1, 2, 3, 4, 5, 0xA0) and fields[1] <= 10
        elif op == 0x86:
            valid = (
                fields[0] in (0, 0xA1, self.records[0x87][0]) and fields[1] == self.records[0x87][1]
            )
        elif op == 0x45:
            valid = fields[0] <= 100 and int.from_bytes(fields[-2:]) in (
                0,
                60,
                120,
                180,
                240,
                300,
                600,
                900,
                1200,
                1500,
                1800,
            )
        else:  # 44 stores three colors, 4C previews one of those exact entries.
            valid = max(fields[::4]) <= 100
        if not valid:
            raise ValueError("Invalid Smart settings")
        if op == 0x44:
            self.follow_up = tuple(b"\x4c\xa1" + fields[i : i + 4] for i in (0, 4, 8))
        self.records[op] = fields

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost == b"\x01\0\0"
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed disconnected or its Bluetooth session changed. Reconnect and try again."
        ):
            return (
                "The old Smart session cannot release or refresh a press on the replacement link."
            )
        return None
