"""Independent iOBED 2.2.2 (23) mattress.

The app names no service, so the UUIDs here are made up. Changes take one status
read to finish: the first read after a change still reports it as running.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route, gatt_properties
from .smartlife import _BASE

CCCD = "00002902-0000-1000-8000-00805f9b34fb"
# A one-zone receiver with a single characteristic, and a module that splits its roles.
SINGLE = ("0000ffe0-0000-1000-8000-00805f9b34fb", ("0000ffe1-0000-1000-8000-00805f9b34fb",) * 2)
DUAL = (
    "a3400001-6d61-4774-8265-73732d613334",
    ("a3400002-6d61-4774-8265-73732d613334", "a3400003-6d61-4774-8265-73732d613334"),
)
SPARE_WRITER = "a3400004-6d61-4774-8265-73732d613334"


class IobedMattress:
    def __init__(self, single: bool) -> None:
        self.single = single
        self.reply, self.receive = SINGLE[1] if single else DUAL[1]
        self.subscribed = False
        self.last = b""
        self.level = {"L": "5", "R": "7"}
        self.working = {"L": 0, "R": 0}
        self.relax = {"L": "CM", "R": "CM"}
        self.finishing = {"L": 0, "R": 0}
        self.minutes = {"L": "10", "R": "20"}
        self.relief = {"L": "DS", "R": "EN"}
        self.check = {"L": "1405", "R": "0000"}
        self.today = {"L": "80,10,30,60", "R": "55,20,40,40"}
        self.alarms: dict[str, str] = {}
        self.resetting = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
        elif action == "before":
            # Whatever ran has settled by now, as the next status reads would show.
            if self.subscribed:
                for frame in self.settle():
                    notify(self.reply, frame)
        elif action == "subscribe" and uuid == self.reply:
            self.subscribed = True
        elif action == "write" and self.subscribed and len(data) <= 20:
            if uuid == SPARE_WRITER and not self.single:
                # The app copies each frame to every writable characteristic.
                if data != self.last:
                    raise ValueError("The writers must carry the same frame")
            elif uuid == self.receive:
                self.last = data
                frame = self.write(data.decode("ascii")).encode("ascii")
                notify(self.reply, frame[:3])
                notify(self.reply, frame[3:])
            else:
                raise ValueError("Unexpected iOBED writer")
        else:
            raise ValueError("Unexpected iOBED operation")
        return b""

    def settle(self) -> list[bytes]:
        frames = []
        for side in "LR":
            if self.working[side]:
                self.working[side] = 0
                frames.append(f"<CP{side}{self.level[side]}0>".encode())
            if self.relax[side] == "FN":
                self.relax[side] = "CM"
                frames.append(f"<RR{side}CM>".encode())
        if self.resetting:
            self.resetting = 0
            frames.append(b"<INCM>")
        return frames

    def write(self, frame: str) -> str:
        if frame == "<VG>":
            return "<FVVER123>"
        if re.fullmatch(r"<ST[0-9]{10}[1-7]>", frame):
            return "<AK>"
        if frame == "<INST>":
            self.resetting = 2
            return "<AK>"
        if frame == "<ING0>":
            self.resetting = max(0, self.resetting - 1)
            return "<INAC>" if self.resetting else "<INCM>"
        if frame == "<AG>":
            return "<ARS>" + "".join(self.alarms.values()) + "<ARE>"
        if re.fullmatch(r"<ASL(0[1-9]|1[0-9])0001010001000>", frame):
            del self.alarms[frame[4:6]]
            return "<AK>"
        side = frame[3]
        if side not in "LR" or self.single and side == "R" and frame != "<BRR>":
            raise ValueError("Invalid iOBED side")
        if re.fullmatch(r"<AS[LR](0[1-9]|1[0-9])1[01]([01][0-9]|2[0-3])[0-5][0-9][01]{7}>", frame):
            self.alarms[frame[4:6]] = "<AR" + frame[3:6] + frame[7:]
            return "<AK>"
        argument = frame[4:-1]
        if frame == f"<RX{side}G0>":
            if self.relax[side] == "FN":
                self.finishing[side] -= 1
                if not self.finishing[side]:
                    self.relax[side] = "CM"
            return f"<RR{side}{self.relax[side]}>"
        if frame == f"<RX{side}ST>":
            self.relax[side] = "AC"
            return f"<RR{side}AC>"
        if frame == f"<RX{side}ED>":
            self.relax[side], self.finishing[side] = "FN", 2
            return "<AK>"
        if re.fullmatch(r"<CT[LR][0-9]>", frame):
            if argument != "0":
                self.level[side], self.working[side] = argument, 2
            else:
                self.working[side] = max(0, self.working[side] - 1)
            return f"<CP{side}{self.level[side]}{int(self.working[side] > 0)}>"
        if frame == f"<RT{side}G0>":
            return f"<RS{side}{self.minutes[side]}>"
        if re.fullmatch(r"<RT[LR](05|10|20|30)>", frame):
            self.minutes[side] = argument
            return "<AK>"
        if frame == f"<BR{side}>":
            return f"<BS{side}{self.relief[side]}>"
        if re.fullmatch(r"<BP[LR](EN|DS)>", frame):
            self.relief[side] = argument
            return "<AK>"
        if frame == f"<LG{side}>":
            return f"<LT{side}{self.check[side]}>"
        if re.fullmatch(r"<LS[LR]EN([01][0-9]|2[0-3])[0-5][0-9]>", frame):
            self.check[side] = argument[2:]
            return "<AK>"
        if frame == f"<QG{side}>":
            return f"<QR{side}{self.today[side]}>"
        raise ValueError(f"The app never sends {frame}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "Air firmness only. No adjustable base."
        return None


def build(route: Route) -> Recipe | None:
    single = route.entry_data.get("product_type") == "iobed_single"
    if not single and route.entry_data.get("product_type") != "iobed_dual":
        return None
    service, (reply, receive) = SINGLE if single else DUAL
    chars = [reply] if single else [reply, receive, SPARE_WRITER]
    if (
        route.layout.get("services", {}).get(service) != chars
        or route.layout.get("descriptors", {}).get(reply) != [CCCD]
        or not {"notify", "indicate"}.intersection(gatt_properties(route.layout, reply))
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, receive)
        )
    ):
        return None
    poll = method("async_refresh_diagnostics")
    # The planned diagnostics refresh was the first poll: settings and the other sleeper.
    extra = {"poll": poll}
    for side in "L" if single else "LR":
        name = "left" if side == "L" else "right"
        extra["firmness:settles:" + side] = steps(
            set_value("number", f"smartlife_{name}_firmness", 6), poll, poll
        )
        extra["relax:settles:" + side] = steps(
            set_value("switch", f"smartlife_{name}_relaxation", True),
            poll,
            set_value("switch", f"smartlife_{name}_relaxation", False),
            poll,
        )
        extra["status:" + side] = method("status", side)
        extra["schedule:" + side] = method("self_check", side, {"local_time": [7, 5]})
        extra["alarm:add:" + side] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 7,
                    "minute": 5,
                    "mattress_side": name,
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
    extra["reset:settles"] = steps(press("smartlife_calibrate"), poll, poll)
    return Recipe(
        IobedMattress(single),
        connect=("async_discover_capabilities", "async_on_connect"),
        blocked_hold=True,
        extra=extra,
    )
