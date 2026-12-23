"""BicoFlex 2.0 A103, swissflex 1.0 A156, rummel remote 1.0 A158 and RUF Betten Motor 1.2 A315.

Each report defines its own layouts, key masks, release and feedback parser.
The bed guides also describe HA's optional Bluetooth name probe. GATT properties,
identity, icon transitions, delivery timing and link loss are synthetic. Rummel
specifies only bytes 2–6 of a report. No profile measures actuator positions.
Grand Luxe remote smart 1.0 (6) A309 is swissflex under another name: its report
freezes the same frames, timing and notifications as the swissflex receiver here.
RUF ties one status bit to all its keys; when a receiver sets it is synthetic.
"""

from __future__ import annotations

from collections import deque

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route

_BICO = "bicoflex"
_SWISS = "swissflex"
_RUMMEL = "rummel_remote"
_RUF = "ruf_betten_motor"
BED_TYPES = (_BICO, _SWISS, _RUMMEL, _RUF)

_CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_FEEDBACK = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MARKER = "00001721-0000-1000-8000-00805f9b34fb"
_AUX = "90311623-25fa-3346-12ef-3cfb7a2556ac"
_QUERY = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_RANGE = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_NAME_SERVICE = "92111420-72ab-4564-62ef-2a881286a6b0"
_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_INFO = {
    "00002a29-0000-1000-8000-00805f9b34fb": b"Demo",
    "00002a24-0000-1000-8000-00805f9b34fb": b"Example",
}
_WRITES = {"write", "write-without-response"}
_DEFAULT = _WRITES | {"read", "notify", "indicate"}

# Individually visible head and foot keys, and selectable memory count.
_LAYOUTS = {
    _BICO: {
        **dict.fromkeys(("layout1", "62211", "63360", "88807", "88810"), (True, True, 4)),
        **dict.fromkeys(("layout2", "65433", "88773"), (False, False, 4)),
    },
    _RUF: {"standard": (False, False, 0)},
    _RUMMEL: {"typ2": (False, False, 2), "typ3": (False, True, 3), "typ4": (True, True, 3)},
    _SWISS: {
        "81": (False, False, 4),
        "82": (True, False, 4),
        "83": (False, True, 4),
        "84": (True, True, 4),
    },
}
_ARM, _SYNC, _LOCK = 0x10000, 0x100, 0x8000000
_RUF_STATE = 0x4000000
# RX bits differ from the key on sync and lock. The last octet is A156 fixture padding.
_ICONS = {
    0x20000: (0x20000, 0x15),
    _SYNC: (0x10000000, 0x07),
    0x200: (0x200, 0x15),
    _LOCK: (0x4000000, 0x13),
}


class Gateway:
    """Follow isolated presses, the two timed save phases and the Swiss startup check."""

    loss_write_count = 2
    loss_deadline_ms = 180

    def __init__(
        self,
        app: str,
        variant: str,
        reads: list[str],
        *,
        p2: bool,
        name: str | None,
    ) -> None:
        self.bico, self.swiss, self.ruf = app == _BICO, app == _SWISS, app == _RUF
        # Both smart remote apps subscribe before they read the device information.
        self.smart = self.bico or self.ruf
        # RUF's timer adds ten idle writes to the one at release, the others eleven.
        self.idle_writes = 11 if self.ruf else 12
        self.p2, self.name = p2, name
        head, foot, slots = _LAYOUTS[app][variant]
        self.memories = (0x1000, 0x2000, 0x4000, 0x8000)[:slots]
        self.keys = {1, 2, 4, 8, *self.memories}
        if not self.ruf:
            self.keys.update((_ARM, 0x20000))
        if head:
            self.keys.update((0x10, 0x20))
        if foot:
            self.keys.update((0x40, 0x80))
        self.keys.update((0x15, 0x2A) if self.swiss and variant in ("81", "82") else (0x55, 0xAA))
        if not self.smart:
            self.keys.update(_ICONS)
        info = [("read", uuid) for uuid in (*reads[:1], *reads)]
        subscribe = [("subscribe", _FEEDBACK)]
        self.setup = subscribe + info if self.smart else info + subscribe
        if name == _QUERY:
            self.setup[:0] = [("subscribe", _RANGE), ("write", _QUERY)]
        self.red: set[int] = set()
        self.lost_while_held = False
        self._new_link()

    def _new_link(self) -> None:
        self.pending = deque(self.setup)
        self.startup = deque([_LOCK] * 10 + [0] * 5 if self.swiss else [])
        self.highlight = 0x5000
        self.held = self.idles = self.save_ticks = self.slot = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_while_held = self.held == 2 and not self.idles
            self._new_link()
        elif action == "before":
            # Swiss raw ID 130000 shares the sync word but stops refreshing without idle.
            if self.swiss and self.held == _SYNC and not self.idles:
                self.held = 0
            if self.pending or self.startup or self.held or self.save_ticks:
                raise ValueError("Incomplete setup, save or release before another control")
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError("Unexpected gateway initialization order")
            if action == "write" and data != b"\x01\x02":
                raise ValueError("Expected the settings service's Range query")
            self.pending.popleft()
            if action == "read":
                return _INFO[uuid]
            if action == "write":
                notify(_RANGE, bytes.fromhex("0103d8"))
            elif uuid == _FEEDBACK:
                if self.bico:
                    notify(
                        _FEEDBACK,
                        bytes.fromhex("050b7000500080" if self.p2 else "e6fe0b7000500088"),
                    )
                elif self.ruf:
                    # The report's masked state with a status byte.
                    header = "090b" if self.p2 else "0afe0b"
                    notify(_FEEDBACK, bytes.fromhex(header + "04000001ff0000007f"))
                else:
                    for key in _ICONS:
                        if key != _LOCK or not self.swiss:
                            self._icon(key, notify)
        elif action == "write" and uuid == _WRITE:
            if self.p2 and len(data) == 6 and data[:2] == b"\x04\x02":
                mask = int.from_bytes(data[2:])
            elif (
                not self.p2
                and len(data) == 8
                and data[:3] == b"\xe5\xfe\x16"
                and sum(data) % 256 == 255
            ):
                mask = int.from_bytes(data[3:7])
            else:
                raise ValueError("Wrong gateway frame format or checksum")
            self._key(mask, notify)
        elif (
            action == "write"
            and uuid == self.name
            and not (self.held or self.save_ticks or self.startup)
        ):
            if data != (b"\x03\x04Bed" if uuid == _QUERY else b"Bed"):
                raise ValueError("Unexpected Bluetooth name probe")
        else:
            raise ValueError(f"Unexpected gateway {action} on {uuid}")
        return b""

    def _icon(self, key: int, notify: Notify) -> None:
        bit, suffix = _ICONS[key]
        active = key in self.red
        signature = bytes([6 if active else 7]) + bit.to_bytes(4)
        frame = (
            b"\xe3\xfe" + signature + bytes([suffix + active])
            if self.swiss
            else b"\0\0" + signature
        )
        notify(_FEEDBACK, frame)

    def _ruf_state(self, opcode: int, notify: Notify) -> None:
        header = b"\x04" if self.p2 else b"\x05\xfe"
        notify(_FEEDBACK, header + bytes([opcode]) + _RUF_STATE.to_bytes(4))

    def _key(self, mask: int, notify: Notify) -> None:
        if self.startup:
            if mask != self.startup[0]:
                raise ValueError("Expected swissflex lock check before controls")
            self.startup.popleft()
            if len(self.startup) == 5:
                self._icon(_LOCK, notify)
        elif self.save_ticks or (not self.smart and mask == _ARM and not self.held):
            if self.swiss and _LOCK in self.red:
                raise ValueError("Save submitted with red child-lock indicator")
            if self.save_ticks < 9:
                if mask != _ARM:
                    raise ValueError("Expected nine arm writes before the slot")
            elif mask in self.memories and self.slot in (0, mask):
                self.slot = mask
            else:
                raise ValueError("Expected five writes to the selected slot")
            self.save_ticks += 1
            if self.save_ticks == 14:
                self.save_ticks = self.slot = 0
        elif not mask:
            if self.held:
                self.idles += 1
                if self.idles == self.idle_writes:
                    self.held = self.idles = 0
                    if self.ruf:
                        self._ruf_state(7, notify)
        elif mask not in self.keys:
            raise ValueError("Key unavailable on this gateway layout")
        elif self.held:
            if self.held != mask or self.idles:
                raise ValueError("Key changed before neutral release")
        else:
            self.held = mask
            if self.ruf:
                self._ruf_state(6, notify)
            elif self.bico and mask in self.memories:
                self.highlight ^= mask
                # Exercise A103's two clear examples, 07 on P1 and 09 on P2.
                opcode = 6 if self.highlight & mask else (9 if self.p2 else 7)
                header = b"\x02" if self.p2 else b"\xe3\xfe"
                notify(_FEEDBACK, header + bytes([opcode]) + mask.to_bytes(2))
            elif not self.bico and mask in _ICONS:
                self.red.symmetric_difference_update((mask,))
                self._icon(mask, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_while_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during the back-down hold, before release."
        if error != "ServiceValidationError":
            return None
        unsupported = {
            "lights_toggle": "Light toggle",
            "memory_recall_1": "Memory 1",
            "recall_memory_1": "Memory 1",
            "memory_program_1": "Program memory slot",
        }
        if self.ruf and detail == f"Contract Test Bed does not support {unsupported.get(name)}.":
            return "RUF Betten Motor has movement keys only."
        if declared:
            if (
                name == "rename_device"
                and self.name is None
                and detail == "Contract Test Bed cannot change its Bluetooth name."
            ):
                return "This receiver has no writable Bluetooth name characteristic."
            if (
                name == "probe:save_with_lock"
                and self.swiss
                and _LOCK in self.red
                and detail
                == "The receiver reported the app's lock indicator. Clear it in the app before saving."
            ):
                return "The swissflex red child-lock indicator blocks memory saves."
            return None
        if name == "preset_flat" and detail == "Contract Test Bed does not support Flat.":
            return "This app has combined down but no Flat key."
        unavailable = {"head_up": 16, "head_down": 32, "feet_up": 64, "feet_down": 128}
        if (
            name in unavailable
            and unavailable[name] not in self.keys
            and detail == "Choose a movement or memory control available on this layout."
        ):
            return "The selected layout hides this individual movement."
        if self.bico:
            if (
                name == "lights_toggle"
                and detail == "Contract Test Bed does not support Light toggle."
            ):
                return "BicoFlex exposes a pocket-light key only."
            if (
                name in {f"memory_program_{i}" for i in range(1, 5)}
                and detail == "Contract Test Bed does not support Program memory slot."
            ):
                return "BicoFlex has a separate Save key without a slot-program sequence."
        return None


def build(route: Route) -> Recipe | None:
    app, variant = route.bed_type, route.variant
    if not variant or variant not in _LAYOUTS.get(app, {}):
        return None
    services = route.layout.get("services", {})
    chars = [char for group in services.values() for char in group]
    props = route.layout.get("properties", {})
    bico, ruf = app == _BICO, app == _RUF
    smart = bico or ruf

    def properties(char: str) -> set[str]:
        return set(props.get(char, props.get("*", _DEFAULT)))

    def channels(group: list[str], tx: str, rx: str) -> bool:
        return (
            group.count(tx) == group.count(rx) == 1
            and len(properties(tx) & _WRITES) == 1
            and properties(rx) & {"notify", "indicate"} == {"notify"}
            and (not smart or route.layout.get("descriptors", {}).get(rx, []).count(_CCCD) == 1)
        )

    control = services.get(_CONTROL, []) if smart else chars
    if not channels(control, _WRITE, _FEEDBACK) or (smart and control.count(_MARKER) > 1):
        return None
    names = services.get(_NAME_SERVICE, []) if smart else chars
    name = _NAME if names.count(_NAME) == 1 and properties(_NAME) & _WRITES else None
    if smart and _AUX in services:
        if not channels(services[_AUX], _QUERY, _RANGE):
            return None
        name = _QUERY
    candidates = list(_INFO) if smart else chars
    scope = services.get(_DIS, []) if smart else chars
    reads = [
        c for c in candidates if c in _INFO and scope.count(c) == 1 and "read" in properties(c)
    ]
    bed = Gateway(app, variant, reads, p2=smart and _MARKER in control, name=name)
    observe = {"head_stop": ("device_information",)}
    extra = {}
    if smart:
        fields = ("wire_mode", "device_information", "app_indicators", "feedback_status")
        if ruf:
            fields = (*fields, "receiver_state_raw")
        if name == _QUERY:
            fields += ("receiver_range_raw",)
        observe["head_stop"] = fields
    if ruf:
        observe["back_up"] = ("receiver_state_raw",)
    elif bico:
        for prefix in ("memory_recall", "recall_memory", "hold_memory"):
            for slot in range(1, 5):
                observe[f"{prefix}_{slot}"] = ("app_indicators",)
    else:
        extra["probe:save_with_lock"] = press("program_memory_1")
    loss = route.receiver_options.get("link_loss")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
        again = "after_reconnect:legs_up" if ruf else "after_reconnect:memory"
        extra[again] = method("move_legs_up") if ruf else method("preset_memory", 1)
        observe[again] = observe["head_stop"]
    return Recipe(
        bed,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=150 if loss else None,
        observe_after_notify=() if smart else ("app_indicators",),
        observe_after=observe,
    )
