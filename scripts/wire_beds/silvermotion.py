"""SILVERmotion Android 1.0.0 (2), net.logicdata.mobile.sfapp, queue038-inputs01.

The report's vectors.json provides all 26 final custom-LDP frames. NATIVE_TRACE
describes the same-characteristic reply and custom status dispatch. Assume an
already bonded link. Reply bytes, fragmentation, latency, silence and link
loss are synthetic. An acknowledgement ends a wait and conveys no bed state.
"""

from scripts.wire_calls import cover, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "b9934c43-5c91-462b-80a1-30fccc29d758"
_CHAR = "b9934c44-5c91-462b-80a1-30fccc29d758"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
# The report reproducer's encode_plain(03 00 00 00 00), dispatch ID 3 and status 0.
_ACK = bytes.fromhex("c0040132f1738b377bb36555a1c0")
_MOVES = {"head_up", "head_down", "feet_up", "feet_down"}
_RECALLS = {"flat", "recall_1", "recall_2"}
_FRAMES = {
    "c00c0af5053e093c031e6aa58589c1cbea117879cdc0": "head_up",
    "c00c0afb455f70b62c84ea7c8d72efb539954dc2d1c0": "head_down",
    "c00c0a982ba5c8dbdd6bc13887737a46ea17074adf5ac0": "feet_up",
    "c00c0abc3b7806cc23e78bf08615b65bb372cf0aacc0": "feet_down",
    "c00c0af111213aa2f56b0b7dd36cbbb2c7fbc664c3c0": "flat",
    "c00c0a90f636f22cf795903352f04269a7975ad0adc0": "recall_1",
    "c00c0ace12b4f786cf71c46955e99abdcbd909332ac0": "recall_2",
    "c00c0a44b141e1fff24b0ac7f88ea9afa8c2228aa5c0": "save_1",
    "c00c0ac975e540d9b510c1717dd842ea0be7812accc0": "save_2",
    "c00c0ad2fbaa8e3648225f73bede415711b714cd55c0": "massage_increase",
    "c00c0ae6b38ddbdc815dc875037f36893ef62fb8da21c0": "massage_decrease",
    "c00c0a062875a5808412fb4bc3b3bb0e02a95e53efc0": "massage_program_1",
    "c00c0ad9d1de9cde8dd40c6a2897038cbf5c2ff615c0": "massage_program_2",
    "c00c0a8a729536947034cc8c83dbdc77abd7b22b77b5c0": "massage_program_3",
    "c00c0ac8eba9981c8a38bab9e87b9ae8dff37e9d79c0": "massage_off",
    "c00c0a8e2d2d4ab57d9cf2acc21e49872be91ffb39c0": "light_toggle",
    "c00c0a84d9d4a285c902857d828c52ed6f81297fecc0": "light_off",
    "c00c0c85342ad964762f29315b653f240a306801e8c0": "preset_anti_snore",
    "c00c0c04f66d000fe1d419238118e5f62e083385c7c0": "preset_zero_gravity",
    "c00c0c12a02efca774b1f14f40d5bd8f61dea66ba5c0": "preset_leg_up",
    "c00c0c0c9d4c660334a0dd5c8b180c1661d2f2bd00c0": "preset_lounge",
    "c00c0ca63ae8e9c2ac7776b8989fda48925ffb4eb6c0": "preset_breakfast",
    "c00c0a6f552d690d84410d1dae88f9c41363893663c0": "flat_reset",
    "c00c0a85f227a6360f3cdf9e2eeb9e884409fb550ac0": "default_reset",
    "c00c0a775c83e0893e14a15a8014dbdd7f2d15374aa6c0": "key_release",
    "c00c0a915f712029e407a7f18caf32f1c44f2b005ec0": "any_key",
}
# The first 20 bytes uniquely identify the required two- or three-byte tail.
_CHUNKS = {
    bytes.fromhex(frame[:40]): (bytes.fromhex(frame[40:]), action)
    for frame, action in _FRAMES.items()
}


class Silvermotion:
    """Accept complete envelopes only. Discard a partial transaction on link loss."""

    loss_deadline_ms = 17  # First delivery at 7 ms, then the native 10 ms chunk gap.

    def __init__(self, *, silent: bool, massage: bool) -> None:
        self.silent = silent
        self.massage = massage
        self.subscribed = self.lost_prefix = False
        self.pending: tuple[bytes, str] | None = None
        self.motion: str | None = None
        self.preamble: int | None = None
        self.last_chunk: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_prefix = self.pending is not None and self.pending[1] == "head_up"
            self.subscribed = False
            self.pending = self.motion = self.preamble = self.last_chunk = None
        elif action == "before":
            if self.pending or self.motion or self.preamble is not None:
                raise ValueError("unfinished SILVERmotion frame, motion or recall")
        elif uuid != _CHAR:
            raise ValueError("wrong SILVERmotion endpoint")
        elif action == "subscribe" and not self.subscribed:
            self.subscribed = True
        elif action != "write" or not self.subscribed:
            raise ValueError("expected a subscribed SILVERmotion writer")
        else:
            if self.last_chunk is not None and now_ms - self.last_chunk < 10:
                raise ValueError("missing SILVERmotion chunk delay")
            self.last_chunk = now_ms
            if self.pending is None:
                if data not in _CHUNKS:
                    raise ValueError("unknown SILVERmotion first chunk")
                self.pending = _CHUNKS[data]
            else:
                tail, key = self.pending
                if data != tail:
                    raise ValueError("wrong SILVERmotion frame tail")
                self.pending = None
                self._command(key, now_ms)
                if not self.silent:
                    notify(_CHAR, _ACK[:7])
                    notify(_CHAR, _ACK[7:])
        return b""

    def _command(self, key: str, now_ms: int) -> None:
        if self.motion and key not in (self.motion, "key_release"):
            raise ValueError("SILVERmotion direction changed without release")
        if self.preamble is not None:
            if key not in _RECALLS or now_ms - self.preamble < 50:
                raise ValueError("expected flat or memory after the AnyKey delay")
            self.preamble = None
        elif key in _RECALLS:
            raise ValueError("missing SILVERmotion AnyKey before recall")
        elif key == "any_key":
            self.preamble = now_ms
        elif key in _MOVES:
            self.motion = key
        elif key == "key_release":
            self.motion = None
        elif key.startswith("massage_") and not self.massage:
            raise ValueError("massage disabled on this SILVERmotion layout")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and not self.silent
            and self.lost_prefix
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "SILVERmotion physical session or configuration changed"
        ):
            return "The link dropped after the first back-up chunk, before the tail could be sent."
        return None


def build(route: Route) -> Recipe | None:
    properties = route.layout.get("properties", {}).get(_CHAR, ())
    if (
        route.bed_type != "silvermotion"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "queen") not in ("queen", "king", "twin_xl")
        or _CHAR not in route.layout.get("services", {}).get(_SERVICE, ())
        or not {"write-without-response", "notify"}.issubset(properties)
        or _CCCD not in route.layout.get("descriptors", {}).get(_CHAR, ())
    ):
        return None
    bed = Silvermotion(
        silent=route.receiver_options.get("silent", False),
        massage=route.entry_data.get("has_massage", True),
    )
    if bed.silent:
        return Recipe(bed, renew=(1200, 800))
    extra = {"stop_after_flat": steps(method("preset_flat"), method("stop_all"))}
    if bed.massage:
        extra["timer:one_minute"] = method("set_massage_timer", 1)
        extra["timer:start"] = press("massage_form_two")
        extra["timer:after_expiry"] = {**method("lights_toggle"), "before": {"wait_ms": 60_100}}
    extra["fault:link_loss"] = cover("back", "open")
    extra["after_reconnect:back_up"] = cover("back", "open")
    # Both events fall between the chunks. STOP permits the tail, loss invalidates it.
    return Recipe(bed, renew=(1200, 800), stop_ms=1362, loss_after_ms=12, extra=extra)
