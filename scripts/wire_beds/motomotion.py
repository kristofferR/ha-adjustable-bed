"""MotoMotion 3.1.9 (com.HHC.MotoMotion), row 113 repair 003, P1–P5.

The panel selectors, framer, command tables and notification branches are from
the repaired app report. Names, GATT properties, binding state, comfort levels,
RGB, timing of feedback and link loss are synthetic. The receiver reports its
state on subscription and after applying an edit. No ACK or angle is inferred.
"""

from __future__ import annotations

from functools import reduce
from operator import xor

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
_FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"
_FFF2 = "0000fff2-0000-1000-8000-00805f9b34fb"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FFE2 = "0000ffe2-0000-1000-8000-00805f9b34fb"
_ONE = "SOFA000001MC00H"
_FIVE = "SOFA000005S00FM"
_SIX = "SOFA000006AD00H"
_BINARY = "MOTOA0000600000"
_MOVES = {
    _ONE: {1, 2, 4, 8, 85, 128},
    _FIVE: {1, 2, 4, 8, 16, 32, 64, 128, 32775, 32776},
    _SIX: {1, 2, 4, 8, 16, 32, 64, 128, 80, 1445, 337, 338},
    _BINARY: {1, 2, 128, 64, 32, 16, 8, 4, 80, 1445, 512, 256},
}
_HEAT = (335, 332, 333, 334)
_MASSAGE = (353, 350, 351, 352)
_UNPAIR = b"$#005001234500004R\r"
_OWNER_ERROR = "MotoMotion binding ownership does not match this address's saved code"
_EQ_PROBES = {f"number:motomotion_{key}={value}" for key in ("treble", "bass") for value in (0, 15)}
_POSTURES = ("upright", "recline", "tv", "lay")
_POSTURE_PROBES = {f"button:motomotion_posture_{name}" for name in (*_POSTURES, "recall", "reset")}
# On a refused Six session, only these probes can reach the write guard.
_REFUSED_PROBES = {
    "feet_stop",
    *(
        f"{axis}_{direction}"
        for axis in ("head", "legs", "back")
        for direction in ("up", "down", "stop")
    ),
}
_REFUSED_CONTROLS = {
    "stop_all",
    "memory_recall_1",
    "memory_program_1",
    "recall_memory_1",
    "hold_motomotion_memory_1",
    "button:motomotion_program_release",
    *(
        f"{prefix}motomotion_{axis}_{direction}"
        for prefix in ("button:", "hold_")
        for axis in ("headrest", "main", "back", "legrest", "lumbar", "tilt")
        for direction in ("up", "down")
    ),
}


def _decode(data: bytes, binary: bool) -> tuple[int, int]:
    if data.startswith(b"$#"):
        if binary and len(data) == 9 and data.endswith(b"A\r") and reduce(xor, data[2:7]) == 0:
            return int.from_bytes(data[2:4]), int.from_bytes(data[4:6])
        if (
            not binary
            and len(data) == 19
            and data.endswith(b"R\r")
            and data[2:17].isdigit()
            and reduce(xor, (digit - 48 for digit in data[2:12])) == int(data[12:17])
        ):
            return int(data[2:7]), int(data[7:12])
    raise ValueError(f"Bad MotoMotion frame or checksum: {data.hex()}")


class MotoMotion:
    loss_deadline_ms = 250  # Next 100 ms movement tick, then the 50 ms cleanup.

    def __init__(self, name: str, *, other_owner: bool = False, bound: bool = False) -> None:
        self.name = name
        self.binary = name == _BINARY
        self._needs_code = self.binary and not bound
        self.tx, self.rx = (_FFE1, _FFE1) if self.binary else (_FFF1, _FFF2)
        self.refusal = {"error": "ValueError", "detail": _OWNER_ERROR} if other_owner else None
        self._bound_at: int | None = None
        self._unpaired_at: int | None = None
        self._subscribed = False
        self._motion: tuple[int, int] | None = None
        self._stop_side = 0
        self._stops_left = 0
        self._lost_main = False
        self._rgb = [0, 0, 0]
        self._component = 0
        self._heat = [0 if name == _SIX else 1, 2]
        self._massage = [1, 3]
        self._custom = True
        self._saw_live = False

    def _report(self) -> bytes:
        # 11 tokens with a single CM for name[10] == M, otherwise left/right.
        if self.name == _ONE:
            fields = [*self._rgb, 30 * self._heat[0], self._massage[0], *([0] * 6)]
        elif self.name == _FIVE:
            fields = [0] * 11
            for index, offset in enumerate((3, 8)):
                fields[offset : offset + 2] = [30 * self._heat[index], self._massage[index]]
        else:
            # 39-token CM. The lift flag is synthetic during a main movement.
            fields = [0] * 39
            fields[4] = 500 if self._motion in ((1445, 0), (80, 0)) else 0
            fields[16], fields[33] = self._massage[0], 30 * self._heat[0]
        return b"$" + b" ".join(str(n).encode() for n in fields) + b"\r"

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self._motion or self._stops_left or self._component or self._unpaired_at is not None:
                raise ValueError("Incomplete MotoMotion release, color or unbind")
        elif self.refusal:
            raise ValueError("Foreign MotoMotion binding must reject before GATT")
        elif action == "disconnect":
            if self._unpaired_at is not None and now_ms - self._unpaired_at != 1000:
                raise ValueError("Wrong MotoMotion unbind delay")
            self._lost_main = self._motion == (1445, 0)
            self._motion = self._bound_at = self._unpaired_at = None
            self._stops_left = self._component = 0
            self._subscribed = False
        elif action == "write" and uuid == _FFE2 and self._needs_code:
            if self._bound_at is not None or self._subscribed or len(data) != 8 or 255 in data:
                raise ValueError("Expected one raw MotoMotion binding code before subscription")
            self._bound_at = now_ms
        elif action == "subscribe" and uuid == self.rx and not self._subscribed:
            if self._needs_code and (self._bound_at is None or now_ms - self._bound_at < 100):
                raise ValueError("Subscribe 100 ms after MotoMotion binding")
            self._subscribed = True
            notify(self.rx, self._report())
        elif (
            action == "write" and uuid == self.tx and self._subscribed and self._unpaired_at is None
        ):
            if self.binary and data == _UNPAIR:
                self._unpaired_at = now_ms
            elif self._apply(data):
                notify(self.rx, self._report())
        else:
            raise ValueError(f"Unexpected MotoMotion {action} on {uuid}")
        return b""

    def _apply(self, data: bytes) -> bool:
        """Return whether this write changes a reported field."""
        if self.name in (_ONE, _FIVE) and data[2:3] in (b"M", b"T", b"B", b"V"):
            self._music(data)
            return False
        if (
            self.name == _SIX
            and len(data) == 16
            and data.startswith(b"AIOK")
            and data.endswith(b"R\r")
        ):
            return False  # Five raw u16 targets, no position readback.
        # The program/release key is ASCII even on the binary Six.
        if (
            self.binary
            and data == b"$#000000000000000R\r"
            and not (self._motion or self._stops_left)
        ):
            return False
        code, arg = _decode(data, self.binary)
        if self._stops_left and (code, arg) != (0, self._stop_side):
            raise ValueError("Incomplete MotoMotion STOP on the starting side")
        if self.name == _ONE and code == 315 + self._component and (arg == 0 or 10 <= arg <= 120):
            self._rgb[self._component] = arg
            self._component = (self._component + 1) % 3
            return self._component == 0
        if arg != 0 and (self.name != _FIVE or arg != 10000):
            raise ValueError("Invalid MotoMotion side or argument")
        if code == 0:
            if self._motion:
                if self._motion[1] != arg:
                    raise ValueError("MotoMotion STOP on the wrong side")
                report = self._motion[0] in (1445, 80)
                self._motion = None
                self._stop_side = arg
                self._stops_left = 2
                return report
            if self._stops_left:
                self._stops_left -= 1
            return False
        if code in _MOVES[self.name]:
            if self._motion not in (None, (code, arg)):
                raise ValueError("MotoMotion changed movement without a complete STOP")
            changed = self._motion is None and code in (1445, 80)
            self._motion = (code, arg)
            return changed
        if self.name in (_ONE, _FIVE) and code in (256, 257, 263, 264):
            return False
        if self.binary and code in (32777, 33050):
            return False
        if self.name in (_ONE, _SIX) and code == 262:
            return False
        if self.name in (_FIVE, _SIX) and code in _HEAT:
            self._heat[arg // 10000] = _HEAT.index(code)
            return True
        if self.name == _FIVE and code in _MASSAGE:
            self._massage[arg // 10000] = _MASSAGE.index(code)
            return True
        raise ValueError(f"Unexpected MotoMotion command {code} on {self.name}")

    def _music(self, data: bytes) -> None:
        if len(data) not in (6, 24):
            raise ValueError("Invalid MotoMotion equalizer length")
        letters = data[2::6]
        if len(data) == 24 and letters != b"MTBV":
            raise ValueError("Invalid MotoMotion equalizer order")
        for i in range(0, len(data), 6):
            part = data[i : i + 6]
            if (
                part[:2] != b"$#"
                or part[-1:] != b"\r"
                or not part[3:5].isdigit()
                or int(part[3:5]) > (22 if part[2:3] == b"M" else 15)
            ):
                raise ValueError("Invalid MotoMotion equalizer command")
        if len(data) == 24:
            # These probes select Custom before editing its factory EQ values.
            # Restoring a previously customized tuple is outside the sample.
            self._custom = data[6:] == b"$#T02\r$#B02\r$#V07\r"
            self._saw_live |= data[6:] == b"$#T10\r$#B15\r$#V13\r"
        elif not self._custom and letters in (b"T", b"B"):
            raise ValueError("Non-custom mode cannot change treble or bass")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal:
            if (
                not declared
                and name == "connect"
                and error == "ValueError"
                and detail == _OWNER_ERROR
            ):
                return "The advertised binding suffix differs from this address's saved code."
            if (
                name in (_REFUSED_CONTROLS if declared else _REFUSED_PROBES)
                and error == "ConnectionError"
                and detail == "MotoMotion notification session is unavailable"
            ):
                return (
                    "A foreign binding prevents the notification session required for this write."
                )
            if (
                declared
                and name == "button:motomotion_unbind"
                and error == "ValueError"
                and detail == "Application unbinding requires the FFE0/FFE1 layout"
            ):
                return "Rejected ownership leaves no admitted FFE1 unbind target."
            return None
        if (
            self.name == _SIX
            and name == "fault:link_loss"
            and self._lost_main
            and declared
            and error == "ConnectionError"
            and detail == "MotoMotion BLE session changed"
        ):
            return "The link dropped after the first main movement write, before the next tick."
        if error != "ValueError":
            return None
        if (
            self.name == _ONE
            and not declared
            and name in {"back_up", "back_down", "legs_up", "legs_down"}
            and detail == "Choose a control this bed offers and a duration of up to 60 seconds"
        ):
            return (
                "Panel One has headrest, main and lumbar controls but no separate back or legrest."
            )
        if (
            declared
            and not self.binary
            and name == "button:motomotion_unbind"
            and detail == "Application unbinding requires the FFE0/FFE1 layout"
        ):
            return "Unbinding has its own FFE1 selector, absent on this FFF0-only layout."
        if (
            declared
            and self.name in (_ONE, _FIVE)
            and self._saw_live
            and name in _EQ_PROBES
            and detail == "Treble and bass require custom music mode"
        ):
            return "Live mode only changes volume and vibration. Retry these limits in custom mode."
        if self.name == _SIX:
            if (
                not declared
                and name in ("memory_recall_1", "memory_program_1")
                and detail == "This bed has no such memory position"
            ) or (
                declared
                and name == "recall_memory_1"
                and detail
                == "Choose a memory position this bed offers and a duration of up to 60 seconds"
            ):
                return "This Six has the heat-only center instead of a memory button."
            if (
                declared
                and name in _POSTURE_PROBES
                and detail
                == "Set height, buttocks height and knee height before recalling a posture"
            ):
                return "No measurements or saved targets yet. Retry after entering all three dimensions."
            if (
                declared
                and name == "button:motomotion_posture_save"
                and detail == "Recall or fine tune a posture first"
            ):
                return "There is no working target yet. Retry after fine tuning."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "motomotion" or route.variant not in (None, "auto"):
        return None
    name = route.entry_data.get("ble_device_name")
    other = route.receiver_options.get("other_owner", False)
    if name not in _MOVES or (other and name != _BINARY):
        return None
    service, chars = (_FFE0, [_FFE1, _FFE2]) if name == _BINARY else (_FFF0, [_FFF1, _FFF2])
    if route.layout.get("services") != {service: chars}:
        return None
    bed = MotoMotion(name, other_owner=other, bound=route.receiver_options.get("bound", False))
    if other:
        return Recipe(bed)
    extra = {}
    if name in (_ONE, _FIVE):
        extra["eq:custom"] = set_value("select", "motomotion_music_mode", "custom")
        for key in ("treble", "bass"):
            for value in (0, 15):
                extra[f"custom:{key}={value}"] = set_value("number", "motomotion_" + key, value)
    if name == _ONE:
        extra["light:after_white"] = press("motomotion_light_toggle")
    if name == _FIVE:
        extra["right:save"] = method("program_memory", 1)
        extra["right:heat_up"] = press("motomotion_heat_up")
        extra["right:massage_down"] = press("motomotion_massage_down")
    if name == _SIX:
        extra["heat:next"] = press("motomotion_heat_cycle")
        extra["posture:dimensions"] = steps(
            set_value("number", "motomotion_height", 170),
            set_value("number", "motomotion_buttocks", 100),
            set_value("number", "motomotion_knee", 55),
        )
        for posture in _POSTURES:
            extra[f"posture:{posture}"] = press("motomotion_posture_" + posture)
        # Report d-order: slider order differs from the five words on the wire.
        extra["posture:fine_tune"] = steps(
            *(
                set_value("number", "motomotion_target_" + field, value)
                for value, field in enumerate(("head", "base", "back", "lumbar", "tilt"), 1)
            )
        )
        for key in ("save", "recall", "reset"):
            extra[f"posture:{key}"] = press("motomotion_posture_" + key)
        extra["fault:link_loss"] = press("motomotion_main_up")
        extra["heat:after_reconnect"] = press("motomotion_heat_cycle")
    return Recipe(
        bed,
        # Deliver the subscription report, then its queued CM/LR event before controls run.
        startup=("settle_notifications", "settle_notifications"),
        finite=FiniteProbe(press("motomotion_headrest_up"), expire_ms=650, stop_ms=350),
        extra=extra,
        loss_after_ms=150 if name == _SIX else None,
    )
