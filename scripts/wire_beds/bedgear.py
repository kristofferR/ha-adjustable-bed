"""HHC receivers, based on each selected app's frozen report.

Bedgear 2.0.1 DART_PROTOCOL, L2 Motion 2.0.2 DART_EVIDENCE (A1/A2
corrections), MoodBase 1.0.5 accepted normal returns, ErgoBed 1.0.3 E15–E24,
Adjustable Lift Bed 1.0.4 (A54 audit), and VivaSleep 1.0.4 full-contract.

Status values and their arrival at subscription or between actions are synthetic.
The setting markers do not establish a command acknowledgement.
No report decodes motor travel or position.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import reduce
from operator import xor

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("bedgear", "l2motion", "moodbase", "ergobed", "adjustable_lift_bed", "vivasleep")
CHARACTERISTIC = "0000ffe1-0000-1000-8000-00805f9b34fb"
_REFRESH_ONLY = {"ergobed", "adjustable_lift_bed"}
_COLOR_FIELDS = {"00315": 0, "00316": 1, "00317": 2}
_ALARM_FIELDS = {"0017": 0, "0118": 1, "0219": 2}
_ARROWS = frozenset("KLMNPQpq")
_MOTION = _ARROWS | frozenset("ORSTUV")
_SHORT_CONTROLS = _MOTION | frozenset("ABCDEFGHIJWZa")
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
    couplable: bool = True
    mock_handset_pairing: bool = False
    wait_for_alarm_write: bool = False
    characteristic: str | None = None
    active_motion: tuple[str, int] | None = None
    light: bool = False
    rgb: list[int] = field(default_factory=lambda: [0, 0, 0])
    timer: int = 0
    alarm: tuple[int, int, int] = (8, 15, 0)
    pairing: bool = False
    sync_mode: int = 0
    clock: bytes | None = None
    report_settings: bool = False
    report_sync: bool = False
    last_motion: str | None = None
    memories: dict[str, str | None] = field(default_factory=dict)
    mixer: dict[bytes, int] = field(default_factory=dict)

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

    @property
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

    @property
    def arrows(self) -> str:
        # The reports' actuator branches overlap on these handset selectors.
        selector = self.name[8:10]
        panel, axis = selector
        if panel == "0":
            return "KLMNPQpq"
        if panel in {"5", "E"} and selector != "55" or (axis == "1" and panel not in "6789ABCD"):
            return "KL"
        if selector == "95" and self.app == "adjustable_lift_bed":
            return "KLMNpq"
        if panel == "A" or selector == "15":
            return "KLMNpq" if self.name[13] == "H" and self.app not in _REFRESH_ONLY else "KLMNPQ"
        if panel == "C" or selector in {"35", "45", "85"}:
            return "KLMNpq" if self.name[13] == "H" and self.app == "moodbase" else "KLMNPQ"
        if selector in {"34", "44", "55", "75", "97"}:
            return "KLMNPQpq"
        if selector in {"13", "19", "23", "25", "33", "43", "65", "95"} or (
            panel not in "123456789ABCDE" and axis not in "12"
        ):
            return "KLMNPQ"
        return "KLMNpq" if selector == "98" else "KLMN"

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.active_motion is not None and now_ms >= self.active_motion[1]:
            self.active_motion = None
        if action == "disconnect":
            self.characteristic = None
            self.active_motion = None
        elif action == "before":
            self._report(notify)
        elif "ffe1" not in uuid.lower():
            raise ValueError(f"unexpected HHC characteristic {uuid}")
        elif action == "subscribe":
            self.characteristic = uuid
            self.report_settings = self.has_alarm
            self.report_sync = self.app in {"l2motion", "vivasleep", "moodbase"}
            self._report(notify)
        elif action == "write" and self.characteristic == uuid:
            self._write(data, now_ms)
        else:
            raise ValueError(f"unexpected HHC operation {action}")
        return b""

    def _report(self, notify: Notify) -> None:
        if (uuid := self.characteristic) is None:
            return
        for count in (75, 39):
            if not (self.report_settings if count == 75 else self.report_sync):
                continue
            if count == 75 and self.wait_for_alarm_write:
                continue  # Simulate missing settings until the first alarm write.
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
                fields[24] = str(self.sync_mode)
                fields[27] = ("00065" if self.pairing else "00066") if self.couplable else "00000"
                rgb, timer = 18, 30
            fields[rgb : rgb + 3] = map(str, self.rgb)
            fields[timer] = str(self.timer)
            body = " ".join(fields).encode("ascii")
            if self.app in _REFRESH_ONLY:
                # Once active, these assemblers also append the marker
                # fragment before searching its suffix. Keep it separate so
                # repeated reports don't duplicate all 75 tokens.
                notify(uuid, b"$")
                notify(uuid, body + b"\r")
            else:
                notify(uuid, b"$" + body)
                notify(uuid, b"R\r")
        self.report_settings = self.report_sync = False

    def _write(self, frame: bytes, now_ms: int) -> None:
        if frame == b"$z" and not self.wrapped:
            # Source proves that this marker precedes settings. Reports are
            # independently queued by receiver state changes.
            return
        if self.wrapped and frame[:3] == b"$#$" and frame[-2:] == b"R\r" and len(frame) == 6:
            letter = chr(frame[3])
        elif not self.wrapped and frame.startswith(b"$") and len(frame) == 2:
            letter = chr(frame[1])
        elif (match := _SETTING_FRAME.fullmatch(frame)) is not None:
            self._setting(self._body(*match.groups()).decode("ascii"))
            return
        elif self.app in _REFRESH_ONLY and (match := _CLOCK_FRAME.fullmatch(frame)) is not None:
            clock = self._body(*match.groups())[:-4]
            # HA's legacy direct ErgoBed probe also writes on non-E handsets.
            # The app only schedules clock sync on the E route.
            if self.has_clock:
                self.clock = clock
            return
        elif (self.wrapped or self.app == "moodbase" and self.name[10] == "B") and self._mix(frame):
            return
        else:
            raise ValueError(f"unknown {self.app} frame {frame!r}")
        self._short(letter, now_ms)

    def _short(self, letter: str, now_ms: int) -> None:
        if letter == "b" and self.app not in _REFRESH_ONLY:
            self.active_motion = None
        elif letter in _ARROWS and letter not in self.arrows:
            raise ValueError(f"{self.app} handset has no arrow {letter!r}")
        elif letter not in _SHORT_CONTROLS:
            raise ValueError(f"unknown {self.app} short control {letter!r}")
        elif letter in "ZaW":
            self.memories[{"Z": "U", "a": "V", "W": "R"}[letter]] = self.last_motion
        elif letter in _MOTION:
            self.active_motion = letter, now_ms + _REFRESH_TIMEOUT_MS
            self.last_motion = self.memories.get(letter) or letter
        elif letter == "A":
            self.light = not self.light

    @staticmethod
    def _body(body: bytes, checksum: bytes) -> bytes:
        if int(checksum) != reduce(xor, (digit - ord("0") for digit in body), 0):
            raise ValueError("invalid HHC decimal XOR")
        return body

    def _setting(self, body: str) -> None:
        first, second = body[:5], body[5:]
        if len(body) == 10 and first in {"00012", "00015", "33049"}:
            if first == "33049" and self.has_sync_settings and second in {"00000", "00001"}:
                self.sync_mode = int(second)
                if self.mock_handset_pairing and self.sync_mode == 1:
                    # This route starts unpaired for the mode selector, then
                    # a synthetic handset pairs before the toolbar checks.
                    self.couplable = True
                    self.mock_handset_pairing = False
            elif first != "33049" and self.couplable and second == "00000":
                self.pairing = first == "00012"
            else:
                raise ValueError(f"unavailable {self.app} synchronization frame {body}")
            self.report_sync = True
        elif self.has_alarm and self._alarm_fields(body)[0] in _ALARM_FIELDS:
            strength, clock = self._alarm_fields(body)
            if len(clock) != 6 or clock[-2:] != "00":
                raise ValueError("invalid HHC alarm time")
            hour, minute = int(clock[:2]), int(clock[2:4])
            if hour > 23 or minute > 59:
                raise ValueError("HHC alarm time out of range")
            self.alarm = hour, minute, _ALARM_FIELDS[strength]
            self.wait_for_alarm_write = False
            self.report_settings = True
        elif len(body) == 10:
            # MoodBase puts the value before the opcode.
            if self.app == "moodbase":
                first, second = second, first
            value = int(second)
            if first in _COLOR_FIELDS and self.has_rgb and value <= 120:
                self.rgb[_COLOR_FIELDS[first]] = value
            elif (
                first == "00319"
                and self.has_timer
                and value <= (540 if self.app in _REFRESH_ONLY else 1439)
            ):
                self.timer = value
            else:
                raise ValueError(f"unknown {self.app} setting {body}")
            self.report_settings = True
        else:
            raise ValueError(f"unknown {self.app} setting {body}")

    def _alarm_fields(self, body: str) -> tuple[str, str]:
        if self.app in _REFRESH_ONLY:
            return body[:4], body[4:]
        return body[-4:], body[:-4]

    def _mix(self, frame: bytes) -> bool:
        # Preserve released audio probes alongside the bed vibration writes.
        # Only the reached envelope and channel range are checked here.
        if frame.endswith(b"R\r"):
            frame = frame[:-2]
        channels = list(_CHANNEL_FRAME.finditer(frame))
        if not channels or b"".join(match[0] for match in channels) != frame:
            return False
        for match in channels:
            channel, value = match[1], int(match[2])
            if value > 22:
                raise ValueError("invalid HHC mixer value")
            self.mixer[channel] = value
        return True

    def _missing_layout_control(self, name: str) -> str | None:
        """Only the specific absence demonstrated by the handset's app route."""
        if (
            name in {"light_color", "lights_on", "lights_off"}
            and self.app in {"moodbase", "vivasleep", "ergobed", "adjustable_lift_bed"}
            and not self.has_rgb
        ):
            return "The app leaves the RGB picker unavailable for this handset."
        if self.app not in {"moodbase", "vivasleep"}:
            return None
        selector = self.name[8:10]
        panel = self.panel
        _, subtype = selector
        if name in {"feet_up", "feet_down", "legs_up", "legs_down"} and "M" not in self.arrows:
            return "This handset's panel selects a single head actuator."
        if name in {"neck_up", "neck_down"} and not (
            panel == "one"
            and subtype not in "12"
            or panel == "d"
            and selector not in {"45", "85"}
            or selector in {"23", "33", "34", "43", "44", "55", "75", "97"}
        ):
            return "The selected handset has no neck axis."
        if name in {"lumbar_up", "lumbar_down"} and not (
            panel == "a" or selector in {"25", "34", "44", "45", "65", "75", "97", "98"}
        ):
            return "The selected handset has no lumbar axis."
        if name in {"tilt_up", "tilt_down"} and not (
            panel == "zero" or selector in {"55", "85", "95"}
        ):
            return "The selected handset has no tilt axis."
        if name in {"memory_recall_1", "memory_program_1"} and panel not in _MEMORY_PANELS:
            return "The selected panel has no numbered memory buttons."
        if name == "preset_flat" and panel == "six_zg":
            return "The SixZG panel replaces Flat with Zero Gravity."
        if name == "preset_zero_g" and panel not in _PRESET_PANELS | {"six_zg"}:
            return "The selected panel has no Zero Gravity button."
        if name == "preset_tv" and panel not in _PRESET_PANELS:
            return "The selected panel has no TV button."
        if name == "preset_anti_snore" and panel not in _PRESET_PANELS | {"e"}:
            return "The selected panel has no anti-snore button."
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
            not declared
            and error == "unsupported"
            and not detail
            and name == "massage_toggle"
            and self.app in {"adjustable_lift_bed", "ergobed", "moodbase", "vivasleep"}
        ):
            return "The app has no global massage toggle. Panel controls address each zone or stop."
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
            and self.app == "l2motion"
            and self.wrapped
            and self.name[10:14] == "DM0H"
            and name
            in {
                f"number:{self.app}_{channel}={edge}"
                for channel in ("treble", "bass")
                for edge in (0, 22)
            }
            and error == "ServiceValidationError"
            and detail == "Treble and bass change only in the Custom sound mode."
        ):
            return "L2 Motion A2 admits these sliders only in Custom mode."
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
            and self.app == "l2motion"
            and error == "ValueError"
            and detail
            == (
                "This control or memory position is not available on this bed, or the bed "
                "has not reported its state yet. A clock sync change also needs its "
                "confirmation turned on"
            )
        ):
            if name == "sync:without_confirmation" and self.has_sync_settings:
                return "L2 Motion D6 requires the local allow-change checkbox."
            if name == "sync:handset_without_mode" and not self.has_sync_settings:
                return "L2 Motion D2 exposes settings only on names ending in X."
        if (
            declared
            and self.app == "vivasleep"
            and not self.has_sync_settings
            and name == "sync:handset_without_mode"
            and error == "ServiceValidationError"
            and detail == "Confirm the synchronization mode change before sending it to the bed."
        ):
            return "VivaSleep R4 exposes settings only on names ending in X."
        return None


def _alarm(enabled: bool, strength: int = 1) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 6,
                "minute": 45,
                "massage_intensity": strength,
                "time_provided": True,
                "reference_time": "local_start",
                "weekdays": [],
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe:
    app = route.bed_type
    name = route.entry_data.get("ble_device_name")
    if not isinstance(name, str) or len(name) != 14 or "HHC" not in name:
        raise ValueError("select a synthetic HHC handset name")
    mode_first = route.receiver_options.get("pair_handset_after_wired") is True
    bed = Bed(
        app,
        name,
        couplable=not (mode_first or route.receiver_options.get("no_coupling")),
        mock_handset_pairing=mode_first,
        wait_for_alarm_write=route.receiver_options.get("wait_for_alarm_write") is True,
    )
    # On the two app routes without a native STOP frame, the same named
    # renewable motor ends by stopping its refresh, including explicit STOP.
    actuator = "actuator" if app == "bedgear" and name[8] in "5E" and name[8:10] != "55" else "head"
    extra: dict[str, Description] = {}
    if bed.has_alarm and app in {"bedgear", "l2motion"}:
        extra.update({"alarm:enabled_0645": _alarm(True), "alarm:disabled_0645": _alarm(False)})
    if bed.has_sync_settings and app == "vivasleep":
        for mode in ("wireless", "wired"):
            extra[f"sync:confirmed_{mode}"] = method("set_sync_mode", mode, confirmed=True)
    if bed.has_sync_settings and app == "l2motion":
        for mode in ("wireless", "wired"):
            extra[f"sync:confirmed_{mode}"] = {
                "service": "l2motion.sync_mode",
                "data": {"wired": mode == "wired", "confirm": True},
            }
        if route.receiver_options.get("no_coupling") is True:
            extra["sync:without_confirmation"] = {
                "service": "l2motion.sync_mode",
                "data": {"wired": True, "confirm": False},
            }
    if name[13] == "H" and app == "l2motion":
        extra["sync:handset_without_mode"] = {
            "service": "l2motion.sync_mode",
            "data": {"wired": True, "confirm": True},
        }
    if name[13] == "H" and app == "vivasleep":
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
    extra["release_subscription"] = method("stop_notify")
    return Recipe(
        bed, lease_control=f"{app}_{actuator}_up", renew=(1200, 800), stop_ms=1375, extra=extra
    )
