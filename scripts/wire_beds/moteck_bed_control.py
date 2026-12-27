"""Moteck Bed Control 1.0.1 (18) for iPhone, com.moteck.ble-bed-control, from its frozen report.

The bed's one message carries sync mode and the running massage. When it sends it, how fast
its motors move and what its stored positions hold are illustrative: the report leaves them
to the bed. So is what the setup frame does. It is only accepted once.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, set_value, steps, timed_move

from . import Notify, Recipe, Route

_SERVICE = "46434d4a-2d31-3072-6553-6b6365746f4d"
_WRITE = "46434d4a-2d31-3061-6843-6b6365746f4d"
_NOTIFY = "46434d4a-2d32-3061-6843-6b6365746f4d"
_SETUP = bytes.fromhex("b0080108000000c1")
# The codes of each remote's motor keys: the bits that go up and the bits that go down.
_KEYS = {
    "t1": ((1, 0), (2, 0), (3, 0)),
    "t2": ((1, 0), (2, 0), (3, 0)),
    "t3": ((1, 0), (2, 0), (4, 0)),
    "t4": ((1, 0), (2, 0), (12, 0), (8, 4)),
    "t5": ((1, 0), (2, 0), (4, 0), (8, 0)),
}
_BITS = (1, 2, 4, 8)
_DEFAULTS = {1: (30, 40), 2: (10, 5), 3: (55, 20), 4: (0, 0), 5: (0, 0)}
_STEPS = {
    "t1": {(0xFE, 0xFE), (0xFD, 0xFD), (0, 0)},
    None: {(0xFE, 0xFF), (0xFD, 0xFF), (0xFF, 0xFE), (0xFF, 0xFD), (0, 0)},
}


class _Side:
    def __init__(self) -> None:
        self.position = dict.fromkeys(_BITS, 40)
        self.stored = dict(_DEFAULTS)
        self.moving = (0, 0)
        self.moved_at = 0
        self.stops = 0
        self.levels = [0, 0]
        self.minutes = 0
        self.refreshes = 0

    def travel(self, now_ms: int) -> None:
        for bits, step in zip(self.moving, (1, -1), strict=True):
            for bit in _BITS:
                if bits & bit:
                    moved = self.position[bit] + step * (now_ms - self.moved_at) // 100
                    self.position[bit] = max(0, min(100, moved))
        self.moved_at = now_ms


class _Bed:
    loss_deadline_ms = 500
    loss_write_count = 4

    def __init__(self, remote: str, *, in_sync: bool) -> None:
        self.keys = {code for up, down in _KEYS[remote] for code in ((up, down), (down, up))}
        self.steps = _STEPS.get(remote, _STEPS[None])
        self.in_sync = in_sync
        # Two holds long enough for it meet a sync change: on, then off again.
        self.sync_changes = 0 if in_sync or remote != "t1" else 2
        self.sides = {1: _Side(), 2: _Side()} if remote == "t1" else {1: _Side()}
        self.light = False
        self.set_up = False
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
            self._report(notify)
        elif action == "disconnect":
            self.subscribed = False
            for side in self.sides.values():
                side.moving = (0, 0)
        elif action == "before":
            for side in self.sides.values():
                if side.moving != (0, 0) or side.stops % 3:
                    raise ValueError("a Moteck motor was not released with three STOP frames")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data, now_ms, notify)
        elif action != "unsubscribe":
            raise ValueError(f"unexpected Moteck {action} on {uuid}")
        return b""

    def _report(self, notify: Notify) -> None:
        flags = 0
        for number, side in self.sides.items():
            for zone, level in enumerate(side.levels):
                flags |= bool(level) << (zone + 2 * (number - 1))
        body = bytes((0xB0, 8, 0x0F, not self.in_sync, flags, 0, 0))
        notify(_NOTIFY, body + bytes((sum(body) & 0xFF,)))

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if len(data) != 8 or data[:2] != b"\xb0\x08" or data[7] != sum(data[:7]) & 0xFF:
            raise ValueError(f"invalid Moteck frame {data.hex()}")
        opcode, p1, p2, p3, p4 = data[2:7]
        if data == _SETUP:
            if self.set_up:
                raise ValueError("the app sends its setup frame once")
            self.set_up = True
            return
        if not self.set_up:
            raise ValueError("a Moteck frame came before setup finished")
        if opcode == 0x50:
            self._routine(p1, p2, p3, p4, now_ms, notify)
            return
        side = self.sides.get(p4)
        # A side that was moving when the bed went in sync still gets its frames and STOP.
        ending = side is not None and (side.moving != (0, 0) or side.stops % 3)
        if side is None or (self.in_sync and p4 != 1 and not (opcode == 0x10 and ending)):
            raise ValueError(f"no Moteck side {p4}")
        if opcode == 0x10 and p3 == 0:
            side.travel(now_ms)
            if (p1, p2) == (0, 0):
                side.stops += 1
            elif (p1, p2) not in self.keys:
                raise ValueError(f"no motor key of this remote sends {data.hex()}")
            else:
                side.stops = 0
            side.moving = (p1, p2)
            side.refreshes = side.refreshes + 1 if (p1, p2) != (0, 0) else 0
            if side.refreshes == 12 and self.sync_changes and (p4 == 2) is (self.sync_changes == 2):
                self.sync_changes -= 1
                self.in_sync = not self.in_sync
                self._report(notify)
            return
        if side.moving != (0, 0):
            raise ValueError("a Moteck key came while a motor was held")
        if opcode == 0x30 and p3 == 1 and p1 <= 5 and p2 <= 2 and (p1 or p2 == 1):
            if p2 == 1:
                self._recall(side, p1)
            else:
                side.stored[p1] = (side.position[1], side.position[2]) if p2 == 2 else _DEFAULTS[p1]
        elif opcode == 0x40 and p3 == 0 and (p1, p2) in self.steps:
            for zone, step in enumerate((p1, p2)):
                if step != 0xFF:
                    change = {0xFE: 1, 0xFD: -1}.get(step, -3)
                    side.levels[zone] = max(0, min(3, side.levels[zone] + change))
            self._report(notify)
        elif opcode == 0x42 and p1 in (1, 2, 3) and (p2, p3) == (0, 0):
            side.levels = [1, 1]
            self._report(notify)
        elif opcode == 0x43 and p1 in (1, 2, 3) and (p2, p3) == (0, 0):
            if any(side.levels):
                raise ValueError("the app sets no time while the massage runs")
            side.minutes = p1 * 10
        elif opcode == 0xC0 and (p1, p2, p3) == (1, 2, 0):
            self.light = not self.light
        else:
            raise ValueError(f"unknown Moteck frame {data.hex()}")

    @staticmethod
    def _recall(side: _Side, number: int) -> None:
        side.position |= dict(zip((1, 2), side.stored.get(number, (0, 0)), strict=True))

    def _routine(
        self, position: int, zones: int, program: int, light: int, now_ms: int, notify: Notify
    ) -> None:
        time, level = program >> 4, program & 15
        massage = (
            zones == program == 0xFF
            or (zones, program) == (0, 0xF0)
            or time in (1, 2, 3)
            and (
                zones == 0xFF and level in (1, 2, 3)
                or level == 15 and zones in {0x01, 0x02, 0x03, 0x10, 0x20, 0x30, 0x11, 0x22, 0x33}
            )
        )
        if not massage or position not in (*range(6), 0xFF) or light > 2:
            raise ValueError("invalid Moteck routine")
        for side in self.sides.values():
            side.travel(now_ms)
            if side.moving != (0, 0):
                raise ValueError("a Moteck routine came while a motor was held")
            if position != 0xFF:
                self._recall(side, position)
            if (zones, program) == (0, 0xF0):
                side.levels = [0, 0]
            elif program != 0xFF:
                side.levels = [level] * 2 if zones == 0xFF else [zones & 15, zones >> 4]
                side.minutes = time * 10
        self.light = not self.light if light == 2 else bool(light)
        if program != 0xFF:
            self._report(notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The link dropped during a hold, and the capture has no new one to send STOP on."
        if name.startswith("memory_program_") and error == "ServiceValidationError":
            return "Saving a position overwrites it, so it needs a confirmation."
        if name in ("memory_3", "memory_4") and error == "ServiceValidationError":
            return "The app has two memories."
        if name.startswith("massage_") and error == "ServiceValidationError":
            return "Remote T1 steps both zones together, and the other remotes one at a time."
        return None


def _routines() -> dict[str, Description]:
    """Every frame the app's reminders can send."""
    rows: dict[str, Description] = {
        "routine:off": method("run_routine"),
        "routine:light_on": method("run_routine", light="on"),
        "routine:light_toggle": method("run_routine", light="toggle"),
    }
    for position in ("flat", "zero_g", "sleep", "tv", "memory_1", "memory_2"):
        rows[f"routine:{position}"] = method("run_routine", position=position)
    for massage in ("head", "legs", "head_and_legs", "wave"):
        for level in (1, 2, 3):
            for minutes in (10, 20, 30):
                rows[f"routine:{massage}_{level}_{minutes}"] = method(
                    "run_routine", massage=massage, level=level, minutes=minutes
                )
    rows["routine:massage_off"] = method("run_routine", massage="off")
    return rows


def _sided(side: str) -> dict[str, Description]:
    """What a Left, Right or Both control of Remote T1 runs."""
    calls = {
        **{
            f"{motor}_{way}": method("hold_control", f"{motor}_{way}", 500)
            for motor in ("head", "legs", "head_legs") for way in ("up", "down")
        },
        "stop": method("stop_all"),
        "flat": method("preset_flat"),
        "stop_after_flat": method("stop_all"),
        "zero_g": method("preset_zero_g"),
        "tv": method("preset_tv"),
        "memory_1": method("preset_memory", 1),
        "memory_2": method("preset_memory", 2),
        "save_memory_1": method("program_memory_confirmed", 1),
        "save_memory_2": method("program_memory_confirmed", 2),
        "light": method("lights_toggle"),
        "massage_up": method("massage_intensity_up"),
        "massage_up_again": method("massage_intensity_up"),
        "massage_down": method("massage_intensity_down"),
        "massage_off": method("massage_off"),
        "wave": method("set_wave", "2"),
        "wave_off": method("massage_off"),
    }
    return {f"{side}:{name}": {**call, "side": side} for name, call in calls.items()}


def _massage_times(remote: str) -> dict[str, Description]:
    """The time goes out with the first massage after it, and not while one runs."""
    up = "massage_intensity_up" if remote == "t1" else "massage_head_up"
    down = "massage_intensity_down" if remote == "t1" else "massage_head_down"
    rows: dict[str, Description] = {"massage:reset": method("massage_off")}
    for minutes in ("10", "20", "30"):
        rows[f"massage:{minutes}_step"] = steps(
            set_value("select", "moteck_bed_control_massage_time", minutes), method(up)
        )
        rows[f"massage:{minutes}_running"] = method(up)
        rows[f"massage:{minutes}_down"] = method(down)
        rows[f"massage:{minutes}_off"] = method("massage_off")
        rows[f"massage:{minutes}_wave"] = method("set_wave", str(int(minutes) // 10))
        rows[f"massage:{minutes}_wave_off"] = method("massage_off")
    return rows


def build(route: Route) -> Recipe | None:
    remote = route.entry_data.get("product_type")
    if remote not in _KEYS or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ()):
        return None
    extra = {
        **_massage_times(remote),
        **_routines(),
        "timed:last": timed_move({
            "t3": "mid_body", "t4": "bed_height", "t5": "bed_tilt",
        }.get(remote, "head_legs"), False, 700),
        # Stop taps a motor key only while a position may still run.
        "stop:after_position": steps(method("preset_tv"), method("stop_all")),
        "stop:after_routine": steps(method("run_routine", position="sleep"), method("stop_all")),
        "stop:after_motor": steps(
            method("preset_tv"), method("move_legs_up"), method("stop_all")
        ),
        "stop:after_save": steps(press("program_memory_2"), method("stop_all")),
    }
    if remote == "t1":
        for side in ("left", "right", "both"):
            extra |= _sided(side)
        if not route.receiver_options.get("in_sync"):
            for name in ("sync_starts", "sync_ends"):
                extra[f"right:{name}"] = {**method("hold_control", "head_up", 1500), "side": "right"}
    extra["fault:link_loss"] = method("hold_control", "head_up", 1200)
    extra["after_reconnect:move"] = method("move_head_down")
    return Recipe(
        _Bed(remote, in_sync=route.receiver_options.get("in_sync") is True),
        renew=(1200, 800), extra=extra, loss_after_ms=450,
    )
