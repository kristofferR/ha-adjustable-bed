"""DEWERT smart remote 2.1 (14), de.dewertokin.dewert, A110.

E-session, E-encoding, E-touch, E-hold and E-poll cover the two framings.
E-feedback, E-cs and E-dis supply synthetic indicator, Range and information
examples. Their timing and association with key edges, ATT properties, peer
and link loss are synthetic. See docs/beds/okin-nframe.md for HA's schedule.
"""

from __future__ import annotations

from collections import deque

from scripts.wire_calls import method, press, stop

from . import Notify, Recipe, Route

_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_CS = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_INFORMATION = {
    f"0000{short}-0000-1000-8000-00805f9b34fb": f"A0{i}".encode()
    for i, short in enumerate(("2a29", "2a24", "2a25", "2a27", "2a26", "2a28"), 1)
}
# A110's P1A and P1B examples describe app indicators only.
_SNAPSHOT = ("e6fe0b03f0013041ab", "050b03f0013041")
_EDGES = {
    0x0C: ("e3fe06008197", "02060081"),
    0x03: ("e3fe07008196", "02070081"),
    0x11: ("e3fe08008195", "02080081"),
}
_PROBES = {"preset_flat": "Flat", "memory_recall_1": "Memory", "memory_program_1": "Memory"}
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)


class DewertSmartRemote:
    loss_write_count = 3
    loss_deadline_ms = 187  # Immediate down and timer tick, then 90 ms refreshes.

    def __init__(self, plain: bool, cs: bool, info: tuple[str, ...], keys: set[int]) -> None:
        self.plain = plain
        self.cs = cs
        self.keys = keys
        self.start = [("subscribe", _RANGE), ("write", _QUERY)] if cs else []
        self.start.append(("subscribe", _RX))
        self.start.extend(("read", uuid) for uuid in info)
        if plain:
            self.start.append(("write", _TX))
        self.pending = deque(self.start)
        self.held = self.zeros_due = self.poll_due = 0
        self.interrupted = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.cs and self.held == 1
            self.held = self.zeros_due = self.poll_due = 0
            self.pending = deque(self.start)
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError(f"expected DEWERT setup step {self.pending[0]}")
            if uuid == _QUERY:
                if data != b"\x01\x02":
                    raise ValueError("invalid DEWERT Range request")
                notify(_RANGE, bytes.fromhex("0103f8"))
            elif uuid == _TX:
                if data != b"\x00\x04":
                    raise ValueError("missing initial P1B poll")
                self._report(_SNAPSHOT, now_ms, notify)
            elif uuid == _RX and not self.plain:
                self._report(_SNAPSHOT, now_ms, notify)
            self.pending.popleft()
            if action == "read":
                return _INFORMATION[uuid]
        elif action == "before":
            if self.zeros_due:
                raise ValueError("incomplete DEWERT release before the next command")
        elif action == "write" and uuid == _TX:
            if data == b"\x00\x04":
                if not self.plain or self.zeros_due or now_ms < self.poll_due:
                    raise ValueError("unexpected DEWERT poll")
                self._report(_SNAPSHOT, now_ms, notify)
            else:
                self._key(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected DEWERT {action} on {uuid}")
        return b""

    def _report(self, frames: tuple[str, str], now_ms: int, notify: Notify) -> None:
        notify(_RX, bytes.fromhex(frames[self.plain]))
        self.poll_due = now_ms + 2000

    def _key(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.plain and len(data) == 6 and data[:2] == b"\x04\x02":
            mask = int.from_bytes(data[2:])
        elif (
            not self.plain
            and len(data) == 8
            and data[:3] == b"\xe5\xfe\x16"
            and sum(data) % 256 == 255
        ):
            mask = int.from_bytes(data[3:7])
        else:
            raise ValueError(f"invalid DEWERT key frame {data.hex()}")
        if not mask:
            self.held = 0
            self.zeros_due = max(0, self.zeros_due - 1)
            return
        if mask not in self.keys:
            raise ValueError(f"unexpected DEWERT key {mask:x} for this layout")
        if (
            self.zeros_due
            and self.held != mask
            and {self.held, mask} not in ({1, 0x11}, {0x10, 0x11})
        ):
            raise ValueError("DEWERT key changed before release")
        if self.held != mask and mask in _EDGES:
            self._report(_EDGES[mask], now_ms, notify)
        # A changed bitmap is an edge. Only a timer repeat shortens the release.
        if not self.held:
            self.zeros_due = 12
        elif self.held == mask:
            self.zeros_due = 11
        self.held = mask

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail == _DISCONNECTED
        ):
            return "The original connection was lost while holding Head up."
        if declared or error != "ServiceValidationError":
            return None
        if name in _PROBES and detail == f"Contract Test Bed does not support {_PROBES[name]}.":
            return "A110 has directional Reset keys and no Flat preset or memory slots."
        if (
            4 not in self.keys
            and name in {"legs_up", "legs_down", "feet_up", "feet_down"}
            and detail == "Contract Test Bed does not support Movement."
        ):
            return "The four-button layout exposes Head and Lift only."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def properties(uuid: str) -> set[str]:
        return set(
            props.get(
                uuid,
                props.get("*", ("read", "write", "write-without-response", "notify", "indicate")),
            )
        )

    def pair(service: str, tx: str, rx: str) -> bool:
        chars = services.get(service, ())
        return (
            chars.count(tx) == chars.count(rx) == 1
            and bool(properties(tx) & {"write", "write-without-response"})
            and "notify" in properties(rx)
        )

    confirmed = route.entry_data.get("dewert_smart_remote_receiver")
    markers = services.get(_CONTROL, ()).count(_MARKER)
    if (
        route.bed_type != "dewert_smart_remote"
        or not isinstance(confirmed, str)
        or confirmed.strip().upper() != "AA:BB:CC:DD:EE:FF"
        or not pair(_CONTROL, _TX, _RX)
        or markers > 1
        or route.variant not in {"bed 4mot 10 buttons", "bed 2-3mot 4 buttons"}
    ):
        return None
    keys = {1, 2, 0x10, 0x20, 0x11}  # Head, Lift and their aggregate up key.
    if route.variant == "bed 4mot 10 buttons":
        keys.update((4, 8, 0x100, 0x200, 0x40, 0x80))
    if route.entry_data.get("has_lamp", True):
        keys.add(0x0C)
    if "has_lamp" not in route.entry_data or route.entry_data.get("has_light", True):
        keys.add(0x03)
    dis = services.get(_DIS, ())
    info = tuple(
        uuid for uuid in _INFORMATION if dis.count(uuid) == 1 and "read" in properties(uuid)
    )
    cs = pair(_CS, _QUERY, _RANGE)
    bed = DewertSmartRemote(bool(markers), cs, info, keys)
    extra = {
        "overlap:head_and_lift": {
            "overlap": [
                {"motor": "back", "action": "up", "at_ms": 0, "duration_ms": 300},
                {"motor": "bed_height", "action": "up", "at_ms": 120, "duration_ms": 400},
            ]
        }
    }
    if 4 not in keys:
        extra["stop:early_lift"] = stop(
            method("hold_control", "bed_height_up", 1000), scheduled=True, after_s=0.003
        )
    if cs:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:light"] = press("toggle_under_bed_light")
    return Recipe(
        bed,
        renew=(1200, 800),
        startup=({"wait_ms": 2010},) if info and markers else (),
        observe_after_notify=("indicator_mask", "app_status", "range_display"),
        observe_after={"head_up": ("format", "device_information")},
        extra=extra,
        loss_after_ms=150 if cs else None,
    )
