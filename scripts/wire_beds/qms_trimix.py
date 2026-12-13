"""Adjustable bed (com.wnhz.shidaodianqi 8.0/8), frozen A136.

P1 and G1 establish the literal FFE1 writes and A1–A4 establish gesture,
slot and callback rules. FFE0 and acknowledged ATT are fixture choices.
The latch, saved flags and accessory settings model the app's controls.
Synthetic read/notify samples exercise signed callback predicates. The
report supplies no peripheral replies or position data. The anomalous
D8 14 background write has unresolved effects and is not an HA action.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
_TYPES = {f"qms_trimix_{kind}": kind for kind in (1, 2, 4, 5, 6, 7, 8)}
_STANDARD = frozenset((1, 2, 4, 5))
_KQ = frozenset((6, 8))

# A136 command table with the shared FF FF FF FF prefix omitted.
_QUERIES = {
    "standard": "03001600097ec2 03001f0009aec0 03002800091f0e 0300310009cec9 03003a0009bf0b",
    "kq": "03001400035f05 03001c0003dec7 03002400035f0a 03002c0003dec8 03003a0009bf0b",
    "ups": "03001800039f06 03002000031ecb 03002800039f09 03003000031f0e 03003800039ecc",
}
_BACK = "05000000039701 0500000004d6c3"
_HEAD = "050000000116c0 050000000256c1"
_HIP_OR_WAIST = "050000000d16c5 050000000e56c4"
_LEGS = "05000000065702 050000000796c2"
_BACK_AND_LEGS = "050000002b971f 050000002cd6dd"
_RELEASE = "0500000000d700"
_BACKGROUND = "0500000000d814"
_SAVE = ["050000a00a2f07", "050000b00be307", "05000050052b03", "05000090097b06", "050000f00fd304"]
_CLEAR = ["050000af0a2af7", "050000bf0be6f7", "0500005f052ef3", "0500009f097ef6", "050000ff0fd6f4"]
_RECALL_M2 = "050000b10be297"
_CUSTOM_PRESETS = {"05000051052a93", "05000091097a96", "050000f10fd294"}
_FACTORY = ["05000000051703", "05000000091706", "050000000f9704"]
_FLAT = "0500000008d6c6"
_LUMBAR = "050000002e571c"
_CIRCULATION = "05000500e4c74a 05000500e6468b 05000500e5068a"
_MASSAGE_STEPS = [
    "0500000010d6cc",
    "0500000011170c",
    "0500000012570d",
    "050000001396cd",
    "0500000014d70f",
    "050000001516cf",
]
_MASSAGE_TIMERS = dict(
    zip(
        ["050000001cd6c9", "050000001656ce", "0500000017970e", "0500000018d70a"],
        (0, 10, 20, 30),
        strict=True,
    )
)
_LIGHT_TIMERS = dict(
    zip(
        ["050000001916ca", "050000001a56cb", "050000001b970b"],
        (10, 480, 600),
        strict=True,
    )
)

# Source callback inputs. The address byte in the standard M1 recognizer
# (1F) differs from the third transmitted query (28).
_CALLBACKS = {
    "standard": ("ffffffff03002800091f0e", "000a", "ffffffff03001f00091f0e", "000a"),
    "kq": ("ffffffff03002400035f0a", "000a"),
    "ups": ("ffffffff03002800039f09", "000a"),
}
_BAR_SAMPLES = ("011f", "0221", "0325")


class TrimixReceiver:
    """Track accepted commands and permit one latched motor until a release."""

    def __init__(self, kind: int, *, sample_callbacks: bool) -> None:
        self.kind = kind
        self.query_group = "kq" if kind in _KQ else "ups" if kind == 7 else "standard"
        self.queries = _QUERIES[self.query_group].split()
        self.sample_callbacks = sample_callbacks
        self.subscribed_at: int | None = None
        self.last_query_at: int | None = None
        self.query_step = 0
        self.did_read = False
        self.held: int | None = None
        self.memories: set[int] = set()
        self.massage_timer = 0
        self.massage_steps = [0, 0, 0]
        self.light_minutes: int | None = None

        movement = [_BACK]
        circulation = []
        if kind in _STANDARD:
            movement.append(_HIP_OR_WAIST)
            circulation.append(_CIRCULATION)
        if kind in (2, 4, 5):
            movement.append(_HEAD)
            circulation.append("05000500e38688")
        if kind == 1:
            movement.append(_BACK_AND_LEGS)
            circulation.append("05000500e8c74f")
        if kind != 6:
            movement.append(_LEGS)
        self.motion = set(" ".join(movement).split())
        self.presets = set(_FACTORY[:2] + [_LUMBAR] if kind in _KQ else [*_FACTORY, _FLAT])
        if kind in (4, 5):
            self.presets.update(("0500000028d71e", "050000002916de"))
        self.circulation = set(" ".join(circulation).split())

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action in {"before", "disconnect"}:
            if action == "before" and (self.held is not None or self.query_step):
                raise ValueError("previous command left a Trimix gesture or query unfinished")
            if action == "disconnect":
                self.subscribed_at = self.last_query_at = self.held = None
                self.did_read = False
                self.query_step = 0
            return b""
        if uuid != _CHAR:
            raise ValueError(f"unexpected Trimix GATT characteristic {uuid}")
        if action == "subscribe" and self.subscribed_at is None:
            self.subscribed_at = now_ms
            if self.sample_callbacks:
                notify(_CHAR, bytes.fromhex("ffffffff" + _SAVE[0]))
            return b""
        if self.subscribed_at is None:
            raise ValueError("Trimix FFE1 was not subscribed")
        if action == "read" and not self.did_read and now_ms - self.subscribed_at >= 200:
            self.did_read = True
            if self.sample_callbacks:
                for sample in (*_CALLBACKS[self.query_group], *_BAR_SAMPLES):
                    notify(_CHAR, bytes.fromhex(sample))
                return bytes.fromhex("ffffffff" + _CLEAR[0])
            return b""
        if action != "write" or not self.did_read or data[:4] != b"\xff" * 4:
            raise ValueError("unexpected Trimix operation before FFE1 startup")
        frame = data[4:].hex()
        if data[4:5] == b"\x03":
            self._query(frame, now_ms)
        elif self.last_query_at is None or self.query_step:
            raise ValueError("Trimix control during incomplete query schedule")
        else:
            self._control(frame, now_ms)
        return b""

    def _query(self, frame: str, now_ms: int) -> None:
        previous = self.last_query_at if self.query_step else self.subscribed_at
        delay = 200 if self.query_step else 2000
        if previous is None or now_ms - previous < delay or frame != self.queries[self.query_step]:
            raise ValueError(f"invalid Trimix query {self.query_step + 1}: {frame}")
        self.last_query_at = now_ms
        self.query_step = (self.query_step + 1) % len(self.queries)

    def _control(self, frame: str, now_ms: int) -> None:
        if frame == _RELEASE:
            if self.held is not None and now_ms <= self.held:
                raise ValueError("Trimix release did not follow its start")
            self.held = None
        elif frame == _BACKGROUND:
            # A136 C1 records the bytes but cannot establish STOP behavior.
            return
        elif self.held is not None:
            raise ValueError("Trimix movement requires release before another control")
        elif frame in self.motion:
            self.held = now_ms
        elif frame in _SAVE:
            self.memories.add(_SAVE.index(frame) + 1)
        elif frame in _CLEAR and (frame != _CLEAR[4] or self.kind not in _KQ):
            self.memories.discard(_CLEAR.index(frame) + 1)
        elif frame == _RECALL_M2:
            if 2 not in self.memories:
                raise ValueError("Trimix M2 recall without a saved position")
        elif frame in self.presets or frame in self.circulation or frame in _CUSTOM_PRESETS:
            return
        elif frame in _MASSAGE_TIMERS:
            self.massage_timer = _MASSAGE_TIMERS[frame]
        elif frame in _MASSAGE_STEPS:
            zone, down = divmod(_MASSAGE_STEPS.index(frame), 2)
            self.massage_steps[zone] = max(
                0, min(4 if zone == 2 else 3, self.massage_steps[zone] + (1, -1)[down])
            )
        elif frame in _LIGHT_TIMERS:
            self.light_minutes = _LIGHT_TIMERS[frame]
        else:
            raise ValueError(f"Trimix TYPE {self.kind} does not have write {frame}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "memory:recall_cleared_m2"
            and declared
            and (error, detail)
            == (
                "ValueError",
                "Save this memory position before recalling it",
            )
        ):
            return "A136 A2 requires a saved M2 flag for a recall"
        if declared:
            return None
        if name == "memory_recall_1" and (error, detail) == (
            "ServiceValidationError",
            "The Adjustable bed app (QMS / Tri-mix) can save and clear Memory 1. "
            "It does not send a recall command for this slot.",
        ):
            return "A136 A2 records the M1 click assignment without a GATT submission"
        if error != "ValueError":
            return None
        if name in ("feet_up", "feet_down") and detail == "BedSense has no separate feet control":
            return "A136 P1 lists no independent feet axis"
        if (
            name in ("head_up", "head_down")
            and self.kind not in (2, 4, 5)
            or name in ("legs_up", "legs_down")
            and self.kind in _KQ
        ) and detail == f"This bed model does not offer {name}":
            return f"A136 P1 has no {name} on TYPE {self.kind}"
        if (
            name == "preset_anti_snore"
            and self.kind in _KQ
            and detail == "This bed model has Flat instead of Anti-snore"
        ):
            return "A136 P1 uses alternate Flat instead of Anti-snore on TYPE 6 and 8"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "qms_trimix" or route.variant is None:
        return None
    kind = _TYPES.get(route.variant)
    if kind is None or route.entry_data.get("protocol_variant") != route.variant:
        return None
    return Recipe(
        TrimixReceiver(
            kind, sample_callbacks=route.receiver_options.get("sample_callbacks") is True
        ),
        renew=(1250, 750),
        observe_after_notify=("memory_parser_n",),
        extra={
            "memory:recall_cleared_m2": method("preset_memory", 2),
            "timer:massage_off": method("set_massage_timer", 0),
            "session:unsubscribe": method("stop_notify"),
        },
    )
