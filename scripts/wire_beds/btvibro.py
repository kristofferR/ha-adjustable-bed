"""The BTvibro massage apps, from their frozen reports.

The unit takes ASCII lines and never answers, so the model checks what it hears:
the grammar, which commands each app can send, the clock first on every link, and
that a move ends with the stop line. The GATT tables are synthetic, since no app
names more than FFE0 and FFE1.
"""

import re

from scripts.wire_calls import Description, method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route, gatt_properties

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_CLOCK = re.compile(rb"AT\+H([01]\d|2[0-3])[0-5]\d(0[1-9]|[12]\d|3[01])(0[1-9]|1[0-2])20\d\d\r\n")
_SHARED = (
    rb"A0[01]|B(0[1-9]|10)|C(00|11){2}|D0[01]|E0[01]|G0[01]([01]\d|2[0-3])[0-5]\d[01]{7}"
    rb"|J(0[1-9]|10)|K[01]{2}|N(0[1-9]|[1-9]\d|[1-9]\d\d|1\d{3}|2000)|P0[01]"
    rb"|Q([0-5][05]|60)"
)
_QUANTUM = rb"|I0[0-5]"
_LIGHT = rb"|F(0\d|1[0-6])"
_SOUND = rb"|O0[01]"
_HEAT = rb"|T([0-8][05]|90)|U0[0-2]"
_MOVE = {b"0001", b"0010", b"0101", b"1010", b"0100", b"1000"}
# What each app shows besides the shared controls.
_EXTRA = {
    None: _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "keiko": _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "vida_saude": _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "kenko": _QUANTUM + _LIGHT,
    "mills": _QUANTUM + _LIGHT,
    "photon": _QUANTUM,
    "perfect_spine": _QUANTUM,
    "sol": _QUANTUM,
    "olpe": _QUANTUM,
    "beaumont": b"",
    "eko7": _QUANTUM + _LIGHT,
    "relaxtek": _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "maca_desejo": _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "ciclo_do_sono": _QUANTUM + _LIGHT + _SOUND + _HEAT,
    "revigore": _QUANTUM,
}
_BASES = {None, "eko7", "relaxtek", "maca_desejo", "ciclo_do_sono"}
_FIXED = {"mills", "photon"}
_NEEDS_MASSAGE = (
    "massage_timer_",
    *(f"switch:btvibro_{key}=" for key in ("automatic", "turbo", "left_side", "right_side")),
)
_MOTION = {f"{axis}_{op}" for axis in ("head", "back", "legs", "feet") for op in ("up", "down")}


class Unit:
    def __init__(self, variant: str | None, writer: str) -> None:
        self.grammar = re.compile(rb"AT\+(" + _SHARED + _EXTRA[variant] + rb")\r\n")
        self.base = variant in _BASES
        self.writer = writer
        self.clock = False
        self.moving = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.clock = False
        elif action == "write" and uuid == self.writer:
            self.hear(data)
        elif action != "before":
            raise ValueError("The app only writes to its one characteristic")
        return b""

    def hear(self, data: bytes) -> None:
        if _CLOCK.fullmatch(data):
            self.clock = True
        elif not self.clock:
            raise ValueError("The clock comes first on every link")
        elif self.base and data == b"AT+U0000\r\n":
            self.moving = False
        elif self.moving:
            raise ValueError("A move ends with the stop line")
        elif self.base and data[:4] == b"AT+U" and data[4:-2] in _MOVE:
            self.moving = True
        elif not self.grammar.fullmatch(data):
            raise ValueError("Not a line this app sends")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if detail == "Turn on the massage first." and name.startswith(_NEEDS_MASSAGE):
            return "These need a running massage, which starts the app's own countdown."
        if name == "massage_all_0":
            return "The lowest intensity is 1."
        if declared:
            return None
        if name == "preset_flat" or name.startswith("memory_"):
            return "The app has no presets or memory."
        if name in _MOTION and not self.base:
            return "This app moves nothing."
        return None


def _alarm(enabled: bool, hour: int, minute: int, weekdays: list[int]) -> Description:
    fields: dict[str, object] = {"record_identity": None, "reference_time": "local_start"}
    fields.update(enabled=enabled, hour=hour, minute=minute, weekdays=weekdays)
    return method("configure_alarm", {"alarm": fields})


def _running(key: str, on: bool) -> Description:
    return steps(
        set_value("switch", "btvibro_massage", True), set_value("switch", f"btvibro_{key}", on)
    )


def _writer(route: Route) -> str | None:
    if route.variant in _FIXED:
        return _WRITE if _WRITE in route.layout["services"].get(_SERVICE, ()) else None
    for chars in route.layout["services"].values():
        for uuid in chars:
            if "write-without-response" in gatt_properties(route.layout, uuid):
                return uuid
    return None


def build(route: Route) -> Recipe | None:
    variant = None if route.variant == "auto" else route.variant
    if variant not in _EXTRA or (writer := _writer(route)) is None:
        return None
    return Recipe(
        Unit(variant, writer),
        renew=(1200, 800) if variant in _BASES else None,
        finite=None
        if variant in _BASES
        else FiniteProbe(method("sync_clock"), 5, 3, cancel_only=True),
        extra={
            "alarm:weekdays": _alarm(True, 7, 30, [0, 1, 2, 3, 4]),
            "alarm:sunday": _alarm(True, 22, 45, [6]),
            "alarm:off": _alarm(False, 8, 0, []),
            **{
                f"running:{key}={'on' if on else 'off'}": _running(key, on)
                for key in ("automatic", "turbo", "left_side", "right_side")
                for on in (False, True)
            },
            **{
                f"running:timer={minutes}": steps(
                    set_value("switch", "btvibro_massage", True),
                    method("set_massage_timer", minutes),
                )
                for minutes in range(5, 61, 5)
            },
        },
    )
