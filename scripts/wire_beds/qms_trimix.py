"""Adjustable bed 8.0 (8), com.wnhz.shidaodianqi, A136 P1.

The seven layouts use signed literals on the last FFE1 found. Services,
ATT mode, initial memory, echoes and bar samples are synthetic. The app
parses these callback values but establishes no physical replies or angles.
Its D8 14 background tap has unknown effects and cannot release a gesture.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_TYPES = {f"qms_trimix_{kind}": kind for kind in (1, 2, 4, 5, 6, 7, 8)}
_KQ = (6, 8)

# Signed FFE1 literals after FF FF FF FF. There is no sixth query.
_STANDARD = "03001600097ec2 03001f0009aec0 03002800091f0e 0300310009cec9 03003a0009bf0b"
_ALTERNATE = "03001400035f05 03001c0003dec7 03002400035f0a 03002c0003dec8 03003a0009bf0b"
_UPS = "03001800039f06 03002000031ecb 03002800039f09 03003000031f0e 03003800039ecc"
_RELEASE = "0500000000d700"
_SAVE = ("050000a00a2f07", "050000b00be307", "05000050052b03", "05000090097b06", "050000f00fd304")
_CLEAR = ("050000af0a2af7", "050000bf0be6f7", "0500005f052ef3", "0500009f097ef6", "050000ff0fd6f4")
_RECALL_M2 = "050000b10be297"
_STEPS = (
    "0500000010d6cc",
    "0500000011170c",
    "0500000012570d",
    "050000001396cd",
    "0500000014d70f",
    "050000001516cf",
)
_BARS = (
    ("0100", "011e", "011f", "0120"),
    ("0200", "0221", "0222", "0223"),
    ("0324", "0325", "0326", "0327"),
)
_TIMER_OFF = "050000001cd6c9"


class TrimixReceiver:
    """One subscription and read per match, then the model's query sequence."""

    def __init__(self, kind: int, services: tuple[str, ...]) -> None:
        self.kind = kind
        self.services = services
        self.queries = (_ALTERNATE if kind in _KQ else _UPS if kind == 7 else _STANDARD).split()
        self.subscribed_at: int | None = None
        self.subscriptions = self.reads = self.query = 0
        self.next_query_ms = 0
        self.held = False
        self.saved: set[int] = set()
        self.levels = [1, 0, 0]

        self.motors = {"05000000039701", "0500000004d6c3"}  # Back
        self.taps = {
            "05000000051703",
            "05000051052a93",  # TV
            "05000000091706",
            "05000091097a96",  # Zero gravity
            "050000f10fd294",  # Custom anti-snore or alternate flat
            "050000001656ce",
            "0500000017970e",
            "0500000018d70a",  # Massage
            "050000001916ca",
            "050000001a56cb",
            "050000001b970b",  # Light
        }
        if kind != 6:  # TYPE 8 labels these Rise and Fall.
            self.motors.update(("05000000065702", "050000000796c2"))
        if kind in (1, 2, 4, 5):
            self.motors.update(("050000000d16c5", "050000000e56c4"))
            self.taps.update(("05000500e4c74a", "05000500e6468b", "05000500e5068a"))
            if kind == 1:
                self.motors.update(("050000002b971f", "050000002cd6dd"))
                self.taps.add("05000500e8c74f")
            else:
                self.motors.update(("050000000116c0", "050000000256c1"))
                self.taps.add("05000500e38688")
        if kind in (4, 5):
            self.taps.update(("0500000028d71e", "050000002916de"))
        if kind in _KQ:
            self.taps.add("050000002e571c")
        else:
            self.taps.update(("0500000008d6c6", "050000000f9704"))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed_at = None
            self.subscriptions = self.reads = self.query = 0
            self.held = False
        elif action == "before":
            if self.held or self.query != len(self.queries):
                raise ValueError("unfinished Trimix gesture or setup at command boundary")
        else:
            if len(self.services) != 1:
                raise ValueError("ambiguous Trimix characteristic")
            return self.respond_gatt(action, self.services[0], uuid, data, now_ms, notify)
        return b""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if uuid != _FFE1:
            raise ValueError("unexpected Trimix characteristic")
        if action == "subscribe" and self.subscriptions < len(self.services):
            if service != self.services[self.subscriptions]:
                raise ValueError("wrong FFE1 subscription order")
            self.subscriptions += 1
            self.subscribed_at = now_ms
            self.next_query_ms = now_ms + 2000
            return b""
        if self.subscriptions != len(self.services) or self.subscribed_at is None:
            raise ValueError("missing Trimix subscription")
        if action == "read" and self.reads < len(self.services):
            if service != self.services[self.reads] or now_ms - self.subscribed_at < 200:
                raise ValueError("unexpected Trimix read")
            self.reads += 1
            return bytes.fromhex("ffffffff" + (_SAVE[0] if 1 in self.saved else _CLEAR[0]))
        if (
            action != "write"
            or service != self.services[-1]
            or self.reads != len(self.services)
            or data[:4] != b"\xff" * 4
        ):
            raise ValueError("expected Trimix write on last FFE1 after reads")
        frame = data[4:].hex()
        if self.query < len(self.queries):
            if frame != self.queries[self.query] or now_ms < self.next_query_ms:
                raise ValueError(f"invalid Trimix query {self.query + 1}")
            self.query += 1
            self.next_query_ms = now_ms + 200
            if self.query == 3:
                # Echo the actual request, including the standard 28 (the M1 parser looks for 1F).
                notify(_FFE1, data)
        else:
            self._control(frame, data, notify)
        return b""

    def _control(self, frame: str, data: bytes, notify: Notify) -> None:
        if frame == _RELEASE:
            self.held = False
        elif self.held:
            raise ValueError("Trimix requires release before another control")
        elif frame in self.motors:
            self.held = True
        elif frame in _SAVE:
            self.saved.add(_SAVE.index(frame) + 1)
            notify(_FFE1, data)
        elif frame in _CLEAR and (frame != _CLEAR[4] or self.kind not in _KQ):
            self.saved.discard(_CLEAR.index(frame) + 1)
            notify(_FFE1, data)
        elif frame == _RECALL_M2:
            if 2 not in self.saved:
                raise ValueError("unsaved Trimix M2 recall")
        elif frame in _STEPS:
            zone, down = divmod(_STEPS.index(frame), 2)
            level = max(0, min(3, self.levels[zone] + (-1 if down else 1)))
            self.levels[zone] = level
            notify(_FFE1, bytes.fromhex(_BARS[zone][level]))
        elif frame == _TIMER_OFF:
            self.levels = [0, 0, 0]
            notify(_FFE1, data)
        elif frame not in self.taps:
            raise ValueError(f"unexpected Trimix TYPE {self.kind} frame {frame}")
        elif frame.startswith("050005"):
            notify(_FFE1, data)  # Circulation buttons have their own callback patterns.

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                name == "memory:recall_cleared_m2"
                and 2 not in self.saved
                and error == "ValueError"
                and detail == "Save this memory position before recalling it"
            ):
                return "The M2 short press needs a saved position. This slot was cleared."
            return None
        if (
            name == "memory_recall_1"
            and error == "ServiceValidationError"
            and detail
            == "The Adjustable bed app (QMS / Tri-mix) can save and clear Memory 1. "
            "It does not send a recall command for this slot."
        ):
            return "A136 sets the M1 value on short release without submitting a write."
        if error != "ValueError":
            return None
        if name in ("feet_up", "feet_down") and detail == "BedSense has no separate feet control":
            return "The app has no independent feet axis."
        if (
            name in ("head_up", "head_down")
            and self.kind not in (2, 4, 5)
            or name in ("legs_up", "legs_down")
            and self.kind in _KQ
        ) and detail == f"This bed model does not offer {name}":
            return f"A136 TYPE {self.kind} has no {name} control."
        if (
            name == "preset_anti_snore"
            and self.kind in _KQ
            and detail == "This bed model has Flat instead of Anti-snore"
        ):
            return "TYPE 6 and 8 use alternate Flat in place of Anti-snore."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "qms_trimix" or route.variant not in _TYPES:
        return None
    entry = route.entry_data
    if (
        entry.get("protocol_variant") != route.variant
        or not entry.get("address")
        or entry.get("qms_trimix_receiver") != entry["address"]
    ):
        return None
    services = tuple(s for s, chars in route.layout.get("services", {}).items() if _FFE1 in chars)
    props = route.layout.get("properties", {})
    if not services or not {"read", "notify", "write"} <= set(
        props.get(_FFE1, props.get("*", ("read", "notify", "write")))
    ):
        return None
    extra = {
        "memory:recall_cleared_m2": method("preset_memory", 2),
        "timer:massage_off": method("set_massage_timer", 0),
    }
    if _TYPES[route.variant] in (1, 2, 4, 5):
        extra["memory:factory_zero_g"] = method("preset_zero_g")
    if len(services) > 1:
        if not route.layout.get("service_scoped"):
            return None
        extra["fault:link_loss"] = method("move_back_up")
        extra["recovered:back_down"] = method("move_back_down")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        TrimixReceiver(_TYPES[route.variant], services),
        renew=(1250, 750),
        observe_after_notify=("memory_parser_n",),
        extra=extra,
        loss_after_ms=100 if len(services) > 1 else None,
    )
