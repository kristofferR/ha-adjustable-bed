"""VRA, com.vibradorm.vmatbasic 2.4.3 (14), P1 repair-001, sealed by repair-002.

E06-E22 and T001-T093 describe one primary receiver with three user-selected
control sets. Q1-Q5 are reads, never notifications. N1-N5 supply example
values, including ED bit 0 (no position feedback). Identity, initial floor
state, immediate CBI readback, link loss, fresh samples and a truncated first
floor read after reconnect are synthetic. XT has no proved settings readback.
"""

from __future__ import annotations

from scripts.wire_calls import method, press, set_value

from . import Notify, Recipe, Route

_VENDOR = "-9f03-0de5-96c5-b8f4f3081186"
_STANDARD = "-0000-1000-8000-00805f9b34fb"
_MOTOR = "00001526" + _VENDOR
_FLOOR = "00001529" + _VENDOR
_XT = "00001550" + _VENDOR
_ED = "00001531" + _VENDOR
_TEMPERATURE = "00001532" + _VENDOR
_NAME = "00002a00" + _STANDARD
_MODEL = "00002a24" + _STANDARD
_FIRMWARE = "00002a26" + _STANDARD
_READS = {_MODEL, _TEMPERATURE, _FLOOR, _FIRMWARE, _ED}
_MOVES = {b"\x10", b"\x00", b"\x0b", b"\x0a", b"\x09", b"\x08"}
_XT_KEYS = {
    "0011",
    "0077",
    "00770801",
    "00770802",
    "00770803",
    "002c",
    "002d",
    "0034",
    "0031",
    "0028",
    "0029",
}


def _xt_frame(data: bytes) -> bool:
    if len(data) == 4 and data.startswith(b"\x00\x11"):
        return data[2] <= 6
    if len(data) == 4 and data.startswith(b"\x00\x77\x09"):
        return True  # Progress + 1 wraps at 256.
    if len(data) == 7:
        return data.startswith(b"\x00\x77\x01\x00")
    return data.hex() in _XT_KEYS


class VMatBasic:
    # The 30 ms movement pump observes the 135 ms loss at its next refresh.
    loss_deadline_ms = 150

    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.motion: bytes | None = None
        self.floor = bytes.fromhex("ff059f")
        self._lost_motion = False
        self._short_pending = False
        self._short_sent = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._lost_motion = self.profile == "cbi" and self.motion == b"\x10"
            self.motion = None
            self._short_pending = self._lost_motion
        elif action == "write" and uuid == _MOTOR:
            if data == b"\xff":
                self.motion = None
            elif data in _MOVES and self.motion in (None, data):
                self.motion = data
            else:
                raise ValueError("Unexpected V-MAT Basic movement or missing FF")
        elif self.motion is not None:
            raise ValueError("V-MAT Basic movement crossed a command boundary without FF")
        elif action == "before":
            pass
        elif action == "read" and uuid in _READS:
            if uuid == _FLOOR and self._short_pending:
                self._short_pending = False
                self._short_sent = True
                return self.floor[:2]
            return {
                _MODEL: b"V-MAT ",
                _TEMPERATURE: bytes.fromhex("f0ffffff" if self._lost_motion else "80000000"),
                _FLOOR: self.floor,
                _FIRMWARE: b"1.0",
                _ED: b"\x02" if self._lost_motion else b"\x03",
            }[uuid]
        elif action == "write" and uuid == _FLOOR and self.profile == "cbi":
            if len(data) != 3 or int.from_bytes(data[1:]) > 1439:
                raise ValueError("Invalid CBI level or timer")
            self.floor = data
        elif action == "write" and uuid == _XT and self.profile == "xtbox":
            if not _xt_frame(data):
                raise ValueError("Invalid XT-Box frame")
        elif action == "write" and uuid == _NAME:
            if len(data.decode().encode("utf-16-le")) > 20 or (
                data and min(data[0], data[-1]) <= 32
            ):
                raise ValueError("Invalid V-MAT Basic GAP name")
        else:
            raise ValueError("Unexpected V-MAT Basic operation or endpoint")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self._lost_motion
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "V-MAT Basic receiver is not connected")
        ):
            return "The combined movement lost its link before the next refresh and FF."
        if (
            declared
            and self._short_sent
            and name == "floor:short"
            and (error, detail) == ("ValueError", "Floor status requires three bytes")
        ):
            return "CBI needs a fresh three-byte level and timer before choosing a toggle."
        return None


def build(route: Route) -> Recipe | None:
    profile = route.entry_data.get("vmatbasic_profile", "basic")
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    control = services.get("00001525" + _VENDOR, ())
    writers = {_MOTOR, _NAME}
    if profile == "cbi":
        writers.add(_FLOOR)
    if profile == "xtbox":
        writers.add(_XT)
    if (
        route.bed_type != "vmatbasic"
        or route.variant not in (None, "auto")
        or profile not in ("basic", "cbi", "xtbox")
        or not {_MOTOR, _FLOOR} <= set(control)
        or (profile == "xtbox" and _XT not in control)
        or not {_ED, _TEMPERATURE} <= set(services.get("00001527" + _VENDOR, ()))
        or _NAME not in services.get("00001800" + _STANDARD, ())
        # The app accepts either write bit before requesting a response.
        or any(
            not {"write", "write-without-response"}.intersection(props.get(uuid, ()))
            for uuid in writers
        )
    ):
        return None
    extra = {"rename:utf8": method("rename_device", " Béd ")}
    if profile == "cbi":
        toggle = press("vmatbasic_floor_toggle")
        extra.update(
            {
                "floor:off": toggle,
                "floor:on": toggle,
                "fault:link_loss": method("hold_control", "all_up", 1000),
                "floor:short": toggle,
                "floor:retry": toggle,
                "info:after_reconnect": press("vmatbasic_refresh_info"),
                "motion:after_reconnect": method("hold_control", "all_up", 100),
            }
        )
    elif profile == "xtbox":
        extra["floor:level_1"] = set_value("number", "vmatbasic_floor_level", 1)
        extra["floor:15_min"] = set_value("number", "vmatbasic_floor_minutes", 15)
        # The regular plan leaves the last palette color (white) selected.
        extra["mood:half"] = set_value("number", "vmatbasic_mood_brightness", 50)
        for index in range(1, 20):
            extra[f"mood:half:col{index}"] = set_value(
                "select", "vmatbasic_mood_palette", f"col{index}"
            )
    return Recipe(
        VMatBasic(profile),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=135 if profile == "cbi" else None,
    )
