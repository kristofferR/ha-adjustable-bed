"""FurniMove and Dunlopillo direct BLE receivers.

FurniMove com.dewertokin.okinsmartcomfort 2.0.1 (18), Dec 1 ANALYSIS.md
E02/E06/E08/E11/E12 and RECHECK, establishes offline keys, P1/P2 and status.
Dunlopillo de.dewertokin.dunlopillo 2.2 (8), A113 E04–E06/E09–E11/E14/E18,
independently establishes its P1 keys, status, label write and release gates.
00000 has no release row in either report.

FurniMove com.okin.okinsmartcomfort 2.2.0 (19) is a separate app artifact.
The historical row 157 dispositions D013/D014/D030 and the Okin DOT guide
document the DOT envelope, consumer formats, query and release. The frozen
backend rows in tools/okin_remotes/master.json establish the six DOT handsets
and 83126's keys. They omit some utilities, reset bindings and timer fields.
DOT queries are exercised without inventing a reply envelope.

The GATT layouts, revision strings, initial accessory values, the hold
timeout, command effects and when reports arrive are synthetic. Neither
offline report establishes motor positions or a bed clock or alarm.
"""

from __future__ import annotations

from functools import cache
from itertools import combinations
from pathlib import Path

from scripts import wire_calls
from scripts.wire_contract import read_json

from . import Notify, Recipe, Route

BED_TYPES = ("furnimove", "dunlopillo_offline")

_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_FEEDBACK = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_DOT_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RF_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_CSS = {"90311625-25fa-3346-12ef-3cfb7a2556ac", "90311725-25fa-3346-12ef-3cfb7a2556ac"}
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
_DOT_IDS = {"90167", "91983", "93558", "97450", "97544", "98035"}
_LIGHT, _SYNC, _LOCK = 0x00020000, 0x10000000, 0x04000000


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
    elif len(frame) == 6 and frame.startswith(b"\x04\x02"):
        return int.from_bytes(frame[2:6], "big")
    raise ValueError(f"invalid {carrier} frame {frame.hex()}")


class _Receiver:
    def __init__(self, route: Route, handset: str, chars: list[str]) -> None:
        self.dunlopillo = route.bed_type == "dunlopillo_offline"
        self.handset = handset
        self.chars = chars
        # E06 and RECHECK: each CSS role clears the RF marker. A later
        # gateway name restores it, so membership alone cannot pick P1/P2.
        rf = False
        for uuid in chars:
            if uuid == _RF_NAME or uuid in _CSS:
                rf = uuid == _RF_NAME
        self.carrier = "dot" if _DOT_WRITE in chars else "rf" if rf else "ordinary"
        self.writer = _DOT_WRITE if self.carrier == "dot" else _WRITE
        if self.carrier == "dot" and (_WRITE in chars or _RF_NAME in chars):
            raise ValueError("DOT fixture must have its own carrier")
        source: dict = _OFFLINE if handset == "00000" else _catalog()[handset]
        if handset != "00000" and source["source"] != "backend":
            raise ValueError("handset keys require a captured backend row")
        self.axes = tuple(axis for axis, field in _MOTORS.items() if field + "_up" in source)
        motor_keys = [
            tuple(int(source[f"{_MOTORS[axis]}_{direction}"], 16) for direction in ("up", "down"))
            for axis in self.axes
        ]
        self.motion = {word for keys in motor_keys for word in keys}
        self.motion.update(
            left | right
            for first, second in combinations(motor_keys, 2)
            for left in first
            for right in second
        )
        self.presets = {
            int(source[key], 16)
            for key in ("flat", "zero_gravity", "quiet_sleep", "anti_snore")
            if key in source
        }
        self.keys = {
            key: int(source[key], 16)
            for key in ("ubl", "sync", "child_lock", "memory_save")
            if key in source
        }
        self.memories = {int(value, 16) for value in source.get("memory", {}).values()}
        self.save_period = int(source.get("memory_save_frequency_ms", 0))
        self.massage = {
            int(value, 16): action for action, value in source.get("massage", {}).items()
        }
        self.model = b"CU170" if route.receiver_options.get("cu170") else b""
        self.external_lock = bool(route.receiver_options.get("external_lock"))
        self.short_first_status = bool(route.receiver_options.get("short_first_status"))
        self.status_reads = 0
        self.lights = self.external_lock or self.short_first_status
        self.sync = self.external_lock
        self.locked = False
        self.held: int | None = None
        self.last_ms = 0
        self.save_at: int | None = None
        self.saved: set[int] = set()
        self.massage_keys: list[str] = []
        self.rename = b""

    def _status(self, changed: int | None = None) -> bytes:
        flags = _LIGHT * self.lights | _SYNC * self.sync | _LOCK * self.locked
        if self.model == b"CU170":
            status = bytearray(b"\x09\x0b" + bytes(8))
            status[4] = status[8] = 2 * self.lights
            status[5] = status[9] = 16 * self.sync | 4 * self.locked
            if changed == _LOCK and self.locked:
                status[9] = 4  # This sentinel leaves the prior sync state alone.
            return bytes(status)
        if self.carrier == "rf":
            mask = changed if changed is not None else _LIGHT | _SYNC | _LOCK
            return (
                bytes((0xE5, 0xFE, 6 if flags & mask else 7)) + mask.to_bytes(4, "big") + bytes(3)
            )
        word = flags.to_bytes(4, "big")
        return b"\x09\x0b" + word * 2

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.handset == "00000" and now_ms - self.last_ms > 150:
            self.held = None
        if action == "before":
            if self.handset != "00000" and self.held is not None:
                raise ValueError("FurniMove held key crossed a command boundary without release")
            return b""
        if action == "disconnect":
            self.held = self.save_at = None
        elif action in {"subscribe", "unsubscribe"} and uuid in self.chars:
            if (
                action == "subscribe"
                and uuid == _FEEDBACK
                and self.external_lock
                and self.status_reads == 1
            ):
                # Seed the newly opened subscription before the lock-only read.
                notify(uuid, self._status())
        elif action == "read" and uuid in self.chars:
            if uuid == _MODEL:
                return self.model
            if uuid == _FEEDBACK:
                self.status_reads += 1
                if self.short_first_status and self.status_reads == 1:
                    return self._status()[:-1]
                if self.external_lock and self.status_reads in (2, 3):
                    self.locked = self.status_reads == 2
                    return self._status(_LOCK)
                return self._status()
            if uuid in _REVISIONS:
                return _REVISIONS[uuid]
            raise ValueError(f"unexpected FurniMove read {uuid}")
        elif action == "write" and uuid == self.writer:
            self._write(data, now_ms, notify)
        elif action == "write" and uuid in self.chars and uuid in {_GAP_NAME, _RF_NAME}:
            # The documented receiver label is a GATT string, outside key frames.
            data.decode("utf-8")
            self.rename = data
        else:
            raise ValueError(f"unexpected FurniMove {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        carrier = self.carrier
        if carrier == "dot":
            if data == b"\x00\xb0":
                return
            if data.startswith(b"\x04\x02"):
                carrier = "ordinary"  # DOT's memory save, massage and mode consumers use P1.
        key = _word(data, carrier)
        new_press = key != self.held or now_ms - self.last_ms > 150
        self.last_ms = now_ms
        if key == 0 and self.handset != "00000":
            self.held = None
        elif key in self.motion or key in self.presets:
            if self.dunlopillo and self.locked:
                raise ValueError("Dunlopillo command reached a locked receiver")
            if carrier != self.carrier:
                raise ValueError("motor or preset on the wrong FurniMove carrier")
            self.held = key
        elif key == self.keys.get("ubl"):
            if new_press:
                self.lights = not self.lights
                if self.carrier != "dot":
                    notify(_FEEDBACK, self._status(_LIGHT))
            self.held = key
        elif key == self.keys.get("sync") or key == self.keys.get("child_lock"):
            changed = _SYNC if key == self.keys.get("sync") else _LOCK
            if new_press:
                if changed == _SYNC:
                    self.sync = not self.sync
                else:
                    self.locked = not self.locked
                notify(_FEEDBACK, self._status(changed))
            self.held = key
        elif key in self.massage:
            if self.carrier == "dot" and carrier != "ordinary":
                raise ValueError("DOT massage requires the P1 envelope")
            effect = self.massage[key]
            if effect == "MassagerStop":
                self.massage_keys.clear()
            else:
                self.massage_keys.append(effect)
        elif key in self.memories or key == self.keys.get("memory_save"):
            if self.carrier == "dot" and carrier == "dot" and key in self.memories:
                self.held = key
            elif (
                key in self.memories
                and self.save_at is not None
                and now_ms - self.save_at > self.save_period
            ):
                self.saved.add(key)
                self.save_at = None
            elif key == self.keys.get("memory_save"):
                self.save_at = now_ms
            else:
                self.held = key
        elif not (
            # The export omits reset and mode-switch keycodes. Only their
            # configured carriers are known. Do not simulate a key effect.
            (self.handset == "83126" and carrier == "ordinary")
            or (self.handset == "90167" and carrier == "dot")
            or (self.handset in {"90167", "91983", "93558"} and carrier == "ordinary")
        ):
            raise ValueError(f"unmapped FurniMove key {key:#010x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.dunlopillo
            and self.external_lock
            and name == "motion:locked"
            and error == "ServiceValidationError"
            and detail
            == "The bed reports that child lock is on. Turn it off with the bed remote before moving the bed."
        ):
            return "A113 E14/E15: the receiver lock report disables motion"
        if error != "ValueError":
            return None

        for axis, motor in zip(_MOTORS, range(1, 5), strict=True):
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
        return self._missing_binding(name, detail)

    def _missing_binding(self, name: str, detail: str) -> str | None:
        # Probe-only methods exist on all configurations. Require the actual
        # local table or frozen catalog to establish each unavailable binding.
        missing = {
            "preset_tv": "TV",
            "child_lock_toggle": "ChildLock",
            "sync_positions": "Sync",
            "preset_zero_g": "ZeroGravity",
            "preset_anti_snore": "Snore",
            "lights_toggle": "UBL",
            "set_control_mode_press_and_hold": "SwitchToPH",
        }
        known_absent = {"preset_tv"}
        if self.handset != "83126":
            known_absent.update(("child_lock_toggle", "sync_positions"))
        if self.handset not in {"90167", "91983", "93558"}:
            known_absent.update(("preset_zero_g", "set_control_mode_press_and_hold"))
        if self.handset not in {"91983", "93558"}:
            known_absent.add("preset_anti_snore")
        if "ubl" not in self.keys:
            known_absent.add("lights_toggle")
        if name in known_absent and detail == f"The selected handset has no {missing[name]} action":
            return f"Handset {self.handset} has no {missing[name]} binding"
        if (
            self.handset not in {"90167", "91983", "93558"}
            and name == "set_control_mode_press_and_release"
            and detail == "SwitchToPH is required to expose the mode section"
        ):
            return "Press-and-release is gated on the handset's press-and-hold binding"
        if (
            not self.memories
            and name in {"memory_recall_1", "memory_program_1"}
            and detail == "Memory slot is absent from the selected handset"
        ):
            return f"Handset {self.handset} has no memory slots"
        if (
            self.carrier == "dot"
            and name == "rename_device"
            and detail == "This receiver cannot be renamed"
        ):
            return "Nordic UART fixture has no receiver label characteristic"
        if name == "furnimove_massage_program_1":
            if not self.massage and detail == "FurniMove massage program must be 1–4":
                return f"Handset {self.handset} has no massage rows"
            if (
                self.massage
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
                return f"Handset {self.handset} has no massage program bindings"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    handset = (
        "00000"
        if route.bed_type == "dunlopillo_offline"
        else route.entry_data.get("furnimove_remote")
    )
    if handset not in _DOT_IDS | {"00000", "83126"}:
        return None  # Other selections, including unknown IDs, are resolved by the factory.
    chars = [char for service in route.layout.get("services", {}).values() for char in service]
    bed = _Receiver(route, handset, chars)
    extra = {}
    if bed.short_first_status:
        extra["status:retry"] = wire_calls.method("start_notify")
    if bed.external_lock:
        extra.update(
            {
                "status:locked": wire_calls.method("start_notify"),
                "motion:locked": wire_calls.method("move_back_up"),
                "status:unlocked": wire_calls.method("start_notify"),
                "motion:unlocked": wire_calls.method("move_back_up"),
            }
        )
    if bed.carrier == "dot" and not {"back", "legs"} <= set(bed.axes):
        extra["motion:actual_axes"] = wire_calls.method(
            "move_simultaneously", bed.axes[0], True, bed.axes[1], True
        )
    lease_setup = None
    if handset == "83126":
        # The original plan turns the lock on and still issues motion.
        # Release it explicitly before exercising both renewable holds.
        lease_setup = wire_calls.method("child_lock_toggle")
        extra.update(
            {
                "state:readback": wire_calls.method("read_positions"),
                "state:sync_clear": wire_calls.method("sync_positions"),
                "state:relock": wire_calls.method("child_lock_toggle"),
                "state:unlock": wire_calls.method("child_lock_toggle"),
                "massage:decrease_active_foot": wire_calls.steps(
                    wire_calls.method("set_massage_intensity", "foot", 2),
                    wire_calls.method("massage_foot_down"),
                ),
            }
        )
    return Recipe(bed, extra=extra, lease_setup=lease_setup, renew=(1200, 800))
