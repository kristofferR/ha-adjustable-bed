"""BedSense 1.8 (18), com.fenmenbielei.bedsense, accepted round002 report.

C001–C079 and the repaired TYPE matrix describe the FFE1 protocol. C080
has no assigned payload. The report distinguishes the app's local write
echoes from unknown hardware query replies and finds no measured positions,
clock or alarm. The empty initial read, empty slots and command effects below
are synthetic. The receiver checks writes without supplying undocumented replies.
"""

from dataclasses import dataclass, field

from scripts import wire_calls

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
_MASSAGE = {
    "000010d6cc": ("head", 1),
    "000011170c": ("head", -1),
    "000012570d": ("foot", 1),
    "00001396cd": ("foot", -1),
    "000014d70f": ("wave", 1),
    "00001516cf": ("wave", -1),
}
_MASSAGE_TIMERS = {"00001656ce": 10, "000017970e": 20, "000018d70a": 30, "00001cd6c9": 0}
_LIGHT_TIMERS = {"00001916ca": 10, "00001a56cb": 480, "00001b970b": 600}
_QUERIES = {
    "default": ("1600097ec2", "1f0009aec0", "2800091f0e", "310009cec9", "3a0009bf0b"),
    "68": ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", "3a0009bf0b"),
    "7": ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3800039ecc"),
}
_EMPTY_MEMORY = "Save this memory position before recalling it"


@dataclass
class BedSense:
    layout: str
    subscribed_at: int | None = None
    read: bool = False
    queries_seen: int = 0
    last_query_ms: int = 0
    motion: str | None = None
    saved: set[int] = field(default_factory=set)
    recalled_slot: int | None = None
    selected_preset: str | None = None
    massage_steps: dict[str, int] = field(default_factory=dict)
    massage_minutes: int = 0
    light_minutes: int = 0

    def _query(self, frame: str, now_ms: int) -> None:
        group = self.layout if self.layout == "7" else "68" if self.layout in "68" else "default"
        frames = _QUERIES[group]
        if self.queries_seen >= len(frames) or frame != frames[self.queries_seen]:
            raise ValueError("unexpected BedSense memory query for this layout or order")
        if self.subscribed_at is None or not self.read or now_ms < self.subscribed_at + 2000:
            raise ValueError("BedSense queried memory before startup")
        if self.queries_seen and now_ms - self.last_query_ms < 200:
            raise ValueError("BedSense memory queries were sent too close together")
        self.last_query_ms = now_ms
        self.queries_seen += 1

    def _control(self, frame: str) -> None:
        if frame == _STOP:
            self.motion = None
            return
        if self.motion is not None:
            raise ValueError("BedSense motion needs a release before another control")
        if self.layout in _MOTION.get(frame, ""):
            self.motion = frame
        elif self.layout in _PRESETS.get(frame, ""):
            self.selected_preset = frame
        elif frame in _MEMORY:
            slot, operation = _MEMORY[frame]
            if operation == "save":
                self.saved.add(slot)
            elif operation == "clear":
                if slot == 5 and self.layout in "68":
                    raise ValueError("BedSense Flat memory has no clear control")
                self.saved.discard(slot)
            elif slot in self.saved:
                self.recalled_slot = slot
            elif slot <= 2:
                raise ValueError("BedSense sent M1/M2 recall before saving the slot")
            else:
                # TYPE 6/8 always send the Flat recall. Other preset slots can
                # receive a stored recall from an inaccurate app indicator.
                self.recalled_slot = None
        elif frame in _MASSAGE:
            zone, delta = _MASSAGE[frame]
            self.massage_steps[zone] = max(0, self.massage_steps.get(zone, 0) + delta)
        elif frame in _MASSAGE_TIMERS:
            self.massage_minutes = _MASSAGE_TIMERS[frame]
        elif frame in _LIGHT_TIMERS:
            self.light_minutes = _LIGHT_TIMERS[frame]
        elif frame != "000000d814":  # C018 has no verified physical meaning.
            raise ValueError(f"unsupported BedSense control {frame} on layout {self.layout}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in {"before", "disconnect"}:
            if self.queries_seen != 5:
                raise ValueError("BedSense startup omitted memory queries")
            if self.motion is not None and not (self.layout == "9" and self.motion in _LIFT_CLICKS):
                raise ValueError("BedSense movement ended without D7 00 release")
            self.motion = None
        elif uuid != _FFE1:
            raise ValueError("BedSense commands require FFE1")
        elif action == "subscribe" and self.subscribed_at is None:
            self.subscribed_at = now_ms
        elif (
            action == "read"
            and self.subscribed_at is not None
            and now_ms - self.subscribed_at >= 200
        ):
            self.read = True
        elif action == "write" and len(data) == 11:
            frame = data[6:].hex()
            if data[:6] == b"\xff\xff\xff\xff\x03\x00":
                self._query(frame, now_ms)
            elif data[:6] == b"\xff\xff\xff\xff\x05\x00" and self.queries_seen == 5:
                self._control(frame)
            else:
                raise ValueError("invalid BedSense command header or startup order")
        else:
            raise ValueError("unexpected BedSense GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ValueError":
            return None
        if (
            declared
            and name in {"memory_recall_1", "memory_recall_1:cleared"}
            and detail == _EMPTY_MEMORY
        ):
            return "The app sends no M1 recall for an empty slot."
        if declared:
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


def build(route: Route) -> Recipe | None:
    if route.bed_type != "bedsense":
        return None
    variant = route.variant or "auto"
    if variant == "auto":
        # The original auto and property cases have an unmatched BLE name.
        layout = "3"
    elif not variant.startswith("bedsense_") or (layout := variant[9:]) not in tuple("123456789"):
        return None
    return Recipe(
        BedSense(layout),
        renew=(1200, 800),
        extra={
            "memory_recall_1:saved": wire_calls.steps(
                wire_calls.method("program_memory", 1),
                wire_calls.method("preset_memory", 1),
            ),
            "memory_clear_1:after_recall": wire_calls.press("bedsense_clear_m1"),
            "memory_recall_1:cleared": wire_calls.method("preset_memory", 1),
            "massage_timer_cancel": wire_calls.method("set_massage_timer", 0),
        },
    )
