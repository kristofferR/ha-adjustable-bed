"""Synthetic first-service receiver for 智能床遥控器 1.0.6.

Only the reported command bytes and alarm replies are modeled. The startup has
no application reply and movement has no position feedback. The alarm reply's
arrival on the second subscribed characteristic is synthetic.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

BED_TYPES = ("richmat_classic_apps",)
STARTUP = "6e02010071"
STOP = "6e01006edd"
ALARM_ON = "6e07010177"
ALARM_OFF = "6e07010278"
MOVEMENT = {
    "back_up": "6e01002493",
    "back_down": "6e01002594",
    "legs_up": "6e01002695",
    "legs_down": "6e01002796",
}
PRESETS = {
    "flat": "6e010031a0",
    "zero_g": "6e010045b4",
    "anti_snore": "6e010046b5",
    "recall_1": "6e01002e9d",
    "recall_2": "6e01002f9e",
    "save_1": "6e01002b9a",
    "save_2": "6e01002c9b",
}
LAYOUT_KEYS = {
    "bed_0": {"long_zero_g": "6e010066d5", "long_anti_snore": "6e010069d8"},
    "bed_1": {"recall_3": "6e0100309f", "save_3": "6e01002d9c"},
    "bed_2": {},
}


class BlbmBed:
    def __init__(self, layout: str, tx: str, rx: tuple[str, str]) -> None:
        self.tx = tx
        self.rx = rx
        self.keys = {*MOVEMENT.values(), *PRESETS.values(), *LAYOUT_KEYS[layout].values()}
        self.subscribed: set[str] = set()
        self.greetings = 0
        self.pressed: str | None = None
        self.low: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "subscribe" and uuid in self.rx:
            self.subscribed.add(uuid)
        elif action == "unsubscribe" and uuid in self.rx:
            self.subscribed.discard(uuid)
        elif action == "write" and uuid == self.tx:
            self._write(data, now_ms, notify)
        elif action == "disconnect":
            self.subscribed.clear()
            self.greetings = 0
            self.pressed = None
            self.low = None
        else:
            raise ValueError("operation on the wrong characteristic")
        return b""

    def _write(self, frame: bytes, now_ms: int, notify: Notify) -> None:
        data = frame.hex()
        if self.greetings < 2:
            if data != STARTUP or self.subscribed != set(self.rx):
                raise ValueError("subscribe and send both startups on the selected writer first")
            self.greetings += 1
        elif data == STOP:
            self.pressed = None
        elif data in self.keys:
            if self.pressed and self.pressed != data:
                raise ValueError("new button before the previous release")
            self.pressed = data
        elif len(frame) == 5 and frame[0] == 0x6E and sum(frame[:4]) & 255 == frame[4]:
            self._alarm(frame, now_ms, notify)
        else:
            raise ValueError(f"unknown layout frame: {data}")

    def _alarm(self, frame: bytes, now_ms: int, notify: Notify) -> None:
        _, group, arg, qualifier, _ = frame
        if group == 5 and qualifier == 0 and self.low is None:
            self.low = (arg, now_ms)
            return
        if group != 6 or self.low is None:
            raise ValueError("alarm high without alarm low")
        low, started = self.low
        self.low = None
        if now_ms - started != 50:
            raise ValueError("alarm writes must be spaced 50 ms apart")
        if qualifier == 0 and not (arg or low):
            reply = ALARM_OFF
        elif qualifier == 0x85 and (arg or low):
            reply = ALARM_ON
        else:
            raise ValueError("unknown alarm qualifier")
        notify(self.rx[-1], bytes.fromhex(reply))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant != "blbm":
        return None
    layout = str(route.entry_data["product_type"])
    _, notify, tx, indicate, _ = next(iter(route.layout["services"].values()))
    return Recipe(
        BlbmBed(layout, tx, (notify, indicate)),
        connect=("async_on_connect",),
        renew=(1200, 800),
        timed_lease=True,
        extra={
            f"alarm:{name}": method(
                "configure_alarm",
                {"alarm": {"enabled": enabled, "hour": 7, "minute": 30,
                           "weekdays": [], "record_identity": None,
                           "reference_time": "local_start"}},
            )
            for name, enabled in (("on", True), ("off", False))
        },
    )
