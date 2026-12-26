"""TrueMotion com.trueBlue.trueMotion 2.7.9 (44), accepted P1 and A61-01–03.

The model matrix, gesture release, massage rules and fragmented version
come from the final report and reproducer. Split cases exercise one physical
link selected by the primary editor. The command still says BOTH. GATT IDs,
delivery times, initial timers and link loss are synthetic. No position
parser or outgoing GA/GD query was found in this app.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_STOP = "AT+CTRL=BOTH STOP"
_VERSION = "AT+GETSYSTEM=VERSION"


class _Editor(NamedTuple):
    motors: tuple[str, ...]
    recall: tuple[str, ...] = ()
    save: tuple[str, ...] = ()
    massage: bool = False
    light: bool = False


_BASE = ("BACK", "FOOT", "TWO")
_SAVE = ("M1", "M2", "SNORE", "TV", "ZEROG")
_EDITORS = {
    "B202": _Editor(_BASE, ("FLAT", *_SAVE), _SAVE, massage=True, light=True),
    "B206": _Editor(_BASE, ("FLAT", *_SAVE), _SAVE),
    "B206A": _Editor(
        _BASE, ("FLAT", "M1", "M8", "SNORE", "SWING", "TV", "ZEROG"), ("M1",), massage=True
    ),
    "B207": _Editor(_BASE, ("FLAT", "M1", "SNORE", "TV", "ZEROG"), ("M1",)),
    "B301": _Editor(("TWO",), ("FLAT", "TV")),
    "B402": _Editor(("TWO",)),
    "B603": _Editor(
        (*_BASE, "HEAD", "T/L"), ("FLAT", "M1", "TV", "ZEROG"), ("M1", "TV", "ZEROG"), massage=True
    ),
    "B903": _Editor(
        ("BACK", "FOOT", "HEAD", "T/L"),
        ("FLAT", "M1", "M2", "TV", "ZEROG"),
        ("M1", "M2"),
        massage=True,
        light=True,
    ),
    "M510": _Editor(_BASE, ("FLAT", *_SAVE, "PILATES"), ("M1", "M2"), massage=True),
}


def _single(name: str) -> str:
    if name.startswith(("SUTA-B205", "SUTA-B206B", "SUTA-B206F")):
        return "B206"
    if name.startswith("SUTA-B206"):
        return "B206A"
    if name.startswith("SUTA-B604"):
        return "B603"
    if name.startswith("SUTA-B701"):
        return "B207"
    return next((model for model in _EDITORS if name.startswith("SUTA-" + model)), "M510")


def _missing(editor: _Editor) -> dict[str, str]:
    """Only the specific generic probes outside this editor's command table."""
    missing = {}
    for key, motor in (("head", "HEAD"), ("back", "BACK"), ("legs", "FOOT"), ("feet", "FOOT")):
        if motor not in editor.motors:
            for direction in ("up", "down"):
                name = f"{key}_{direction}"
                missing[name] = name.replace("feet_", "legs_")
    for key, token in (
        ("flat", "FLAT"),
        ("zero_g", "ZEROG"),
        ("anti_snore", "SNORE"),
        ("tv", "TV"),
    ):
        if token not in editor.recall:
            missing[f"preset_{key}"] = token
    if "M1" not in editor.recall:
        missing["memory_recall_1"] = "M1"
    if "M1" not in editor.save:
        missing["memory_program_1"] = "M1"
    if not editor.light:
        missing.update(lights_on="light", lights_off="light")
    return missing


class TrueMotion:
    loss_deadline_ms = 450

    def __init__(self, tx: str, rx: str, model: str, *, split: bool) -> None:
        self.tx, self.rx = tx, rx
        self.model = model
        self.split = split
        self.editor = editor = _EDITORS[model]
        self.missing = _missing(editor)
        self.moves = {
            f"AT+CTRL=BOTH {axis} {direction}"
            for axis in editor.motors
            for direction in ("UP", "DOWN")
        }
        self.keys = {
            *(f"AT+MODE=BOTH {mode}" for mode in editor.recall),
            *(f"AT+SETMODE=BOTH {mode}" for mode in editor.save),
        }
        if not split:
            self.keys.add(_VERSION)
        if model not in ("B301", "B402"):
            self.keys.add("AT+ENABLE=BEEP")
        if editor.light:
            self.keys.update(("AT+ENABLE=LIGHT", "AT+DISABLE=LIGHT"))
        if model == "B207":
            self.keys.update(("AT+SETLOCK=ON", "AT+SETLOCK=OFF"))
        self.subscribed = False
        self.moving: str | None = None
        self.releases = 0
        self.active: set[str] = set()
        self.lost_in_motion = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_in_motion = self.moving == "AT+CTRL=BOTH BACK DOWN" and not self.releases
            self.subscribed = False
            self.moving = None
        elif action == "before":
            if self.moving:
                raise ValueError("TrueMotion command ended without all three release writes")
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == self.tx and self.subscribed and data.endswith(b"\r\n"):
            self._write(data[:-2].decode("ascii"), notify)
        else:
            raise ValueError("Expected TrueMotion FFF0 subscription then CRLF writes")
        return b""

    def _write(self, command: str, notify: Notify) -> None:
        if command == _STOP:
            if self.moving:
                self.releases += 1
                if self.releases == 3:
                    self.moving = None
        elif self.moving and (command != self.moving or self.releases):
            raise ValueError("TrueMotion key changed before release")
        elif command in self.moves:
            self.moving, self.releases = command, 0
        elif command in self.keys:
            if command == _VERSION:
                notify(self.rx, b"+OK:Ver")
                notify(self.rx, b"sion=2.3\r\n")
        elif self.editor.massage and (
            match := re.fullmatch(
                r"AT\+MASS=BOTH (HEAD|FOOT) (DT00|DT20|DT33|DT50|LV[0-3]0)", command
            )
        ):
            zone, code = match.groups()
            if code == "DT00":
                self.active.discard(zone)
            elif code.startswith("DT"):
                self.active.add(zone)
            elif zone not in self.active and not (self.model == "B202" and zone == "HEAD"):
                raise ValueError("Level sent to a zone with no active TrueMotion timer")
        else:
            raise ValueError(f"Unknown {self.model} command {command!r}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.model == "M510"
            and self.lost_in_motion
            and name == "fault:link_loss"
            and declared
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The M510 lost its link between back refreshes."
        if error != "ServiceValidationError":
            return None
        if (
            name == "probe:inactive_level"
            and self.model == "B206A"
            and self.split
            and declared
            and not self.active
            and detail == "Turn on head or foot massage before changing the massage mode."
        ):
            return "B206A requires an active timer to set a level."
        if (
            not declared
            and (control := self.missing.get(name))
            and detail
            == f"This trueMotion layout does not offer the {control} control or the requested duration."
        ):
            return f"The {self.model} editor has no {control} control."
        return None


def build(route: Route) -> Recipe | None:
    name = route.entry_data.get("ble_device_name")
    if (
        route.bed_type != "truemotion"
        or route.variant not in (None, "auto")
        or not isinstance(name, str)
        or not name.startswith("SUTA-")
    ):
        return None
    split = route.receiver_options.get("split_editor")
    if split is not None and split not in ("B202", "B206", "B206A"):
        return None
    model = split or _single(name)
    props = route.layout.get("properties", {})
    tx = rx = None
    for uuid in route.layout.get("services", {}).get(_SERVICE, ()):
        flags = props.get(uuid, props.get("*", ("write", "notify")))
        if {"write", "write-without-response"}.intersection(flags):
            tx = uuid
        if "notify" in flags:
            rx = uuid
    if not tx or not rx:
        return None
    bed = TrueMotion(tx, rx, model, split=split is not None)
    extra: dict[str, Description] = {}
    level = press("truemotion_level")
    foot = press("truemotion_timer_foot")
    if model == "B202":
        extra["massage:timers_off"] = level
    elif model == "B603":
        # Only wrapping the last active timer clears B603's level to null.
        extra["massage:foot_after_wrap"] = steps(foot, foot, foot, foot, foot, level)
    elif model == "B206A":
        if split:
            extra["probe:inactive_level"] = level
        else:
            extra["massage:wrap_level"] = steps(
                press("truemotion_timer_head"), foot, foot, level, level, level, level
            )
    elif model == "M510":
        extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
        extra["after_reconnect:version"] = press("truemotion_version")
    return Recipe(
        bed,
        renew=(1200, 800),
        lease_control="tl_up" if model in ("B603", "B903") else None,
        loss_after_ms=375 if model == "M510" else None,
        extra=extra,
    )
