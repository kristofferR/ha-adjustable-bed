"""纺锤波 1.2.0 (129): a two-sided mattress from the accepted report.

How fast the pressure follows a set-point is synthetic: the app does not say.
Neither does it say what happens to the bits a mode write leaves out. This
mattress stores the register as it was written, and one with a fixed layout
keeps that layout.
"""

from __future__ import annotations

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
SINGLE, FIXED, POINT_KEY, ONLINE = 0x8000, 0x4000, 0x2000, 0x1000
RAMP_MS_PER_UNIT = 1


def seal(body: bytes) -> bytes:
    crc = 0xFFFF
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return body + bytes((crc & 0xFF, crc >> 8))


class Mattress:
    def __init__(self, *, single: bool = False, fixed: bool = False) -> None:
        self.own = SINGLE | FIXED | POINT_KEY if fixed else 0
        self.registers = [0] * 15
        self.registers[0] = ONLINE | self.own | (SINGLE if single else 0)
        self.registers[4] = 1 << 8 | 129
        self.registers[5:9] = [int.from_bytes(b"ABCD1234"[i : i + 2], "big") for i in (0, 2, 4, 6)]
        self.registers[9:11] = [3800, 3900]
        self.registers[12:14] = [3700, 1500]
        self.moved_at = 0
        self.subscribed = False

    def settle(self, now_ms: int) -> None:
        """Move both current values towards their set-points."""
        room = max(0, now_ms - self.moved_at) // RAMP_MS_PER_UNIT
        for target, current in ((9, 12), (10, 13)):
            gap = self.registers[target] - self.registers[current]
            self.registers[current] += max(-room, min(room, gap))
        self.moved_at = now_ms

    def state(self) -> bytes:
        return seal(b"\x01\x03\x1e" + b"".join(r.to_bytes(2, "big") for r in self.registers))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self.settle(now_ms)
        if action == "subscribe" and uuid == NOTIFY:
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = False
        elif action == "write" and uuid == WRITE and self.subscribed:
            notify(NOTIFY, self.write(data))
        elif action != "before":
            raise ValueError("Unexpected Fangchuibo operation")
        return b""

    def write(self, frame: bytes) -> bytes:
        if frame != seal(frame[:-2]) or frame[0] != 1:
            raise ValueError("Invalid frame")
        function, start, body = frame[1], int.from_bytes(frame[2:4], "big"), frame[4:-2]
        if function == 3 and (start, body) == (0, b"\0\x0f"):
            return self.state()
        if function == 6 and start == 0 and len(body) == 2:
            value = int.from_bytes(body, "big")
            if value & ~0x9113 or bin(value & 0x8003).count("1") > 1:
                raise ValueError("The app never writes this mode")
            self.registers[0] = value | self.own
            return frame
        if function == 6 and start in (9, 10) and len(body) == 2:
            self.set(start, body)
            return frame
        if function == 16 and start == 9 and body[:3] == b"\0\x02\x04" and len(body) == 7:
            self.set(9, body[3:5])
            self.set(10, body[5:7])
            return seal(frame[:6])
        raise ValueError(f"Unknown Fangchuibo frame {frame.hex()}")

    def set(self, register: int, value: bytes) -> None:
        number = int.from_bytes(value, "big")
        if not 2000 <= number <= 12000:
            raise ValueError("The app keeps set-points between 2000 and 12000")
        self.registers[register] = number

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and detail.startswith("This control does not match the mattress layout."):
            return "The reported layout uses the other set of firmness controls."
        if declared and detail == "This mattress has only the layout for one sleeper.":
            return "The app hides the layout menu for this product."
        if declared and detail.startswith("The mattress cannot be made softer in wake up mode."):
            return "The app shows the same refusal and writes nothing."
        if not declared and error == "ServiceValidationError" and detail.endswith(
            "does not support adjustable base motors or position presets."
        ):
            return "The mattress changes its firmness. It has no motors or position presets."
        return None


def build(route: Route) -> Recipe:
    fixed = bool(route.receiver_options.get("fixed"))
    single = fixed or bool(route.receiver_options.get("single"))
    keys = ("fangchuibo_",) if single else ("fangchuibo_left_", "fangchuibo_right_")
    layout = "single" if single else "double"
    # Wake up mode, which the plan's own taps can leave on, refuses lower levels.
    extra = {"sleep": set_value("select", "fangchuibo_mode", "sleep")}
    if not fixed:
        # Choosing a mode leaves the layout out of the register.
        extra["layout"] = set_value("select", "fangchuibo_layout", layout)
    for key in keys:
        for name in ("firmest", "softer", "softest", "firmer", "middle"):
            extra[f"{key}{name}"] = press(f"{key}{name}")
        for level in range(-9, 6):
            extra[f"{key}{level}"] = set_value("number", f"{key}firmness", level)
    extra["wake"] = set_value("select", "fangchuibo_mode", "wake")
    if not fixed:
        extra["other_layout"] = steps(
            set_value("select", "fangchuibo_layout", "double" if single else "single"),
            set_value("select", "fangchuibo_layout", layout),
        )
    else:
        extra["awake:softer"] = press("fangchuibo_softer")
    extra["poll"] = method("refresh")
    return Recipe(
        Mattress(single=single, fixed=fixed),
        connect=("async_on_connect",),
        # Each tap is one frame that no stop follows.
        finite=FiniteProbe(press(f"{keys[0]}firmest"), 120, 60, cancel_only=True),
        # The plan's own taps have switched the layout and the mode before this.
        lease_setup=None if fixed else set_value("select", "fangchuibo_layout", layout),
        extra=extra,
    )
