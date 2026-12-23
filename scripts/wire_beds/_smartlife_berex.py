"""BEREX Smart Mattress 1.0.2 (4): the six Coway models from the accepted report.

The replies use the report's literal shapes and arrive in 20-byte notifications.
Travel and program times are synthetic. A command the app would hold back is an
error here, because the app never shows what the mattress does with it.
"""

from __future__ import annotations

import re

from scripts.wire_calls import cover, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

SERVICE = "4880c12c-fdcb-4077-8920-a450d7f9b907"
CHANNEL = "fec26ec4-6d71-4442-9f81-55bc21d658d6"
SIDES = "LRC"
PARTS = {"SH": "head", "SW": "back", "SL": "legs"}
CARE = ("WC", "WA", "WB")
STEP_MS = 1000
STOP_MS = 700
ADJUST_MS = 2000
RESET_MS = 5000
TURNS = (
    "S",
    "0{day}00010203",
    "104050607080910",
    "211121314151617",
    "318192021222399",
    "E",
)


class Part:
    """A cell that moves one level a second until its end or a stop."""

    def __init__(self, level: int = 0) -> None:
        self.level = level
        self.state = "E"
        self.since = 0

    def at(self, now_ms: int) -> tuple[str, int]:
        elapsed = now_ms - self.since
        if self.state in "UD":
            room = 9 - self.level if self.state == "U" else self.level
            moved = min(elapsed // STEP_MS, room)
            level = self.level + (moved if self.state == "U" else -moved)
            if moved == room:
                self.level, self.state = level, "E"
            return self.state, level
        if self.state == "P" and elapsed >= STOP_MS:
            self.state = "E"
        return self.state, self.level

    def command(self, state: str, now_ms: int) -> None:
        _state, self.level = self.at(now_ms)
        self.state, self.since = state, now_ms


class Program:
    """Relax or care: it runs until it is stopped, then takes a moment to end."""

    def __init__(self, running: str, stopping: str, done: str) -> None:
        self.names = running, stopping, done
        self.on = False
        self.stopped_at: int | None = None

    def at(self, now_ms: int) -> str:
        running, stopping, done = self.names
        if self.on:
            return running
        if self.stopped_at is not None and now_ms - self.stopped_at < STOP_MS:
            return stopping
        return done

    def stop(self, now_ms: int) -> None:
        if self.on:
            self.on, self.stopped_at = False, now_ms


class BerexMattress:
    def __init__(self, *, single: bool, comfort: bool, posture: bool, combined: bool) -> None:
        self.single, self.comfort, self.posture = single, comfort, posture
        self.combined = combined
        self.sleepers = "L" if single else "LR"
        self.subscribed = False
        self.now = 0
        self.level = list("555")
        self.zones = list("123456789123")
        self.saved = list("567123443219876")
        self.adjusted: dict[str, int] = {}
        self.relax = {side: Program("AC", "FN", "CM") for side in SIDES}
        self.fast = dict.fromkeys("LR", "0")
        self.minutes = dict.fromkeys(SIDES, "05")
        self.relief = {"L": "DS", "R": "OT", "C": "EN"}
        self.check = {"L": "E", "R": "D"}
        self.care = {(op, side): Program("I", "P", "E") for op in CARE for side in "LR"}
        self.parts = {(op, side): Part(3) for op in PARTS for side in "LR"}
        self.flat = {side: Program("I", "P", "E") for side in "LR"}
        self.flat_since = dict.fromkeys("LR", 0)
        self.alarms: dict[str, str] = {}
        self.reset_at: int | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != SERVICE:
            raise ValueError("BEREX service mismatch")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self.now = now_ms
        if action == "disconnect":
            self.subscribed = False
        elif action == "before":
            self.settle()
        elif action == "subscribe" and uuid == CHANNEL:
            self.subscribed = True
        elif action == "write" and self.subscribed and uuid == CHANNEL:
            for reply in self.write(data.decode("ascii")):
                raw = reply.encode("ascii")
                for i in range(0, len(raw), 20):
                    notify(CHANNEL, raw[i : i + 20])
        else:
            raise ValueError("Unexpected BEREX operation")
        return b""

    # --- State ------------------------------------------------------------

    def settle(self) -> None:
        """Whatever ran has ended, as the mattress would report when asked."""
        self.adjusted.clear()
        for side, program in self.flat.items():
            self.flattening(side)
            program.on = False
        for program in (*self.relax.values(), *self.care.values()):
            program.on = False
        for part in self.parts.values():
            part.command("E", self.now)

    def adjusting(self, side: str) -> bool:
        started = self.adjusted.get(side)
        return started is not None and self.now - started < ADJUST_MS

    def flattening(self, side: str) -> str:
        """Lower every part one level a second while the program runs."""
        program = self.flat[side]
        if program.on:
            moved = (self.now - self.flat_since[side]) // STEP_MS
            for op in PARTS:
                self.parts[op, side].level = max(0, self.parts[op, side].level - moved)
            self.flat_since[side] += moved * STEP_MS
            if not any(self.parts[op, side].level for op in PARTS):
                program.on = False
        return program.at(self.now)

    def busy(self, side: str, own: str = "") -> bool:
        """What keeps the app from starting something else on this side."""
        relax = self.relax[side].at(self.now) != "CM"
        both = "LR" if side != "C" and not self.single and not self.comfort else side
        firmness = any(self.adjusting(s) for s in both)
        if side == "C" or not self.posture:
            return (relax and own != "relax") or firmness
        return (
            (relax and own != "relax")
            or firmness
            or any(self.care[op, side].at(self.now) != "E" for op in CARE)
            or any(self.parts[op, side].at(self.now)[0] != "E" for op in PARTS)
            or self.flattening(side) != "E"
        )

    def require(self, allowed: bool, body: str) -> None:
        if not allowed:
            raise ValueError(f"The app holds {body} back")

    # --- Frames -----------------------------------------------------------

    def write(self, frame: str) -> list[str]:
        if not re.fullmatch(r"<[A-Z0-9]{2,18}>", frame):
            raise ValueError("Invalid text")
        body = frame[1:-1]
        if re.fullmatch(r"ST[0-9]{10}[1-7][0-5][0-9]", body):
            return []
        if body == "OM" and not self.single:
            return ["<OSEN>" if self.combined else "<OSDS>"]
        if body in ("OMEN", "OMDS") and self.comfort and not self.single:
            self.combined = body == "OMEN"
            return ["<OSEN>" if self.combined else "<OSDS>"]
        if body == "VG":
            return ["<FVxxx102>"]
        if body == "INST":
            self.reset_at = self.now
            return []
        if body == "ING0":
            resetting = self.reset_at is not None and self.now - self.reset_at < RESET_MS
            return ["<INAC>" if resetting else "<INCM>"]
        if self.comfort and (replies := self.shared(body)) is not None:
            return replies
        return self.sided(body)

    def shared(self, body: str) -> list[str] | None:
        """Deluxe and DeluxePlus frames for the whole mattress."""
        if body == "CZ":
            flags = "".join(str(int(self.adjusting(side))) for side in SIDES)
            return [f"<CZ{''.join(self.zones)}{flags}>"]
        if body == "UZ":
            return [f"<UZ{''.join(self.saved)}>"]
        if body == "RXLS0" and not self.single and not self.combined:
            return [f"<RX{self.fast['L']}{self.fast['R']}>"]
        if body == "AG":
            return ["<ARS>", *self.alarms.values(), "<ARE>"]
        if body == "DSL":
            return ["<DSL261201261222>"]
        if found := re.fullmatch(r"DG([LR])([0-9]{6})([0-9]{6})", body):
            if found[1] not in self.sleepers:
                raise ValueError("No second sleeper")
            return [f"<DG{found[1]}{part.format(day=found[2])}>" for part in TURNS]
        if found := re.fullmatch(r"AS([LRC])(0[1-5])([01])([01])([0-9]{4})([01]{7})", body):
            side, slot, keep, on, at, days = found.groups()
            row = f"<AR{side}{slot}{on}{at}{days}>"
            if keep == "1":
                self.alarms[slot] = row
            elif self.alarms.pop(slot) != row:
                raise ValueError("A removal echoes the stored alarm")
            return []
        return None

    def sided(self, body: str) -> list[str]:
        op, side, rest = body[:2], body[2:3], body[3:]
        active = "L" if self.single else "C" if self.combined else "LR"
        if op == "BP" and self.comfort and rest in ("DS", "OT", "EN"):
            self.require(side in ("C" if self.single else active), body)
            self.relief[side] = rest
            return [f"<BS{side}{rest}>"]
        if op == "BR" and self.comfort and not rest and side in ("LR" if self.single else active):
            return [f"<BS{side}{self.relief[side]}>"]
        if op == "LG" and side in self.sleepers and (side == "L" or self.comfort):
            if rest in ("E", "D"):
                self.check[side] = rest
            elif rest:
                raise ValueError("Unknown self-check")
            return [f"<LT{side}{self.check[side]}>"]
        if self.posture and side in self.sleepers and (replies := self.plus(op, side, rest, body)):
            return replies
        if op == "RX" and rest in ("ED", "G0") and side in self.sleepers + "C":
            # A side that is not in use has nothing to stop.
            if rest == "ED":
                self.relax[side].stop(self.now)
            return [f"<RR{side}{self.relax[side].at(self.now)}>"]
        if side not in tuple(active):
            raise ValueError(f"No such side now: {body}")
        i = SIDES.index(side)
        if op == "CT" and len(rest) == 1:
            if rest != "0":
                self.require(not self.busy(side), body)
                self.level[i], self.adjusted[side] = rest, self.now
                self.zones[i * 4 : i * 4 + 4] = rest * 4
            return [f"<CP{side}{self.level[i]}{int(self.adjusting(side))}>"]
        if op == "UM":
            if rest:
                self.saved[i] = rest
            return [f"<UM{side}{self.saved[i]}>"]
        if self.comfort and (replies := self.deluxe(op, side, rest, body)) is not None:
            return replies
        raise ValueError(f"Unknown BEREX request {body}")

    def deluxe(self, op: str, side: str, rest: str, body: str) -> list[str] | None:
        i = SIDES.index(side)
        if op in ("CS", "CW", "CH", "CC") and rest in tuple("123456789"):
            self.require(not self.busy(side), body)
            self.zones[i * 4 + "SWHC".index(op[1])] = rest
            self.adjusted[side] = self.now
            return [f"<{op}{side}{rest}1>"]
        if op in ("US", "UW", "UH", "UC") and rest in tuple("123456789"):
            self.saved[3 + i * 4 + "SWHC".index(op[1])] = rest
            return [f"<{op}{side}{rest}>"]
        if op == "RX":
            other = {"L": "R", "R": "L"}.get(side, "") if not self.single else ""
            beside = bool(other) and self.relax[other].at(self.now) != "CM"
            if rest == "ST":
                own_fast = bool(other) and self.fast[side] == "1"
                self.require(not self.busy(side), body)
                self.require(not beside or not own_fast and self.fast[other] == "0", body)
                self.relax[side].on = True
                return [f"<RR{side}AC>"]
            if rest in ("SP", "SC") and other:
                fast = rest == "SP"
                self.require(not self.busy(side, "relax"), body)
                self.require(not beside or not fast and self.fast[other] == "0", body)
                self.fast[side] = str(int(fast))
                return [f"<RX{self.fast['L']}{self.fast['R']}>"]
        if op == "RT":
            if rest in ("05", "10", "15"):
                self.minutes[side] = rest
                return []
            if rest == "G0":
                return [f"<RS{side}{self.minutes[side]}>"]
        if op == "PD" and not rest and side != "C":
            return [f"<PR{side}010,075,150,200>"]
        return None

    def plus(self, op: str, side: str, rest: str, body: str) -> list[str] | None:
        if op in CARE and re.fullmatch(r"S|P|C[345]", rest):
            program = self.care[op, side]
            if rest[0] == "C":
                self.require(not self.combined and not self.busy(side), body)
                program.on = True
            elif rest == "P":
                program.stop(self.now)
            return [f"<{op}{side}{program.at(self.now)}>"]
        if op in PARTS and rest in ("U", "D", "P", "S"):
            part = self.parts[op, side]
            if rest in "UD":
                self.require(not self.combined and not self.busy(side), body)
                part.command(rest, self.now)
            elif rest == "P" and part.at(self.now)[0] in "UD":
                self.require(self.flattening(side) == "E", body)
                part.command("P", self.now)
            state, level = part.at(self.now)
            return [f"<{op}{side}{state}{level}>"]
        if op == "SF" and rest in ("C", "P", "S"):
            if rest == "C":
                self.require(not self.combined and not self.busy(side), body)
                self.flat[side].on, self.flat_since[side] = True, self.now
            state = self.flattening(side)
            if rest == "P":
                self.flat[side].stop(self.now)
                state = self.flattening(side)
            levels = "".join(str(self.parts[p, side].at(self.now)[1]) for p in PARTS)
            return [f"<SF{side}{state}{levels}>", f"<SP{side}{levels}>"]
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and detail.startswith("This control is not available for that side now."):
            return "The selected side is inactive in the current mode."
        if declared and error == "ServiceValidationError" and detail.startswith(
            (
                "The mattress is still changing its firmness.",
                "The relax massage is still active on this side.",
                "A care program is still active on this side.",
                "The head, back or legs of this side are still moving.",
                "This side is still flattening.",
                "The fast relax massage works on one side at a time.",
                "The other side is using the fast relax massage.",
            )
        ):
            return "The app holds this back while another function works."
        if not declared and error == "ServiceValidationError" and detail.endswith(
            "does not support adjustable base motors or position presets."
        ):
            return "The mattress lifts air cells. It has no motor base or base presets."
        return None


def build(route: Route) -> Recipe | None:
    size, sleepers = str(route.entry_data["product_type"]).removeprefix("berex_").rsplit("_", 1)
    single = sleepers == "single"
    comfort, posture = size != "standard", size == "deluxe_plus"
    combined = bool(route.receiver_options.get("combined"))
    bed = BerexMattress(single=single, comfort=comfort, posture=posture, combined=combined)
    active = "C" if combined else bed.sleepers
    names = {"L": "left", "R": "right", "C": "combined"}
    poll = method("async_refresh_diagnostics")
    extra = {"poll": poll}
    if comfort and not single:
        extra = {"mode": set_value("switch", "king_care_combined", combined), **extra}
    for side in active:
        for zone in ("", "shoulder_", "waist_", "hip_", "leg_") if comfort else ("",):
            key = f"king_care_{names[side]}_{zone}firmness"
            extra[f"set:{key}"] = set_value("number", key, 7)
    settled = f"king_care_{names[active[0]]}_firmness"
    extra["settles"] = steps(set_value("number", settled, 4), poll, poll, poll)
    if comfort:
        slots = {
            side: {
                "enabled": True,
                "hour": 6,
                "minute": 35,
                "mattress_side": None if single else names[side].replace("combined", "both"),
                "slot_provided": False,
                "weekdays": [0, 1, 2, 3, 4],
                "reference_time": "local_start",
                "record_identity": None,
            }
            for side in active
        }
        for side in active:
            prefix = f"king_care_{names[side]}"
            for value in ("5", "10", "15"):
                extra[f"minutes:{side}:{value}"] = set_value("select", f"{prefix}_relax_time", value)
            for value in ("once", "automatic", "off"):
                extra[f"relief:{side}:{value}"] = set_value("select", f"{prefix}_relief", value)
            if side != "R":
                extra[f"relax:{side}"] = steps(
                    set_value("switch", f"{prefix}_relax", True),
                    poll,
                    set_value("switch", f"{prefix}_relax", False),
                    poll,
                )
            if not single and not combined:
                extra[f"fast:{side}"] = steps(
                    set_value("switch", f"{prefix}_relax_fast", True),
                    set_value("switch", f"{prefix}_relax_fast", False),
                    set_value("switch", f"{prefix}_relax", False),
                )
            extra[f"alarm:add:{side}"] = method("configure_alarm", {"alarm": slots[side]})
        extra["alarms"] = method("alarm_list")
        extra["alarm:off"] = method("change_alarm", "toggle", 1, enabled=False)
        extra["alarm:edit"] = method("change_alarm", "edit", 1, enabled=True, days=(5, 6))
        extra["alarm:delete"] = method("change_alarm", "delete", 1)
        extra["history"] = method("sleep_history")
    if posture and not combined:
        for side in bed.sleepers:
            prefix = f"king_care_{names[side]}"
            for part in PARTS.values():
                extra[f"raise:{side}:{part}"] = cover(f"{prefix}_{part}", "open")
                extra[f"lower:{side}:{part}"] = cover(f"{prefix}_{part}", "close")
                for rounds in ("3", "4", "5"):
                    extra[f"care:{side}:{part}:{rounds}"] = steps(
                        set_value("select", f"{prefix}_care_rounds", rounds),
                        set_value("switch", f"{prefix}_{part}_care", True),
                        set_value("switch", f"{prefix}_{part}_care", False),
                    )
            extra[f"raise_again:{side}"] = cover(f"{prefix}_legs", "open")
            extra[f"flat:{side}"] = steps(
                set_value("switch", f"{prefix}_flat", True),
                poll,
                set_value("switch", f"{prefix}_flat", False),
                poll,
            )
    extra["reset"] = steps(press("king_care_reset_cells"), poll)
    lifts = posture and not combined
    probe = FiniteProbe(cover("king_care_left_head", "open"), 3000, 2500)
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        blocked_hold=not lifts,
        finite=probe if lifts else None,
    )
