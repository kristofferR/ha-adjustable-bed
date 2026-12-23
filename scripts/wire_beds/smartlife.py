"""KingKoil Smartlife 1.1.1 (11), P1 E1–E8 and E11–E14.

Synthetic receiver with the report's literal replies and field shapes. Changes
are instantaneous here. Neither the pump response time nor persistence is known.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method, press, set_value

from . import Notify, Recipe, Route, gatt_properties

SERVICE = "4880c12c-fdcb-4077-8920-a450d7f9b907"
CHANNEL = "fec26ec4-6d71-4442-9f81-55bc21d658d6"
_BASE = {
    f"{axis}_{action}"
    for axis in ("head", "back", "legs", "feet")
    for action in ("up", "down", "stop")
} | {"preset_flat", "memory_program_1", "memory_recall_1"}


class Mattress:
    def __init__(self, cow: bool, combined: bool) -> None:
        self.cow = cow
        self.combined = combined
        self.subscribed = False
        self.level = list("579")
        self.zone = list("123456789123")
        self.memory = list("234123496789123")
        self.status = dict.fromkeys("LRC", "CM")
        self.relief = dict.fromkeys("LRC", "DS")
        self.duration = dict.fromkeys("LRC", "05")
        self.check = dict.fromkeys("LR", "E" if cow else "2259")
        self.fast = "0"
        self.alarms: dict[str, str] = {}
        self.calibrating = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != SERVICE:
            raise ValueError("Smartlife service mismatch")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
        elif action == "before":
            pass
        elif action == "subscribe" and uuid == CHANNEL:
            self.subscribed = True
        elif action == "write" and self.subscribed and uuid == CHANNEL:
            reply = self.write(data.decode("ascii"))
            if reply:
                chunk = reply.encode("ascii")
                if chunk.startswith(b"<CP"):
                    notify(CHANNEL, chunk[:3] + b" ")
                    chunk = chunk[3:]
                notify(CHANNEL, chunk)
        else:
            raise ValueError("Unexpected Smartlife operation")
        return b""

    def write(self, frame: str) -> str:
        if not re.fullmatch(r"<[A-Z0-9]{2,18}>", frame):
            raise ValueError("Invalid framing")
        side = frame[3]
        if re.fullmatch(r"<ST[0-9]{10}[1-7]>", frame):
            return "<AK>"
        if frame == "<OM>" and self.cow:
            return "<OSEN>" if self.combined else "<OSDS>"
        if self.cow and frame in ("<OMEN>", "<OMDS>"):
            self.combined = frame == "<OMEN>"
            return "<AK>"
        if frame == "<VG>":
            return "<FVabc123def456>"
        if frame == "<CZ>":
            return "<CZ" + "".join(self.zone) + "000>"
        if frame == "<UZ>":
            return "<UZ" + "".join(self.memory) + ">"
        if frame == "<INST>":
            self.calibrating = True
            return ""
        if frame == "<ING0>":
            was = self.calibrating
            self.calibrating = False
            return "<INAC>" if was else "<INCM>"
        if frame == "<AG>":
            return "<ARS>" + "".join(self.alarms.values()) + "<ARE>"
        if self.cow and frame == "<DSL>":
            return "<DSL261201261215>"
        if not self.cow and frame in ("<DCLD>", "<DCLM>"):
            return "<DSL" + frame[4] + "03>"
        if self.cow and re.fullmatch(r"<DG[LR][0-9]{12}>", frame):
            prefix = "<DG" + side
            return "".join(
                prefix + p + ">"
                for p in (
                    "S",
                    "0" + frame[4:10] + "00010203",
                    "104050607080910",
                    "104050607080910",
                    "211121314151617",
                    "318192021222399",
                    "E",
                )
            )
        if not self.cow and re.fullmatch(r"<DG[LR][0-9]{6}>", frame):
            return "<DR" + frame[3:10] + "FL092100>"
        if re.fullmatch(r"<AS[LRC][0-9]{2}[01]{2}[0-9]{4}[01]{7}>", frame):
            index = frame[4:6]
            row = "<AR" + frame[3:6] + frame[7:]
            if frame[6] == "1":
                self.alarms[index] = row
            elif self.alarms.pop(index) != row:
                raise ValueError("delete must echo alarm")
            return ""
        if side not in "LRC":
            raise ValueError("Invalid side")
        i = "LRC".index(side)
        suffix = frame[4:-1]
        if re.fullmatch(r"<CT[LRC][0-9]>", frame):
            if suffix == "0":
                return f"<CP{side}{self.level[i]}0>"
            self.level[i] = suffix
            return ""
        if self.cow and re.fullmatch(r"<UM[LRC][1-9]>", frame):
            self.memory[i] = suffix
            return ""
        if re.fullmatch(r"<[CU][SWHC][LRC][1-9]>", frame):
            j = 4 * i + "SWHC".index(frame[2])
            if frame[1] == "U":
                self.memory[3 + j] = suffix
                return ""
            self.zone[j] = suffix
            return frame[:-1] + "0>"
        if frame in ("<PDL>", "<PDR>"):
            return f"<PR{side}005,099,150,185>"
        if frame.startswith("<RX"):
            if suffix == "G0":
                return f"<RR{side}{self.status[side]}>"
            if suffix in ("ST", "ED"):
                self.status[side] = "AC" if suffix == "ST" else "CM"
                return ""
            if self.cow and (frame == "<RXLS0>" or side in "LR" and suffix in ("SP", "SC")):
                if suffix != "S0":
                    self.fast = "1" if suffix == "SP" else "0"
                return f"<RX{side}{self.fast}>"
        if re.fullmatch(r"<RT[LRC](G0|05|10|20|30)>", frame):
            if suffix == "G0":
                return f"<RS{side}{self.duration[side]}>"
            self.duration[side] = suffix
            return ""
        if re.fullmatch(r"<BR[LRC]>", frame):
            return f"<BS{side}{self.relief[side]}>"
        if re.fullmatch(r"<BP[LRC](EN|OT|DS)>", frame) and (self.cow or suffix != "OT"):
            self.relief[side] = suffix
            return ""
        if frame in ("<LGL>", "<LGR>"):
            return f"<LT{side}{self.check[side]}>"
        if self.cow and re.fullmatch(r"<LG[LR][ED]>", frame):
            self.check[side] = suffix
            return ""
        if not self.cow and re.fullmatch(r"<LS[LR]EN[0-9]{4}>", frame):
            self.check[side] = frame[6:10]
            return ""
        raise ValueError(f"Unknown Smartlife request {frame}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "Air firmness and zones only. No adjustable base."
        if (
            self.cow
            and declared
            and error == "ServiceValidationError"
            and detail == "Choose a mattress side available in the current mode."
        ):
            if name.startswith(
                ("button:smartlife_", "select:smartlife_", "number:smartlife_", "switch:smartlife_")
            ) and (
                "_combined_" in name or self.combined and ("_left_" in name or "_right_" in name)
            ):
                return "The selected side is inactive in the current mode."
        return None


def build(route: Route) -> Recipe | None:
    if route.variant == "iobed":
        from ._smartlife_iobed import build as iobed

        return iobed(route)
    if route.variant == "berex":
        from ._smartlife_berex import build as berex

        return berex(route)
    if route.variant not in (None, "auto"):
        from ._smartlife_mobile import build as mobile

        return mobile(route)
    profile = route.entry_data.get("product_type")
    if route.bed_type != "smartlife" or profile not in ("standard", "cow"):
        return None
    if route.layout.get("services", {}).get(SERVICE, []).count(CHANNEL) != 1:
        return None
    props = gatt_properties(route.layout, CHANNEL)
    if "write-without-response" not in props or not {"notify", "indicate"}.intersection(props):
        return None
    cow = profile == "cow"
    extra = {"poll": method("async_refresh_diagnostics")}
    if cow:
        extra["total:combine"] = press("smartlife_combine")
        for zone in ("", "shoulder_", "waist_", "hip_", "leg_"):
            key = f"smartlife_combined_{zone}firmness"
            extra[key] = set_value("number", key, 5)
            extra[key + ":save"] = press(key + "_save")
            extra[key + ":recall"] = press(key + "_recall")
        for value in ("5", "10", "20", "30"):
            extra["total:minutes:" + value] = set_value(
                "select", "smartlife_combined_minutes", value
            )
        for value in ("off", "once", "automatic"):
            extra["total:relief:" + value] = set_value("select", "smartlife_combined_relief", value)
        for enabled in (True, False):
            extra[f"total:relax:{enabled}"] = set_value(
                "switch", "smartlife_combined_relaxation", enabled
            )
        extra["total:poll"] = method("async_refresh_diagnostics")
    else:
        extra["overview"] = method("overview")
        extra["schedule"] = method("self_check", "L", {"local_time": [7, 5]})
        for month in (True, False):
            extra[f"summary:{month}"] = method("summary", {"time": "local_start"}, month)
    for action in (
        "scenario_start",
        "scenario_stop",
        "scenario_level",
        "stop_scenario",
        "stop_and_calibrate",
    ):
        extra[action] = method("scenario", action, "L", 4)
    extra["set_alarm"] = method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": 7,
                "minute": 5,
                "mattress_side": "both",
                "slot_provided": False,
                "weekdays": [0, 1, 2, 3, 4],
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )
    extra["alarm:toggle"] = method("change_alarm", "toggle", 1, "C", False, None, ())
    extra["alarm:edit"] = method(
        "change_alarm", "edit", 1, "C", True, {"local_time": [6, 45]}, (5, 6)
    )
    extra["alarm:delete"] = method("change_alarm", "delete", 1, "C", None, None, ())
    return Recipe(
        Mattress(cow, route.receiver_options.get("combined", False)),
        connect=("async_discover_capabilities", "async_on_connect"),
        blocked_hold=True,
        extra=extra,
    )
