"""Independent text receiver for the Ativitá family apps.

Each app's movement, clock, alarm and settings tables use these same literals.
Initial settings, write latency, status echoes and link loss are synthetic.
The two M reports track direction only. None of the apps report travel or angles.
"""

from __future__ import annotations

import re
from datetime import time

from scripts.wire_calls import method

from . import Notify, Recipe, Route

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
)
SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
UART = "0000ffe1-0000-1000-8000-00805f9b34fb"
MOTORS = {b"CC1CB0PC0PB0", b"CC0CB1PC0PB0", b"CC0CB0PC1PB0", b"CC0CB0PC0PB1"}
CLEAR = b"CC0CB0PC0PB0"
CLOCK = re.compile(rb"WT([0-9]{2})([0-9]{2})([0-9]{2})[1-7]")
ALARM = re.compile(rb"G([0-9]{2})([0-9]{2})(WG1)?")
DAY = re.compile(rb"R(DO|SI|TE|QA|QI|SE|SB|RE)[01]")
MINUTES = range(5, 46, 5)
ROUTINE_LIGHT = {b"O2", b"O3", b"O5", b"P5", b"P15", b"P20"}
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

    def __init__(self, dual: bool, *, routine_light_only: bool = False) -> None:
        self.routine_light_only = routine_light_only
        self.dual = dual
        self.subscribed: int | None = None
        self.clock = self.ready = self.interrupted = False
        self.moving: set[bytes] = set()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.moving:
                raise ValueError("Motion was left latched")
        elif action == "disconnect":
            self.subscribed = None
            self.clock = self.ready = False
            self.interrupted = True
            self.moving.clear()
        elif action == "subscribe" and uuid == UART and self.subscribed is None:
            self.subscribed = now_ms
        elif action == "write" and uuid == UART and self.subscribed is not None:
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
    return Recipe(
        Receiver(
            route.receiver_options.get("dual", False),
            routine_light_only=route.bed_type == "kenko_patto_relax",
        ),
        lease_control="head_up",
        renew=(1200, 800),
        stop_ms=825,
        loss_after_ms=303,
        extra={
            "alarm:enable": alarm_call(True, hour=6, minute=5, weekdays=[0, 6]),
            "alarm:disable": alarm_call(False, time_provided=False),
            "alarm:edit": alarm_call(False, time_provided=True, hour=7, minute=10),
            "motion:short": method("hold_control", "head_down", 100),
            "fault:link_loss": method("hold_control", "head_up", 1000),
            "after_reconnect:hold": method("hold_control", "legs_down", 800),
        },
    )
