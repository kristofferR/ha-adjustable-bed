"""芝华仕智能床Z系 1.0.2 (3), both remotes and all five models. Write-only."""

from . import Notify, Recipe, Route

_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_STOP = "24230000000000410d"
_PRELUDE = "24238101000080410d"
_FLAT = "24235555000000410d"
_LIGHT = "242380fa00007a410d"
_MASSAGE = {"242380fe00007e410d", "242380ff00007f410d", "24238100000081410d"}
_PRESETS = {"2423800d00008d410d", "2423800c00008c410d", "2423800b00008b410d"}
_MEMORY = {
    "24238009000089410d", "2423800a00008a410d", "2423811a00009b410d", "2423811b00009a410d",
}
_HEAD = {"24230020000020410d", "24230010000010410d"}
_BACK_LEGS = {
    "24230002000002410d", "24230001000001410d", "24230008000008410d", "24230004000004410d",
}
_ALL = {"242300aa0000aa410d", "24230055000055410d"}
_ALL_Z007 = {"2423000a00000a410d", "24230005000005410d"}
_REFUSED = {
    **{f"{prefix}{axis}_{way}": f"the {axis} motor" for prefix in ("", "hold_")
       for axis in ("head", "back", "legs", "feet") for way in ("up", "down")},
    **dict.fromkeys(("preset_zero_g", "preset_tv", "preset_anti_snore"), "this preset"),
    **dict.fromkeys(("memory_recall_1", "memory_program_1"), "memory presets"),
    "massage_off": "massage",
    "lights_toggle": "a light",
}


class Bed:
    def __init__(self, model: str) -> None:
        self.full = model != "Z007"
        self.motors = _BACK_LEGS | (_ALL if self.full else _ALL_Z007)
        if model.startswith("Z009"):
            self.motors |= _HEAD
        self.keys = {_FLAT}
        if self.full:
            self.keys |= _MEMORY | (_PRESETS if model.endswith("A") else set())
        self.after_prelude = {_LIGHT} | (_MASSAGE if model.endswith("B") else set()) if self.full else set()
        self.moving = 0  # Zero frames the running movement still needs.
        self.prelude_at: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            if self.moving:
                raise ValueError("A movement ended without both zero frames")
            return b""
        frame = data.hex()
        if action != "write" or uuid != _WRITE:
            raise ValueError("The app only writes FFE1")
        prelude, self.prelude_at = self.prelude_at, None
        if frame in self.after_prelude:
            if prelude is None or now_ms - prelude < 100:
                raise ValueError("Massage and light follow the prelude after 100 ms")
        elif frame == _STOP:
            self.moving = max(0, self.moving - 1)
        elif frame in self.motors:
            self.moving = 2
        elif self.moving:
            raise ValueError("A key interrupted the release")
        elif frame == _PRELUDE and self.after_prelude:
            self.prelude_at = now_ms
        elif frame not in self.keys:
            raise ValueError("Unknown key for this model")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if detail == f"Contract Test Bed does not support {_REFUSED.get(name)}.":
            return "This model's remote has no such key."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if not isinstance(model, str) or _WRITE not in route.layout["services"].get(
        "0000ffe0-0000-1000-8000-00805f9b34fb", ()
    ):
        return None
    return Recipe(Bed(model), renew=(1200, 800), stop_ms=2050)
