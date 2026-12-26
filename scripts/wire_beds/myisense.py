"""myisense 5.0.3. Synthetic motor counts, pump travel and lighting replies."""

from __future__ import annotations

from struct import pack

from scripts.wire_calls import method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("myisense", "myisense_pump")
_SIG = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _SIG
_NOTIFY = "0000ffe4" + _SIG
_SET = ("95ae8e50-29af-47bc-aa34-55daac0202df", "ace41e3d-1e48-4fac-bcae-43d7e7d202df")
_READ = ("a3cded49-47e6-4d77-8e10-3e2c5d6602df", "0638f1b8-f242-4c47-b5b1-a07623cc02df")
_STATUS = "084103c2-3350-4fec-9900-84e468c702df"
_STOP = "ff8b5e76-a610-4ccd-9e7e-354f72c902df"


class Receiver:
    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The interrupted operation belongs to the disconnected receiver."
        return None

    def dis(self, uuid: str) -> bytes:
        if uuid.startswith("00002a") and uuid.endswith(_SIG):
            return b"base.i5" if uuid[6:8] == "24" else b""
        raise ValueError(f"Unexpected DIS role {uuid}")


class Base(Receiver):
    def __init__(self, size: int, secondary: bool) -> None:
        self.size = size
        self.secondary = secondary
        self.positions = [1000, 1000]
        self.levels = [2, 2]
        self.timer = 15356416
        self.on = False
        self.toggled = -1000

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action == "read":
            return self.dis(uuid)
        if action == "subscribe" and uuid == _NOTIFY:
            if self.secondary:
                notify(uuid, (bytes(14) + b"\x20").ljust(self.size, b"\xcc"))
        elif action == "write" and uuid == _WRITE:
            if len(data) != 8 or data[:3] != bytes.fromhex("e5fe16") or sum(data) % 256 != 255:
                raise ValueError("Invalid myisense base packet")
            key = int.from_bytes(data[3:7], "little")
            if key in (1, 2, 4, 8):
                axis = int(key >= 4)
                self.positions[axis] = max(0, self.positions[axis] + (25 if key in (1, 4) else -25))
            elif key in (2048, 8388608, 1024, 16777216):
                zone = int(key in (1024, 16777216))
                self.levels[zone] += 1 if key in (2048, 1024) else -1
            elif key == 512:
                self.timer = 0 if self.timer else 15356416
            elif key == 131072:
                if now_ms - self.toggled > 100:
                    self.on = not self.on
                self.toggled = now_ms
            elif key not in (0, 4096, 16384, 32768, 134217728, 134221824):
                raise ValueError("Unreachable base word")
        else:
            raise ValueError(f"Unexpected base operation {action} {uuid}")
        status = pack("<3xHHBBiB?", *self.positions, *self.levels, self.timer, 0, self.on)
        notify(_NOTIFY, status.ljust(self.size, b"\xcc"))
        return b""


class Pump(Receiver):
    def __init__(self) -> None:
        self.pressures = [40, 60]
        self.busy = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action == "read":
            if uuid == _STATUS:
                active, self.busy = self.busy, False
                return bytes((0, int(active)))
            if uuid in _READ:
                return bytes((5, self.pressures[_READ.index(uuid)], 255))
            return self.dis(uuid)
        if action == "write":
            if uuid in _SET and len(data) == 1 and 10 <= data[0] <= 100:
                self.pressures[_SET.index(uuid)] = data[0]
                self.busy = True
                return b""
            if uuid == _STOP and data in (b"\x01", b"\xff"):
                return b""
        raise ValueError("Unexpected pump operation or pressure")


def build(route: Route) -> Recipe | None:
    hooks = ("async_on_connect", "async_after_connect", "settle_notifications")
    if route.bed_type == "myisense":
        return Recipe(
            Base(**route.receiver_options),
            connect=hooks,
            extra={"stop:running_flat": steps(method("preset_flat"), method("stop_all"))},
        )
    return Recipe(
        Pump(),
        connect=hooks,
        finite=FiniteProbe(
            set_value("number", "myisense_left_firmness", 55), 420, 350, cancel_only=True
        ),
        extra={
            f"{side}:55": set_value("number", f"myisense_{side}_firmness", 55)
            for side in ("left", "right")
        },
    )
