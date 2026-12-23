"""Sleep Smarter 1.0.00 (com.reidea.ormatek): frames, sequences and startup order.

From the frozen report: 20-byte tagged frames with a low-byte sum, 200 ms after
every write and read, and the clock, firmware read and subscription on connect.
The firmware text, the undecoded status and all timing on the bed are synthetic.
The bed reports no position, light or massage state, so this model moves none.
"""

from . import Notify, Recipe, Route

_WRITE = "0000f1a1-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000f1a4-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_GAP_MS = 200
_TAGS = (b"ATCBGT", b"ATCBGW", b"ATCBGH", b"ATCBGF", b"ATCBP", b"ATCBH", b"ATCBM", b"ATCBS",
         b"ATCBL", b"ATCBG", b"ATCD")
_MOVES = {(1, 0), (255, 0), (0, 1), (0, 255)}


class Base:
    def __init__(self) -> None:
        self.stage = "clock"
        self.last_ms: int | None = None
        self.moving = False
        # What the app always sends next, by tag and argument.
        self.expected: list[tuple[bytes, set[int]]] = []
        self.previous: tuple[bytes, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.moving:
                raise ValueError("A motor was left running")
            self.expected, self.previous = [], None
            return b""
        if action == "disconnect":
            self.__init__()
            return b""
        if self.last_ms is not None and now_ms - self.last_ms < _GAP_MS:
            raise ValueError("The app waits 200 ms after every write and read")
        self.last_ms = now_ms if action in ("read", "write") else None
        if action == "read" and uuid == _FIRMWARE and self.stage == "firmware":
            self.stage = "subscribe"
            return b"V1.0.7"
        if action == "subscribe" and uuid == _NOTIFY and self.stage == "subscribe":
            self.stage = "ready"
            notify(_NOTIFY, b"ATR" + bytes(17))
            return b""
        if action == "write" and uuid == _WRITE:
            self._frame(data)
            return b""
        raise ValueError(f"Unexpected {action} on {uuid} while waiting for {self.stage}")

    def _frame(self, data: bytes) -> None:
        if len(data) != 20 or sum(data[:19]) & 0xFF != data[19]:
            raise ValueError("Bad frame length or sum")
        tag = next((tag for tag in _TAGS if data.startswith(tag)), None)
        if tag is None:
            raise ValueError("Unknown tag")
        arguments = data[len(tag) : 19]
        if self.stage == "clock":
            if tag != b"ATCD":
                raise ValueError("The clock is the app's first write")
            self.stage = "firmware"
        elif self.stage != "ready":
            raise ValueError("A command overtook the startup")
        size = {b"ATCD": 6, b"ATCBP": 2}.get(tag, 1)
        if any(arguments[size:]):
            raise ValueError("Nothing but zeros follows the arguments")
        if tag == b"ATCD":
            _, month, day, hour, minute, second = arguments[:6]
            if not (1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 60):
                raise ValueError("Impossible clock")
            return
        if tag == b"ATCBP":
            self._motor(arguments[0], arguments[1])
            return
        if self.moving:
            raise ValueError("A held motor is stopped before the next command")
        self._command(tag, arguments[0])

    def _motor(self, head: int, feet: int) -> None:
        if (head, feet) == (0, 0):
            self.moving = False
        elif (head, feet) in _MOVES and not self.moving:
            self.moving = True
        else:
            raise ValueError("One start frame per hold, one motor at a time")

    def _command(self, tag: bytes, value: int) -> None:
        if self.expected:
            next_tag, values = self.expected.pop(0)
            if tag != next_tag or value not in values:
                raise ValueError(f"The app sends {next_tag!r} here")
            if tag == b"ATCBGW" and self.previous != (b"ATCBG", int(value > 0)):
                raise ValueError("A timer keeps the massage off only without a wave")
        elif tag == b"ATCBGW":
            if self.previous != (b"ATCBG", 1) or not value:
                raise ValueError("A chosen wave follows massage on")
            self.expected = [(b"ATCBGH", {3}), (b"ATCBGF", {3})]
        elif tag == b"ATCBGT":
            if self.previous != (b"ATCBG", 0):
                raise ValueError("A timer follows massage off")
            self.expected = [
                (b"ATCBG", {0, 1}), (b"ATCBGW", {0, 1, 2, 3}), (b"ATCBGH", {0, 1, 2, 3}),
                (b"ATCBGF", {0, 1, 2, 3}),
            ]
        elif tag == b"ATCBH" and value and self.previous != (b"ATCBH", 0):
            raise ValueError("Auto mode 0 precedes every preset")
        elif tag == b"ATCBL" and value and self.previous != (b"ATCBL", 0):
            raise ValueError("Light off precedes light on")
        limits = {b"ATCBH": 4, b"ATCBL": 1, b"ATCBG": 1}
        if tag in (b"ATCBM", b"ATCBS"):
            if value != ord("A"):
                raise ValueError("The app has one favorite")
        elif value > limits.get(tag, 3) or tag == b"ATCBGT" and not value:
            raise ValueError("Unknown argument")
        self.previous = (tag, value)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe:
    return Recipe(Base(), lease_control="head_up", renew=(1200, 800))
