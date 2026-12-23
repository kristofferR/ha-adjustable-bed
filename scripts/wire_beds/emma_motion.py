"""Emma Remote Control 1.3.3, from its frozen report. Levels, names and versions are synthetic."""

from __future__ import annotations

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_beds.glamour import absent_controls
from scripts.wire_calls import press, set_value, steps


def _uuid(short: str) -> str:
    return f"0000{short}-5571-cc8e-f24f-eb3c1a014cfa"


_STATE, _ERROR, _SETUP, _LEVEL = map(_uuid, ("2001", "2100", "2010", "2006"))
_SMART_MODE, _RESET, _REMOVE = map(_uuid, ("2005", "2003", "2007"))


class Mattress:
    """A side sleeper on a bed that keeps its levels between connections."""

    def __init__(self, *, first: bool) -> None:
        self.first = first
        self.smart_mode = True
        self.levels = [2, 3]
        self.subscribed: set[str] = set()

    def _state(self, notify: Notify, *, moving: int | None = None, step: int = 0) -> None:
        current = [v - step if i == moving else v for i, v in enumerate(self.levels)]
        report = (self.smart_mode, 2, current[0], self.levels[0], current[1], self.levels[1], 0)
        notify(_STATE, bytes(report))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed.clear()
        elif action == "subscribe":
            expected = (_STATE, _ERROR, _SETUP)[len(self.subscribed)]
            if uuid != expected or (now_ms < 800 and not self.subscribed):
                raise ValueError("Unexpected Emma Motion subscription")
            self.subscribed.add(uuid)
            if uuid == _STATE:
                self._state(notify)
            elif uuid == _ERROR:
                notify(_ERROR, b"\x00")
        elif action == "write" and _ERROR in self.subscribed:
            self._write(uuid, data, notify)
        elif action != "before":
            raise ValueError("Unexpected Emma Motion operation")
        return b""

    def _write(self, uuid: str, data: bytes, notify: Notify) -> None:
        toggle = (_SMART_MODE, b"\x00") if self.first else (_SETUP, b"\x01")
        reset = (_RESET, b"\x00") if self.first else (_SETUP, b"\x55")
        remove = (_REMOVE, b"\x00") if self.first else (_SETUP, b"\xaa")
        if uuid == _LEVEL and len(data) == 2 and max(data) <= 1:
            step = 1 if data[1] else -1
            self.levels[data[0]] = min(5, max(0, self.levels[data[0]] + step))
            self._state(notify, moving=data[0], step=step)
            self._state(notify)
        elif (uuid, data) == toggle:
            self.smart_mode = not self.smart_mode
            self._state(notify)
        elif (uuid, data) == reset:
            self.levels = [0, 0]
        elif (uuid, data) == remove:
            if not self.first:
                notify(_SETUP, b"\x00\xaa")
        elif (uuid, data) == (_SETUP, b"\x08"):
            notify(_SETUP, b"\x25\x06MOTION\x051.2.3")
            notify(_SETUP, b"\x00\x08")
        else:
            raise ValueError("Unexpected Emma Motion command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe:
    first = any(_SMART_MODE in chars for chars in route.layout["services"].values())
    switch = "emma_motion_smart_mode"
    return Recipe(
        Mattress(first=first),
        # A press is one write, so both probes end while it is on its way.
        finite=FiniteProbe(
            steps(set_value("switch", switch, True), press("emma_motion_shoulder_firmer")),
            5,
            3,
            cancel_only=True,
        ),
        extra={
            "smart_mode:off": set_value("switch", switch, False),
            "smart_mode:on": set_value("switch", switch, True),
            "reset": press("emma_motion_reset"),
            "remove_devices": press("emma_motion_remove_devices"),
        },
    )
