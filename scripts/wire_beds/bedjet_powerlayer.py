"""BedJet PowerLayer frame from docs/beds/bedjet-powerlayer.md, no app report.

tests/bedjet_powerlayer_vectors.py supplies the 11 pre-v5 keys. The flat frame
in tests/test_bedjet_powerlayer.py and the guide's isolated-axis captures give
the raw fields, travel per press and median watchdogs. Continuous travel under
refresh, linear interpolation, stored targets, 800 ms preset travel, report
timing, GATT properties and the link loss are synthetic. No STOP key exists.
"""

from __future__ import annotations

import asyncio

from scripts.wire_calls import cover, method, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "00001001-bed0-0080-aa55-4265644a6574"
_NAME = "00002001-bed0-0080-aa55-4265644a6574"
_STATUS = "00002006-bed0-0080-aa55-4265644a6574"
_WRITE = "00002007-bed0-0080-aa55-4265644a6574"
_FLAT = bytes.fromhex("014716010010012a00000008004e00000001ffff")
_MOVES = {2: (24, 0, 1340), 3: (-24, 0, 1340), 4: (0, 18, 1280), 5: (0, -18, 1280)}
_TARGETS = {
    0x10: (78, 0),
    0x11: (419, 0),
    0x12: (1204, 639),
    0x13: (1923, 269),
    0x20: (119, 34),
    0x21: (154, 0),
    0x22: (1542, 468),
}


class PowerLayer:
    loss_deadline_ms = 221  # Loss during the third 7 ms write at a 107 ms cadence.
    loss_write_count = 3

    def __init__(self) -> None:
        self.origin = self.target = _TARGETS[0x10]
        self.started = 0
        self.duration = 1
        self.timers: list[asyncio.TimerHandle] = []
        self.key: int | None = None
        self.subscribed = False
        self.lost_moving = False

    def _counts(self, now_ms: int) -> tuple[int, int]:
        fraction = min(1, (now_ms - self.started) / self.duration)
        head, foot = self.origin
        return (
            head + round((self.target[0] - head) * fraction),
            foot + round((self.target[1] - foot) * fraction),
        )

    def _status(self, now_ms: int) -> bytes:
        head, foot = self._counts(now_ms)
        return _FLAT[:12] + head.to_bytes(2, "big") + foot.to_bytes(2, "big") + _FLAT[16:]

    def _cancel_reports(self) -> None:
        for timer in self.timers:
            timer.cancel()
        self.timers.clear()

    def _press(self, key: int, now_ms: int, notify: Notify) -> None:
        if now_ms - self.started >= self.duration:
            self.key = None
        if self.key in _TARGETS and key in _MOVES:
            self._cancel_reports()
            self.origin = self.target = self._counts(now_ms)
            self.started = now_ms
            self.duration = 1
            self.key = None
            if self.subscribed:
                notify(_STATUS, self._status(now_ms))
            return
        if self.key is not None and (key != self.key or key not in _MOVES):
            raise ValueError("Only a held PowerLayer direction may repeat")
        self._cancel_reports()
        self.origin = self._counts(now_ms)
        self.started = now_ms
        if key in _MOVES:
            head, foot = self.origin
            dh, df, self.duration = _MOVES[key]
            self.target = (min(3362, max(78, head + dh)), min(1704, max(0, foot + df)))
            if self.key is not None and self.subscribed:
                notify(_STATUS, self._status(now_ms))
            reports = (self.duration,)
        else:
            self.target = _TARGETS[key]
            self.duration = 800
            reports = (400, 800)
        self.key = key
        if self.subscribed:
            loop = asyncio.get_running_loop()
            for delay in reports:
                frame = self._status(now_ms + delay)
                self.timers.append(loop.call_later(delay / 1000, notify, _STATUS, frame))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            # A new command may replace the previous motion. Silence lets it finish.
            self.key = None
        elif action == "disconnect":
            self.lost_moving = self.key == 2 and self._counts(now_ms) != self.target
            self._cancel_reports()
            self.subscribed = False
            self.key = None
        elif action == "read" and uuid == _NAME:
            return b"BEDFRM"
        elif action == "read" and uuid == _STATUS:
            return self._status(now_ms)
        elif action == "subscribe" and uuid == _STATUS:
            self.subscribed = True
            notify(_STATUS, self._status(now_ms))
        elif action == "write" and uuid == _WRITE:
            if (
                len(data) != 2
                or data[0] != 1
                or (data[1] not in _MOVES and data[1] not in _TARGETS)
            ):
                raise ValueError("Unknown PowerLayer button")
            self._press(data[1], now_ms, notify)
        else:
            raise ValueError("Unexpected PowerLayer GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and declared
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "GATT link lost during write")
        ):
            return "The link dropped during a head-up refresh before it reached the frame."
        if (
            not declared
            and name in {"memory_program_1", "memory_program_2", "memory_program_3"}
            and error == "ValueError"
            and detail
            == "This bed cannot save memory positions from Home Assistant. "
            "Hold M1, M2 or M3 on the remote instead"
        ):
            return "PowerLayer can recall M1 to M3 over BLE. Only the remote saves them."
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "notify", "write-without-response"))
    if (
        route.bed_type != "bedjet_powerlayer"
        or route.variant not in (None, "auto")
        or not {_NAME, _STATUS, _WRITE}.issubset(chars)
        or "read" not in props.get(_NAME, default)
        or not {"read", "notify"}.issubset(props.get(_STATUS, default))
        or "write-without-response" not in props.get(_WRITE, default)
    ):
        return None
    return Recipe(
        PowerLayer(),
        startup=("settle_notifications",),
        observe_after={
            "read_positions": ("frame_name",),
            "after_reconnect:status": ("frame_name",),
        },
        finite=FiniteProbe(cover("back", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=217,
        extra={
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:back_close": cover("back", "close"),
            "after_reconnect:status": method("read_positions"),
            "stop_after_flat": {
                **steps(method("preset_flat"), method("stop_all")),
                "before": {"wait_ms": 1350},
            },
        },
    )
