"""FurniMove and Dunlopillo receiver fixtures.

The December com.dewertokin.okinsmartcomfort 2.0.1 (18) repair and recheck
(E02/E06/E08/E11/E12), and de.dewertokin.dunlopillo 2.2 (8) corrected A113
(E04–E06/E09–E11/E14/E18) establish the two offline controls independently.
Both reports stop at the configured handset boundary. Neither 00000 sends
a release key, reports positions or sets a bed clock.

For the separate com.okin.okinsmartcomfort 2.2.0 (19) artifact, the full
report was unavailable. Sources are historical row 157 (D012–D020, D029–D058),
docs/beds/furnimove.md, the DOT guide and tools/okin_remotes/master.json.
The status probe exercises the DOT light field with synthetic padding.
The mixed RF/DOT layout is a precedence test. GATT properties, identities,
initial state, switch effects, report timing and faults are synthetic.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from scripts.wire_calls import Description, method, steps
from scripts.wire_contract import read_json

from . import Notify, Recipe, Route

BED_TYPES = ("furnimove", "dunlopillo_offline")

_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_FEEDBACK = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_DOT_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_DOT_FEEDBACK = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_RF_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_CSS_WRITE = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_CSS_NOTIFY = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_GAP_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_REVISIONS = {
    "00002a27-0000-1000-8000-00805f9b34fb": b"1",
    "00002a28-0000-1000-8000-00805f9b34fb": b"2",
    "00002a26-0000-1000-8000-00805f9b34fb": b"3",
}
_MOTORS = {"head": "tilt", "back": "back", "legs": "legs", "feet": "feet"}
_OFFLINE = {
    "back_up": "0x1",
    "back_down": "0x2",
    "legs_up": "0x4",
    "legs_down": "0x8",
    "flat": "0x10000000",
}
_RF1058 = {"90167", "91983", "93558"}
_DOT_IDS = _RF1058 | {"97450", "97544", "98035"}
_LIGHT, _SYNC, _LOCK = 0x00020000, 0x10000000, 0x04000000
# Utilities omitted from the normalized export. The September catalog
# literals match row 157’s independent semantic and frame hashes.
_RESET = {"83126": {0xAA, 0x55}, "90167": {0x100000AA}}
_MODES = {0x08010000, 0x01800000}


@cache
def _catalog() -> dict:
    return read_json(Path(__file__).resolve().parents[2] / "tools/okin_remotes/master.json")


def _word(frame: bytes, carrier: str) -> int:
    if carrier == "rf":
        if len(frame) == 8 and frame.startswith(b"\xe5\xfe\x16") and sum(frame) & 0xFF == 0xFF:
            return int.from_bytes(frame[3:7], "big")
    elif carrier == "dot":
        if len(frame) == 7 and frame.startswith(b"\x05\x02") and frame[6] == 0:
            return int.from_bytes(frame[2:6], "big")
    elif carrier == "ordinary" and len(frame) == 6 and frame.startswith(b"\x04\x02"):
        return int.from_bytes(frame[2:6], "big")
    raise ValueError(f"invalid {carrier} frame {frame.hex()}")


class _Receiver:
    def __init__(self, route: Route, handset: str, chars: list[str]) -> None:
        self.dunlopillo = route.bed_type == "dunlopillo_offline"
        self.handset = handset
        self.chars = chars
        # Both CSS characteristics clear the RF marker. The last match wins,
        # independently of the writer, even in the legacy mixed GATT fixture.
        rf = False
        self.writer = _WRITE
        for uuid in chars:
            if not self.dunlopillo and uuid in {_RF_NAME, _CSS_WRITE, _CSS_NOTIFY}:
                rf = uuid == _RF_NAME
            if not self.dunlopillo and uuid in {_WRITE, _DOT_WRITE}:
                self.writer = uuid
        self.dot = not self.dunlopillo and _DOT_WRITE in chars
        self.carrier = "rf" if rf else "dot" if self.dot else "ordinary"
        self.label = _RF_NAME if rf else _GAP_NAME
        table: dict = _OFFLINE if handset == "00000" else _catalog()[handset]
        if handset != "00000" and table["source"] != "backend":
            raise ValueError("handset keys require a captured backend row")
        self.axes = tuple(axis for axis, field in _MOTORS.items() if field + "_up" in table)
        first, second = (
            {int(table[f"{_MOTORS[axis]}_{direction}"], 16) for direction in ("up", "down")}
            for axis in self.axes
        )
        self.motion = first | second | {a | b for a in first for b in second}
        self.keys = {
            key: int(table[key], 16)
            for key in (
                "flat",
                "zero_gravity",
                "quiet_sleep",
                "anti_snore",
                "ubl",
                "sync",
                "child_lock",
                "memory_save",
            )
            if key in table
        }
        self.memories = {int(value, 16) for value in table.get("memory", {}).values()}
        self.save_delay = table.get("memory_save_duration_ms", 0) + 2 * table.get(
            "memory_save_frequency_ms", 0
        )
        self.massage = {
            int(value, 16): action
            for action, value in table.get("massage", {}).items()
            if action not in ("MassageAll", "MassagerHead", "MassagerFeet")
        }
        options = route.receiver_options
        self.cu170 = bool(options.get("cu170"))
        self.external_lock = bool(options.get("external_lock"))
        self.short_first_status = bool(options.get("short_first_status"))
        self.missing_status = bool(options.get("missing_status"))
        self.link_loss = bool(options.get("link_loss"))
        self.status_reads = 0
        self.flags = _LIGHT if options.get("light_on") else 0
        self.held: tuple[str, int] | None = None
        self.second_release = False
        self.query_due = False
        self.save_since: int | None = None

    def _status(self) -> bytes:
        word = self.flags.to_bytes(4, "big")
        return b"\x09\x0b" + word * 2

    def _read_status(self) -> bytes:
        self.status_reads += 1
        if self.dunlopillo:
            if self.cu170:
                if self.external_lock and self.status_reads == 2:
                    self.flags |= _LOCK
                    # A113 E14: a 04 mask preserves the previous sync state.
                    return bytes.fromhex("09000000000400000004")
                self.flags &= ~_LOCK
                return bytes.fromhex("09000000021000000210")
            if self.short_first_status:
                report = bytes.fromhex("09001402000010000000")
                return report[:-1] if self.status_reads == 1 else report
            return bytes.fromhex("09000000000000000000")
        if self.handset == "00000":
            # FurniMove P2-offset4-off and P1-mask-intersection fixtures.
            if self.carrier == "rf":
                return bytes.fromhex("e6fe0700140200000000")
            return bytes.fromhex("080b1402000010020000")
        return self._status()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.held = None
            self.save_since = None
            self.second_release = self.query_due = False
            return b""
        if action == "before":
            if self.held or self.second_release:
                raise ValueError("FurniMove press crossed a command boundary without release")
            if self.query_due or self.save_since is not None:
                raise ValueError("incomplete light query or memory save")
            return b""
        if uuid not in self.chars:
            raise ValueError(f"unknown FurniMove characteristic {uuid}")
        if action == "subscribe" and uuid in {_FEEDBACK, _DOT_FEEDBACK, _CSS_NOTIFY}:
            if self.external_lock and uuid == _FEEDBACK and self.status_reads == 1:
                # Deliver a fresh sync value before the lock-only mask on this subscription.
                notify(uuid, bytes.fromhex("09000000021000000210"))
            return b""
        if action == "read":
            if uuid == _MODEL:
                if self.dunlopillo:
                    return b"CU170" if self.cu170 else b"other"
                return b"HE150"
            if uuid == _FEEDBACK and not self.dot:
                return self._read_status()
            if uuid in _REVISIONS and not self.dunlopillo:
                return _REVISIONS[uuid]
        if action == "write" and uuid == self.writer:
            self._write(data, now_ms, notify)
            return b""
        if action == "write" and uuid == self.label and data.decode("utf-8").strip():
            return b""
        raise ValueError(f"unexpected FurniMove {action} on {uuid}")

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.dot and data == b"\x00\xb0":
            if self.held or self.second_release or self.save_since is not None:
                raise ValueError("DOT query before release or slot")
            self.query_due = False
            self.status_reads += 1
            if self.handset in _DOT_IDS and not (self.missing_status and self.status_reads <= 2):
                # Only byte 13 is modeled. The other bytes are synthetic, including
                # the nonmatching header so no second parser can override UBL.
                notify(_DOT_FEEDBACK, bytes(13) + bytes([bool(self.flags & _LIGHT), 0]))
            return
        if self.query_due:
            raise ValueError("missing DOT light query")
        # Memory programming, mode and massage use P1 even on DOT.
        carrier = (
            "ordinary" if self.carrier == "dot" and data.startswith(b"\x04\x02") else self.carrier
        )
        key = _word(data, carrier)
        if self.handset == "00000":
            if self.dunlopillo and self.flags & _LOCK:
                raise ValueError("Dunlopillo movement while locked")
            if key not in self.motion and key != self.keys["flat"]:
                raise ValueError(f"unmapped offline key {key:#010x}")
            return  # Ending the refresh is the only release.
        if self.second_release:
            if key != 0 or carrier != self.carrier:
                raise ValueError("missing second main release")
            self.second_release = False
            return
        if self.held:
            pressed_carrier, pressed = self.held
            if self.held == (carrier, key):
                return
            if key or pressed_carrier != carrier:
                raise ValueError("wrong or missing FurniMove release")
            self.held = None
            self.query_due = self.dot and pressed == self.keys["ubl"]
            self.second_release = not self.dot and (
                pressed in self.motion
                or pressed in _RESET.get(self.handset, ())
                or pressed in {self.keys["flat"], self.keys["ubl"]}
            )
            return
        if self.save_since is not None:
            if carrier != "ordinary":
                raise ValueError("memory programming requires P1")
            # 97544 shares the save key with slot 1. Only the delayed write selects it.
            if key in self.memories and now_ms - self.save_since >= self.save_delay:
                self.save_since = None
            elif key != self.keys["memory_save"]:
                raise ValueError("missing or early memory slot")
            return
        if carrier == "ordinary" and key == self.keys.get("memory_save"):
            self.save_since = now_ms
            return
        if carrier == "ordinary" and key in self.massage:
            if self.massage[key] != "MassagerStop":
                self.held = (carrier, key)
            return
        if carrier == "ordinary" and self.handset in _RF1058 and key in _MODES:
            self.held = (carrier, key)
            return
        if carrier != self.carrier:
            raise ValueError("wrong FurniMove consumer format")
        if key == 0:
            return  # Explicit STOP with no preceding hold.
        if not (
            key in self.motion
            or key in self.memories
            or key in _RESET.get(self.handset, ())
            or key in self.keys.values()
            and key != self.keys.get("memory_save")
        ):
            raise ValueError(f"unmapped FurniMove key {key:#010x}")
        self.held = (carrier, key)
        for action, mask in (("ubl", _LIGHT), ("sync", _SYNC), ("child_lock", _LOCK)):
            if key == self.keys.get(action):
                self.flags ^= mask
                if not self.dot:
                    notify(_FEEDBACK, self._status())

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error == "ServiceValidationError":
            if (
                self.dunlopillo
                and self.external_lock
                and self.cu170
                and self.status_reads >= 2
                and declared
                and name == "motion:locked"
                and detail
                == "The bed reports that child lock is on. Turn it off with the bed remote before moving the bed."
            ):
                return "Dunlopillo suppresses movement on an active lock report"
            if (
                self.missing_status
                and self.carrier == "dot"
                and self.status_reads >= 2
                and name in {"lights_on", "lights_off"}
                and detail
                == "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed reports it, then try again."
            ):
                return "Absolute light actions need a report. Both initial DOT queries went unanswered."
            return None
        if error != "ValueError":
            return None

        for motor, axis in enumerate(_MOTORS, 1):
            for direction, suffix in (("up", "Out"), ("down", "In")):
                if (
                    axis not in self.axes
                    and name == f"{axis}_{direction}"
                    and detail == f"The selected handset has no M{motor}{suffix} action"
                ):
                    return f"Handset {self.handset} has no {axis} motor"
        if (
            name == "move_back_legs_up"
            and not {"back", "legs"} <= set(self.axes)
            and detail == "Choose two different motors this remote has"
        ):
            return f"Handset {self.handset} selects {' and '.join(self.axes)} for simultaneous movement"
        bindings = {
            "preset_tv": ("TV", False),
            "child_lock_toggle": ("ChildLock", "child_lock" in self.keys),
            "sync_positions": ("Sync", "sync" in self.keys),
            "preset_zero_g": ("ZeroGravity", "zero_gravity" in self.keys),
            "preset_anti_snore": ("Snore", self.handset in _RF1058),
            "lights_toggle": ("UBL", "ubl" in self.keys),
            "set_control_mode_press_and_hold": ("SwitchToPH", self.handset in _RF1058),
        }
        if name in bindings:
            binding, available = bindings[name]
            if not available and detail == f"The selected handset has no {binding} action":
                return f"Handset {self.handset} has no {binding} binding"
        if (
            self.handset not in _RF1058
            and name == "set_control_mode_press_and_release"
            and detail == "SwitchToPH is required to expose the mode section"
        ):
            return "Press-and-release requires the handset's press-and-hold binding"
        if (
            not self.memories
            and name in {"memory_recall_1", "memory_program_1"}
            and detail == "Memory slot is absent from the selected handset"
        ):
            return f"Handset {self.handset} has no memory slots"
        if (
            self.label not in self.chars
            and name == "rename_device"
            and detail == "This receiver cannot be renamed"
        ):
            return "The selected receiver has no writable name characteristic"
        if name == "furnimove_massage_program_1":
            if not self.massage and detail == "FurniMove massage program must be 1–4":
                return f"Handset {self.handset} has no massage rows"
            if (
                "MassagerWave" in self.massage.values()
                and "Massager1" not in self.massage.values()
                and detail == "This remote has no such massage program"
            ):
                return f"Handset {self.handset} provides Wave without massage program 1"
        if not self.massage:
            if (
                name in {"massage_toggle", "massage_foot_toggle", "massage_head_toggle"}
                and detail == "Unsupported massage intensity"
            ):
                return f"Handset {self.handset} has no massage toggle binding"
            if (
                name
                in {
                    "massage_foot_down",
                    "massage_foot_up",
                    "massage_head_down",
                    "massage_head_up",
                    "massage_intensity_down",
                    "massage_intensity_up",
                }
                and detail == "The handset does not expose massage"
            ):
                return f"Handset {self.handset} has no massage intensity bindings"
            if (
                name == "massage_mode_step"
                and detail == "The selected handset has no massage programs"
            ):
                return f"Handset {self.handset} has no massage programs"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    handset = (
        "00000"
        if route.bed_type == "dunlopillo_offline"
        else route.entry_data.get("furnimove_remote", "00000")
    )
    if handset not in _DOT_IDS | {"00000", "83126"}:
        return None
    chars = [char for service in route.layout.get("services", {}).values() for char in service]
    required = {_DOT_WRITE, _DOT_FEEDBACK} if handset in _DOT_IDS else {_WRITE, _FEEDBACK}
    if not required.issubset(chars):
        return None
    bed = _Receiver(route, handset, chars)
    if (bed.carrier == "dot") != (handset in _DOT_IDS) or (
        handset == "83126" and bed.carrier != "ordinary"
    ):
        return None
    extra: dict[str, Description] = {}
    if bed.short_first_status:
        extra["status:retry"] = method("start_notify")
    if bed.external_lock:
        extra["status:locked"] = method("start_notify")
        extra["motion:locked"] = method("move_back_up")
        extra["status:unlocked"] = method("start_notify")
        extra["motion:unlocked"] = method("move_back_up")
    if not bed.dunlopillo:
        first, second = bed.axes
        if bed.axes != ("back", "legs"):
            extra["motion:actual_axes"] = method("move_simultaneously", first, True, second, True)
        extra["motion:both_down"] = method("move_simultaneously", first, False, second, False)
    if bed.missing_status:
        extra["light:recovered_off"] = method("lights_off")
        extra["light:recovered_on"] = method("lights_on")
    if bed.link_loss:
        extra["fault:link_loss"] = method("move_simultaneously", "back", True, "legs", True)
        extra["motion:reconnected"] = method("move_back_up")
    setup = None
    if handset == "83126":
        # The plan already toggled the lock. Exercise the leases after clearing it.
        setup = method("child_lock_toggle")
        extra["state:readback"] = method("read_positions")
        extra["state:sync_clear"] = method("sync_positions")
        extra["massage:active_foot_down"] = steps(
            method("set_massage_intensity", "foot", 2), method("massage_foot_down")
        )
    return Recipe(
        bed,
        extra=extra,
        lease_setup=setup,
        renew=(1200, 800),
        loss_after_ms=155 if bed.link_loss else None,
    )
