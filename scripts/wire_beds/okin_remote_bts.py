"""OKIN smart remote de.dewertokin.okinremote.bts 2.1 (23), A112 P1.

The GATT marker selects framing independently of the handset's portrait key set.
The report supplies the LED parser, bindings and sample records. Initial values,
key-triggered indicator changes, identity, GATT properties, latency and link loss
are synthetic. The app reports neither motor positions nor key acknowledgments.
"""

from __future__ import annotations

from collections import deque

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_CSS = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_INFO = {
    f"0000{short}-0000-1000-8000-00805f9b34fb": value
    for short, value in (
        ("2a29", b"Demo"),
        ("2a24", b"Model-1"),
        ("2a25", b"Sample"),
        ("2a27", b"H1"),
        ("2a26", b"F2"),
        ("2a28", b"S3"),
    )
}
_WRITES = {"write", "write-without-response"}
_DEFAULT = _WRITES | {"read", "notify", "indicate"}

# Key words and drawable bits are distinct, especially for sync, lock and mode 3.
_TOGGLES = {
    0x1000: 0x1000,
    0x2000: 0x2000,
    0x4000: 0x4000,
    0x10000: 0x10000,
    0x20000: 0x20000,
    0x100: 0x10000000,
    0x200: 0x200,
    0x8000000: 0x4000000,
}
_MODES = {
    0x20000000: (0x20000000, 1),
    0x40000000: (0x40000000, 2),
    0x80000000: (0x8000000, 3),
    0x400: (0, 0),
}
_KEYS = {
    "bedding-all": {
        1,
        2,
        4,
        8,
        0x10,
        0x20,
        0x40,
        0x80,
        0x55,
        0xAA,
        0x10000000,
        *_TOGGLES,
        *_MODES,
        0x800,
        0x800000,
        0x400000,
        0x1000000,
        0x200000,
        0x4000000,
    },
    "76691": {1, 2, 4, 8, 0x55, 0xAA, 0x1000, 0x10000, 0x20000, 0x10000000},
    "84582": {0x10, 0x20, 0x55, 0xAA},
}


class SmartRemote:
    """A single selected receiver with a fresh initialization queue per link."""

    loss_write_count = 3
    loss_deadline_ms = 187

    def __init__(self, handset: str, reads: list[str], *, compact: bool, css: bool) -> None:
        self.handset = handset
        self.compact = compact
        self.setup = [("subscribe", _RANGE), ("write", _QUERY)] if css else []
        self.setup.append(("subscribe", _LED))
        self.setup.extend(("read", uuid) for uuid in (*reads[:1], *reads))
        self.lost_while_held = False
        self._new_link()

    def _new_link(self) -> None:
        self.pending = deque(self.setup)
        self.held = self.idles = 0
        self.ticked = False
        self.led = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_while_held = self.held == 2 and self.ticked and not self.idles
            self._new_link()
        elif action == "before":
            if self.pending or self.held:
                raise ValueError("Incomplete Smart Remote setup or release before another control")
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError("Unexpected Smart Remote initialization order")
            if action == "write" and data != b"\x01\x02":
                raise ValueError("Expected CSS Range query")
            self.pending.popleft()
            if action == "read":
                return _INFO[uuid]
            if action == "write":
                notify(_RANGE, bytes.fromhex("0103d6"))
            elif uuid == _LED:
                if self.handset == "bedding-all":
                    # A112 odd-length LED snapshot, including the unsigned FF status.
                    self.led = 0x68080000
                    self._report(11, bytes.fromhex("681a000068080000ff"), notify)
                else:
                    self._report(11, bytes(8), notify)
        elif action == "write" and uuid == _WRITE:
            if self.compact and len(data) == 6 and data[:2] == b"\x04\x02":
                mask = int.from_bytes(data[2:])
            elif (
                not self.compact
                and len(data) == 8
                and data[:3] == b"\xe5\xfe\x16"
                and sum(data) % 256 == 255
            ):
                mask = int.from_bytes(data[3:7])
            else:
                raise ValueError("Wrong Smart Remote frame format or checksum")
            self._key(mask, notify)
        else:
            raise ValueError(f"Unexpected Smart Remote {action} on {uuid}")
        return b""

    def _key(self, mask: int, notify: Notify) -> None:
        if not mask:
            if self.held:
                # Immediate zero, then ten ticks (eleven if no refresh has run).
                self.idles += 1
                if self.idles == (11 if self.ticked else 12):
                    self.held = self.idles = 0
                    self.ticked = False
            return
        if mask not in _KEYS[self.handset]:
            raise ValueError("Key unavailable on this handset")
        if self.held:
            if mask != self.held or self.idles:
                raise ValueError("Key changed before neutral release")
            self.ticked = True
            return
        self.held = mask
        if mask in _MODES:
            bit, status = _MODES[mask]
            self.led = (self.led & ~0x68180000) | bit
            self._report(11, b"\xff" * 4 + self.led.to_bytes(4) + bytes([status]), notify)
        elif mask in _TOGGLES:
            bit = _TOGGLES[mask]
            self.led ^= bit
            self._report(6 if self.led & bit else 7, bit.to_bytes(4), notify)
        elif self.handset == "84582" and mask in (0x10, 0x20):
            # This handset has only the movement indicator. Show both appearances.
            self._report(6 if mask == 0x10 else 7, bytes.fromhex("04000000"), notify)

    def _report(self, opcode: int, payload: bytes, notify: Notify) -> None:
        header = bytes([len(payload)]) if self.compact else bytes([0xE1 + len(payload), 0xFE])
        notify(_LED, header + bytes([opcode]) + payload)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_while_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped before the next back-down refresh and its neutral release."
        if declared or error != "ServiceValidationError":
            return None
        slots = 3 if self.handset == "bedding-all" else 1
        if (
            name in {f"memory_program_{i}" for i in range(1, slots + 1)}
            and detail == "Contract Test Bed does not support Saving to a specific memory slot."
        ):
            return "The app provides no slot-programming gesture."
        if detail != "Choose a control available on the configured handset.":
            return None
        if self.handset == "76691" and name in {"head_up", "head_down", "feet_up", "feet_down"}:
            return "Handset 76691 has only individual back and leg keys."
        if self.handset == "84582" and name in {
            "back_up",
            "back_down",
            "legs_up",
            "legs_down",
            "head_up",
            "head_down",
            "feet_up",
            "feet_down",
            "preset_flat",
            "memory_recall_1",
            "lights_toggle",
        }:
            return "The 84582 portrait handset offers neck and combined movement only."
        return None


def build(route: Route) -> Recipe | None:
    handset = route.variant
    if route.bed_type != "okin_remote_bts" or not handset or handset not in _KEYS:
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def properties(char: str) -> set[str]:
        return set(props.get(char, props.get("*", _DEFAULT)))

    def channels(service: str, tx: str, rx: str) -> bool:
        group = services.get(service, [])
        return (
            group.count(tx) == group.count(rx) == 1
            and bool(properties(tx) & _WRITES)
            and "notify" in properties(rx)
        )

    css = _CSS in services
    if not channels(_CONTROL, _WRITE, _LED) or (css and not channels(_CSS, _QUERY, _RANGE)):
        return None
    markers = services[_CONTROL].count(_MARKER)
    if markers > 1:
        return None
    reads = [c for c in _INFO if c in services.get(_DIS, ()) and "read" in properties(c)]
    bed = SmartRemote(handset, reads, compact=bool(markers), css=css)
    indicators = ("app_indicators",)
    startup = ("frame_format", "device_information", *indicators)
    if css:
        startup += ("css_range",)
    if handset == "bedding-all":
        startup += ("massage_indicator_status",)
    # CSS is delivered during setup, before diagnostics are available.
    observe = {"head_stop": startup}
    seating = handset == "84582"
    if seating:
        for key in (
            "cover:neck_open",
            "cover:neck_close",
            "hold_neck_up",
            "hold_neck_down",
            "stop:neck_open",
            "stop:neck_close",
            "lease:expire",
            "lease:stop",
            "tap:early_release",
        ):
            observe[key] = indicators
    else:
        for key in ("lights_toggle", "hold_light", "button:save_memory"):
            observe[key] = indicators
        for prefix in ("memory_recall", "recall_memory", "hold_memory"):
            for slot in range(1, 4 if handset == "bedding-all" else 2):
                observe[f"{prefix}_{slot}"] = indicators
    if handset == "bedding-all":
        for key in (
            "sync",
            "outlet",
            "lock",
            "massage_mode_1",
            "massage_mode_2",
            "massage_mode_3",
            "massage_off",
        ):
            fields = (
                (*indicators, "massage_indicator_status")
                if key.startswith("massage")
                else indicators
            )
            observe[f"hold_{key}"] = observe[f"button:okin_remote_bts_{key}"] = fields
    motor = "neck" if seating else "back"
    # A112's early tap and 200 ms hold, with the write lane occupied for 7 ms.
    extra = {"tap:early_release": method("hold_control", f"{motor}_up", 3)}
    if handset == "bedding-all":
        extra["probe:held_release"] = method("hold_control", "back_up", 200)
    loss = route.receiver_options.get("link_loss")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
        extra["after_reconnect:light"] = method("lights_toggle")
        observe["after_reconnect:light"] = startup
    return Recipe(
        bed,
        renew=(1200, 800),
        lease_control=f"{motor}_up",
        extra=extra,
        loss_after_ms=150 if loss else None,
        observe_after=observe,
    )
