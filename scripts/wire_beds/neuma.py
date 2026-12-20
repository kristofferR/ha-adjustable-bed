"""Neuma By Duroflex 1.0.1. Synthetic two-chamber pressure and completion replies."""

from scripts.wire_calls import press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_WRITE = "5e9bf2a8-f93f-4481-a67e-3b2f4a07891a"
_READ = "00002a19-0000-1000-8000-00805f9b34fb"


class Mattress:
    def __init__(self) -> None:
        self.pressure = [60, 80]
        self.pending: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            self.pending = None
            return b""
        if action == "write" and uuid == _WRITE and len(data) == 1:
            op = data[0]
            if 3 <= op <= 12:
                self.pressure[0] = (op - 2) * 10
            elif 15 <= op <= 24:
                self.pressure[1] = (op - 14) * 10
            elif 27 <= op <= 30:
                self.pending = (op, now_ms)
            else:
                raise ValueError("Unexpected Neuma command")
            return b""
        if action == "read" and uuid == _READ and self.pending is not None:
            op, start = self.pending
            self.pending = None
            if now_ms - start < (1000 if op < 29 else 500):
                raise ValueError("Early query read")
            return bytes([(*self.pressure, 140, 180)[op - 27]])
        raise ValueError("Unexpected Neuma operation")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The interrupted query belongs to the lost connection."
        return None


def build(route: Route) -> Recipe:
    def adjust(side: str, level: int) -> dict:
        return steps(
            set_value("number", f"neuma_{side}_target", level),
            press(f"neuma_{side}_apply"),
        )

    return Recipe(
        Mattress(),
        connect=("async_on_connect",),
        finite=FiniteProbe(press("neuma_refresh"), 1900, 600, cancel_only=True),
        extra={
            "left:low": adjust("left", 40),
            "right:firm": adjust("right", 100),
            "left:favorite": press("neuma_left_recall"),
            "right:favorite": press("neuma_right_recall"),
            "pressure": press("neuma_refresh"),
        },
    )
