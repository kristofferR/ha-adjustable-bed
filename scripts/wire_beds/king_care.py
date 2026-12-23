"""KINGKOIL King Care 1.1.25 (1025): an S5 or S7 mattress from the accepted report.

The replies use the report's literal shapes. Travel and program times are
synthetic: the app does not establish how fast the mattress reacts.
"""

from __future__ import annotations

import re

from scripts.wire_calls import cover, method, press, set_value

from . import FiniteProbe, Notify, Recipe, Route

PLAIN = "fec26ec4-6d71-4442-9f81-55bc21d658d6"
WRAPPED = ("00000002-0000-1000-8000-00805f9b34fb", "00000001-0000-1000-8000-00805f9b34fb")
SIDES = "LRC"
PARTS = {"SH": "head", "SW": "back", "SL": "legs"}
STEP_MS = 1000
TURNS = (
    "S",
    "0{day}00010203",
    "104050607080910",
    "211121314151617",
    "318192021222399",
    "E",
)


class Lift:
    """One posture part. It moves a level per second until its end or a pause."""

    def __init__(self, level: int) -> None:
        self.level = level
        self.state = "K"
        self.since = 0

    def at(self, now_ms: int) -> tuple[str, int]:
        if self.state in "UD":
            steps = (now_ms - self.since) // STEP_MS
            room = 9 - self.level if self.state == "U" else self.level
            moved = min(steps, room)
            level = self.level + (moved if self.state == "U" else -moved)
            if moved == room:
                self.level, self.state = level, "K"
            return self.state, level
        return self.state, self.level

    def command(self, action: str, now_ms: int) -> None:
        _state, self.level = self.at(now_ms)
        self.state, self.since = action, now_ms


class Mattress:
    def __init__(
        self, *, single: bool, posture: bool, wrapped: bool, combined: bool = False
    ) -> None:
        self.single, self.posture, self.wrapped = single, posture, wrapped
        self.combined = combined
        self.sleepers = "L" if single else "LR"
        self.subscribed = False
        self.now = 0
        self.level = list("555")
        self.zones = list("555555555555")
        self.saved = list("234123496789123")
        self.relax = dict.fromkeys(SIDES, "CM")
        self.minutes = dict.fromkeys(SIDES, "05")
        self.fast = {"L": "0", "R": "1"}
        self.relief = dict.fromkeys(SIDES, "DS")
        self.check = dict.fromkeys("LR", "D")
        self.care = {(p, s): "K" for p in ("WC", "WA", "WB") for s in "LR"}
        self.lifts = {(p, s): Lift(3) for p in PARTS for s in "LR"}
        self.flat: dict[str, int] = {}
        self.reset_at: int | None = None
        self.waking = ""
        self.rang = False
        self.alarms: dict[str, str] = {}
        self.erased_at: int | None = None

    def stored(self) -> bool:
        """An erased store fills again, here within seconds instead of a night."""
        return self.erased_at is None or self.now - self.erased_at > 5_000

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self.now = now_ms
        write, listen = WRAPPED if self.wrapped else (PLAIN, PLAIN)
        if action == "disconnect":
            self.subscribed = False
        elif action == "subscribe" and uuid == listen:
            self.subscribed = True
        elif action == "write" and uuid == write and self.subscribed:
            for reply in self.write(self.unwrap(data)):
                notify(listen, self.wrap(reply))
        elif action != "before":
            raise ValueError("Unexpected King Care operation")
        return b""

    def unwrap(self, data: bytes) -> str:
        if self.wrapped:
            if data[:2] != b"\xfe\x32" or data[-1:] != b"\xfd" or int(data[2:5]) != len(data) - 5:
                raise ValueError("Invalid wrapping")
            data = data[5:-1]
        return data.decode("ascii")

    def wrap(self, text: str) -> bytes:
        data = text.encode("ascii")
        if self.wrapped:
            return b"\xfe\x32%03d" % (len(data) + 1) + data + b"\xfd"
        return data

    def write(self, frame: str) -> list[str]:
        if not re.fullmatch(r"<[A-Z0-9]{2,18}>", frame):
            raise ValueError("Invalid text")
        body = frame[1:-1]
        if re.fullmatch(r"ST[0-9]{10}[1-7][0-5][0-9]", body):
            return []
        fixed = {
            "SG": "<SRNP>",
            "OM": "<OSEN>" if self.combined else "<OSDS>",
            "CZ": f"<CZ{''.join(self.zones)}000>",
            "RXLS0": f"<RX{self.fast['L']}{self.fast['R']}>",
            "RXRS0": f"<RX{self.fast['L']}{self.fast['R']}>",
            "DSL": "<DSL261201261215>" if self.stored() else "<DSL000000000000>",
        }
        if body in fixed:
            return [fixed[body]]
        if body in ("OMEN", "OMDS") and not self.single:
            self.combined = body == "OMEN"
            return []
        if body == "AG":
            return ["<ARS>", *self.alarms.values(), "<ARE>"]
        if body == "AE":
            self.waking = ""
            return []
        if body == "TTA":
            self.erased_at = self.now
            return []
        if body == "INST":
            self.reset_at = self.now
            return []
        if body == "ING0":
            step = 5 if self.reset_at is None else (self.now - self.reset_at) // STEP_MS
            if step >= 5:
                self.reset_at = None
            ringing = next((row[3] for row in self.alarms.values() if row[6] == "1"), "")
            if ringing and not self.waking and not self.rang:
                # The mattress announces its alarm without being asked.
                self.waking, self.rang = ringing.replace("C", "LR"), True
            return [
                f"<INAC{step}>" if self.reset_at is not None else "<INCM>",
                *(f"<AM{side}I3>" for side in self.waking),
            ]
        if found := re.fullmatch(r"DG([LR])([0-9]{6})([0-9]{6})", body):
            if found[1] not in self.sleepers:
                raise ValueError("No second sleeper")
            return [f"<DG{found[1]}{part.format(day=found[2])}>" for part in TURNS]
        if found := re.fullmatch(r"AS([LRC])(0[1-5])([01])([01])([0-9]{4})([01]{7})", body):
            side, slot, keep, on, at, days = found.groups()
            if keep == "1":
                self.alarms[slot] = f"<AR{side}{slot}{on}{at}{days}>"
            else:
                stored = self.alarms.pop(slot)
                if stored[:6] + stored[7:] != f"<AR{side}{slot}{at}{days}>":
                    raise ValueError("A delete echoes the stored alarm")
            return []
        return self.sided(body)

    def sided(self, body: str) -> list[str]:
        op, side, rest = body[:2], body[2:3], body[3:]
        if op == "PT" and re.fullmatch(r"PTR[LR]", body):
            return [f"<PTR{body[3]}0000>"]
        if side not in (self.sleepers if self.single else SIDES):
            raise ValueError("No such side")
        i = SIDES.index(side)
        if op == "CT":
            if rest == "0":
                return [f"<CP{side}{self.level[i]}05>"]
            self.level[i] = rest
            self.zones[i * 4 : i * 4 + 4] = rest * 4
            return []
        if op in ("CS", "CW", "CH", "CC"):
            j = i * 4 + "SWHC".index(op[1])
            if rest != "0":
                self.zones[j] = rest
                return []
            return [f"<{op}{side}{self.zones[j]}0>"]
        if op in ("UM", "US", "UW", "UH", "UC"):
            j = i if op == "UM" else 3 + i * 4 + "SWHC".index(op[1])
            if not rest:
                return [f"<{op}{side}{self.saved[j]}>"]
            self.saved[j] = rest
            return []
        if op == "RX":
            if rest == "G0":
                return [f"<RR{side}{self.relax[side]}{'00500' if self.relax[side] == 'AC' else ''}>"]
            if rest in ("ST", "ED"):
                self.relax[side] = "AC" if rest == "ST" else "CM"
                return []
            if rest in ("SP", "SC") and side in "LR" and not self.single:
                self.fast[side] = str(int(rest == "SP"))
                return []
        if op == "RT":
            if rest == "G0":
                return [f"<RS{side}{self.minutes[side]}>"]
            if rest in ("05", "10", "15"):
                self.minutes[side] = rest
                return []
        if op == "BR" and not rest:
            return [f"<BS{side}{self.relief[side]}>"]
        if op == "BP" and rest in ("EN", "DS", "OT"):
            self.relief[side] = rest
            return []
        if side in self.sleepers:
            if op == "LG":
                if not rest:
                    return [f"<LT{side}{self.check[side]}>"]
                if rest in "ED":
                    self.check[side] = rest
                    return []
            if op == "PD" and not rest:
                return [f"<PR{side}045,150,200,000>"]
            if op == "AM" and rest == "S":
                return [f"<AM{side}{'I3' if side in self.waking else 'K'}>"]
            if self.posture:
                return self.s7(op, side, rest)
        raise ValueError(f"Unknown King Care request {body}")

    def s7(self, op: str, side: str, rest: str) -> list[str]:
        if (op, side) in self.care and re.fullmatch(r"S|[CP][345]", rest):
            if rest == "S":
                state = self.care[op, side]
                return [f"<{op}{side}{state}>"]
            self.care[op, side] = f"I0{rest[1]}" if rest[0] == "C" else "K"
            return []
        if (op, side) in self.lifts and rest in ("U", "D", "P", "S"):
            lift = self.lifts[op, side]
            if rest != "S":
                if rest != "P" and len(set(self.zones[SIDES.index(side) * 4 :][:4])) != 1:
                    raise ValueError("Posture needs equal zones")
                lift.command(rest, self.now)
                return []
            state, level = lift.at(self.now)
            return [f"<{op}{side}{state}{level}>"]
        if op == "SF" and rest in ("C", "P", "S"):
            if rest == "C":
                self.flat[side] = self.now
            elif rest == "P":
                self.flat.pop(side, None)
            else:
                done = (self.now - self.flat.get(side, self.now - 10 * STEP_MS)) // STEP_MS * 10
                if side in self.flat and done < 100:
                    return [f"<SF{side}I{done:03}>"]
                if self.flat.pop(side, None) is not None:
                    for part in PARTS:
                        self.lifts[part, side] = Lift(0)
                levels = "".join(str(self.lifts[p, side].at(self.now)[1]) for p in PARTS)
                return [f"<SF{side}K{levels}>"]
            return []
        raise ValueError(f"Unknown S7 request {op}{side}{rest}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and detail.startswith("This control is not available for that side now."):
            return "The selected side is inactive in the current mode."
        if declared and detail == "The head, back and legs of this side are already flat.":
            return "The lowered covers left every part at level 0. The app disables the button too."
        if not declared and error == "ServiceValidationError" and detail.endswith(
            "does not support adjustable base motors or position presets."
        ):
            return "The mattress lifts air cells. It has no motor base or base presets."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "king_care":
        return None
    size, sleepers = str(route.entry_data["product_type"]).split("_")
    single, posture = sleepers == "single", size == "s7"
    combined = bool(route.receiver_options.get("combined"))
    bed = Mattress(
        single=single,
        posture=posture,
        wrapped=bool(route.receiver_options.get("wrapped")),
        combined=combined,
    )
    active = "C" if combined else bed.sleepers
    names = {"L": "left", "R": "right", "C": "combined"}
    extra = {
        "mode": set_value("switch", "king_care_combined", combined),
        "poll": method("async_refresh_diagnostics"),
        "set_alarm": method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 7,
                    "minute": 10,
                    "mattress_side": None if single else names[active[0]].replace("combined", "both"),
                    "slot_provided": False,
                    "weekdays": [0, 1, 2, 3, 4],
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        ),
        "alarms": method("alarm_list"),
        "ring": method("async_refresh_diagnostics"),
        "quiet": press("king_care_dismiss_alarm"),
        "quiet:poll": method("async_refresh_diagnostics"),
        "alarm:off": method("change_alarm", "toggle", 1, enabled=False),
        "alarm:edit": method("change_alarm", "edit", 1, enabled=True, days=(5, 6)),
        "alarm:delete": method("change_alarm", "delete", 1),
        "reset": press("king_care_reset_cells"),
    }
    if single:
        del extra["mode"]
    for side in active:
        for zone in ("", "shoulder_", "waist_", "hip_", "leg_"):
            key = f"king_care_{names[side]}_{zone}firmness"
            extra[f"set:{key}"] = set_value("number", key, 7)
            extra[f"level:{key}"] = set_value("number", key, 5)
        for value in ("5", "10", "15"):
            extra[f"minutes:{side}:{value}"] = set_value(
                "select", f"king_care_{names[side]}_relax_time", value
            )
        for value in ("once", "automatic", "off"):
            extra[f"relief:{side}:{value}"] = set_value(
                "select", f"king_care_{names[side]}_relief", value
            )
    if posture and not combined:
        for side in bed.sleepers:
            extra[f"raise:{side}"] = cover(f"king_care_{names[side]}_back", "open")
            extra[f"flat:{side}"] = set_value("switch", f"king_care_{names[side]}_flat", True)
            extra[f"flat:{side}:poll"] = method("async_refresh_diagnostics")
            extra[f"flat_end:{side}"] = set_value("switch", f"king_care_{names[side]}_flat", False)
            for rounds in ("4", "5"):
                extra[f"rounds:{side}:{rounds}"] = set_value(
                    "select", f"king_care_{names[side]}_care_rounds", rounds
                )
                extra[f"care:{side}:{rounds}"] = set_value(
                    "switch", f"king_care_{names[side]}_head_care", True
                )
                extra[f"care_end:{side}:{rounds}"] = set_value(
                    "switch", f"king_care_{names[side]}_head_care", False
                )
    extra["history"] = method("sleep_history")
    extra["erase"] = press("king_care_delete_sleep_data")
    extra["erase:poll"] = method("async_refresh_diagnostics")
    # A lift is one tap that runs on. The capture interrupts it once it has started.
    probe = FiniteProbe(cover("king_care_left_head", "open"), 3000, 2500)
    lifts = posture and not combined
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        blocked_hold=not lifts,
        finite=probe if lifts else None,
    )
