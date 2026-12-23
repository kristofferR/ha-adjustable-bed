"""Froli remote 1.0 (10), A108, and RÖWA remote 1.0 (4), A109.

The de.dewertokin.froliremote and de.dewertokin.rowa.de.dewertokin.rowa.remote
reports independently give the two marker-selected key formats. Froli's LED
records keep the legacy envelope on both, unlike RÖWA's. The guide gives HA's
startup, single-key admission, neutral tails and BlueZ write modes. Indicator
transitions, initial values on each link, reply timing and loss are synthetic.
No positions, SAVE acknowledgement or physical Range units are inferred.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, press

BED_TYPES = ("froli_remote", "roewa_legacy")
CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
LED = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MARKER = "00001721-0000-1000-8000-00805f9b34fb"
AUX = "90311623-25fa-3346-12ef-3cfb7a2556ac"
AUX_TX = "90311625-25fa-3346-12ef-3cfb7a2556ac"
AUX_RX = "90311725-25fa-3346-12ef-3cfb7a2556ac"

_MOTORS = {
    "four_axes": {"back": (1, 2), "legs": (4, 8), "head": (16, 32), "feet": (64, 128)},
    "hs2": {"back": (4, 8), "legs": (16, 32)},
    "hs3": {"back": (4, 8), "legs": (16, 32), "feet": (64, 128)},
    "hs4": {"head": (1, 2), "back": (4, 8), "legs": (16, 32), "feet": (64, 128)},
}
_SLOTS = (0x1000, 0x2000, 0x4000, 0x8000)
_STORE, _LIGHT = 0x10000, 0x20000
_LOCK_LED = 0x04000000
# Froli's sync, lock and third massage keys differ from their indicators.
_TOGGLES = {
    0x100: 0x10000000,
    0x200: 0x200,
    0x08000000: _LOCK_LED,
    _LIGHT: _LIGHT,
    0x80000: 0x80000,
    0x100000: 0x100000,
}
_MODES = {0x20000000: 0x20000000, 0x40000000: 0x40000000, 0x80000000: 0x08000000}


def _record(opcode: int, payload: bytes) -> bytes:
    prefix = bytes((0xE1 + len(payload), 0xFE, opcode)) + payload
    return prefix + bytes((~sum(prefix) & 255,))


@dataclass
class LegacyRemote:
    loss_write_count = 2
    loss_deadline_ms = 180  # Refresh ticks are scheduled 90 ms apart.

    layout: str
    r1: bool
    aux: bool
    ready: bool = False
    aux_subscribed: bool = False
    queried: bool = False
    held: int = 0
    neutral_due: int = 0
    save_count: int = 0
    save_slot: int = 0
    flags: int = 0
    saw_lock: bool = False
    lost_held: bool = False

    @property
    def froli(self) -> bool:
        return self.layout == "four_axes"

    def _startup(self, action: str, uuid: str, data: bytes, notify: Notify) -> None:
        if self.aux and not self.aux_subscribed:
            if (action, uuid) != ("subscribe", AUX_RX):
                raise ValueError("expected auxiliary subscription")
            self.aux_subscribed = True
        elif self.aux and not self.queried:
            if (action, uuid, data) != ("write", AUX_TX, b"\x01\x02"):
                raise ValueError("expected auxiliary Range request")
            self.queried = True
            notify(AUX_RX, bytes.fromhex("0103d8"))
        elif (action, uuid) == ("subscribe", LED):
            self.ready = True
            if not self.froli:
                # A109 odd snapshot exercises the separate, uninterpreted status octet.
                self.flags = 0x13
                notify(LED, bytes.fromhex("050b00330013a5" if self.r1 else "e6fe0b00330013a525"))
        else:
            raise ValueError("expected LED subscription")

    def _decode(self, data: bytes) -> int:
        if self.r1:
            if len(data) == 6 and data[:2] == b"\x04\x02":
                return int.from_bytes(data[2:], "big")
        elif len(data) == 8 and data[:3] == b"\xe5\xfe\x16" and sum(data) % 256 == 255:
            return int.from_bytes(data[3:7], "big")
        raise ValueError("invalid legacy key frame")

    def _save(self, key: int) -> None:
        if self.flags & _LOCK_LED:
            raise ValueError("Froli save while locked")
        if self.save_count < 9:
            if key != _STORE:
                raise ValueError("incomplete Froli arm sequence")
        elif key not in _SLOTS[:3] or self.save_slot not in (0, key):
            raise ValueError("invalid Froli save slot")
        else:
            self.save_slot = key
        self.save_count += 1
        if self.save_count == 14:
            # A completed save is a direct sequence with no neutral tail.
            self.save_count = self.save_slot = 0

    def _froli_feedback(self, key: int, notify: Notify) -> None:
        if key in _TOGGLES:
            mask = _TOGGLES[key]
            self.flags ^= mask
            if mask == _LOCK_LED and self.flags & mask:
                self.saw_lock = True
            op = 8 if key == 0x100 else 6 if self.flags & mask else 7
            notify(LED, _record(op, mask.to_bytes(4, "big")))
        elif key in _MODES or key == 0x400:
            self.flags = (self.flags & ~0x68000000) | _MODES.get(key, 0)
            # Opcode 0B preserves the outlet bit from the preceding report.
            notify(LED, _record(11, (self.flags & ~0x200).to_bytes(4, "big") + b"\xff" * 4))
        elif key not in (*_SLOTS[:3], 0x3000):
            raise ValueError("unknown Froli key")

    def _roewa_feedback(self, key: int, notify: Notify) -> None:
        if key in _SLOTS:
            self.flags = (self.flags & ~0xF000) | key
        elif key in (_STORE, _LIGHT):
            self.flags ^= key
        else:
            raise ValueError("unknown legacy RÖWA key")
        payload = self.flags.to_bytes(4, "big") + b"\xff" * 4
        notify(LED, b"\x08\x0b" + payload if self.r1 else _record(11, payload))

    def _press(self, key: int, notify: Notify) -> None:
        if self.save_count or self.froli and key == _STORE and not self.neutral_due:
            self._save(key)
        elif not key:
            if not self.neutral_due:
                raise ValueError("unexpected neutral")
            self.held = 0
            self.neutral_due -= 1
        elif self.held == key:
            self.neutral_due = 11
        elif self.neutral_due:
            raise ValueError("missing legacy key release")
        else:
            if key != 0xAA and not any(key in pair for pair in _MOTORS[self.layout].values()):
                if self.froli:
                    self._froli_feedback(key, notify)
                else:
                    self._roewa_feedback(key, notify)
            self.held = key
            self.neutral_due = 12

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.held == _MOTORS[self.layout]["back"][1]
            self.held = self.neutral_due = self.save_count = self.save_slot = 0
            self.ready = self.queried = self.aux_subscribed = False
            self.flags = 0
        elif action == "before":
            if self.neutral_due or self.save_count:
                raise ValueError("unfinished release or save")
        elif not self.ready:
            self._startup(action, uuid, data, notify)
        elif action == "write" and uuid == TX:
            self._press(self._decode(data), notify)
        else:
            raise ValueError("unexpected legacy remote operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped while the back-down key was held."
        if error != "ServiceValidationError":
            return None
        if declared:
            if (
                name == "probe:locked_save"
                and self.froli
                and self.saw_lock
                and detail
                == "The receiver reported the app's lock indicator. Clear it in the app before saving."
            ):
                return "The reported Froli child lock blocks confirmed memory saves."
            return None
        if name == "preset_flat" and detail == "Contract Test Bed does not support Flat.":
            return "Lower all sections is a held key, with no autonomous Flat preset."
        if self.froli:
            return None
        if (
            name in {f"memory_program_{slot}" for slot in range(1, 5)}
            and detail == "Contract Test Bed does not support Save memory."
        ):
            return "Legacy RÖWA has a separate Store key and no confirmed save sequence."
        for axis in ("head", "feet"):
            if (
                axis not in _MOTORS[self.layout]
                and name in (f"{axis}_up", f"{axis}_down")
                and detail == "Choose a single direction available in your bed's app layout."
            ):
                return f"The selected RÖWA remote has no {axis} keys."
        return None


def build(route: Route) -> Recipe | None:
    layout = route.variant or route.entry_data.get("protocol_variant")
    if route.bed_type not in BED_TYPES or layout not in _MOTORS:
        return None
    froli = route.bed_type == "froli_remote"
    if froli != (layout == "four_axes"):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def roles(service: str, tx: str, rx: str) -> bool:
        chars = services.get(service, [])
        modes = {"write", "write-without-response"}
        return (
            chars.count(tx) == chars.count(rx) == 1
            and not modes.isdisjoint(props.get(tx, props.get("*", modes)))
            and "notify" in props.get(rx, props.get("*", ("notify",)))
        )

    aux = not froli and AUX in services
    if not roles(CONTROL, TX, LED) or aux and not roles(AUX, AUX_TX, AUX_RX):
        return None
    bed = LegacyRemote(layout, MARKER in services[CONTROL], aux)
    observations: dict[str, tuple[str, ...]] = {}
    extra = {}
    if froli:
        extra["probe:locked_save"] = method("program_memory_confirmed", 1)
        extra["probe:unlock"] = press("toggle_child_lock")
        extra["probe:unlocked_save"] = method("program_memory_confirmed", 1)
    else:
        # AUX arrives before activation, when the controller has no live diagnostics yet.
        setup = ("status", "led_flags", "auxiliary_range") if aux else ("status", "led_flags")
        observations = {"back_up": setup, "probe:reconnected": setup}
        observations["lights_toggle"] = observations["button:memory_store"] = ("led_flags",)
        for action in ("memory_recall", "recall_memory", "hold_memory"):
            for slot in range(1, 5):
                observations[f"{action}_{slot}"] = ("led_flags",)
    extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
    extra["probe:reconnected"] = method("hold_control", "legs_up", 200)
    if froli:
        extra["probe:reconnected_light"] = method("lights_toggle")
    return Recipe(
        bed,
        renew=(1200, 800),
        loss_after_ms=135,
        observe_after_notify=("led_flags",) if froli else (),
        observe_after=observations,
        extra=extra,
    )
