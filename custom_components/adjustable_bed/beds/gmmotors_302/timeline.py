"""TE00 records local timing rows. Only playback submits movement to the worker."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field

from ...errors import invalid
from ...profiles.gmmotors_302 import PLAYBACK

# Duration and gap are whole timer callbacks, not elapsed BLE writes.
type Row = tuple[str, int]


@dataclass(slots=True)
class Timeline:
    rows: list[Row] = field(default_factory=list)
    expires: int = 0
    index: int = 0
    remaining: int = 0
    until_tick: float = 0.0
    token: str = "n"

    @property
    def recording(self) -> bool:
        return self.expires > time.time()

    def snapshot(self) -> dict[str, object]:
        return {
            "rows": [list(row) for row in self.rows],
            "expires": self.expires,
            "index": self.index,
            "remaining": self.remaining,
            "until_tick": self.until_tick,
        }

    def restore(self, state: Mapping[str, object]) -> None:
        rows = state.get("rows")
        expires = state.get("expires", 0)
        if type(expires) is not int or expires and expires <= time.time():
            return
        if not isinstance(rows, list):
            return
        parsed: list[Row] = []
        for row in rows:
            if (
                not isinstance(row, list)
                or len(row) != 2
                or not isinstance(row[0], str)
                or row[0] not in PLAYBACK
                or type(row[1]) is not int
                or not 0 <= row[1] < 65535
            ):
                return
            parsed.append((row[0], row[1]))
        if expires:
            self.expires = expires
            self.rows = parsed
        elif parsed and parsed[-1][0] == "stop":
            self.rows = parsed
            index, remaining = state.get("index"), state.get("remaining")
            if (
                type(index) is int
                and 0 <= index <= len(parsed)
                and type(remaining) is int
                and 0 <= remaining <= (parsed[index - 1][1] if index else 0)
            ):
                self.index = index
                self.remaining = remaining
                # Index zero is the wrap interval. Every finished list ends in Stop.
                self.token = PLAYBACK[parsed[index - 1][0]]
                delay = state.get("until_tick")
                limit = 1.0 if index else 0.1
                if (type(delay) is int or type(delay) is float) and 0 <= delay <= limit:
                    self.until_tick = delay

    def validate(self, operation: str) -> None:
        if self.expires and not self.recording:
            self.edit("clear", 0, 0)
        if operation in ("record", "clear"):
            return
        if operation in ("play", "pause", "stop"):
            if not self.recording and (operation == "stop" or self.rows):
                return
        elif self.recording and (operation in PLAYBACK or operation == "finish"):
            return
        raise invalid("gmmotors_302_key")

    def edit(self, operation: str, duration: int, gap: int) -> None:
        if operation in ("record", "clear", "stop"):
            self.index = self.remaining = 0
            self.until_tick = 0.0
            self.token = "n"
            if operation != "stop":
                self.rows.clear()
                self.expires = int(time.time()) + 65535 if operation == "record" else 0
        elif operation == "finish":
            self.rows.append(("stop", gap))
            self.expires = 0
        elif operation in PLAYBACK:
            if self.rows:
                self.rows.append(("stop", gap))
            self.rows.append((operation, duration))
            self.expires = int(time.time()) + 65535

    def tick(self) -> float:
        """Return seconds to next timer callback. At wrap the worker keeps its last slot."""
        if not self.remaining:
            if self.index == len(self.rows):
                self.index = 0
                return 0.1
            name, duration = self.rows[self.index]
            self.index += 1
            self.token = PLAYBACK[name]
            self.remaining = duration + 1
        self.remaining -= 1
        return 1.0
