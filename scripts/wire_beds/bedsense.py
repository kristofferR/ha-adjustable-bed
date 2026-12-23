"""BedSense 1.8 (18), com.fenmenbielei.bedsense, round002 P1 C001-C079 and parser rules.

The app leaves C080's payload unassigned. Its write echoes can change the
indicators without any device reply. Services, initial slots, empty reads,
immediate notifications using the parser's memory and massage tokens, and
link loss are synthetic. No measured position, clock or alarm is reported.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_STOP = "000000d700"
_MOTION = {
    "0000039701": "123456789",
    "000004d6c3": "123456789",
    "00000116c0": "23459",
    "00000256c1": "23459",  # Head, or TYPE 9 lift.
    "00000d16c5": "123459",
    "00000e56c4": "123459",  # Waist / hip.
    "0000065702": "12345789",
    "00000796c2": "12345789",  # Leg, or TYPE 8 rise and fall.
    "00002b971f": "1",
    "00002cd6dd": "1",
}
_LIFT_CLICKS = {"00000116c0", "00000256c1"}  # C030/C031 reuse the TYPE 9 arrow bytes.
_PRESETS = {
    "000008d6c6": "1234579",  # Ordinary Flat. TYPE 6/8 use memory 5.
    "0000051703": "123456789",
    "0000091706": "123456789",
    "00000f9704": "1234579",
    "00002e571c": "68",
    "000028d71e": "45",
    "00002916de": "45",
    "0500e4c74a": "1245",
    "0000e7974a": "3",
    "0500e8c74f": "1",
    "0500e38688": "2345",
    "0500e6468b": "12345",
    "0500e5068a": "12345",
}
_MEMORY = {
    frame: (slot, operation)
    for slot, frames in enumerate(
        (
            ("00a00a2f07", "00af0a2af7", "00a10a2e97"),
            ("00b00be307", "00bf0be6f7", "00b10be297"),
            ("0050052b03", "005f052ef3", "0051052a93"),
            ("0090097b06", "009f097ef6", "0091097a96"),
            ("00f00fd304", "00ff0fd6f4", "00f10fd294"),
        ),
        1,
    )
    for operation, frame in zip(("save", "clear", "recall"), frames, strict=True)
}
# C052-C057, followed by the app's display tokens at successive levels.
_MASSAGE = {
    "000010d6cc": (1, 1),
    "000011170c": (1, -1),
    "000012570d": (2, 1),
    "00001396cd": (2, -1),
    "000014d70f": (3, 1),
    "00001516cf": (3, -1),
}
_LEVELS = {1: (0, 0x1E, 0x1F, 0x20), 2: (0, 0x21, 0x22, 0x23), 3: (0x24, 0x25, 0x26, 0x27)}
_CLICKS = {
    "00001656ce",
    "000017970e",
    "000018d70a",
    "00001cd6c9",  # C058-C061
    "00001916ca",
    "00001a56cb",
    "00001b970b",  # C062-C064
    "000000d814",  # C018 background tap, distinct from release
}
_QUERIES = {
    "default": ("1600097ec2", "1f0009aec0", "2800091f0e", "310009cec9", "3a0009bf0b"),
    "68": ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", "3a0009bf0b"),
    "7": ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3800039ecc"),
}
_EMPTY_MEMORY = "Save this memory position before recalling it"


@dataclass
class BedSense:
    layout: str
    services: tuple[str, ...]
    initial_m1: bool
    saved: set[int] = field(init=False)
    levels: dict[int, int] = field(default_factory=dict)
    subscribed_at: int | None = None
    subscriptions: int = 0
    reads: int = 0
    queries_seen: int = 0
    last_query_ms: int = 0
    motion: tuple[str, int] | None = None
    lost_while_held: bool = False
    cleared_m1: bool = False
    loss_deadline_ms = 1007  # The tap tries to release 1 s after its 7 ms write.

    def __post_init__(self) -> None:
        self.saved = {1} if self.initial_m1 else set()

    def _query(self, frame: str, now_ms: int, notify: Notify) -> None:
        group = "68" if self.layout in "68" else "7" if self.layout == "7" else "default"
        if self.queries_seen >= 5 or frame != _QUERIES[group][self.queries_seen]:
            raise ValueError("unexpected BedSense memory query for this layout or order")
        if (
            self.subscribed_at is None
            or self.reads != len(self.services)
            or now_ms < self.subscribed_at + 2000
            or now_ms - self.last_query_ms < 200
        ):
            raise ValueError("premature BedSense memory query")
        self.last_query_ms = now_ms
        self.queries_seen += 1
        if self.queries_seen == 3 and 1 in self.saved:
            # The default M1 query has no n association. The independent 00 AA
            # indicator works without an armed parser state.
            notify(_FFE1, b"\x00\xaa")

    def _control(self, frame: str, now_ms: int, notify: Notify) -> None:
        if frame == _STOP:
            self.motion = None
        elif self.motion is not None:
            raise ValueError("BedSense motion requires release before another control")
        elif self.layout in _MOTION.get(frame, ""):
            self.motion = frame, now_ms
        elif frame in _MEMORY:
            slot, operation = _MEMORY[frame]
            if operation == "save":
                self.saved.add(slot)
            elif operation == "clear":
                if slot == 5 and self.layout in "68":
                    raise ValueError("BedSense Flat memory has no clear control")
                if slot == 1:
                    self.cleared_m1 = slot in self.saved
                self.saved.discard(slot)
            elif slot <= 2 and slot not in self.saved:
                raise ValueError("BedSense sent M1/M2 recall before saving the slot")
        elif frame in _MASSAGE:
            zone, delta = _MASSAGE[frame]
            tokens = _LEVELS[zone]
            level = max(0, min(len(tokens) - 1, self.levels.get(zone, 0) + delta))
            self.levels[zone] = level
            notify(_FFE1, bytes((zone, tokens[level])))
        elif frame not in _CLICKS and self.layout not in _PRESETS.get(frame, ""):
            raise ValueError(f"unsupported BedSense control {frame} on layout {self.layout}")

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        index = {"subscribe": self.subscriptions, "read": self.reads}.get(action)
        if index is not None and (
            index >= len(self.services) or self.services[index] != service_uuid
        ):
            raise ValueError(f"expected each BedSense FFE1 {action} in order")
        if action == "write" and service_uuid != self.services[-1]:
            raise ValueError("BedSense writes must use the last FFE1")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_while_held = self.motion is not None
            self.motion = self.subscribed_at = None
            self.subscriptions = self.reads = self.queries_seen = 0
        elif action == "before":
            if self.queries_seen != 5:
                raise ValueError("BedSense startup omitted memory queries")
            if self.motion is not None:
                frame, at = self.motion
                # Only the one-shot RISE/DECLINE buttons return at delivery.
                if self.layout != "9" or frame not in _LIFT_CLICKS or at != now_ms:
                    raise ValueError("BedSense movement ended without D7 00 release")
                self.motion = None
        elif uuid != _FFE1:
            raise ValueError("BedSense commands require FFE1")
        elif action == "subscribe":
            self.subscribed_at = now_ms
            self.subscriptions += 1
        elif (
            action == "read"
            and self.subscriptions == len(self.services)
            and self.subscribed_at is not None
            and now_ms >= self.subscribed_at + 200
        ):
            self.reads += 1
        elif action == "write" and len(data) == 11:
            if data[:6] == b"\xff\xff\xff\xff\x03\x00":
                self._query(data[6:].hex(), now_ms, notify)
            elif data[:6] == b"\xff\xff\xff\xff\x05\x00" and self.queries_seen == 5:
                self._control(data[6:].hex(), now_ms, notify)
            else:
                raise ValueError("invalid BedSense command header or startup order")
        else:
            raise ValueError("unexpected BedSense GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_while_held
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "BedSense is disconnected")
        ):
            return "The simulated link was gone when the held arrow tried to release."
        if error != "ValueError":
            return None
        if declared:
            if detail == _EMPTY_MEMORY and (
                (name == "memory_recall_1" and not self.initial_m1)
                or (name == "memory_recall_1:cleared" and self.cleared_m1)
            ):
                return "The app sends no M1 recall for an empty slot."
            return None
        if name in {"feet_up", "feet_down"} and detail == "BedSense has no separate feet control":
            return "The app offers no distinct feet control on any TYPE."
        if (
            name == "preset_anti_snore"
            and self.layout in "68"
            and detail == "This bed model has Flat instead of Anti-snore"
        ):
            return "TYPE 6/8 use slot 5 for Flat."
        if detail == f"This bed model does not offer {name}":
            if name in {"head_up", "head_down"} and self.layout not in "2345":
                return "This TYPE has no head-labelled axis. TYPE 9 offers Lift separately."
            if name in {"legs_up", "legs_down"} and self.layout in "68":
                return "TYPE 6/8 have no leg-labelled axis. TYPE 8 offers Rise and Fall separately."
        return None


def _auto(name: str) -> str:
    for marker, layout in (("JQ-D", "2"), ("JQ", "1"), ("NQ", "1"), ("IQ", "4"), ("LQ", "5")):
        if marker in name:
            return layout
    if "KQ" in name and "H" not in name:
        return "6"
    if "MQ" in name or "UPS" in name:
        return "7"
    if "S4-2" in name:
        return "9"
    return "8" if "H" in name and "S4" not in name else "3"


def build(route: Route) -> Recipe | None:
    services = tuple(s for s, chars in route.layout.get("services", {}).items() if _FFE1 in chars)
    props = route.layout.get("properties", {})
    flags = set(props.get(_FFE1, props.get("*", ("read", "notify", "write-without-response"))))
    if (
        route.bed_type != "bedsense"
        or not services
        or (len(services) > 1 and not route.layout.get("service_scoped"))
        or not {"read", "notify"} <= flags
        or not flags.intersection({"write", "write-without-response"})
    ):
        return None
    variant = route.variant or "auto"
    if variant == "auto":
        layout = _auto(route.entry_data.get("ble_device_name", ""))
    elif not variant.startswith("bedsense_") or (layout := variant[9:]) not in tuple("123456789"):
        return None

    extra = {
        "memory_recall_1:cleared": method("preset_memory", 1),
        "memory_save_1": method("program_memory", 1),
        "memory_recall_1:saved": method("preset_memory", 1),
        "massage_timer_cancel": method("set_massage_timer", 0),
    }
    if len(services) > 1:
        extra.update(
            {
                "probe:background_tap": method("execute_action", "background_tap"),
                "fault:link_loss": method("move_back_up"),
                "after_reconnect:recall": method("preset_memory", 1),
                "after_reconnect:back_up": method("move_back_up"),
            }
        )
    return Recipe(
        BedSense(layout, services, route.receiver_options.get("m1_saved", False)),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=300,
    )
