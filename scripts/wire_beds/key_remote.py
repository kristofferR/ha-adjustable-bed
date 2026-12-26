"""Write-only receivers for two apps that send the AB 01 01 key frame.

iFLEX Remote 1.1.1.022, frozen E05 and E07 to E11: one press, then the release
twice, with 500 ms after every write. The app subscribes to the first
characteristic of FF02 and writes to the second, so both UUIDs here are made up.
Power Bob Plus 2.1 (3), frozen E2 to E4, E8 and E9: directional stops, single
preset clicks and a stop pair after a massage plus or minus.

Neither app reads a reply, so these beds send none. Travel and light, massage
or preset effects are unknown.
"""

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route, gatt_properties

_C002 = "0000c002-0000-1000-8000-00805f9b34fb"
_FF02 = "0000ff02-0000-1000-8000-00805f9b34fb"
BED_TYPES = ("kingtronic", "power_bob_plus")

_IFLEX_REMOTE = {
    f"ab0101{press}ba": (f"ab0101{release}ba",) * 2
    for press, release in (
        ("01", "c1"), ("02", "c2"), ("03", "c3"), ("04", "c4"), ("05", "c5"), ("06", "c6"),
        ("07", "c7"), ("08", "c8"), ("09", "c9"), ("0a", "ca"), ("0b", "cb"), ("0c", "cc"),
        ("0d", "cd"), ("0e", "ce"), ("0f", "cf"), ("11", "d1"), ("12", "d2"), ("13", "d3"),
        ("14", "d4"), ("15", "d5"),
    )
}
_STOP_PAIR = ("ab0101c1ba", "ab0101c2ba")
_POWER_BOB: dict[str, tuple[str, ...]] = {
    "ab010101ba": ("ab0101c1ba",),
    "ab010102ba": ("ab0101c2ba",),
    "ab010103ba": ("ab0101c2ba",),
    "ab010104ba": ("ab0101c2ba",),
    "ab01010aba": _STOP_PAIR,
    "ab01010bba": _STOP_PAIR,
    "ab01010cba": _STOP_PAIR,
    "ab01010dba": _STOP_PAIR,
    **dict.fromkeys(
        (
            "ab010105ba", "ab010107ba", "ab010108ba", "ab01010eba", "ab01010fba",
            "ab010111ba", "ab010112ba", "ab010113ba",
        ),
        (),
    ),
}


class KeyRemoteBed:
    def __init__(
        self, keys: dict[str, tuple[str, ...]], writer: str, notifier: str | None, gap_ms: int
    ) -> None:
        self.keys = keys
        self.writer = writer
        self.notifier = notifier
        self.gap_ms = gap_ms
        self.subscribed = notifier is None
        self.pending: tuple[str, ...] = ()
        self.last_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
        elif action in {"before", "disconnect"}:
            if self.pending:
                raise ValueError("A key was left pressed")
            if action == "disconnect":
                self.subscribed, self.last_ms = self.notifier is None, None
        elif action == "write" and uuid == self.writer:
            self._write(data.hex(), now_ms)
        else:
            raise ValueError("Unexpected key remote operation")
        return b""

    def _write(self, frame: str, now_ms: int) -> None:
        if not self.subscribed:
            raise ValueError("The app subscribes before its first key")
        if self.last_ms is not None and now_ms - self.last_ms < self.gap_ms:
            raise ValueError(f"The app waits {self.gap_ms} ms between frames")
        self.last_ms = now_ms
        if self.pending:
            if frame != self.pending[0]:
                raise ValueError(f"Expected release {self.pending[0]}, not {frame}")
            self.pending = self.pending[1:]
        elif frame in self.keys:
            self.pending = self.keys[frame]
        else:
            raise ValueError(f"Unknown key {frame}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in ("memory_recall_1", "memory_program_1")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support memory presets."
        ):
            return "The app has fixed presets and no memory slots."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if route.variant not in (None, "auto"):
        return None
    if route.bed_type == "kingtronic":
        chars = services.get(_FF02, ())
        if len(chars) < 2:
            return None
        bed = KeyRemoteBed(_IFLEX_REMOTE, chars[1], chars[0], 500)
    else:
        if not any("ff02" in service and _C002 in chars for service, chars in services.items()):
            return None
        bed = KeyRemoteBed(_POWER_BOB, _C002, None, 0)
    if not {"write", "write-without-response"}.intersection(
        gatt_properties(route.layout, bed.writer)
    ):
        return None
    extra = {}
    if route.bed_type == "kingtronic":
        extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(bed, lease_control="head_up", renew=(1200, 800), extra=extra)
