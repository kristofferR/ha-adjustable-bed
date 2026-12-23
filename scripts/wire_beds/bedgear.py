"""HHC receivers, based on each selected app's frozen report.

Bedgear 2.0.1 DART_PROTOCOL, L2 Motion 2.0.2 DART_EVIDENCE (A1/A2
corrections), MoodBase 1.0.5 accepted normal returns, ErgoBed 1.0.3 E15–E24,
Adjustable Lift Bed 1.0.4 (A54 audit), VivaSleep 1.0.4 full-contract and
Dreams by Hollywood 1.0.0 (A439 audit).

For the music pages omitted by the older Bedgear, MoodBase and VivaSleep
audits, use each app's Controls section in docs/beds/motomotion.md and the
literal exchanges in tests/test_hhc_music_page.py.

Names, GATT layouts, starting settings, status fragmentation and delivery
after a write, coupling changes, link loss and motion timeout are synthetic.
The reports establish neither an ACK protocol nor measured motor positions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property, reduce
from operator import xor

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = (
    "bedgear",
    "l2motion",
    "moodbase",
    "ergobed",
    "adjustable_lift_bed",
    "vivasleep",
    "hollywood_dreams",
)
CHARACTERISTIC = "0000ffe1-0000-1000-8000-00805f9b34fb"
_REFRESH_ONLY = {"ergobed", "adjustable_lift_bed"}
_COLOR_FIELDS = {"00315": 0, "00316": 1, "00317": 2}
_ALARM_FIELDS = {"0017": 0, "0118": 1, "0219": 2}
# Per-app report examples, in addition to the shared 06:45 controls.
_ALARM_EXAMPLES = {
    "bedgear": ((0, 0, 1), (0, 0, 0), (7, 30, 1), (7, 30, 0), (8, 30, 1), (8, 30, 2), (23, 59, 2)),
    "moodbase": ((7, 30, 1), (7, 30, 0)),
    "l2motion": ((6, 30, 1), (23, 59, 2)),
    "ergobed": ((7, 30, 0), (12, 34, 1), (23, 45, 2)),
    "adjustable_lift_bed": ((7, 5, 0), (7, 5, 1), (23, 59, 2)),
    "vivasleep": ((6, 30, 0), (6, 30, 1), (6, 30, 2), (23, 59, 2)),
    "hollywood_dreams": ((7, 30, 0), (7, 30, 1), (22, 5, 2)),
}
_ARROWS = frozenset("KLMNPQpq")
_MOTION = _ARROWS | frozenset("ORSTUV")
_PRESET_PANELS = frozenset({"three", "four", "eight", "a", "wr1140"})
_MEMORY_PANELS = _PRESET_PANELS | {"zero", "two", "seven", "d"}
_CLOCK_FRAME = re.compile(rb"\$#([0-9]{3,6}1100)([0-9]{5})A\r")
_SETTING_FRAME = re.compile(rb"\$#([0-9]+)([0-9]{5})R\r")
_CHANNEL_FRAME = re.compile(rb"\$#([MTBV])([0-9]{2})\r")
# Synthetic receiver watchdog. The app reports give a 100 ms refresh, with
# neither a receiver timeout nor the mechanical travel per refresh.
_REFRESH_TIMEOUT_MS = 150


@dataclass
class Bed:
    app: str
    name: str
    targets: tuple[str, ...] = (CHARACTERISTIC,)
    couplable: bool = True
    mock_handset_pairing: bool = False
    wait_for_alarm_write: bool = False
    link_loss: bool = False
    subscriptions: int = 0
    interrupted_motion: str | None = None
    marked: bool = False
    active_motion: tuple[str, int] | None = None
    rgb: list[int] = field(default_factory=lambda: [0, 0, 0])
    timer: int = 0
    alarm: tuple[int, int, int] = (8, 15, 0)
    pairing: bool = False
    sync_mode: int = 0
    # intended() classifies all probes after the final Custom edit.
    entertainment_seen: bool = False
    loss_deadline_ms = 107  # A finite Bedgear hold writes at 0 ms and again at 100 ms.

    @property
    def wrapped(self) -> bool:
        return self.name[11] == "M" and self.app not in _REFRESH_ONLY

    @property
    def has_alarm(self) -> bool:
        return self.name[11] == "E"

    @property
    def has_clock(self) -> bool:
        return (self.app == "ergobed" and self.has_alarm) or (
            self.app == "adjustable_lift_bed" and not self.has_alarm
        )

    @property
    def has_sync_settings(self) -> bool:
        return self.name[13] == "X" and self.app not in _REFRESH_ONLY

    @property
    def has_rgb(self) -> bool:
        color, page = self.name[10:12]
        if self.app == "moodbase":
            return color == "D" and page == "M"
        if self.app == "l2motion":
            return color != "B" and page != "D"
        if self.app == "vivasleep":
            return color != "B"
        return color == "D"

    @property
    def has_timer(self) -> bool:
        if self.app == "moodbase":
            return self.wrapped
        if self.app == "ergobed":
            return True
        if self.app == "adjustable_lift_bed":
            return not self.has_rgb
        return self.name[10] != "B"

    @cached_property
    def panel(self) -> str:
        selector = self.name[8:10]
        first, second = selector
        if selector == "15" or first == "A":
            return "a"
        if selector in {"35", "45", "85"} or first == "C":
            return "d"
        if first in "4B" or selector in {"25", "55"}:
            return "four"
        if first == "9" and second in "5678":
            return "four" if self.app == "adjustable_lift_bed" else "wr1140"
        if first == "3" or selector in {"65", "75"}:
            return "three"
        if first not in "0123456789ABCD" and self.app in _REFRESH_ONLY:
            raise ValueError(f"no {self.app} panel for {selector}")
        return {
            "0": "zero",
            "2": "two",
            "5": "five",
            "6": "six",
            "7": "seven",
            "8": "eight",
            "9": "nine",
            "D": "six_zg",
            "E": "e",
        }.get(first, "one")

    @cached_property
    def axes(self) -> dict[str, str]:
        """Physical labels matter: P/Q is not invariably a neck control."""
        selector, suffix = self.name[8:10], self.name[13]
        panel = self.panel
        axes = {"head": "KL", "feet": "MN"}
        if panel in {"e", "five"} or selector in {"21", "31", "41"}:
            return {"head": "KL"}
        if panel == "one":
            if selector[1] == "1":
                return {"head": "KL"}
            if selector[1] == "3" or (selector[1] != "2" and self.app != "bedgear"):
                axes["neck"] = "PQ"
        elif panel == "zero":
            axes.update(combined="pq", tilt="PQ")
        elif panel == "a":
            axes["lumbar"] = "pq" if suffix == "H" and self.app not in _REFRESH_ONLY else "PQ"
        elif panel == "d":
            label = {"45": "lumbar", "85": "tilt"}.get(selector, "neck")
            axes[label] = "pq" if suffix == "H" and self.app == "moodbase" else "PQ"
        elif selector == "95":
            axes["tilt"] = "pq" if self.app == "adjustable_lift_bed" else "PQ"
        elif selector == "55":
            axes.update(neck="PQ", tilt="pq")
        elif selector in {"25", "65"}:
            axes["lumbar"] = "PQ"
        elif selector == "98":
            axes["lumbar"] = "pq"
        elif selector in {"44", "75", "97"} or selector == "34" and self.app not in _REFRESH_ONLY:
            axes.update(neck="PQ", lumbar="pq")
        elif selector in {"23", "33", "43"}:
            axes["neck"] = "PQ"
        return axes

    @cached_property
    def buttons(self) -> str:
        panel = self.panel
        keys = "".join(self.axes.values())
        if self.app == "hollywood_dreams" and panel in {"e", "five", "six", "six_zg"}:
            pass  # This app draws neither a flat nor a zero gravity button here.
        elif panel == "six_zg":
            keys += "T"
        elif panel != "e" or self.app != "bedgear":
            keys += "O"
        if panel in _PRESET_PANELS:
            keys += "RST"
        if panel in _MEMORY_PANELS:
            keys += "AUVZa"
        if panel == "e":
            keys += "ARW"
        if panel in {"d", "two", "four", "seven", "wr1140"}:
            keys += "BCD"
        if panel == "zero":
            keys += "EFGHIJ"
        return keys

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.active_motion is not None and now_ms >= self.active_motion[1]:
            self.active_motion = None
        if action == "disconnect":
            self.interrupted_motion = self.active_motion[0] if self.active_motion else None
            self.subscriptions = 0
            self.active_motion = None
            self.marked = False
        elif action == "subscribe":
            if self.subscriptions >= len(self.targets) or uuid != self.targets[self.subscriptions]:
                raise ValueError(f"unexpected {self.app} subscription {uuid}")
            self.subscriptions += 1
            if self.subscriptions == len(self.targets):
                if self.has_alarm and not self.wait_for_alarm_write:
                    self._report(75, notify)
                if self.app not in _REFRESH_ONLY:
                    self._report(39, notify)
        elif action == "write":
            if self.subscriptions != len(self.targets) or uuid != self.targets[-1]:
                raise ValueError(f"unexpected {self.app} write target {uuid}")
            self._write(data, now_ms, notify)
        elif action != "before":
            raise ValueError(f"unexpected HHC operation {action}")
        return b""

    def _report(self, count: int, notify: Notify) -> None:
        """A status sample on the selected endpoint, not an acknowledgement."""
        fields = ["0"] * count
        if count == 75:
            if self.has_alarm:
                indices = (11, 12, 14) if self.app == "bedgear" else (8, 9, 11)
                hour, minute, strength = self.alarm
                for index, value in zip(
                    indices, (f"{hour:02d}", f"{minute:02d}", str(strength)), strict=True
                ):
                    fields[index] = value
            rgb, timer = 28, 54
        else:
            if count == 39:
                fields[24] = str(self.sync_mode)
                fields[27] = ("00065" if self.pairing else "00066") if self.couplable else "00000"
            rgb, timer = 18, 30
        fields[rgb : rgb + 3] = map(str, self.rgb)
        fields[timer] = str(self.timer)
        body = " ".join(fields).encode("ascii")
        uuid = self.targets[-1]
        if self.app in _REFRESH_ONLY:
            # These assemblers process CR before looking for the next marker.
            notify(uuid, b"$")
            notify(uuid, body + b"\r")
        else:
            notify(uuid, b"$" + body)
            notify(uuid, b"R\r")

    def _write(self, frame: bytes, now_ms: int, notify: Notify) -> None:
        if frame == b"$z" and not self.wrapped:
            self.marked = True
            return
        if self.wrapped and frame[:3] == b"$#$" and frame[-2:] == b"R\r" and len(frame) == 6:
            letter = chr(frame[3])
        elif not self.wrapped and frame.startswith(b"$") and len(frame) == 2:
            letter = chr(frame[1])
        elif (match := _SETTING_FRAME.fullmatch(frame)) is not None:
            self._setting(self._body(*match.groups()).decode("ascii"), notify)
            return
        elif self.app in _REFRESH_ONLY and (match := _CLOCK_FRAME.fullmatch(frame)) is not None:
            self._body(*match.groups())
            self._consume_marker()
            # The direct ErgoBed probe also writes on non-E handsets. The
            # report only establishes an automatic clock on its E route.
            if not self.has_clock and self.app != "ergobed":
                raise ValueError("no clock on this handset")
            return
        elif self._mix(frame):
            return
        else:
            raise ValueError(f"unknown {self.app} frame {frame!r}")
        self._short(letter, now_ms)

    def _short(self, letter: str, now_ms: int) -> None:
        if letter == "b" and self.app not in _REFRESH_ONLY:
            self.active_motion = None
        elif letter not in self.buttons:
            raise ValueError(f"{self.app} {self.panel} has no button {letter!r}")
        elif letter in _MOTION:
            self.active_motion = letter, now_ms + _REFRESH_TIMEOUT_MS

    @staticmethod
    def _body(body: bytes, checksum: bytes) -> bytes:
        if int(checksum) != reduce(xor, (digit - ord("0") for digit in body), 0):
            raise ValueError("invalid HHC decimal XOR")
        return body

    def _consume_marker(self) -> None:
        if not self.wrapped and not self.marked:
            raise ValueError("missing $z before setting")
        self.marked = False

    def _setting(self, body: str, notify: Notify) -> None:
        if len(body) != 10:
            raise ValueError("invalid HHC setting width")
        first, second = body[:5], body[5:]
        # On MoodBase the first five digits can also be a channel or timer value.
        if self.app not in _REFRESH_ONLY and (
            first == "33049" or (first in {"00012", "00015"} and second == "00000")
        ):
            if first == "33049" and self.has_sync_settings and second in {"00000", "00001"}:
                if self.app == "moodbase" and self.couplable:
                    raise ValueError("MoodBase mode selection needs an unbound report")
                self.sync_mode = int(second)
                if self.mock_handset_pairing and self.sync_mode == 1:
                    # A synthetic handset pairs after the mode selector, before
                    # the toolbar action. Wiring alone does not prove pairing.
                    self.couplable = True
                    self.mock_handset_pairing = False
            elif first != "33049" and self.couplable:
                self.pairing = first == "00012"
            else:
                raise ValueError(f"unavailable {self.app} synchronization frame {body}")
            self._report(39, notify)
            return

        self._consume_marker()
        strength, clock = (
            (body[:4], body[4:]) if self.app in _REFRESH_ONLY else (body[-4:], body[:-4])
        )
        if self.has_alarm and strength in _ALARM_FIELDS and clock.endswith("00"):
            hour, minute = int(clock[:2]), int(clock[2:4])
            if hour > 23 or minute > 59:
                raise ValueError("HHC alarm time out of range")
            self.alarm = hour, minute, _ALARM_FIELDS[strength]
            self.wait_for_alarm_write = False
            self._report(75, notify)
            return

        # MoodBase's 00315–00319 vectors put the value before the opcode.
        if self.app == "moodbase":
            first, second = second, first
        value = int(second)
        if first in _COLOR_FIELDS and self.has_rgb and value <= 120:
            self.rgb[_COLOR_FIELDS[first]] = value
            if first != "00317":
                return  # Sample the color only once all three writes arrive.
        elif (
            first == "00319"
            and self.has_timer
            and value <= (540 if self.app in _REFRESH_ONLY else 1439)
        ):
            self.timer = value
        else:
            raise ValueError(f"unknown {self.app} setting {body}")
        self._report(75 if self.app in _REFRESH_ONLY or self.has_alarm else 44, notify)

    def _mix(self, frame: bytes) -> bool:
        if self.wrapped and frame.endswith(b"R\r"):
            frame = frame[:-2]
        elif not (
            self.app == "moodbase"
            and not self.wrapped
            and self.name[10] == "B"
            and frame.startswith(b"$#V")
        ):
            return False
        channels = list(_CHANNEL_FRAME.finditer(frame))
        if not channels or b"".join(match[0] for match in channels) != frame:
            return False
        order = b"".join(match[1] for match in channels)
        if len(order) != 1 and (order != b"MTBV" or not self.wrapped):
            raise ValueError("invalid HHC mixer order")
        values = {match[1]: int(match[2]) for match in channels}
        if max(values.values()) > 22:
            raise ValueError("invalid HHC mixer value")
        if order == b"MTBV" and (values[b"T"], values[b"B"], values[b"V"]) == (15, 19, 17):
            self.entertainment_seen = True
        return True

    def _missing_layout_control(self, name: str) -> str | None:
        """Only the specific absence demonstrated by the handset's app route."""
        if (
            name in {"light_color", "lights_on", "lights_off"}
            and self.app
            in {"moodbase", "vivasleep", "hollywood_dreams", "ergobed", "adjustable_lift_bed"}
            and not self.has_rgb
        ):
            return "The app leaves the RGB picker unavailable for this handset."
        if self.app not in {"moodbase", "vivasleep", "hollywood_dreams"}:
            return None
        axis, _, direction = name.rpartition("_")
        if axis in {"feet", "legs", "neck", "lumbar", "tilt"} and direction in {"up", "down"}:
            if ("feet" if axis == "legs" else axis) not in self.axes:
                return f"The selected panel has no {axis} axis."
        if name in {"memory_recall_1", "memory_program_1"} and self.panel not in _MEMORY_PANELS:
            return "The selected panel has no numbered memory buttons."
        presets = {
            "preset_flat": "O",
            "preset_zero_g": "T",
            "preset_tv": "S",
            "preset_anti_snore": "R",
        }
        if name in presets and presets[name] not in self.buttons:
            return f"The selected panel has no {name.removeprefix('preset_').replace('_', ' ')} preset."
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError":
            if detail == "This control is unavailable on the bed's layout.":
                return self._missing_layout_control(name)
            if (
                self.app == "adjustable_lift_bed"
                and self.has_alarm
                and name == "sync_clock"
                and detail == "Contract Test Bed has no clock to set."
            ):
                return "The A54 E route suppresses clock sync and exposes alarm settings."
        if (
            declared
            and self.app == "bedgear"
            and self.link_loss
            and self.interrupted_motion == "K"
            and self.subscriptions == len(self.targets)
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The injected link loss interrupted a head-up refresh on the old GATT handles."
        if (
            declared
            and self.app == "vivasleep"
            and self.has_sync_settings
            and name in {"button:vivasleep_sync_wireless", "button:vivasleep_sync_wired"}
            and error == "ServiceValidationError"
            and detail == "Confirm the synchronization mode change before sending it to the bed."
        ):
            return "VivaSleep R4 requires the mode-change notice to be accepted."
        if (
            declared
            and self.wrapped
            and self.entertainment_seen
            and name
            in {
                f"number:{self.app}_{channel}={edge}"
                for channel in ("treble", "bass")
                for edge in (0, 22)
            }
            and error == "ServiceValidationError"
            and detail == "Treble and bass change only in the Custom sound mode."
        ):
            return "The music page leaves treble and bass unavailable in Entertainment mode."
        if (
            declared
            and self.app == "l2motion"
            and not self.couplable
            and name in {"switch:l2motion_sync=on", "switch:l2motion_sync=off"}
            and error == "ValueError"
            and detail == "Synchronization is unavailable until the bed reports support"
        ):
            return "L2 Motion D8 hides the toolbar action without a recognized bind token."
        if (
            declared
            and self.app == "moodbase"
            and self.has_sync_settings
            and self.couplable
            and name == "sync:already_bound"
            and error == "ServiceValidationError"
            and detail == "Unbind the bases before changing how they synchronize."
        ):
            return "MoodBase blocks mode changes while the bases report that they are bound."
        if (
            declared
            and self.app in {"bedgear", "l2motion"}
            and error == "ValueError"
            and detail
            == (
                "This control or memory position is not available on this bed, or the bed "
                "has not reported its state yet. A clock sync change also needs its "
                "confirmation turned on"
            )
        ):
            if name == "sync:without_confirmation" and self.has_sync_settings:
                return "The settings page requires confirmation before changing the sync mode."
            if name == "sync:handset_without_mode" and not self.has_sync_settings:
                return "The app exposes synchronization settings only on names ending in X."
        if (
            declared
            and self.app in {"vivasleep", "hollywood_dreams"}
            and not self.has_sync_settings
            and name == "sync:handset_without_mode"
            and error == "ServiceValidationError"
            and detail == "Confirm the synchronization mode change before sending it to the bed."
        ):
            if self.app == "vivasleep":
                return "VivaSleep R4 exposes settings only on names ending in X."
            return "The app exposes synchronization settings only on names ending in X."
        return None


def _alarm(hour: int, minute: int, strength: int) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": strength != 0,
                "hour": hour,
                "minute": minute,
                "massage_intensity": strength or 1,
                "time_provided": True,
                "reference_time": "local_start",
                "weekdays": [],
                "record_identity": None,
            }
        },
    )


def _configure(operation: str, **data: object) -> Description:
    return {"service": "bedgear.configure", "data": {"operation": operation, **data}}


def build(route: Route) -> Recipe | None:
    app = route.bed_type
    if app not in BED_TYPES:
        return None
    name = route.entry_data.get("ble_device_name")
    if not isinstance(name, str) or len(name) != 14 or "HHC" not in name:
        raise ValueError("select a synthetic HHC handset name")
    targets = tuple(
        uuid
        for service, chars in route.layout["services"].items()
        if "ffe0" in service.lower()
        for uuid in chars
        if "ffe1" in uuid.lower()
    )
    if not targets:
        raise ValueError("missing HHC write and notify endpoint")
    mode_first = route.receiver_options.get("pair_handset_after_wired") is True
    bed = Bed(
        app,
        name,
        targets,
        couplable=not (mode_first or route.receiver_options.get("no_coupling")),
        mock_handset_pairing=mode_first,
        wait_for_alarm_write=route.receiver_options.get("wait_for_alarm_write") is True,
        link_loss=route.receiver_options.get("link_loss") is True,
    )
    actuator = "actuator" if app == "bedgear" and bed.panel in {"five", "e"} else "head"
    control = f"{app}_{actuator}_up"
    extra: dict[str, Description] = {}
    if (
        bed.has_alarm
        and (app not in {"vivasleep", "hollywood_dreams"} or bed.panel == "zero")
        and (app != "adjustable_lift_bed" or bed.has_rgb)
    ):
        for hour, minute, strength in _ALARM_EXAMPLES.get(app, ()):
            extra[f"alarm:{hour:02d}{minute:02d}_{strength}"] = _alarm(hour, minute, strength)
    if app == "moodbase":
        if mode_first:
            extra["sync:already_bound"] = set_value("select", "moodbase_sync_mode", "wireless")
        if bed.has_rgb:
            extra["light:threshold"] = method("set_light_color", (22, 64, 64))
            extra["light:timer_90"] = set_value("number", "moodbase_light_timer", 90)
    if app == "ergobed" and bed.has_alarm:
        extra["light:timer_120"] = set_value("number", "ergobed_light_timer", 120)
    if app == "l2motion" and bed.panel == "zero" and bed.couplable:
        extra["tilt:short_down"] = method("hold_control", "l2motion_tilt_down", 250)
    if app in {"bedgear", "l2motion"}:
        if bed.has_alarm:
            extra["alarm:enabled_0645"] = _alarm(6, 45, 1)
            extra["alarm:disabled_0645"] = _alarm(6, 45, 0)
        if bed.has_rgb:
            rgb = [255, 64, 255] if app == "bedgear" else [255, 128, 0]
            extra["light:rgb"] = _configure("rgb", rgb=rgb)
        if app == "bedgear":
            if bed.has_timer:
                extra["light:timer_10"] = _configure("light_timer", minutes=10)
                extra["light:timer_off"] = _configure("light_timer", minutes=0)
            if bed.panel == "e":
                extra["memory:save_snore"] = _configure("save_snore")
            if bed.panel == "zero":
                extra["memory:save_recall"] = _configure(
                    "save_memory", slot=2, recall_on_release=True
                )
            extra["sync:toggle_on"] = _configure("toggle_sync")
            extra["sync:toggle_off"] = _configure("toggle_sync")
        if bed.has_sync_settings:
            for mode in ("wireless", "wired"):
                extra[f"sync:confirmed_{mode}"] = _configure(
                    "sync_mode", wired=mode == "wired", confirm=True
                )
            if not bed.couplable or (app == "bedgear" and bed.panel == "zero"):
                extra["sync:without_confirmation"] = _configure(
                    "sync_mode", wired=True, confirm=False
                )
        elif name[13] == "H":
            extra["sync:handset_without_mode"] = _configure("sync_mode", wired=True, confirm=True)
    if app in {"vivasleep", "hollywood_dreams"}:
        if bed.has_sync_settings:
            for mode in ("wireless", "wired"):
                extra[f"sync:confirmed_{mode}"] = method("set_sync_mode", mode, confirmed=True)
        elif name[13] == "H":
            extra["sync:handset_without_mode"] = method("set_sync_mode", "wired", confirmed=True)
    if bed.wrapped:
        extra["number:custom_tone"] = steps(
            set_value("select", app + "_sound_mode", "custom"),
            *(
                set_value("number", f"{app}_{channel}", edge)
                for channel in ("treble", "bass")
                for edge in (0, 22)
            ),
        )
    if bed.link_loss:
        extra["fault:link_loss"] = method("hold_control", control, 500)
        extra["probe:after_reconnect"] = method("hold_control", control, 500)
    extra["release_subscription"] = method("stop_notify")
    return Recipe(
        bed,
        lease_control=control,
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        loss_after_ms=103 if bed.link_loss else None,
    )
