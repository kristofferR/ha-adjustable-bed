"""莫克星球 (Mok Planet) 1.0.1 (10004), com.medicatech.sharesleep, from its frozen report.

The model joins the 20-byte pieces and checks what the app's order implies: a valid
CRC-32, one sequence number after the other from 0 to 126, 30 ms between pieces, no
frame before the last one was answered or its wait ran out, and STOP for the same place
after every press. It answers each frame, and reports its angles unasked while a section
moves, which the app ignores. The silent bed never answers.
"""

import struct
import zlib

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_END = bytes.fromhex("245f402d")
_STATE = 0x2505


def _frame(kind: int, sequence: int, message: int, content: bytes) -> bytes:
    head = struct.pack(">BBiBHHHH", 1, 1, 0, kind, 1, 0, sequence, message) + content
    return head + struct.pack(">I", zlib.crc32(head)) + _END


class _Bed:
    loss_write_count = 2  # Both pieces of the start frame.

    def __init__(self, replies: bool) -> None:
        self.replies = replies
        # The silent bed's press first waits for the last frame's reply.
        self.loss_deadline_ms = 450 if replies else 1000
        self.ready = False
        self.buffer = b""
        self.sequence: int | None = None
        self.piece_at = 0
        self.free_at = 0  # When the app stops waiting for a reply.
        self.held: tuple[int, int, int] | None = None  # direction, place, since
        self.lost_hold = self.demo = False
        self.mode = 0
        self.angle = [0, 0]
        self.posts = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.demo or self.buffer:
                raise ValueError("a Mok Planet movement, demonstration or frame was left unfinished")
        elif action == "disconnect":
            self.lost_hold = self.held is not None
            self.held, self.demo, self.ready, self.buffer = None, False, False, b""
            self.free_at = 0
        elif action == "subscribe" and uuid == _NOTIFY:
            self.ready = True
        elif action == "write" and uuid == _WRITE and self.ready:
            self._piece(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected Mok Planet {action} on {uuid}")
        return b""

    def _piece(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not self.buffer and now_ms < self.free_at:
            raise ValueError("a Mok Planet frame did not wait for the last one")
        if self.buffer and now_ms - self.piece_at < 30:
            raise ValueError("Mok Planet pieces are 30 ms apart")
        self.buffer += data
        self.piece_at = now_ms
        if not self.buffer.endswith(_END):
            if len(data) != 20:
                raise ValueError("only the last Mok Planet piece may be short")
            return
        frame, self.buffer = self.buffer, b""
        *head, kind, count, index, sequence, message = struct.unpack_from(">BBiBHHHH", frame)
        if (*head, kind, count, index) != (1, 1, 0, 2, 1, 0) or frame != _frame(
            2, sequence, message, frame[15:-8]
        ):
            raise ValueError("invalid Mok Planet frame")
        if self.sequence is not None and sequence != (self.sequence + 1) % 127:
            raise ValueError(f"Mok Planet sequence {sequence} after {self.sequence} at {now_ms}")
        self.sequence = sequence
        self._run(message, frame[15:-8], now_ms, notify)
        if self.replies:
            self._tell(notify, _frame(3, sequence, message, b"\0\0"))
        else:
            self.free_at = now_ms + 2 * len(frame) + 500

    def _run(self, message: int, content: bytes, now_ms: int, notify: Notify) -> None:
        if message == 0x25F1 and content in (b"\0", b"\1"):
            if self.demo and content == b"\1":
                raise ValueError("the Mok Planet demonstration started twice")
            self.demo = content == b"\1"
            return
        if message != 0x2500 or len(content) != 3:
            raise ValueError("no Mok Planet control sends this")
        key, value, place = struct.unpack(">bbb", content)
        if key in (1, 2) and value == 1 and place in (0, 1):
            if self.held:
                raise ValueError("a Mok Planet movement replaced a held one without STOP")
            self.held = (key, place, now_ms)
            self._post(notify)
        elif (key, value) == (0, 0) and place in (-1, 0, 1):
            if self.held:
                direction, moving, since = self.held
                if place != moving:
                    raise ValueError("STOP named another Mok Planet section than the one held")
                step = (now_ms - since) // 100
                self.angle[place] = max(0, self.angle[place] + (step if direction == 2 else -step))
            self.held, self.mode = None, 0
            self._post(notify)
        elif key in range(20, 26) and (value, place) == (0, 0):
            self.mode = key
        else:
            raise ValueError("no Mok Planet control sends this")

    def _post(self, notify: Notify) -> None:
        """An unasked state report: mode, moving, lock, light and four angles."""
        content = struct.pack(">bBBBHHHH", self.mode, self.held is not None, 0, 0, *self.angle, 0, 0)
        self._tell(notify, _frame(1, self.posts, _STATE, content))
        self.posts += 1

    def _tell(self, notify: Notify, frame: bytes) -> None:
        for start in range(0, len(frame), 20):
            notify(_NOTIFY, frame[start : start + 20])

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
        ):
            return "The link dropped during a hold. The next link starts with STOP."
        if error != "ServiceValidationError":
            return None
        if name in ("head_up", "head_down", "feet_up", "feet_down"):
            return "The bed has only a back and a legs section."
        if name in ("memory_recall_1", "memory_program_1"):
            return "The app has no saved positions."
        return None


def build(route: Route) -> Recipe | None:
    if "replies" not in route.receiver_options:
        return None
    bed = _Bed(route.receiver_options["replies"])
    return Recipe(
        bed,
        renew=(1200, 800),
        extra={
            "mode": method("start_mode", "comfort"),
            "stop:after_mode": method("stop_all"),
            "hold:legs": method("hold_control", "legs_up", 500),
            "stop:after_legs": method("stop_all"),
            "hold:back": method("hold_control", "back_down", 500),
            "stop:after_back": method("stop_all"),
            "short_tap": method("hold_control", "back_up", 40),
            "fault:link_loss": method("hold_control", "back_up", 1200),
            "after_reconnect:move": method("move_back_down"),
        },
        loss_after_ms=bed.loss_deadline_ms,
    )
