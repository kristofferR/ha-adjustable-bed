"""SS-Sleep 1.0.0 (1), all six models. The app acts on nothing the bed sends."""

from . import Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_STOP = "24230000000000410d"
_PRELUDE = "24230220000022410d"
_PAIRS = {"24230002000002410d", "24230001000001410d", "24230008000008410d", "24230004000004410d"}
_TOGETHER = {"2423000a00000a410d", "24230005000005410d"}
_SPLIT_FOOT = {"24230020000020410d", "24230010000010410d"}
_FLAT = "24230055000055410d"
_POSITIONS = {"24230200000002410d", "24230201000003410d", "24230202000000410d"}
_LIGHT = {"24230222000020410d", "24230221000023410d"}
_MASSAGE = {"24230226000024410d", "24230227000025410d"}
_MASSAGE_OFF = "2423021900001b410d"
_PRESET_1, _PRESET_2 = "24230203000001410d", "24230204000006410d"
# The keys beside the motors, and whether back and leg massage are there.
_MODELS = {
    "SS200-200": ({_FLAT}, False),
    "SS200-200A": ({_FLAT, *_POSITIONS, *_LIGHT, _PRESET_1, _PRESET_2}, False),
    "SS200-200M": ({_FLAT, _MASSAGE_OFF, *_LIGHT, _PRESET_1}, True),
    "SS200-201M": ({_FLAT, *_POSITIONS, _MASSAGE_OFF}, True),
    "SS200-202": ({_FLAT, *_POSITIONS, _MASSAGE_OFF, *_LIGHT, _PRESET_1}, True),
    "SS300-001": ({_FLAT}, False),
}
_REFUSED = {
    **{f"{prefix}{axis}_{way}": f"the {axis} motor" for prefix in ("", "hold_")
       for axis in ("head", "back", "legs", "feet") for way in ("up", "down")},
    **dict.fromkeys(("preset_zero_g", "preset_tv", "preset_anti_snore"), "this preset"),
    "memory_recall_1": "memory presets",
    **dict.fromkeys(("memory_program_1", "memory_program_2"), "saving memory presets"),
    "massage_off": "massage",
    "lights_on": "a light", "lights_off": "a light",
}


class Bed:
    def __init__(self, model: str) -> None:
        self.keys, self.massage = _MODELS[model]
        self.motors = _PAIRS | (_SPLIT_FOOT if model == "SS300-001" else _TOGETHER)
        self.moving = 0  # Zero frames the running movement still needs.
        self.last: tuple[str, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            if self.moving:
                raise ValueError("A movement ended without all six zero frames")
            self.last = None
            return b""
        frame = data.hex()
        if action != "write" or uuid != _WRITE:
            raise ValueError("The app only writes FFE1")
        last, self.last = self.last, (frame, now_ms)
        if frame == _STOP:
            self.moving = max(0, self.moving - 1)
        elif frame in self.motors:
            self.moving = 6
        elif self.moving:
            raise ValueError("A key interrupted the release")
        elif self.massage and frame in _MASSAGE:
            if last is None or last[0] not in (_PRELUDE, frame) or now_ms - last[1] < 100:
                raise ValueError("A massage key follows its prelude after 100 ms, then repeats")
        elif frame not in self.keys and not (self.massage and frame == _PRELUDE):
            raise ValueError("Unknown key for this model")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if detail == f"Contract Test Bed does not support {_REFUSED.get(name)}.":
            return "This model has no such button in the app."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if model not in _MODELS or _WRITE not in route.layout["services"].get(_SERVICE, ()):
        return None
    return Recipe(Bed(model), renew=(1200, 800), stop_ms=2050)
