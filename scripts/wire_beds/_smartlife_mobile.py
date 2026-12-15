"""Independent mobile receiver for iOBED Remote 1.0.3, Adaptive Sleep and Auto Pilot 1.0.0."""

from __future__ import annotations

import re

from scripts.wire_calls import method

from . import Notify, Recipe, Route, gatt_properties
from .smartlife import CHANNEL, SERVICE, Mattress


class MobileMattress(Mattress):
    """Only transport plumbing and unsupported base probes are shared with KingKoil."""

    def __init__(self, single: bool) -> None:
        super().__init__(False, False)
        self.single = single

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action != "write":
            return super().respond(action, uuid, data, now_ms, notify)
        if not self.subscribed or uuid != CHANNEL or len(data) > 20:
            raise ValueError("Invalid mobile write")
        reply = self.write(data.decode("ascii")).encode("ascii")
        notify(CHANNEL, reply[:3])
        notify(CHANNEL, reply[3:])
        return b""

    def write(self, frame: str) -> str:
        if re.fullmatch(r"<ST[0-9]{10}[1-7]>", frame):
            return "<AK>"
        if frame == "<VG>":
            return "<FVVER123>"
        if frame == "<INST>":
            self.calibrating = True
            return "<AK><INCM>"
        if frame == "<ING0>":
            self.calibrating = False
            return "<INCM>"
        if frame == "<AG>":
            return "<ALS>" + "".join(self.alarms.values()) + "<AR E>"
        if re.fullmatch(r"<ASL(0[1-9]|1[0-9])0001010001000>", frame):
            del self.alarms[frame[4:6]]
            return "<AK>"
        side = frame[3]
        if side not in ("L", "R") or self.single and side == "R" and frame != "<BRR>":
            raise ValueError("Invalid mobile side")
        if re.fullmatch(r"<AS[LR](0[1-9]|1[0-9])1[01][0-9]{4}[01]{7}>", frame):
            self.alarms[frame[4:6]] = "<AL" + frame[3:6] + frame[7:]
            return "<AK>"
        if re.fullmatch(r"<DC[LR][DMY]>", frame):
            return "<DS" + frame[3:5] + "01>"
        if re.fullmatch(r"<DG[LR][0-9]{6}>", frame):
            return "<DR" + frame[3:10] + "FL302001\x00>"
        mode = frame[4:-1]
        if re.fullmatch(r"<RX[LR](ST|ED|G0)>", frame):
            if mode == "ED":
                self.status[side] = "CM"
                return "<AK>"
            if mode == "ST":
                self.status[side] = "AC"
            return "<RR" + side + self.status[side] + ">"
        if re.fullmatch(r"<CT[LR][0-9]>", frame):
            i = "LR".index(side)
            if mode != "0":
                self.level[i] = mode
            return "<CP" + side + self.level[i] + "0>"
        if re.fullmatch(r"<RT[LR](G0|05|10|20|30)>", frame):
            if mode == "G0":
                return "<RS" + side + self.duration[side] + ">"
            self.duration[side] = mode
            return "<AK>"
        if frame in ("<BRL>", "<BRR>"):
            return "<BS" + side + self.relief[side] + ">"
        if re.fullmatch(r"<BP[LR](EN|DS)>", frame):
            self.relief[side] = mode
            return "<AK>"
        if frame in ("<LGL>", "<LGR>"):
            return "<LT" + side + self.check[side] + ">"
        if re.fullmatch(r"<LS[LR]EN[0-9]{4}>", frame):
            self.check[side] = mode[2:]
            return "<AK>"
        raise ValueError("Unrecognized mobile request")


def build(route: Route) -> Recipe | None:
    if route.bed_type != "smartlife" or route.variant not in (
        "iobed_remote",
        "adaptive_sleep",
        "auto_pilot",
    ):
        return None
    single = route.entry_data.get("product_type") == route.variant + "_single"
    if not single and route.entry_data.get("product_type") != route.variant + "_dual":
        return None
    props = gatt_properties(route.layout, CHANNEL)
    if (
        route.layout.get("services", {}).get(SERVICE) != [CHANNEL]
        or route.layout.get("descriptors", {}).get(CHANNEL)
        != ["00002902-0000-1000-8000-00805f9b34fb"]
        or "notify" not in props
        or not {"write", "write-without-response"}.intersection(props)
    ):
        return None
    extra = {"poll": method("async_refresh_diagnostics")}
    for side in "L" if single else "LR":
        extra["status:" + side] = method("status", side)
        if route.variant == "auto_pilot":
            extra["reapply:" + side] = method("save_firmness", side)
        extra["schedule:" + side] = method("self_check", side, {"local_time": [7, 5]})
        for unit in "DMY":
            extra["history:" + side + unit] = method("sleep_history", side, unit)
        extra["alarm:add:" + side] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 7,
                    "minute": 5,
                    "mattress_side": "left" if side == "L" else "right",
                    "slot_provided": False,
                    "weekdays": [0, 1, 2, 3, 4],
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
        slot = "LR".index(side) + 1
        extra["alarm:toggle:" + side] = method(
            "change_alarm", "toggle", slot, side, False, None, ()
        )
        extra["alarm:edit:" + side] = method(
            "change_alarm", "edit", slot, side, None, {"local_time": [6, 45]}, (5, 6)
        )
    for side in "L" if single else "RL":
        extra["alarm:delete:" + side] = method(
            "change_alarm", "delete", "LR".index(side) + 1, side, None, None, ()
        )
    return Recipe(
        MobileMattress(single),
        connect=("async_discover_capabilities", "async_on_connect"),
        blocked_hold=True,
        extra=extra,
    )
