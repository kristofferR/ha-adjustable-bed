"""Rize Home 1.1.2 (12), com.okin.rize, row163 P1.

The command and parser vectors and REPAIR-NOTES (R163-A1 through A3)
distinguish Remedy III and Contempo IV. Initial massage reports come from
the parser examples. One relative change per press, saturating mode and level steps, timer
cycling, state retained over link loss, malformed startup notifications and
replies at write completion are synthetic. There is no position, clock, alarm
or command acknowledgement.
"""

from scripts.wire_calls import cover, method, press, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_QUERY = bytes.fromhex("00b0")
_STOPS = {bytes.fromhex("050200000000"), bytes.fromhex("05020000000300")}
_MOTORS = {
    bytes.fromhex(frame)
    for frame in (
        "050200000001",
        "050200000002",
        "050200000004",
        "050200000008",
        "050200000010",
        "050200000020",
        "050200000040",
        "050200000080",
        "050240000000",
        "050280000000",
    )
}
_PRESETS = {
    bytes.fromhex(frame)
    for frame in (
        "050200004000",
        "050200001000",
        "050200008000",
        "050208000000",
        "050200010000",
        "050200002000",
    )
}
_RESET = bytes.fromhex("050208001000")
_LIGHT_AND_MOTION_SENSOR = {
    bytes.fromhex(frame) for frame in ("050200020000", "05020002100000", "05020002800000")
}
_LEVELS = {
    bytes.fromhex("050200000c0000"): (1, 1),
    bytes.fromhex("05020180000000"): (-1, -1),
    bytes.fromhex("05020000080000"): (1, 0),
    bytes.fromhex("05020080000000"): (-1, 0),
    bytes.fromhex("05020000040000"): (0, 1),
    bytes.fromhex("05020100000000"): (0, -1),
}
_ON = bytes.fromhex("05020008000000")
_OFF = bytes.fromhex("05020200000000")
_TOGGLE = bytes.fromhex("05020000010000")
_TIMER = bytes.fromhex("05020000020000")
_MODE = bytes.fromhex("05021000000000")


class _Receiver:
    loss_deadline_ms = 207  # The injected loss interrupts the second 200 ms refresh.

    def __init__(self, *, contempo: bool, initial: bytes, noise: tuple[bytes, ...]) -> None:
        self.contempo = contempo
        self.report = bytearray(initial)
        self.noise = noise
        self.subscribed = False
        self.queried = False
        self.last = b""
        self.last_ms = 0
        self.repeats = 0
        self.release_left = 0
        self.lost_motion = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_motion = self.last in _MOTORS and self.release_left == 3
            self.subscribed = self.queried = False
            self.last = b""
            self.release_left = 0
        elif action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.release_left:
                raise ValueError(
                    "Rize Home movement crossed a command boundary without its STOP burst"
                )
            if not self.queried:
                raise ValueError("Missing Rize Home startup massage query")
            self.last = b""
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms, notify)
            self.last, self.last_ms = data, now_ms
        else:
            raise ValueError(f"Unexpected Rize Home GATT operation {action} {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        repeat = data == self.last
        self.repeats = self.repeats + 1 if repeat else 1
        if self.release_left:
            if data in _STOPS:
                if self.release_left < 3 and (not repeat or now_ms - self.last_ms != 200):
                    raise ValueError("Rize Home STOP changed source or cadence")
                self.release_left -= 1
                return
            if self.release_left < 3 or not repeat or now_ms - self.last_ms != 200:
                raise ValueError("Rize Home requires the same key every 200 ms until STOP")
        if data == _QUERY:
            for packet in self.noise:
                notify(_RX, packet)
            self.noise = ()
            self.queried = True
            notify(_RX, bytes(self.report))
        elif not self.queried:
            raise ValueError("Rize Home control before startup query")
        elif data in _MOTORS or data == _RESET or (data in _PRESETS and self.repeats > 3):
            # Voice recalls can end after three writes without a release.
            # Longer preset holds use the button path, including programming.
            self.release_left = 3
        elif data in _STOPS or data in _PRESETS or data in _LIGHT_AND_MOTION_SENSOR:
            return
        elif not repeat:
            self._massage(data)

    def _massage(self, data: bytes) -> None:
        # The common voice dispatcher can reach both single and combined
        # intensity keys on either page. Only Contempo has the mode key.
        if data in _LEVELS:
            for offset, change in enumerate(_LEVELS[data], 7):
                step = change if self.contempo else 2 * change
                self.report[offset] = min(255, max(0, self.report[offset] + step))
        elif self.contempo and data == _MODE:
            self.report[6] = min(255, self.report[6] + 1)
        elif data in (_ON, _OFF, _TOGGLE, _TIMER):
            seconds = int.from_bytes(self.report[4:6], "big")
            index = self.report[4] // 2 if self.contempo else (seconds + 599) // 600
            if data == _TIMER:
                index = index % 3 + 1
            else:
                index = int(data == _ON or data == _TOGGLE and not index)
            if self.contempo:
                self.report[4] = 2 * index
            else:
                self.report[4:6] = (600 * index).to_bytes(2, "big")
        else:
            raise ValueError(f"Unknown Rize Home frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_motion
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Rize Home BLE session changed or disconnected"
        ):
            return "The link dropped during refresh. Cleanup cannot use the retired writer."
        if declared or error != "ValueError":
            return None
        if (
            self.contempo
            and name == "memory_program_1"
            and detail == "This Rize Home product cannot program that preset"
        ):
            return "Contempo IV programs Leisure, Zero Gravity and Anti Snore only."
        if detail != "Control is not available on this Rize Home route":
            return None
        if self.contempo:
            if name in ("memory_recall_1", "preset_reading"):
                return "Reading and Memory are voice-only recalls on Contempo IV."
            if name in ("massage_intensity_up", "massage_intensity_down"):
                return "Contempo IV has separate head and foot intensity buttons."
        elif name in ("head_up", "head_down"):
            return "The separate head tilt is absent from the Remedy III page."
        elif name in (
            "massage_head_up",
            "massage_head_down",
            "massage_foot_up",
            "massage_foot_down",
            "massage_mode_step",
        ):
            return "Remedy III has combined intensity and no mode selector."
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "rize_home"
        or route.variant not in (None, "auto", "remedy_iii", "contempo_iv")
        or _TX not in chars
        or _RX not in chars
        or "write-without-response" not in props.get(_TX, ())
        or not {"notify", "indicate"}.intersection(props.get(_RX, ()))
    ):
        return None
    contempo = route.variant == "contempo_iv"
    initial = bytes.fromhex(route.receiver_options.get("massage", "a50b0e000000000000"))
    if len(initial) != 9 or initial[:3] != b"\xa5\x0b\x0e":
        raise ValueError("Invalid initial Rize Home massage report")
    saves = ("leisure", "zero_g", "anti_snore")
    if not contempo:
        saves += ("reading", "memory")
    return Recipe(
        _Receiver(
            contempo=contempo,
            initial=initial,
            noise=tuple(bytes.fromhex(frame) for frame in route.receiver_options.get("noise", ())),
        ),
        lease_control="head_up",
        renew=(1200, 800),
        # Voice actions leave the source set to speech. Restore the actual
        # button branch for motor holds, six-second saves and intensity polls.
        lease_setup=set_value("select", "rize_home_source", "button"),
        loss_after_ms=203,
        extra={
            **{f"save:{key}": press(f"rize_home_save_{key}") for key in saves},
            "massage:start": method("massage_toggle"),
            "massage:foot": steps(
                press("rize_home_voice_massage_foot_up"), press("rize_home_query")
            ),
            "source:button": set_value("select", "rize_home_source", "button"),
            "massage:poll": method(
                "hold_control", "massage_head_up" if contempo else "massage_up", 2200
            ),
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:move": cover("back", "open"),
            "session:unsubscribe": method("stop_notify"),
        },
    )
