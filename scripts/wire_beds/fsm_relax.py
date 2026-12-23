"""FSM Relax 1.9/20 (075, accepted repair-001 E03–E14), Caresse 1.3/13
(A155, E04–E16), stawett Remote 1.3/10 (142, E3–E10) and PM Control 1.4/10
(A312, E01–E10) share FFE1, DD encoding, signed position queries and 03 recall
release. Keyboard release is FF on FSM Relax and 80 on the others. Slots live
on the handset. PM Control has stawett Remote's tables, timing and replies, so
it runs on that receiver with its own chair product.

The fixtures default to eight keys and two memories. Initial values, reply
counters, missed queries, immediate replies, link failures and travel at one
raw unit per virtual ms are synthetic. Travel advances on each refresh, but
only memory-save queries elicit position reports (FSM E10/E12, Caresse E12/E16, stawett E8).
The illustrated individual keys drive their respective raw channels. The
reports establish no physical wiring, accessory state or arrival signal.
Caresse V-rx-05 exercises HA's calibration callback only. It cannot establish
hardware success or callback timing. The stawett replies use synthetic
values with the E9 payload shapes, including a completion after the last target.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route
from .limoss import dd_frame, decode_dd

BED_TYPES = ("fsm_relax", "caresse_limoss", "stawett_remote")
_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
_AXES = (0x10, 0x20, 0x30, 0x40)
_ZERO = bytes(4)
_QUERY = bytes.fromhex("00000003")
_RECALL_RELEASE = bytes.fromhex("0300000000")
# Caresse V-rx-00, V-rx-01, V-rx-02-key-normalization and V-rx-05.
_CARESSE_VERSION = (bytes.fromhex("dd46973b8ba8816c798e"), bytes.fromhex("ddc45d30b18fc9b2ead3"))
_CARESSE_NORMALIZED = bytes.fromhex("dde4a752e7ea08cc76d5")
_CARESSE_CALIBRATION = bytes.fromhex("dd6f6ff906b1a73ac612")


# stawett Remote 1.3 and PM Control 1.4 (A312 section 6) in display order, including unpopulated cells.
STAWETT_LAYOUTS = {
    "keyboard/02/0": (0x12, 0x13),
    "keyboard/02/1": (0x12, 0x13, 0x70, None),
    "keyboard/02/2": (0x12, 0x13, 0x60, 0x61, 0x62, 0x63),
    "keyboard/02/3": (0x12, 0x13, 0x64, 0x65, 0x70, None),
    "keyboard/04/0": (0x12, 0x13, 0x22, 0x23, 0x50, 0x51),
    "keyboard/04/1": (0x12, 0x13, 0x22, 0x23, 0x70, 0x51),
    "keyboard/04/2": (0x12, 0x13, 0x22, 0x23, 0x60, 0x61, 0x62, 0x63),
    "keyboard/04/3": (0x12, 0x13, 0x22, 0x23, 0x70, 0x51, 0x64, 0x65),
    "keyboard/06/0": (0x12, 0x13, 0x22, 0x23, 0x32, 0x33, 0x54, 0x55),
    "keyboard/06/1": (0x12, 0x13, 0x22, 0x23, 0x32, 0x33, 0x70, 0x54),
    "keyboard/06/2": (0x12, 0x13, 0x60, 0x22, 0x23, 0x61, 0x32, 0x33, 0x62, 0x54, 0x55, 0x63),
    "keyboard/06/3": (0x12, 0x13, 0x64, 0x22, 0x23, 0x65, 0x32, 0x33, 0x70, 0x54, 0x55, None),
    "keyboard/08/0": (0x12, 0x13, 0x22, 0x23, 0x50, 0x51, 0x52, 0x53),
    "keyboard/08/1": (0x12, 0x13, 0x70, 0x22, 0x23, None, 0x50, 0x51, None, 0x52, 0x53, None),
    "keyboard/08/2": (0x12, 0x13, 0x60, 0x22, 0x23, 0x61, 0x50, 0x51, 0x62, 0x52, 0x53, 0x63),
    "keyboard/08/3": (0x12, 0x13, 0x64, 0x22, 0x23, 0x65, 0x50, 0x51, 0x70, 0x52, 0x53, None),
    "chair/02": (0x50, 0x51),
    "chair/04": (0x12, 0x13, 0x22, 0x23, 0x50, 0x51),
    "chair/06": (0x12, 0x13, 0x22, 0x23, 0x50, 0x51, 0x32, 0x33),
    "chair/08": (0x12, 0x13, 0x22, 0x23, 0x50, 0x51, 0x32, 0x33),
}


class _Receiver:
    # Link lost at 90 ms. The next 60 ms tick detects it, then cleanup checks the link.
    loss_deadline_ms = 180

    def __init__(self, route: Route) -> None:
        self.stawett = route.bed_type == "stawett_remote"
        self.keyboard = self.stawett or route.bed_type == "caresse_limoss"
        chair = route.entry_data.get("product_type", "bed" if self.keyboard else "chair") != "bed"
        light = not chair and route.entry_data.get("has_light", False)
        massage = not chair and route.entry_data.get("has_massage", False)
        self.key_count = route.receiver_options.get("key_count", 8)
        self.axes = _AXES
        if self.stawett:
            keys = self.key_count if self.key_count in (2, 4, 6, 8) else 8
            self.axes = _AXES[: keys // 2]
            features = int(light) + 2 * int(massage)
            table = f"chair/{keys:02}" if chair else f"keyboard/{keys:02}/{features}"
            self.keys = {op for op in STAWETT_LAYOUTS[table] if op is not None}
        else:
            self.keys = {0x12, 0x13, 0x22, 0x23, 0x50, 0x51}
            if not chair:
                self.keys.update((0x52, 0x53))
            elif self.keyboard:
                self.keys.update((0x32, 0x33))
            if massage:
                self.keys.update((0x64, 0x65) if light else (0x60, 0x61, 0x62, 0x63))
            if light:
                self.keys.add(0x70)
        self.feature_off = {
            op for op, enabled in ((0x66, massage), (0x71, light)) if self.keyboard and enabled
        }
        self.flags = bytes(
            bool(route.entry_data.get(f"reverse_motor_{axis}")) for axis in range(1, 5)
        )
        self.release = bytes((0x80 if self.keyboard else 0xFF,)) + self.flags
        self.missed = route.receiver_options.get("miss_capabilities", 0)
        self.normalize_keys = route.bed_type == "caresse_limoss" and route.receiver_options.get("normalize_keys", False)
        self.drop_hold = chair and route.receiver_options.get("drop_hold", False)
        self.interrupted: int | None = None
        self.positions = list(route.receiver_options.get("positions", [48, -96, 144, 192]))
        self.targets: dict[int, int] = {}
        self.held: int | None = None
        self.last_ms = 0
        self.subscribed = False
        self.expected: tuple[int, ...] = ()
        self.burst = b""
        self.remaining = 0
        self.counter = 0

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        if self.held is not None and self.held in (0x12, 0x13, 0x22, 0x23, 0x32, 0x33):
            axis = (self.held >> 4) - 1
            direction = -1 if (self.held & 1) ^ self.flags[axis] else 1
            raw = self.positions[axis] + direction * elapsed
            self.positions[axis] = max(-(2**31), min(2**31 - 1, raw))
        for axis, target in self.targets.items():
            distance = target - self.positions[axis]
            self.positions[axis] += max(-elapsed, min(elapsed, distance))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "before":
            if self.held is not None or self.targets or self.remaining:
                raise ValueError("missing keyboard or recall release before next command")
            if self.expected:
                raise ValueError("incomplete query sequence")
        elif action == "disconnect":
            self.interrupted = self.held
            self.subscribed = False
            self.held = None
            self.targets.clear()
            self.remaining = 0
            self.expected = ()
        elif action == "subscribe" and uuid == _CHAR:
            self.subscribed = True
            self.expected = (2,)
        elif action == "write" and uuid == _CHAR and self.subscribed:
            body, _ = decode_dd(data)
            if reply := self._write(body):
                notify(_CHAR, reply)
        else:
            raise ValueError("unexpected Limoss keyboard GATT operation")
        return b""

    def _write(self, body: bytes) -> bytes | None:
        op, data = body[0], body[1:]
        if self.expected and self.expected[0] != op:
            raise ValueError(f"expected query {self.expected[0]:02x}")
        if self.remaining:
            if body != self.burst:
                raise ValueError("incomplete keyboard or recall burst")
            self.remaining -= 1
            return None
        # The HA STOP action can send a full release even with no active key.
        if body == self.release and not self.targets:
            self.held = None
            self.burst, self.remaining = body, 4
            return None
        if self.held is not None and self.held != op:
            raise ValueError("key changed without keyboard release")
        if op - 1 in self.axes:
            axis = (op >> 4) - 1
            if (not self.targets and axis != 0) or (self.targets and axis <= max(self.targets)):
                raise ValueError("recall must start at motor 1 and advance in order")
            self.targets[axis] = int.from_bytes(data, "big", signed=True)
            if self.stawett and axis == len(self.axes) - 1:
                return self._reply(bytes((4,)) + data)
            return None
        if self.targets:
            if body != _RECALL_RELEASE:
                raise ValueError("recall requires 03 release")
            self.targets.clear()
            self.burst, self.remaining = body, 4
            return None
        if op == 2 and data == _QUERY:
            if self.missed:
                self.missed -= 1
                return None
            self.expected = (0, 1)
            if self.stawett:
                return self._reply(bytes((2, self.key_count, 0, 0, 2)))
            if self.normalize_keys:
                return _CARESSE_NORMALIZED
            return self._reply(bytes.fromhex("0208010002"))
        if op in (0, 1) and self.expected and data == _QUERY:
            self.expected = self.expected[1:]
            if self.keyboard and not self.stawett:
                return _CARESSE_VERSION[op]
            return self._reply(bytes((op, 1 + op, 2 + op, 3 + op, 4 + op)))
        if op in self.axes and data == _ZERO and (self.expected or op == 0x10):
            self.expected = self.axes[op >> 4 :]
            raw = self.positions[(op >> 4) - 1]
            return self._reply(bytes((op,)) + raw.to_bytes(4, "big", signed=True))
        if op in self.keys and data == self.flags:
            self.held = op
        elif op == 5 and data == self.flags:
            if self.stawett:
                return self._reply(bytes((5,)) + _ZERO)
            if self.keyboard:
                return _CARESSE_CALIBRATION
        elif op in self.feature_off and data == _ZERO:
            self.burst, self.remaining = body, 9
        else:
            raise ValueError(f"unexpected keyboard body {body.hex()}")
        return None

    def _reply(self, body: bytes) -> bytes:
        self.counter += 1
        return dd_frame(body, self.counter)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if name == "calibration:unconfirmed":
            denial = (
                ("ServiceValidationError", "Turn on the confirmation to calibrate the bed.")
                if self.keyboard
                else ("ValueError", "Calibration requires explicit confirmation")
            )
            if (error, detail) == denial:
                return "HA requires confirmation before sending the calibration key"
        if not self.keyboard and (name, error, detail) == (
            "memory_recall_1",
            "ValueError",
            "Save this memory position before recalling it",
        ):
            return "FSM Relax requires a local first-axis row before a recall can send positions"
        if (
            self.drop_hold
            and self.interrupted == 0x12
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "Limoss keyboard connection changed before release",
            )
        ):
            return "The chair disconnected before its first key refresh and release"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or _CHAR not in route.layout.get("services", {}).get(
        _SERVICE, ()
    ):
        return None
    bed = _Receiver(route)
    save = "program_memory_confirmed" if bed.keyboard else "program_memory"
    control = "back_up" if bed.keyboard else "command_12"
    if bed.stawett:
        product = route.entry_data.get("product_type")
        if product in ("chair", "pm_control_chair"):
            first = "footrest_up" if product == "chair" else "chair_back_down"
            control = first if 0x12 in bed.keys else "recline"
        elif bed.key_count == 2:
            control = "bed_up"
    extra = {
        "memory:sample_after_hold": method(save, 2),
        "calibration:unconfirmed": method("calibrate", confirmed=False),
    }
    if bed.feature_off:
        extra["accessories:off"] = method("turn_off_features", False, False)
    if bed.drop_hold:
        extra["fault:link_loss"] = method("hold_control", control, 1000)
    extra["memory:restore_after_hold"] = method("recall_memory", 1, hold_ms=4500)
    extra["memory:readback"] = method(save, 2)
    return Recipe(
        bed,
        lease_control=control,
        renew=(1250, 750),
        extra=extra,
        loss_after_ms=90 if bed.drop_hold else None,
    )
