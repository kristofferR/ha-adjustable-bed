"""MOTECK TBA5, com.moteck.TBA5MTK 1.0.2, repaired A72 P1 and recheck, and
SIGMA BK, com.moteck.TBA5SB 1.0.1, A321 P1 and recheck.

M01-M06 and H01/N01 supply the live arrows and adapter exchange. A321
V01-V13 repeat them, and its buttons unlock only after the exchange. The
corrected rename matcher is unused. A150-A154 independently show the same
UART roles, challenge and checksum. Only the adapters require the reply
before motion in these HA sessions. Properties, identity, exact delivery
cadence and link loss are synthetic. There is no position, ACK or STOP frame.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_REQUEST = bytes.fromhex("b0020101b4")
_NO_MOTOR = "Contract Test Bed does not support this motor."
_LOST = "The bed is not connected. Check that it is powered on and in range, then try again."


def has_uart(route: Route) -> bool:
    chars = route.layout.get("services", {}).get(SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify"))
    return (
        chars.count(RX) == chars.count(TX) == 1
        and bool({"write", "write-without-response"}.intersection(props.get(RX, default)))
        and "notify" in props.get(TX, default)
    )


def checked(body: bytes) -> bytes:
    return body + bytes([sum(body) & 0xFF])


class Uart:
    """One subscription, one requested identity and one key stream at a time."""

    group = 0xC0
    release: int | None = None

    def __init__(self, identity: bytes | None, intervals: dict[int, int]) -> None:
        if identity is not None and len(identity) != 6:
            raise ValueError("expected six identity octets")
        self.identity = identity
        self.intervals = intervals
        self.subscribed = self.recognized = False
        self.held: int | None = None
        self.last_ms = 0
        self.lost_key: int | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != SERVICE:
            raise ValueError("wrong UART service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.release is not None and self.held is not None:
                raise ValueError("missing key release before the next command")
            # For a stream without a release frame the previous gesture ended in silence.
            self.held = None
        elif action == "disconnect":
            self.lost_key = None
            if self.held is not None and 0 <= now_ms - self.last_ms < self.intervals[self.held]:
                self.lost_key = self.held
            self.held = None
            self.subscribed = self.recognized = False
        elif action == "subscribe" and uuid == TX and not self.subscribed:
            self.subscribed = True
            notify(TX, _REQUEST)
        elif action == "write" and uuid == RX and self.subscribed:
            if data.startswith(b"\xb1"):
                if (
                    self.recognized
                    or self.identity is None
                    or data != checked(b"\xb1\x07\x00" + self.identity)
                ):
                    raise ValueError("unexpected UART identity reply")
                self.recognized = True
                self.identified(notify)
            else:
                self._control(data, now_ms, notify)
        else:
            raise ValueError("expected TX subscription before RX writes")
        return b""

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) != 8
            or data[:5] != bytes((0xB0, 5, 0x10, 0, self.group))
            or data != checked(data[:-1])
        ):
            raise ValueError("invalid UART control frame")
        key = int.from_bytes(data[5:7], "little")
        if key == self.release:
            self.held = None
            return
        if key not in self.intervals:
            raise ValueError("unknown key for this layout")
        if self.held is not None and (
            self.held != key or now_ms - self.last_ms != self.intervals[key]
        ):
            raise ValueError("expected a refresh of the same key at the selected cadence")
        self.pressed(key, now_ms, notify)
        self.held, self.last_ms = key, now_ms

    def identified(self, notify: Notify) -> None:
        """Only profiles with a receive parser supply additional notifications."""

    def pressed(self, key: int, now_ms: int, notify: Notify) -> None:
        """Handle a delivered initial press or refresh."""

    def lost_hold(self, key: int, name: str, error: str, detail: str) -> bool:
        return self.lost_key == key and (name, error, detail) == (
            "fault:link_loss",
            "BedNotConnectedError",
            _LOST,
        )


class Adapter(Uart):
    def __init__(
        self, route: Route, keys: set[int], interval: int, back_down: int, absent: set[str]
    ) -> None:
        address = bytes.fromhex(route.receiver_options.get("adapter", "021122334455"))
        super().__init__(address, dict.fromkeys(keys, interval))
        self.absent = absent
        self.back_down = back_down
        self.loss_deadline_ms = 2 * interval

    def pressed(self, key: int, now_ms: int, notify: Notify) -> None:
        if not self.recognized:
            raise ValueError("adapter control before address exchange")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in self.absent
            and (error, detail) == ("ServiceValidationError", _NO_MOTOR)
        ):
            return "The selected adapter layout has no such control."
        if declared and self.lost_hold(self.back_down, name, error, detail):
            return "The next back refresh found the original adapter link gone."
        return None


def adapter_recipe(
    route: Route, keys: set[int], interval: int, back_down: int, absent: set[str]
) -> Recipe:
    return Recipe(
        Adapter(route, keys, interval, back_down, absent),
        renew=(1200, 800),
        observe_after_notify=("adapter_reply_submitted",),
        observe_after=dict.fromkeys(
            ("back_up", "fault:link_loss", "after_reconnect:back"), ("adapter_reply_submitted",)
        ),
        loss_after_ms=interval + 35,
        extra={
            "fault:link_loss": method("hold_control", "back_down", 1000),
            "after_reconnect:back": method("hold_control", "back_up", 500),
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "moteck_tba5" or route.variant is not None or not has_uart(route):
        return None
    motors = route.entry_data.get("motor_count", 2)
    if type(motors) is not int:
        return None
    if motors == 1:
        return adapter_recipe(route, {1, 2}, 80, 2, {"legs_up", "legs_down"})
    if motors == 2:
        return adapter_recipe(route, {1, 2, 4, 8}, 80, 2, set())
    return None
