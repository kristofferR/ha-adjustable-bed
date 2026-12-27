"""Independent text receiver for the Ativitá family apps.

Each app's movement, clock, alarm and settings tables use these same literals.
Initial settings, write latency, status echoes and link loss are synthetic.
The two M reports track direction only. None of the apps report travel or angles.
"""

from __future__ import annotations

import re
from datetime import time

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = (
    "ativita",
    "sono_quality",
    "kenko_light",
    "nippon_brasil",
    "probel_controle",
    "kenko_patto_relax",
    "fisiosonno",
    "bell_arte",
    "takeda_colchoes",
    "relaxmag_infinity",
    "vida_mais",
    "haiflex",
    "sleep_az",
    "damie",
    "trinomio",
    "plenosono",
    "seven_connect",
    "baroni",
    "ativita_lite",
)
# Builds whose reports count a motor as running until its stop, link or no link.
LATCHED = BED_TYPES[10:]
SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
UART = "0000ffe1-0000-1000-8000-00805f9b34fb"
MOTORS = {b"CC1CB0PC0PB0", b"CC0CB1PC0PB0", b"CC0CB0PC1PB0", b"CC0CB0PC0PB1"}
CLEAR = b"CC0CB0PC0PB0"
CLOCK = re.compile(rb"WT([0-9]{2})([0-9]{2})([0-9]{2})[1-7]")
ALARM = re.compile(rb"G([0-9]{2})([0-9]{2})(WG1)?")
DAY = re.compile(rb"R(DO|SI|TE|QA|QI|SE|SB|RE)[01]")
# Sleep AZ sends English day codes and reads the Portuguese ones.
ENGLISH_DAYS = dict(
    zip(b"SU MO TU WE TH FR SA RE".split(), b"DO SI TE QA QI SE SB RE".split(), strict=True)
)
MINUTES = range(5, 46, 5)
ROUTINE_LIGHT = {b"O2", b"O3", b"O5", b"P5", b"P15", b"P20"}
ROUTINE_QUANTUM = {b"L1", b"L8"}
OPTIONS = {
    b"N": range(2),
    b"D": range(1, 11),
    b"C": MINUTES,
    b"F": range(1, 4),
    b"I": range(1, 5),
    b"H": range(1, 11),
    b"T": range(1, 11),
    b"J": (*range(5, 96, 5), 99),
    b"O": range(1, 14),
    b"P": MINUTES,
    b"@U": range(1, 4),
    b"U": range(5, 91, 5),
}


class Receiver:
    loss_deadline_ms = 607

    def __init__(
        self,
        dual: bool,
        *,
        routine_light_only: bool = False,
        routine_quantum_only: bool = False,
        massage_only: bool = False,
        latched: bool = False,
    ) -> None:
        self.routine_light_only = routine_light_only or massage_only
        self.routine_quantum_only = routine_quantum_only or massage_only
        self.massage_only = massage_only
        self.latched = latched
        self.dual = dual
        self.subscribed: int | None = None
        self.clock = self.ready = self.interrupted = self.owed = False
        self.moving: set[bytes] = set()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.moving:
                raise ValueError("Motion was left latched")
        elif action == "disconnect":
            self.subscribed = None
            self.clock = self.ready = False
            self.interrupted = self.owed = True
            if not self.latched:
                self.moving.clear()
        elif action == "subscribe" and uuid == UART and self.subscribed is None:
            self.subscribed = now_ms
        elif action == "write" and uuid == UART and self.subscribed is not None:
            if self.latched and self.owed:
                # A motor may still run after the lost link. Its stop comes before anything else.
                if data != b"M" + CLEAR or now_ms - self.subscribed != 307:
                    raise ValueError("Expected the owed stop first")
                self.moving.clear()
                self.owed = False
                self.subscribed = now_ms
                return b""
            self.write(data, now_ms - self.subscribed, notify)
        else:
            raise ValueError("Expected a subscription and no-response writes on FFE1")
        return b""

    def write(self, data: bytes, elapsed: int, notify: Notify) -> None:
        if clock := CLOCK.fullmatch(data):
            time(int(clock[1]), int(clock[2]), int(clock[3]))
            if not self.clock and elapsed != 307:
                raise ValueError("Expected local clock after the initial queue delay")
            self.clock = True
            return
        if data == b"Z1" and self.clock and elapsed == 807:
            self.ready = True
            for frame in (
                b"M" + CLEAR,
                b"WB0",
                b"WV0",
                b"WO0",
                b"WU0",
                b"WL0",
                b"WG0",
                b"I1",
                b"H8",
                b"C15",
                b"F1",
                b"N0",
                b"O1",
                b"P15",
                b"U15",
                b"@U1",
                b"J15",
                b"G1500",
                b"RDO1",
                b"#P1",
                b"&RN",
            ):
                notify(UART, frame)
            for frame in (
                (b"ME" + CLEAR, b"V2", b"T8", b"B23X", b"L15M", b"E$1L0C1P1")
                if self.dual
                else (b"V1", b"B1", b"L2H", b"ES1L1C1P1")
            ):
                notify(UART, frame)
            return
        if not self.ready:
            raise ValueError("Missing startup clock or configuration request")
        if self.routine_light_only and data.startswith((b"O", b"P")) and data not in ROUTINE_LIGHT:
            raise ValueError("Light setting outside the bundled routines")
        if self.routine_quantum_only and data.startswith(b"L") and data not in ROUTINE_QUANTUM:
            raise ValueError("Quântica setting outside the bundled routines")
        if self.massage_only:
            if data.startswith((b"M", b"WV", b"I", b"H", b"T", b"J", b"@", b"U")) or data == b"WU1":
                raise ValueError("Section this app switches off")
            if data.startswith(b"R"):
                data = b"R" + ENGLISH_DAYS[data[1:3]] + data[3:]
        if data.startswith(b"M"):
            bank = b"ME" if data.startswith(b"ME") else b"M"
            payload = data[len(bank) :]
            if bank == b"ME" and not self.dual:
                raise ValueError("No left bank")
            if payload == CLEAR:
                self.moving.discard(bank)
            elif payload in MOTORS:
                self.moving.add(bank)
            else:
                raise ValueError("Invalid motor vector")
        elif alarm := ALARM.fullmatch(data):
            time(int(alarm[1]), int(alarm[2]))
            if alarm[3]:
                data = b"WG1"
        elif DAY.fullmatch(data) or re.fullmatch(rb"W[BVLOU][01]|WG0", data):
            pass
        elif data.startswith(b"&RN") and data.endswith(b"\r") and 5 <= len(data) <= 17:
            data = b"&RN"
        elif (
            re.fullmatch(rb"E(S[01]L[01]|\$[01]L0|s[01]L0(?=C0))C[01]P[01]", data) and b"1" in data
        ):
            pass
        elif setting := re.fullmatch(rb"(@U|[A-Z])(0|[1-9][0-9]*)", data):
            tag, n = setting[1], int(setting[2])
            if tag == b"B" and 1 <= n <= (50 if self.dual else 20):
                if self.dual:
                    data += b"X"
            elif tag == b"L" and 1 <= n <= 45:
                # Presets use raw hours even on a minute layout.
                data += b"M" if self.dual else b"H"
            elif n not in OPTIONS.get(tag, ()) or (tag == b"T" and not self.dual):
                raise ValueError("Setting outside Ativitá range")
        else:
            raise ValueError("Unrecognized Ativitá record")
        notify(UART, data)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The simulated link dropped before delivery. Cleanup cannot cross sessions."
        if self.massage_only and not declared and error == "ServiceValidationError":
            return "The app has no motors, light, heating or Quântica controls."
        return None


class LiteReceiver:
    """A board for Ativitá Lite 1.5.03, which reports its layout and ends with Z.

    Head and legs latch separately. ``partial`` is a head-only board with two
    zones that leaves out what it lacks.
    """

    loss_deadline_ms = 7

    def __init__(self, partial: bool) -> None:
        self.partial = partial
        self.subscribed = self.ready = self.clock = self.interrupted = False
        self.moving = self.owed = False
        absent = b"PCNPBN" if partial else b"PC0PB0"
        self.clear = b"MCC0CB0" + absent

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.moving:
                raise ValueError("Motion was left latched")
        elif action == "disconnect":
            self.subscribed = self.ready = self.clock = False
            self.interrupted = self.owed = True
        elif action == "subscribe" and uuid == UART and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == UART and self.subscribed:
            if self.owed:
                if data != self.clear:
                    raise ValueError("Expected the owed stop first")
                self.moving = self.owed = False
            else:
                self.write(data, notify)
        else:
            raise ValueError("Expected a subscription and no-response writes on FFE1")
        return b""

    def write(self, data: bytes, notify: Notify) -> None:
        if not self.ready:
            if data != b"Z1":
                raise ValueError("Expected the status request first")
            self.ready = True
            rows = b"B1 WB0 C15 D1 F1 N0 G1500 WG0 RDO1 RRE1 L2 Y1 WL0 V1 WV0 I1 H8 J15"
            if self.partial:
                rows = b"B0 WB0 CN DN FN NN GN LN VN ON UN Es1L0C0P1"
            else:
                rows += b" O1 P15 WO0 U15 WU0 ES1L1C1P1"
            for frame in (self.clear, *rows.split(), b"ZM"):
                notify(UART, frame)
            return
        if clock := CLOCK.fullmatch(data):
            time(int(clock[1]), int(clock[2]), int(clock[3]))
            self.clock = True
            return
        if not self.clock:
            raise ValueError("Expected the clock after the status")
        if data.startswith(b"M"):
            motion = re.fullmatch(rb"MCC([01])CB([01])PC([01N])PB([01N])", data)
            if (
                motion is None
                or motion[1] == motion[2] == b"1"
                or motion[3] == motion[4] == b"1"
                or self.partial != (motion[3] == motion[4] == b"N")
            ):
                raise ValueError("Invalid motor vector")
            self.moving = data != self.clear
        elif self.partial:
            layout = re.fullmatch(rb"Es[01]L0C0P[01]", data)
            if not re.fullmatch(rb"WB[01]|B([1-9]|1[0-9]|20)", data) and not (
                layout and b"1" in data
            ):
                raise ValueError("Control this board does not have")
        elif alarm := re.fullmatch(rb"G([0-9]{2})([0-9]{2})", data):
            time(int(alarm[1]), int(alarm[2]))
        elif DAY.fullmatch(data) or re.fullmatch(rb"W[BGVLOU][01]", data):
            pass
        elif re.fullmatch(rb"ES[01]L[01]C[01]P[01]", data) and b"1" in data:
            pass
        elif setting := re.fullmatch(rb"([A-Z])(0|[1-9][0-9]*)", data):
            ranges = {
                **{key: OPTIONS[key] for key in (b"N", b"D", b"C", b"F", b"I", b"H", b"O", b"P")},
                b"B": range(1, 21),
                b"J": range(5, 96, 5),
                b"L": range(1, 13),
                b"U": MINUTES,
            }
            if int(setting[2]) not in ranges.get(setting[1], ()):
                raise ValueError("Setting outside Ativitá Lite range")
        else:
            raise ValueError("Unrecognized Ativitá Lite record")
        notify(UART, data)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The simulated link dropped before delivery. The next link sends the stop."
        if not declared and error == "ServiceValidationError":
            return "The app cannot rename a bed, or this board left the control out of its status."
        return None


def alarm_call(enabled: bool, **fields: object):
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "record_identity": None,
                "reference_time": "local_start",
                **fields,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type not in BED_TYPES
        or route.variant is not None
        or UART not in route.layout["services"].get(SERVICE, ())
    ):
        return None
    lite = route.bed_type == "ativita_lite"
    if lite:
        bed: Receiver | LiteReceiver = LiteReceiver(route.receiver_options.get("partial", False))
    else:
        bed = Receiver(
            route.receiver_options.get("dual", False),
            routine_light_only=route.bed_type == "kenko_patto_relax",
            routine_quantum_only=route.bed_type == "trinomio",
            massage_only=route.bed_type == "sleep_az",
            latched=route.bed_type in LATCHED,
        )
    alarms = {
        "alarm:enable": alarm_call(True, hour=6, minute=5, weekdays=[0, 6]),
        "alarm:disable": alarm_call(False, time_provided=False),
        "alarm:edit": alarm_call(False, time_provided=True, hour=7, minute=10),
    }
    if route.bed_type == "sleep_az":
        # Without a motor to lease, interrupt a write that waits its 300 ms.
        return Recipe(
            bed, extra=alarms, finite=FiniteProbe(method("sync_clock"), 305, 303, cancel_only=True)
        )
    if route.receiver_options.get("partial"):
        alarms = {}
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        stop_ms=825,
        loss_after_ms=303 if not lite else 3,
        extra={
            **alarms,
            "motion:short": method("hold_control", "head_down", 100),
            "fault:link_loss": method("hold_control", "head_up", 1000),
            "after_reconnect:hold": method(
                "hold_control", "legs_down" if not lite else "head_down", 800
            ),
        },
    )
