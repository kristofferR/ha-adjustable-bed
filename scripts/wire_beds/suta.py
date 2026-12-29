"""Receiver for the two SUTA Smart Home app profiles.

Sources: queue001 ANALYSIS, variant_inventory, commands and vectors, including
the R128-A1/A2/A3 repair. GATT UUID assignments within name-selected services,
notification delivery, starting temperatures, alarm storage and RBHC travel
are synthetic. The app supplies no captured handset-to-bed round trip.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path

from scripts.wire_calls import Description, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

# HomeFragment.h0 selectors and the in-scope P1 rows in commands.json.
_SELECTORS = {
    "B207": "B207 B701",
    "B212D": "B212",
    "B301C": "B301",
    "B302C": "B302",
    "B402": "B402 STOR",
    "B603": "B603",
    "B604": "B604",
    "B702": "B702",
    "B801": "B801",
    "B803": "B803 B804",
    "B805": "B410 B805",
    "B810i": "B810",
    "B901": "B901",
    "B903": "B903",
    "B905": "B905",
    "Drawer": "DRAW",
    "ES204": "B710 ES20",
    "F260A": "F260",
    "IMattress": "MOON",
    "M205": "B205",
    "M500": "B206 B210 S100 S200 S300",
    "M500D": "B201 B202 M400 M410 M411 M500",
    "M510": "B202D M510",
    "M510D": "B206A B206H M510D",
    "M666": "B506 M511",
    "Motor": "RBHC",
    "N520": "N520",
    "RollSofaController": "ROLL",
    "SofaBedController": "SOFA",
    "TempController": "TEMP",
    "YogoController": "Flow YOGA",
}
_ROUTES = {selector: product for product, names in _SELECTORS.items() for selector in names.split()}

_TEXT = {
    "angle_off": "AT+ANGLE_OFF",
    "angle_on": "AT+ANGLE_ON",
    "beep_enable": "AT+ENABLE=BEEP",
    "both_close_all": "AT+MODE=BOTH CLOSEALL",
    "both_open_all": "AT+MODE=BOTH OPENALL",
    "both_set_snore": "AT+SETMODE=BOTH SNORE",
    "both_set_tv": "AT+SETMODE=BOTH TV",
    "both_snore": "AT+MODE=BOTH SNORE",
    "both_stop": "AT+CTRL=BOTH STOP",
    "both_tv": "AT+MODE=BOTH TV",
    "ctrl_back_down": "AT+CTRL=BOTH BACK DOWN",
    "ctrl_back_up": "AT+CTRL=BOTH BACK UP",
    "ctrl_bott_down": "AT+CTRL=BOTH BOTT DOWN",
    "ctrl_bott_up": "AT+CTRL=BOTH BOTT UP",
    "ctrl_foot_down": "AT+CTRL=BOTH FOOT DOWN",
    "ctrl_foot_up": "AT+CTRL=BOTH FOOT UP",
    "ctrl_head_down": "AT+CTRL=BOTH HEAD DOWN",
    "ctrl_head_up": "AT+CTRL=BOTH HEAD UP",
    "ctrl_tl_down": "AT+CTRL=BOTH T/L DOWN",
    "ctrl_tl_up": "AT+CTRL=BOTH T/L UP",
    "ctrl_two_down": "AT+CTRL=BOTH TWO DOWN",
    "ctrl_two_up": "AT+CTRL=BOTH TWO UP",
    "get_alarm": "AT+GA",
    "get_date": "AT+GD",
    "get_sys_version": "AT+GETSYSTEM=VERSION",
    "light_disable": "AT+DISABLE=LIGHT",
    "light_enable": "AT+ENABLE=LIGHT",
    "mass_foot_dt": "AT+MASS=BOTH FOOT DT",
    "mass_foot_lv": "AT+MASS=BOTH FOOT LV",
    "mass_head_dt": "AT+MASS=BOTH HEAD DT",
    "mass_head_lv": "AT+MASS=BOTH HEAD LV",
    "mode_bed": "AT+MODE=BOTH BED",
    "mode_bed_flat": "AT+MODE=BOTH BED FLAT",
    "mode_both_m1": "AT+MODE=BOTH M1",
    "mode_both_m2": "AT+MODE=BOTH M2",
    "mode_both_m3": "AT+MODE=BOTH M3",
    "mode_both_m4": "AT+MODE=BOTH M4",
    "mode_both_pull": "AT+MODE=BOTH PULL",
    "mode_both_yoga": "AT+MODE=BOTH YOGA",
    "mode_chair": "AT+MODE=BOTH CHAIR",
    "mode_close_bk": "AT+MODE=BOTH CLOSEBK",
    "mode_close_ft": "AT+MODE=BOTH CLOSEFT",
    "mode_close_hd": "AT+MODE=BOTH CLOSEHD",
    "mode_fans_all_on_dt": "AT+FUN=BOTH ALL DT",
    "mode_fans_bottom_dt": "AT+FUN=BOTH THREE DT",
    "mode_fans_middle_dt": "AT+FUN=BOTH TWO DT",
    "mode_fans_top_dt": "AT+FUN=BOTH ONE DT",
    "mode_flat": "AT+MODE=BOTH FLAT",
    "mode_m8": "AT+MODE=BOTH M8",
    "mode_open_bk": "AT+MODE=BOTH OPENBK",
    "mode_open_ft": "AT+MODE=BOTH OPENFT",
    "mode_open_hd": "AT+MODE=BOTH OPENHD",
    "mode_pilates": "AT+MODE=BOTH PILATES",
    "mode_read": "AT+MODE=BOTH READ",
    "mode_set_pilates": "AT+SETMODE=BOTH PILATES",
    "mode_set_read": "AT+SETMODE=BOTH READ",
    "mode_sofa": "AT+MODE=BOTH SOFA",
    "mode_sofa_bed": "AT+MODE=BOTH SBED",
    "mode_swing": "AT+MODE=BOTH SWING",
    "mode_zerog": "AT+MODE=BOTH ZEROG",
    "reset_on": "AT+RESET=ON",
    "set_date": "AT+SD=",
    "set_lock_off": "AT+SETLOCK=OFF",
    "set_lock_on": "AT+SETLOCK=ON",
    "set_mode_both_m1": "AT+SETMODE=BOTH M1",
    "set_mode_both_m2": "AT+SETMODE=BOTH M2",
    "set_mode_both_m3": "AT+SETMODE=BOTH M3",
    "set_mode_both_m4": "AT+SETMODE=BOTH M4",
    "set_mode_zerog": "AT+SETMODE=BOTH ZEROG",
}

_PRODUCT_COMMANDS = {
    "B207": (
        "both_snore both_stop both_tv ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up "
        "ctrl_two_down ctrl_two_up mode_both_m1 mode_both_m2 mode_flat mode_pilates mode_read "
        "mode_zerog set_lock_off set_lock_on set_mode_both_m1 set_mode_both_m2"
    ),
    "B212D": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up light_disable light_enable "
        "mass_foot_dt mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_both_m2 mode_flat "
        "mode_swing mode_zerog set_mode_both_m1 set_mode_both_m2 set_mode_zerog"
    ),
    "B301C": ("both_stop both_tv ctrl_two_down ctrl_two_up mode_flat"),
    "B302C": (
        "both_close_all both_open_all both_stop ctrl_back_down ctrl_back_up ctrl_foot_down "
        "ctrl_foot_up ctrl_head_down ctrl_head_up mode_close_bk mode_close_ft mode_close_hd "
        "mode_open_bk mode_open_ft mode_open_hd"
    ),
    "B402": ("both_stop ctrl_two_down ctrl_two_up set_lock_off set_lock_on"),
    "B603": (
        "both_stop ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up ctrl_head_down "
        "ctrl_head_up ctrl_tl_down ctrl_tl_up ctrl_two_down ctrl_two_up mass_foot_dt mass_foot_lv "
        "mass_head_dt mass_head_lv mode_both_m1 mode_both_m2 mode_flat mode_zerog set_mode_both_m1 "
        "set_mode_both_m2"
    ),
    "B604": (
        "both_set_tv both_stop both_tv ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up "
        "ctrl_head_down ctrl_head_up ctrl_tl_down ctrl_tl_up ctrl_two_down ctrl_two_up mass_foot_dt "
        "mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_zerog set_mode_both_m1 "
        "set_mode_zerog"
    ),
    "B702": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_bott_down ctrl_bott_up ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up "
        "mode_both_m1 mode_both_m2 mode_both_m3 mode_both_m4 mode_flat mode_zerog set_lock_off "
        "set_lock_on set_mode_both_m1 set_mode_both_m2 set_mode_both_m3 set_mode_both_m4 "
        "set_mode_zerog"
    ),
    "B801": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_tl_down ctrl_tl_up light_disable light_enable mass_foot_dt "
        "mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_m8 mode_swing mode_zerog "
        "set_mode_both_m1 set_mode_zerog"
    ),
    "B803": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_tl_down ctrl_tl_up mass_foot_dt mass_foot_lv mass_head_dt "
        "mass_head_lv mode_both_m1 mode_both_m2 mode_both_m3 mode_flat mode_zerog set_mode_both_m1 "
        "set_mode_both_m2 set_mode_both_m3 set_mode_zerog"
    ),
    "B805": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_tl_down ctrl_tl_up ctrl_two_up mass_foot_dt mass_foot_lv "
        "mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_zerog set_mode_both_m1 set_mode_zerog"
    ),
    "B810i": (
        "both_stop ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up ctrl_head_down "
        "ctrl_head_up ctrl_tl_down ctrl_tl_up mass_foot_dt mass_head_dt mode_flat mode_zerog"
    ),
    "B901": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_head_down ctrl_head_up ctrl_tl_down ctrl_tl_up "
        "mass_foot_dt mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_zerog "
        "set_mode_both_m1 set_mode_zerog"
    ),
    "B903": (
        "both_set_tv both_stop both_tv ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up "
        "ctrl_head_down ctrl_head_up ctrl_tl_down ctrl_tl_up light_disable light_enable mass_foot_dt "
        "mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_both_m2 mode_flat mode_zerog "
        "set_mode_both_m1 set_mode_both_m2 set_mode_zerog"
    ),
    "B905": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_head_down ctrl_head_up ctrl_tl_down ctrl_tl_up "
        "mass_foot_dt mass_foot_lv mass_head_dt mass_head_lv mode_flat mode_m8 mode_swing mode_zerog "
        "set_mode_zerog"
    ),
    "ES204": ("both_stop ctrl_two_down ctrl_two_up reset_on set_lock_off set_lock_on"),
    "F260A": (
        "both_set_tv both_stop both_tv ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up "
        "ctrl_two_down ctrl_two_up mode_both_m1 mode_fans_all_on_dt mode_fans_bottom_dt "
        "mode_fans_middle_dt mode_fans_top_dt mode_flat mode_zerog set_mode_both_m1 set_mode_zerog"
    ),
    "M205": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up light_disable light_enable "
        "mode_both_m1 mode_both_m2 mode_flat mode_swing mode_zerog set_mode_both_m1 set_mode_both_m2 "
        "set_mode_zerog"
    ),
    "M500": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up mode_both_m1 mode_flat mode_pilates "
        "mode_set_pilates mode_zerog set_mode_both_m1 set_mode_zerog"
    ),
    "M500D": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up mode_both_m1 mode_flat mode_swing "
        "mode_zerog set_mode_both_m1 set_mode_zerog"
    ),
    "M510": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up mass_foot_dt mass_foot_lv "
        "mass_head_dt mass_head_lv mode_both_m1 mode_both_m2 mode_flat mode_read mode_set_read "
        "mode_zerog set_mode_both_m1 set_mode_both_m2 set_mode_zerog"
    ),
    "M510D": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up mass_foot_dt mass_foot_lv "
        "mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_m8 mode_swing mode_zerog "
        "set_mode_both_m1 set_mode_zerog"
    ),
    "M666": (
        "both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down ctrl_back_up "
        "ctrl_foot_down ctrl_foot_up ctrl_two_down ctrl_two_up light_disable light_enable "
        "mass_foot_dt mass_foot_lv mass_head_dt mass_head_lv mode_both_m1 mode_flat mode_m8 "
        "mode_swing mode_zerog set_mode_both_m1 set_mode_zerog"
    ),
    "Motor": (
        "angle_off angle_on both_snore both_stop both_tv ctrl_back_down ctrl_back_up ctrl_foot_down "
        "ctrl_foot_up ctrl_two_down ctrl_two_up mode_bed mode_both_m1 mode_both_m2 mode_chair "
        "mode_flat mode_zerog set_mode_both_m1 set_mode_both_m2"
    ),
    "N520": (
        "angle_off angle_on both_set_snore both_set_tv both_snore both_stop both_tv ctrl_back_down "
        "ctrl_back_up ctrl_foot_down ctrl_foot_up ctrl_tl_down ctrl_tl_up ctrl_two_down ctrl_two_up "
        "mode_bed mode_bed_flat mode_chair mode_zerog set_mode_zerog"
    ),
    "RollSofaController": ("mode_sofa mode_sofa_bed"),
    "SofaBedController": ("mode_sofa mode_sofa_bed"),
    "YogoController": (
        "both_stop ctrl_back_down ctrl_back_up ctrl_foot_down ctrl_foot_up mode_both_pull "
        "mode_both_yoga mode_chair mode_flat mode_swing"
    ),
    "shared/event bus": ("beep_enable get_alarm get_date get_sys_version set_date"),
}

_FFE0_NAMES = tuple(
    "SUTA-" + suffix
    for suffix in ("MOON", "TEMP", "RBHC", "DRAWER", "STORAGE", "SOFA", "YOGABED", "ROLLSOFA")
)
_SHORT_OR_DRAWER = "Supply the complete supported SUTA Bluetooth name; drawer controls are excluded"
_STOP_PROBES = {
    "stop_all",
    *(f"{axis}_stop" for axis in ("head", "back", "legs", "feet", "lumbar")),
}
_STANDARD_PROBES = {
    **{
        f"{axis}_{direction}": f"ctrl_{remote}_{direction}"
        for axis, remote in (
            ("head", "head"),
            ("back", "back"),
            ("legs", "foot"),
            ("feet", "foot"),
            ("lumbar", "tl"),
        )
        for direction in ("up", "down")
    },
    "preset_flat": "mode_flat",
    "preset_zero_g": "mode_zerog",
    "preset_anti_snore": "both_snore",
    "preset_tv": "both_tv",
    "lights_on": "light_enable",
    "lights_off": "light_disable",
    "sync_clock": "set_date",
}
_ALARM = re.compile(r"AT\+(SA|CA|DA)=(0[0-6])([0-9]{4})(0[01])")
_FIRMNESS_PROBE = re.compile(r"button:suta_adaptive_(4|5|6|7|14)_(stiff|moderate)_0[12]0[12]")
_FIRMNESS_ERROR = "Wait until the bed reports its adaptive mode, then change the firmness"
_BINARY_VERSION = bytes((26, 11, 16, 1))
_ADAPTIVE_MODES = (4, 5, 6, 7, 14)
_CURRENT_FIXTURE = Path(__file__).resolve().parents[2] / "tests/fixtures/suta/current_receiver.json"


@cache
def _current_panels() -> dict[str, dict[str, tuple[str, list[str]]]]:
    return json.loads(_CURRENT_FIXTURE.read_text())


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


def _product(name: str) -> str:
    if len(name) < 9:
        return ""
    if not name.startswith("SUTA-"):
        return "M666"
    if name.startswith(("SUTA-B202D", "SUTA-B206A", "SUTA-B206H", "SUTA-M510D")):
        return _ROUTES[name[5:10]]
    return _ROUTES.get(name[5:9], "M666")


def _binary(group: int, opcode: int, payload: bytes) -> bytes:
    prefix = bytes((0x53, 0x59, group, opcode, 0, len(payload))) + payload
    return prefix + bytes((sum(prefix) % 256, 0x54, 0x43))


@dataclass
class MattressSide:
    massage: int = 0
    strength: int = 2
    timer: int = 20
    automatic: bool = False
    adaptive: int = 4
    stiffness: int = 3

    def status(self) -> bytes:
        return bytes((self.massage, self.strength, self.timer, int(not self.automatic)))


@dataclass
class HeatingSide:
    current: int
    setpoint: int
    timer: int

    def status(self) -> bytes:
        return bytes((self.current, self.setpoint))


class Suta:
    def __init__(
        self, product: str, tx: str, receivers: tuple[str, ...], *, panel: str | None = None, yoga_bed: bool = False,
    ) -> None:
        self.product = product
        self.tx = tx
        self.receivers = receivers
        self.attached: set[str] = set()
        self.controls = set(_PRODUCT_COMMANDS.get(product, "").split())
        self.vocabulary = self.controls | set(_PRODUCT_COMMANDS["shared/event bus"].split())
        # The app's snore event has direct BLE effects shared by text layouts.
        if product not in ("IMattress", "TempController"):
            self.vocabulary.update(("both_snore", "mode_flat"))
        self.current_commands = _current_panels()[panel] if panel else None
        if self.current_commands is not None:
            if yoga_bed:
                self.current_commands = {
                    **self.current_commands,
                    "mode_swing": ("AT+MODE=BOTH SWING", []),
                    "mode_chair": ("AT+MODE=BOTH CHAIR", []),
                    "mode_both_yoga": ("AT+MODE=BOTH YOGA", []),
                    "mode_both_pull": ("AT+MODE=BOTH PULL", []),
                }
            self.controls = set(self.current_commands)
            self.vocabulary = {"get_alarm", "get_date", "get_sys_version"}
        self.refusal = (
            {"error": "ValueError", "detail": _SHORT_OR_DRAWER}
            if product in ("", "Drawer")
            else None
        )
        self.reason = (
            "The SUTA Drawer view has only excluded accessory controls"
            if product == "Drawer"
            else "The SUTA name selector exits when the name is shorter than nine characters"
        )
        self.active: str | None = None
        self.updated_ms = 0
        self.angles = {"BACK": 22, "FOOT": 13}
        self.send_angles = False
        self.clock = "2601011210"
        self.alarms: dict[str, str] = {}
        self.mattress = {1: MattressSide(automatic=True), 2: MattressSide(strength=1, timer=10)}
        self.heating = {1: HeatingSide(23, 29, 6), 2: HeatingSide(25, 31, 8)}
        self.power = 0
        self.light = 0
        self.loss_deadline_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active:
                raise ValueError("SUTA motion crossed a command boundary without STOP")
        elif action == "disconnect":
            self._advance(now_ms)
            self.active = None
            self.attached.clear()
            self.send_angles = False
        elif not self.refusal and action == "subscribe" and uuid in self.receivers:
            self.attached.add(uuid)
        elif action == "unsubscribe" and uuid in self.attached:
            self.attached.remove(uuid)
        elif not self.refusal and action == "write" and uuid == self.tx:
            if data.startswith(b"SY"):
                self._receive_binary(data, notify)
            else:
                self._receive_text(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected SUTA {action} on {uuid}")
        return b""

    def _emit(self, packet: bytes, notify: Notify) -> None:
        if self.receivers and self.receivers[0] in self.attached:
            notify(self.receivers[0], packet)

    def _reply_text(self, text: str, notify: Notify) -> None:
        # RBHC's normal app callback consumes raw angle bytes on this route.
        # Keep shared text requests but do not synthesize text replies there.
        if self.product not in ("Motor", "IMattress", "TempController"):
            self._emit((text + "\r\n").encode(), notify)

    def _receive_text(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not data.endswith(b"\r\n"):
            raise ValueError("SUTA text requires CRLF")
        command = data[:-2].decode("utf-8")
        if not command.isascii() or not command.isprintable():
            raise ValueError("Unexpected SUTA text characters")
        if command.startswith(_TEXT["set_date"]):
            stamp = command.removeprefix(_TEXT["set_date"])
            if not re.fullmatch(r"[0-9]{10}", stamp):
                raise ValueError("SUTA clock requires yyMMddHHmm")
            datetime.strptime(stamp, "%y%m%d%H%M")
            self.clock = stamp
            return
        if alarm := _ALARM.fullmatch(command):
            if self.product in ("IMattress", "TempController"):
                raise ValueError("SUTA binary layouts have no text alarm")
            operation, day, clock, loop = alarm.groups()
            datetime.strptime(clock, "%H%M")
            key = day + clock + loop
            if operation == "DA":
                if loop != "01":
                    raise ValueError("SUTA alarm delete ends in 01")
                self.alarms.pop(key, None)
            else:
                self.alarms[key] = "01" if operation == "SA" else "00"
            return
        for key in self.vocabulary:
            if _matches_text(key, command):
                self._apply_text(key, command, now_ms, notify)
                return
        for key, (stem, suffixes) in (self.current_commands or {}).items():
            if not command.startswith(stem):
                continue
            suffix = command[len(stem):]
            if suffix in (suffixes or [""]) or (
                suffixes == ["minutes"] and re.fullmatch(r"[0-9]{3}", suffix) and 1 <= int(suffix) <= 120
            ):
                self._apply_text(key, command, now_ms, notify)
                return
        raise ValueError(f"Unavailable SUTA command for {self.product}: {command}")

    def _advance(self, now_ms: int) -> None:
        if self.active:
            axis, _, direction = self.active.partition(" ")
            # Synthetic travel between reports, in whole degrees.
            delta = (now_ms - self.updated_ms) // 100 * (1 if direction == "UP" else -1)
            for segment in self.angles:
                if axis in (segment, "TWO"):
                    self.angles[segment] = max(0, min(70, self.angles[segment] + delta))
        self.updated_ms = now_ms

    def _angle_report(self, notify: Notify) -> None:
        if self.product == "Motor" and self.send_angles:
            self._emit(
                struct.pack(">Bhhhh", 0, self.angles["BACK"], -2, self.angles["FOOT"], 7), notify
            )

    def _apply_text(self, key: str, command: str, now_ms: int, notify: Notify) -> None:
        if key.startswith("ctrl_"):
            motion = command.removeprefix("AT+CTRL=BOTH ")
            if self.active not in (None, motion):
                raise ValueError("SUTA changed motion before STOP")
            self._advance(now_ms)
            self.active = motion
            self._angle_report(notify)
        elif key in ("both_stop", "panel_stop"):
            self._advance(now_ms)
            self.active = None
            self._angle_report(notify)
        elif key == "angle_on":
            self.send_angles = True
            self._angle_report(notify)
        elif key == "angle_off":
            self.send_angles = False
        elif key == "get_sys_version":
            self._reply_text("+OK:Version=7.4,Update=2026-11-16", notify)
        elif key == "get_date":
            self._reply_text("+OK:GD=" + self.clock, notify)
        elif key == "get_alarm":
            for record, state in sorted(self.alarms.items()):
                self._reply_text("+OK:GA=" + record + state, notify)
            self._reply_text("+OK:GA=0000000002", notify)

    def _receive_binary(self, data: bytes, notify: Notify) -> None:
        if len(data) < 10 or data != _binary(data[2], data[3], data[6:-3]):
            raise ValueError("Bad SUTA binary length, checksum or suffix")
        group, opcode = data[2:4]
        payload = data[6:-3]
        if (group, opcode, payload) == (0xA0, 1, b"\x0f"):
            if self.product not in ("IMattress", "TempController"):
                raise ValueError("SUTA firmware query requires a binary layout")
            reply = 0x81 if self.product == "TempController" else 1
            self._emit(_binary(0xA0, reply, _BINARY_VERSION), notify)
        elif self.product == "IMattress":
            self._moon(group, opcode, payload, notify)
        elif self.product == "TempController" and group == 0xA1:
            self._temp(opcode, payload, notify)
        else:
            raise ValueError("Unexpected SUTA binary route")

    def _moon(self, group: int, opcode: int, payload: bytes, notify: Notify) -> None:
        if payload == b"\x0f" and group == 0x97:
            if opcode == 0x0D:
                self._emit(
                    _binary(group, opcode, self.mattress[1].status() + self.mattress[2].status()),
                    notify,
                )
                return
            if opcode == 0x0A:
                for side, value in ((1, 24.25), (2, 25.75)):
                    self._emit(_binary(group, opcode, struct.pack(">Bf", side, value)), notify)
                if self.current_commands is not None:
                    self._emit(_binary(0x88, 0x88, struct.pack(">BffB", 2, 10.0, 11.375, 0xFF)), notify)
                    self._emit(_binary(0x97, 0x08, struct.pack(">B12f", 1, *range(12))), notify)
                    self._emit(_binary(0x97, 0x8C, b"\x01\x03"), notify)
                    self._emit(_binary(0x97, 0x8C, b"\x02\xff"), notify)
                return
        side, value = _side_value(payload)
        receiver = self.mattress[side]
        if group == 0x96 and opcode == 1 and value in (1, 2, 3, 4, 5):
            receiver.massage, receiver.strength, receiver.timer, receiver.adaptive = value, 2, 10, 0
        elif group == 0x96 and opcode == 2 and value in (10, 20, 30):
            receiver.timer = value
        elif group == 0x96 and opcode == 3 and value in (1, 2, 3):
            receiver.strength = value
        elif group == 0x97 and opcode in _ADAPTIVE_MODES and value in (1, 2, 3):
            # Soft selects the mode. Stiff/moderate apply only to the mode the bed reported.
            if value != 3 and receiver.adaptive != opcode:
                raise ValueError("SUTA firmness was sent for a different adaptive mode")
            receiver.adaptive, receiver.stiffness, receiver.massage = opcode, value, 0
        elif group == 0x97 and opcode == 0x0B and value in (0, 1):
            receiver.automatic = bool(value)
            return  # The report exposes no per-switch echo.
        else:
            raise ValueError("Unavailable SUTA MOON operation or value")
        # Synthetic reply for the matching side, using the report's decoder shapes.
        self._emit(_binary(group, opcode, payload), notify)

    def _temp(self, opcode: int, payload: bytes, notify: Notify) -> None:
        if opcode == 5 and payload == b"\x0f":
            left, right = self.heating.values()
            fields = bytes((left.timer, right.timer, self.light, self.power, 1))
            self._emit(_binary(0xA1, 0x85, left.status() + right.status() + fields), notify)
            if self.current_commands is not None:
                self._emit(_binary(0xA2, 0x81, b"\xfa\x19"), notify)
                self._emit(_binary(0xA2, 0x83, b"\xff\x01"), notify)
                self._emit(_binary(0xA2, 0x82, b"\x00"), notify)
            return
        if opcode in (1, 2) and payload in (b"\x00", b"\x01"):
            if opcode == 1:
                self.power = payload[0]
                if self.power:
                    for receiver in self.heating.values():
                        receiver.setpoint = 30
            else:
                self.light = payload[0]
        else:
            side, value = _side_value(payload)
            if opcode == 3 and 22 <= value <= 40:
                self.heating[side].setpoint = value
            elif opcode == 4 and value in (6, 8, 10):
                self.heating[side].timer = value
            else:
                raise ValueError("Unavailable SUTA TEMP operation or value")
        self._emit(_binary(0xA1, opcode + 0x80, payload), notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.refusal
            and name == "connect"
            and (error, detail) == ("ValueError", _SHORT_OR_DRAWER)
        ):
            return self.reason
        if (
            self.refusal
            and name in _STOP_PROBES
            and (error, detail) == ("ConnectionError", "SUTA physical session changed")
        ):
            return "The refused name never opened a physical session to stop"
        if (
            name == "fault:link_loss"
            and self.loss_deadline_ms
            and (error, detail) == ("ConnectionError", "SUTA physical session changed")
        ):
            return "The active movement lost its starting link before release"
        if error != "ValueError":
            return None
        if detail == "This bed model does not offer that command":
            key = _STANDARD_PROBES.get(name)
            if key and key not in self.controls and (key != "set_date" or self.refusal):
                return f"The selected SUTA route has no {key} control"
        if (
            name == "memory_recall_1"
            and "mode_both_m1" not in self.controls
            and detail == "This bed model has no such memory position"
        ):
            return "This SUTA route has no M1 recall"
        if (
            name == "memory_program_1"
            and "set_mode_both_m1" not in self.controls
            and detail == "This bed model cannot save that memory position"
        ):
            return "This SUTA route has no M1 save"
        if (
            self.product == "IMattress"
            and detail == _FIRMNESS_ERROR
            and _FIRMNESS_PROBE.fullmatch(name)
        ):
            return "The original firmness probe ran without its side in that adaptive mode"
        return None


def _matches_text(key: str, command: str) -> bool:
    stem = _TEXT[key]
    if key.startswith("mass_"):
        suffixes = ("00", "20", "33", "50") if key.endswith("_dt") else ("00", "10", "20", "30")
    elif key.startswith("mode_fans_"):
        suffixes = ("00", "01", "02", "03")
    else:
        suffixes = ("",)
    return command.removeprefix(stem) in suffixes and command.startswith(stem)


def _side_value(payload: bytes) -> tuple[int, int]:
    if len(payload) != 2 or payload[0] not in (1, 2):
        raise ValueError("SUTA command requires side 1 or 2 and one value")
    return payload[0], payload[1]


def _alarm(enabled: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 7,
                "minute": 30,
                "weekdays": [],
                "record_identity": None,
                "reference_time": "local_start",
            }
        },
    )


def _adaptive() -> dict[str, Description]:
    return {
        f"moon:adaptive_{mode}_side_{side}": steps(
            press(f"suta_adaptive_{mode}_soft_0{side}03"),
            press(f"suta_adaptive_{mode}_stiff_0{side}01"),
            press(f"suta_adaptive_{mode}_moderate_0{side}02"),
        )
        for mode in _ADAPTIVE_MODES
        for side in (1, 2)
    }


def build(route: Route) -> Recipe | None:
    if route.bed_type != "suta":
        return None
    name = route.entry_data.get("ble_device_name")
    if not isinstance(name, str):
        return None
    panel = route.receiver_options.get("current_panel")
    product = panel.removeprefix("MattressController").removesuffix("Fragment") if panel else _product(name)
    ffe0_names = (*_FFE0_NAMES, "SUTA-CHILD", "SUTA-YogaChair") if panel else _FFE0_NAMES
    service = _uuid("ffe0" if name.startswith(ffe0_names) else "fff0")
    characteristics = route.layout.get("services", {}).get(service, ())
    properties = route.layout.get("properties", {})
    writers = tuple(
        uuid
        for uuid in characteristics
        if set(properties.get(uuid, ())) & {"write", "write-without-response"}
    )
    if not writers:
        return None
    receivers = tuple(
        uuid
        for uuid in characteristics
        if uuid not in writers and set(properties.get(uuid, ())) & {"notify", "indicate"}
    )
    fault = route.receiver_options.get("drop_during_motion") is True
    bed = Suta(product, writers[-1], receivers, panel=panel, yoga_bed=name.startswith("SUTA-YOGABED"))
    if bed.refusal:
        return Recipe(bed)

    finite_keys = {
        "IMattress": ("waist_massage_0101", "waist_massage_0201", "back_massage_0102"),
        "TempController": ("heating_timer_0106", "heating_timer_0208", "heating_timer_010a"),
        "RollSofaController": ("mode_sofa_bed", "mode_sofa", "mode_sofa_bed"),
        "SofaBedController": ("mode_sofa_bed", "mode_sofa", "mode_sofa_bed"),
    }
    if product in finite_keys:
        probe = FiniteProbe(
            steps(*(press(f"suta_{key}") for key in finite_keys[product])), 10, 11, cancel_only=True
        )
        if product == "IMattress":
            extra = _adaptive()
            extra["moon:automatic_readback"] = steps(
                set_value("switch", "suta_automatic_adjustment_2", True),
                method("action", "current_mattress_state"),
            )
            return Recipe(
                bed,
                finite=probe,
                extra=extra,
                observe_after_notify=("observations",),
            )
        if product == "TempController":
            return Recipe(bed, finite=probe, observe_after_notify=("observations",))
    else:
        probe = None

    extra = {"alarm:enable": _alarm(True), "alarm:disable": _alarm(False)}
    if panel:
        extra["alarm:delete"] = method("action", "delete_alarm", "20635")
        if "mass_head_lv" in bed.controls:
            extra["massage:gear"] = steps(
                method("action", "mass_head_dt", "20"),
                method("action", "mass_foot_dt", "20"),
                method("action", "mass_head_lv", "10"),
                method("action", "mass_head_lv", "00"),
            )
        for key, (command, _) in (bed.current_commands or {}).items():
            if command.startswith("AT+SETMODE") and key.startswith("set_mode_both_m"):
                extra[f"memory:save:{key}"] = method("action", key)
            if key in {"mode_prone", "mode_lateral", "mode_supine"}:
                extra[f"posture:{key}"] = press(f"suta_{key}")
        if "set_lock_off" in bed.controls and (
            "set_lock_on" not in bed.controls or product in ("B207", "B702")
        ):
            extra["lock:off"] = method("action", "set_lock_off")
    if product == "Motor":
        if fault:
            # Drop 75 ms after the first write. The running controller notices
            # it at its next 150 ms refresh, after the harness's 7 ms write.
            bed.loss_deadline_ms = 157
            extra.update(
                {
                    "fault:link_loss": method("hold_control", "ctrl_back_up", 2000),
                    "reconnect:angle_on": method("action", "angle_on"),
                    "reconnect:move": method("move_back_up"),
                }
            )
        return Recipe(
            bed,
            extra=extra,
            lease_control="ctrl_back_up",
            renew=(1200, 800),
            stop_ms=1350,
            lease_setup=method("action", "angle_on"),
            loss_after_ms=75 if fault else None,
        )
    extra = {
        "text:version": method("action", "get_sys_version"),
        "text:date": method("action", "get_date"),
        **extra,
    }
    blocked_hold = panel is not None and not any(key.startswith("ctrl_") for key in bed.controls)
    return Recipe(
        bed,
        extra=extra,
        finite=probe,
        observe_after=dict.fromkeys(extra, ("observations",)),
        blocked_hold=blocked_hold,
        renew=(1200, 800) if probe is None and not blocked_hold else None,
        stop_ms=1350 if probe is None and not blocked_hold else None,
    )
