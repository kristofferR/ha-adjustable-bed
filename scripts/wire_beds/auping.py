"""Auping Connect 2.4.4 (216), nl.auping.connect, Smart Base bed control from its frozen report.

The bed never notifies, so the model checks what the app's order implies: every held
movement ends in STOP on the same side, a choice of both sides writes left then right,
and a preset saved for both sides is recalled with the frame for both sides. Serial,
versions and saved positions are synthetic.
"""

from scripts.wire_calls import Description, method, set_value

from . import Notify, Recipe, Route

_TAIL = "-7570-696e-6743-6f6e6e656374"
_INFO = f"43303041{_TAIL}"
_MOVE = (f"43323141{_TAIL}", f"43323241{_TAIL}")
_STORE = (f"43323341{_TAIL}", f"43323441{_TAIL}")
_ALARM = (f"43343141{_TAIL}", f"43343241{_TAIL}")


def record(bed_type: int, left: int, right: int) -> bytes:
    """All 256 bytes of one bed information read."""
    data = bytearray(256)
    data[0:7], data[10:15] = b"SN12345", b"1.2.3"
    data[90:95] = bytes((bed_type, left, right, 7, 8))
    data[95:98], data[176:179] = b"4.5", b"6.7"
    return bytes(data)


class _Bed:
    loss_deadline_ms = 450

    def __init__(self, bed_type: int, left: int, right: int) -> None:
        self.info = record(bed_type, left, right)
        self.double = (bed_type, left, right) == (0, 0, 0) or bed_type == 1
        self.loss_write_count = 2 if self.double else 1
        # Sections past the motors of the larger side have no button in the app.
        count = 3 if not (bed_type or left or right) else max(n if n in (2, 3) else 1 for n in (left, right))
        self.sections = {1: (1,), 2: (1, 2), 3: (0, 1, 2)}[count]
        self.ready = False
        self.held: list[bytes | None] = [None, None]
        self.lost_hold = False
        self.position = [[0, 0, 0], [0, 0, 0]]
        self.saved: list[dict[int, list[int]]] = [{}, {}]
        self.alarm = [bytes(5), bytes(5)]
        self.pending: bytes | None = None  # The right side's half of an alarm.

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if any(self.held) or self.pending is not None:
                raise ValueError("an Auping movement or alarm was left unfinished")
            return b""
        if action == "disconnect":
            self.lost_hold = any(self.held)
            self.held, self.ready = [None, None], False
            return b""
        if action == "read" and uuid == _INFO:
            self.ready = True
            return self.info
        if action != "write" or not self.ready:
            raise ValueError(f"unexpected Auping {action} on {uuid}")
        if uuid in _MOVE:
            self._move(_MOVE.index(uuid), data)
        elif uuid in _STORE:
            self._store(_STORE.index(uuid), data)
        elif uuid in _ALARM:
            self._alarm(_ALARM.index(uuid), data)
        else:
            raise ValueError(f"unexpected Auping characteristic {uuid}")
        return b""

    def _side(self, side: int) -> None:
        if side and not self.double:
            raise ValueError("only a double bed has a right side")

    def _move(self, side: int, data: bytes) -> None:
        self._side(side)
        if len(data) != 8:
            raise ValueError("invalid Auping movement")
        if data == bytes(8):
            self.held[side] = None
            return
        if self.held[side]:
            raise ValueError("an Auping movement replaced a held one without STOP")
        goal, speed = data[:4], data[4:]
        if goal[0] >= 0x80:
            slot = goal[0] - 0x80
            if len(set(goal)) != 1 or speed != b"\x64" * 4 or slot not in (0, 1, 2, 4, 5, 6):
                raise ValueError("invalid Auping preset")
            self.position[side] = list(self.saved[side].get(slot, self.position[side]))
        elif goal[1] >= 0xF0:
            if (goal[1], speed[1]) not in ((0xF0, 100), (0xF1, 30), (0xF2, 30), (0xF3, 30)):
                raise ValueError("invalid Auping anti-snore frame")
            if data != bytes((0, goal[1], 0, 0, 0, speed[1], 0, 0)):
                raise ValueError("Auping anti-snore moves only the back")
            self.position[side][1] = {0xF0: 10, 0xF2: 20, 0xF3: 0}.get(goal[1], self.position[side][1])
        else:
            moving = tuple(i for i in range(4) if speed[i])
            if (
                any(value not in (0, 100) for value in data)
                or len({goal[i] for i in moving}) != 1
                or any(goal[i] for i in range(4) if i not in moving)
                or (len(moving) != 4 and (len(moving) != 1 or moving[0] not in self.sections))
            ):
                raise ValueError("invalid Auping movement")
            self.held[side] = data
            for section in self.sections:
                if section in moving:
                    self.position[side][section] = goal[section]

    def _store(self, side: int, data: bytes) -> None:
        self._side(side)
        if len(data) != 1 or data[0] not in (0, 1, 2, 4, 5, 6):
            raise ValueError("invalid Auping preset save")
        self.saved[side][data[0]] = list(self.position[side])

    def _alarm(self, side: int, data: bytes) -> None:
        if len(data) != 5 or data[4] > 1 or (not data[4] and any(data)):
            raise ValueError("invalid Auping alarm")
        if (self.pending is None) == bool(side):
            raise ValueError("an Auping alarm writes left, then right")
        if side:
            assert self.pending is not None
            if any(self.pending) and any(data) and self.pending != data:
                raise ValueError("both Auping sides share one alarm")
            if any(data) and not self.double:
                raise ValueError("only a double bed has a right side")
        self.pending = None if side else data
        self.alarm[side] = data

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
        ):
            return "The link dropped during a hold. The replay cannot reopen it to send STOP."
        if error != "ServiceValidationError":
            return None
        if name in ("feet_up", "feet_down"):
            return "The app has no separate foot control."
        if name in ("head_up", "head_down") and 0 not in self.sections:
            return "Only the app's three-motor layout has a head control."
        if name in ("legs_up", "legs_down") and 2 not in self.sections:
            return "The app's one-motor layout has only the back control."
        if name == "preset_flat":
            return "The app has no flat position. It lowers every section while a button is held."
        return None


def _alarm(hour: int, minute: int, *, enabled: bool = True) -> Description:
    return method("configure_alarm", {"alarm": {
        "enabled": enabled, "hour": hour, "minute": minute, "weekdays": [],
        "reference_time": "local_start", "record_identity": None,
    }})


def _on(side: str, call: Description) -> Description:
    return {**call, "side": side}


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if route.bed_type != "auping" or services.get(f"53653041{_TAIL}") != [_INFO]:
        return None
    bed = _Bed(*route.receiver_options["bed"])
    extra: dict[str, Description] = {
        "alarm:morning": _alarm(7, 0),
        "alarm:after_midnight": _alarm(0, 30),
        "alarm:late": _alarm(23, 30),
        "alarm:off": _alarm(0, 0, enabled=False),
    }
    if bed.double:
        for side in ("left", "right"):
            extra |= {
                f"{side}:back_up": _on(side, method("hold_control", "back_up", 500)),
                f"{side}:all_down": _on(side, method("hold_control", "all_motors_down", 500)),
                f"{side}:save": _on(side, method("program_memory_confirmed", 1)),
                f"{side}:recall": _on(side, method("preset_memory", 1)),
                f"{side}:anti_snore": _on(side, method("preset_anti_snore")),
                f"{side}:nudge": _on(side, method("anti_snore_nudge")),
                f"{side}:lift": _on(side, method("set_anti_snore_lift", True)),
                f"{side}:lower": _on(side, method("set_anti_snore_lift", False)),
                f"{side}:alarm": _on(side, _alarm(7, 0)),
                f"{side}:stop": _on(side, method("stop_all")),
            }
    extra["fault:link_loss"] = method("hold_control", "back_up", 1200)
    extra["after_reconnect:move"] = method("move_back_down")
    extra["after_reconnect:lift"] = set_value("switch", "auping_anti_snore_lift", True)
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=450)
