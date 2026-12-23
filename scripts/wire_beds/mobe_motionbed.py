"""MOBE 모션베드 1.0.13 (32), com.mobe.motionbed, from its frozen report.

The model holds the bed to what the app does: no session start within 250 ms of the
subscription, no control before the session start is answered, the same motor frame every
300 ms, and after a movement one release frame with STOP 150 ms later. It echoes STOP, sends
the same frame by itself when a preset arrives, and can refuse a preset. When a preset
arrives, and how often the stubborn bed ignores the app, are illustrative: the report leaves
both to the bed.
"""

from scripts.wire_calls import method, press, steps, timed_move

from . import Notify, Recipe, Route

_KEY = "mobe_motionbed"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_INIT = bytes.fromhex("2a000005810901ffff00002225124b")
_RELEASE = bytes.fromhex("aa000001010400000000")
_STOP = bytes.fromhex("aa0000010200")
_MOVES = {bytes.fromhex(f"aa0000010104{bit:02x}000000") for bit in (1, 2, 4, 8)}
_PRESETS = {bytes.fromhex(f"aa00000103010{code}") for code in (1, 2, 3, 4, 5, 9)}
_SAVES = {bytes.fromhex(f"aa00000105012{code}") for code in (1, 2, 3, 4, 5)}


class _Bed:
    loss_write_count = 2
    loss_deadline_ms = 450  # A lost link ends the hold at once.

    def __init__(self, stubborn: bool) -> None:
        self.stubborn = stubborn
        self.subscribed_at: int | None = None
        self.starts = 0
        self.ready = False
        self.held: tuple[bytes, int] | None = None
        self.released_at: int | None = None
        self.stops = 0
        self.stopped_at = 0
        self.preset: tuple[bytes, int] | None = None
        self.refused: tuple[bytes, int] | None = None
        self.lost_hold = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.released_at is not None or self.stops or self.refused:
                raise ValueError("a MOBE movement, STOP or refused preset was left unfinished")
            if self.preset and now_ms - self.preset[1] > 1000:
                self.preset = None
                notify(_NOTIFY, _STOP)
        elif action == "disconnect":
            self.lost_hold = self.held is not None
            self.subscribed_at = self.held = self.released_at = self.preset = self.refused = None
            self.ready, self.stops, self.starts = False, 0, 0
        elif action == "subscribe" and uuid == _NOTIFY:
            self.subscribed_at = now_ms
        elif action == "write" and uuid == _WRITE and self.subscribed_at is not None:
            self._write(data, now_ms, self.subscribed_at, notify)
        else:
            raise ValueError(f"unexpected MOBE {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, subscribed_at: int, notify: Notify) -> None:
        if data == _INIT:
            if self.ready or now_ms < subscribed_at + 250 + 1500 * self.starts:
                raise ValueError("a MOBE session start came at the wrong time")
            self.starts += 1
            if self.starts == 3 or not self.stubborn:
                self.ready = True
                notify(_NOTIFY, bytes.fromhex("2a0000058109"))
        elif not self.ready:
            raise ValueError("a MOBE control before the session start was answered")
        elif data == _STOP:
            self._stop(now_ms, notify)
        elif self.released_at is not None or self.stops:
            raise ValueError("a MOBE control before STOP was finished")
        elif data == _RELEASE:
            if self.held is None:
                raise ValueError("a MOBE release without a movement")
            self.held, self.released_at = None, now_ms
        elif data in _MOVES:
            if self.held and (data != self.held[0] or now_ms - self.held[1] != 300):
                raise ValueError("a MOBE movement changed or left its 300 ms interval")
            self.held, self.preset = (data, now_ms), None
        elif self.held:
            raise ValueError("a MOBE command during a movement")
        elif data in _PRESETS:
            if self.refused and (data != self.refused[0] or now_ms - self.refused[1] < 700):
                raise ValueError("a refused MOBE preset was not repeated after 700 ms")
            if self.stubborn and not self.refused:
                self.refused = data, now_ms
                notify(_NOTIFY, bytes.fromhex("aa400001030100"))
            else:
                self.refused, self.preset = None, (data, now_ms)
        elif data not in _SAVES:
            raise ValueError("no MOBE control sends this")

    def _stop(self, now_ms: int, notify: Notify) -> None:
        if self.held:
            raise ValueError("a MOBE movement got STOP without its release")
        if self.released_at is not None and now_ms - self.released_at != 150:
            raise ValueError("MOBE STOP follows the release by 150 ms")
        if self.stops and now_ms - self.stopped_at != 300:
            raise ValueError("MOBE STOP is repeated every 300 ms")
        self.released_at = self.preset = self.refused = None
        self.stops, self.stopped_at = self.stops + 1, now_ms
        if self.stops == 3 or not self.stubborn:
            self.stops = 0
            notify(_NOTIFY, _STOP)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared and name == "fault:link_loss" and self.lost_hold
            and error == "BedNotConnectedError"
        ):
            return "The link dropped during a hold."
        if name in {f"button:{_KEY}_save_{key}" for key in ("zero_g", "tv", "anti_snore")}:
            return "The app refuses this save while a preset runs. The save: rows send it."
        return None


def build(route: Route) -> Recipe | None:
    if "stubborn" not in route.receiver_options:
        return None
    stubborn = route.receiver_options["stubborn"]
    return Recipe(
        _Bed(stubborn),
        timed_lease=True,
        renew=(1200, 800),
        extra={
            "stop:during_preset": steps(method("preset_zero_g"), method("stop_all")),
            "preset:arrives": method("preset_tv"),
            "save:zero_g": {**press(f"{_KEY}_save_zero_g"), "before": {"wait_ms": 1500}},
            "save:tv": press(f"{_KEY}_save_tv"),
            "save:anti_snore": press(f"{_KEY}_save_anti_snore"),
            "fault:link_loss": timed_move("legs", True, 1500),
            "after_reconnect:preset": press(f"{_KEY}_wake_up"),
        },
        loss_after_ms=_Bed.loss_deadline_ms,
    )
