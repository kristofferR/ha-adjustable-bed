"""Vibradorm receivers, selected by the actual layout and app settings.

Sources are de.fuse.lattoflex.lattoflex 1.3.1 (11) final E04–E14,
de.vibradorm.diamant 0.3 (3) repair 002 and de.vibradorm.werkmeister 0.2
(2) repair 001, and de.vibradorm.riposa 1.5 (16) with its scoped recheck. The generic two-motor route uses docs/beds/vibradorm.md
and the legacy literals in tests/vibradorm_vectors.py. The GATT inventory,
identity, memory contents, travel, reply latency and link loss are synthetic.
"""

from __future__ import annotations

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import cover, method, press, set_value, steps

BED_TYPES = ("lattoflex", "vibradorm", "vibradorm_app")

_VENDOR = "-9f03-0de5-96c5-b8f4f3081186"
_STANDARD = "-0000-1000-8000-00805f9b34fb"
_SERVICE = "00001525" + _VENDOR
_MOTOR = "00001526" + _VENDOR
_LIGHT = "00001529" + _VENDOR
_CBI = "00001550" + _VENDOR
_RESPONSE = "00001551" + _VENDOR
_NAME = "00002a00" + _STANDARD
_READS = {
    _NAME: b"Bed",
    "00002a29" + _STANDARD: b"Test",
    "00002a24" + _STANDARD: b" Model B\x00",
    "00002a26" + _STANDARD: b" 1.2 ",
    "00002a28" + _STANDARD: b"2.1\x00",
}
_READ_ORDER = tuple(_READS)
_SLOTS = (0x0E, 0x0F, 0x0C, 0x1A, 0x1B, 0x1C)
_MANAGEMENT = "00001533" + _VENDOR


class Lattoflex:
    """P1. A direction or a target goes idle as repeat traffic ends. 0000 is Reset."""

    _directions = (3, 2, 11, 10, 9, 8, 5, 4, 7, 6)

    def __init__(self) -> None:
        self._subscribed = False
        self._pulse: tuple[int, int] | None = None
        self._target: tuple[bytes, int] | None = None
        self._axes = bytearray.fromhex("7dfa7dc8fa")
        self._accessories = {0x11: (3, 60), 0x35: (0, 1)}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self._subscribed = False
            self._pulse = None
            return b""
        if action == "subscribe" and uuid == _RESPONSE:
            self._subscribed = True
            return b""
        if action != "write" or uuid != _CBI or not self._subscribed:
            raise ValueError("Lattoflex needs the subscribed CBI channel")

        # Synthetic travel of one unit per 4 ms, at most 100 ms per refresh.
        if self._pulse is not None:
            index, start = self._pulse
            delta = min(100, now_ms - start) // 4
            axis = index // 2
            value = self._axes[axis] + (delta if index % 2 == 0 else -delta)
            self._axes[axis] = max(0, min(250, value))
            self._pulse = None
        if self._target is not None:
            targets, start = self._target
            step = min(140, now_ms - start) // 4
            for axis, target in enumerate(targets):
                self._axes[axis] += max(-step, min(step, target - self._axes[axis]))
            self._target = None
        if data == b"\x00\x3d\x3d":
            notify(_RESPONSE, bytes.fromhex("3d1f06310000000000"))
        elif data == b"\x00\x3d\x3f":
            notify(_RESPONSE, b"\x3f\x01" + bytes(self._axes) + b"\x00")
        elif data in (b"\x00\x3d\x11", b"\x00\x3d\x35"):
            level, minutes = self._accessories[data[2]]
            notify(_RESPONSE, bytes((data[2], int(level > 0), level, minutes)))
        elif len(data) == 2 and data[0] == 0 and data[1] in self._directions:
            self._pulse = self._directions.index(data[1]), now_ms
        elif data == b"\x00\x00":
            self._target = bytes(5), now_ms
        elif len(data) == 9 and data[:4] == b"\x00\x0e\x01\x3f" and max(data[4:]) <= 250:
            self._target = data[4:], now_ms
        elif (
            len(data) == 4
            and data[0] == 0
            and data[1] in self._accessories
            and data[2] <= 6
            and data[3] <= 60
        ):
            self._accessories[data[1]] = data[2], data[3]
        else:
            raise ValueError(f"Invalid Lattoflex command {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class _Buttons:
    """A held packet cannot change before release. Saves end in four STOPs."""

    def __init__(self) -> None:
        self.subscribed = False
        self.held: bytes | None = None
        self.toggle = 0
        self.stores = 0
        self.releases = 0

    def boundary(self) -> None:
        if self.held or self.stores or self.releases:
            raise ValueError("Movement or memory sequence missing release")

    def release(self) -> None:
        if self.stores:
            raise ValueError("Incomplete memory store")
        self.held = None
        if self.releases:
            self.releases -= 1

    def store(self, opcode: int) -> None:
        if opcode == 0x0D and self.stores < 4:
            self.stores += 1
        elif self.stores == 4 and opcode in _SLOTS:
            self.stores = 0
            self.releases = 4
        else:
            raise ValueError("Expected four STORE words then a memory slot")


class Legacy(_Buttons):
    """Generic 1526 motors, 1529 light and per-send CBI toggle."""

    def __init__(self) -> None:
        super().__init__()
        self._position = [3500, 7000]
        self._memory = {slot: [2100, 2800] for slot in _SLOTS}

    def _move(self, data: bytes) -> None:
        if self.held not in (None, data) or len(data) != 1:
            raise ValueError("Changed legacy motion without FF")
        opcode = data[0]
        # One percent per pulse, saturating at the guide's estimated travel limits.
        if opcode in (11, 10, 9, 8):
            axis = int(opcode in (9, 8))
            step = (70, 140)[axis]
            value = self._position[axis] + (step if opcode % 2 else -step)
            self._position[axis] = max(0, min(100 * step, value))
        elif opcode == 0 or opcode in _SLOTS:
            targets = [0, 0] if opcode == 0 else self._memory[opcode]
            for axis, step in enumerate((70, 140)):
                diff = targets[axis] - self._position[axis]
                self._position[axis] += max(-step, min(step, diff))
        else:
            raise ValueError("Unknown two-motor command")
        self.held = data

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.boundary()
        elif action == "subscribe" and uuid == _RESPONSE:
            self.subscribed = True
        elif action != "write" or not self.subscribed:
            raise ValueError("Expected a subscribed legacy receiver")
        elif uuid == _MOTOR and data == b"\xff":
            self.release()
        elif self.releases or (self.held and uuid != _MOTOR) or (self.stores and uuid != _CBI):
            raise ValueError("Interrupted legacy command")
        elif uuid == _MOTOR:
            self._move(data)
        elif uuid == _LIGHT and data in (bytes(3), b"\xff\x00\x00"):
            pass
        elif uuid == _CBI and len(data) >= 2 and data[0] == self.toggle:
            self.toggle ^= 0x80
            if len(data) == 2:
                self.store(data[1])
                if data[1] in _SLOTS:
                    self._memory[data[1]] = self._position.copy()
            elif self.stores:
                raise ValueError("Interrupted legacy store")
            elif data[1:] == b"\x3d\x3f":
                counts = b"".join(value.to_bytes(2) for value in self._position)
                notify(_RESPONSE, b"\x20\x3f\x00" + counts)
            elif data[1:] not in (b"\x34\x01", b"\x34\x00"):
                raise ValueError("Invalid legacy CBI command")
        else:
            raise ValueError("Unexpected legacy endpoint or toggle")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


_ZONE_KEYS = {
    f"massage_{zone}_{action}" for zone in ("head", "foot") for action in ("toggle", "up", "down")
}
_WAVES = {f"select:vibradorm_app_massage_wave={wave}" for wave in range(1, 5)}


class Remote(_Buttons):
    """Caresse P1 type 2 or restored P2 type 6, Werkmeister P1 type 7."""

    loss_deadline_ms = 214  # Third attempt after two 100 ms cycles with 7 ms writes.

    def __init__(self, control: str) -> None:
        super().__init__()
        self.control = control
        self._info = 0
        self._sync = False
        self._pending: int | None = None
        self._massage = "off"
        self._modes_seen: set[str] = set()
        self._lost_feet = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        basic = self.control == "2"
        if action == "disconnect":
            self._lost_feet = self.control == "7" and self.held in (b"\x00\x05", b"\x80\x05")
            self.subscribed = False
            self.held = self._pending = None  # The bit goes on over a reconnect.
        elif action == "before":
            self.boundary()
            if self._info or self._pending is not None:
                raise ValueError("Unfinished information or sync exchange")
        elif action == "subscribe" and uuid == _RESPONSE and not basic:
            self.subscribed = True
        elif not basic and not self.subscribed:
            raise ValueError("CBI app requires notifications")
        elif action == "read":
            self.boundary()
            if self._info >= len(_READ_ORDER) or uuid != _READ_ORDER[self._info]:
                raise ValueError("Out-of-order information read")
            self._info += 1
            if basic and self._info == len(_READS):
                self._info = 0
            return _READS[uuid]
        elif action != "write" or uuid != (_MOTOR if basic else _CBI):
            raise ValueError("Wrong app operation or endpoint")
        elif self._info:
            if self._info < len(_READS) or data != b"\x01\xa0\xc8":
                raise ValueError("Expected article request after five reads")
            self._info = (self._info + 1) % (len(_READS) + 3)
            notify(_RESPONSE, b"\x21\xa0\xc8 A\x00 ")
        elif data == (b"\xff" if basic else b"\x00\xff"):
            self.release()
            self._pending = None
        elif self.releases or self.held:
            if data != self.held:
                raise ValueError("Missing app release or changed held packet")
        elif basic:
            if data not in (b"\x0b", b"\x0a", b"\x09", b"\x08", b"\x10", b"\x00"):
                raise ValueError("Not a Caresse two-section movement")
            self.held = data
        else:
            self._command(data, notify)
        return b""

    def _command(self, data: bytes, notify: Notify) -> None:
        if len(data) < 2:
            raise ValueError("Incomplete CBI word")
        high, opcode = data[:2]
        werkmeister = self.control == "7"
        group = 0 if werkmeister else 0x10
        if self._pending is not None:
            if data != bytes((self.toggle, self._pending)):
                raise ValueError("Wrong sync action for last status")
            self.toggle ^= 0x80
            self._sync = opcode == 0x18
            self._pending = None
            self.held = data
        elif self.stores == 4:
            if len(data) != 2 or high != 0:
                raise ValueError("Save consumes a fifth toggle but the slot word is literal")
            self.store(opcode)
            self.toggle ^= 0x80
        elif self.stores or opcode == 0x0D:
            if len(data) != 2 or high != self.toggle:
                raise ValueError("Invalid app STORE word")
            self.store(opcode)
            self.toggle ^= 0x80
        elif opcode == 0x11 and high in (group, group | 0x80):
            levels = (0, 32, 64, 96, 128, 160, 192, 224, 250) if werkmeister else range(7)
            if len(data) != 4 or data[2] not in levels or data[3] > 60:
                raise ValueError("Invalid floor light level or timer")
            # A floor toggle advances before construction, a level does not.
            # Both advance on construction and again on execution (E08).
            self.toggle = high & 0x80
        elif (
            high == self.toggle
            and len(data) == 2
            and (
                opcode in (0, 2, 3, 8, 9, 10, 11, 16, *_SLOTS) or (werkmeister and opcode in (4, 5))
            )
        ):
            self.toggle ^= 0x80
            self.held = data
        elif werkmeister and data == bytes((self.toggle, 0x3D, 0x3F)):
            self.toggle ^= 0x80
            self._pending = 0x19 if self._sync else 0x18
            notify(_RESPONSE, bytes.fromhex("203f40" if self._sync else "3f0000"))
        elif not werkmeister and high == group | self.toggle:
            self._accessory(opcode, data[2:])
            self.toggle ^= 0x80
        else:
            raise ValueError(f"Unknown app command or wrong toggle {data.hex()}")

    def _accessory(self, opcode: int, args: bytes) -> None:
        if opcode == 0x77 and (
            not args
            or (len(args) == 5 and args[:2] == b"\x01\x00")
            or (len(args) == 2 and args[0] == 8 and args[1] in (1, 2, 3))
            or (len(args) == 2 and args[0] == 9 and args[1] in range(2, 19, 2))
        ):
            return
        if opcode == 0x34 and args == b"\x00":
            self._massage = "off"
            return
        if (
            opcode == 0x30
            and len(args) == 8
            and args[0] <= 4
            and 1 <= args[1] <= 5
            and max(args[2:4]) <= 5
            and args[4:] == bytes(4)
        ):
            mode = "automatic" if args[0] else "individual"
            if self._massage not in ("off", mode):
                raise ValueError("Switching massage modes requires an off frame first")
            self._massage = mode
            self._modes_seen.add(mode)
            return
        raise ValueError("Invalid restored Caresse accessory command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self._lost_feet
            and declared
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "Not connected")
        ):
            return (
                "The Werkmeister link dropped during feet-up before its next refresh and release."
            )
        if error != "ValueError":
            return None
        if (
            not declared
            and detail == "This bed model does not offer that control"
            and (
                (self.control == "2" and name in ("head_up", "head_down"))
                or (self.control != "7" and name in ("feet_up", "feet_down"))
            )
        ):
            return "This Caresse layout has no independent control for this section."
        if self.control == "2" and not declared:
            if name in ("memory_recall_1", "memory_program_1") and detail == (
                "Memory slot must be an integer from 1 to 0"
            ):
                return "Fresh Caresse type 2 has no memory slots."
            if name in ("lights_toggle", "lights_on", "lights_off") and detail == (
                "This bed model has no floor light"
            ):
                return "Fresh Caresse has no floor light enabled."
        if name in _ZONE_KEYS and detail == (
            "This massage control is not available in the current massage mode"
        ):
            if self.control != "6" and not declared:
                return "This remote has no massage controls."
            if self.control == "6" and declared and "individual" in self._modes_seen:
                return "The initial zone probes precede massage activation."
        if (
            self.control == "6"
            and declared
            and name in _WAVES
            and self._modes_seen == {"individual", "automatic"}
            and detail == "Wave needs automatic massage and a wave option from 1 to 4"
        ):
            return "The wave selector is probed in Individual mode and needs Automatic."
        return None


class Vmat(_Buttons):
    """Vib Control 1.11 (50), E-boundary, E-motor, E-memory, E-light and E-massage."""

    _levels = (0, 32, 64, 96, 128, 160, 192, 224, 250)
    _palette = frozenset(map(bytes.fromhex, (
        "008a00", "00aaa8", "1aa1e2", "0050ee", "6a00ff", "aa00ff", "f472d0", "d80073",
        "a20024", "e51300", "fa6800", "efa209", "e3c800", "825a2c", "6d8764", "647687",
        "76708a", "ffffff",
    )))

    def __init__(self, remote: int) -> None:
        super().__init__()
        self.basic = remote <= 6 or remote == 12
        self.floor = remote in (1, 4, 5, 6, 7, 8, 9, 10)
        self.sync = 7 <= remote <= 11
        self.accessories = remote in (12, 13)
        self.motor = _MOTOR if self.basic else _CBI
        self.moves = {0, 8, 9, 10, 11, 16}
        if remote in (11, 13):
            self.moves.update((2, 3))
        if remote == 13:
            self.moves.update((4, 5))
        self._status = False
        self._pending: int | None = None
        self._read = 0
        self._last_write: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.boundary()
            if self._read or self._pending is not None:
                raise ValueError("Incomplete VMAT information or sync query")
        elif action == "subscribe" and uuid == _RESPONSE:
            self.subscribed = True
        elif not self.subscribed:
            raise ValueError("Every VMAT remote subscribes to CBI responses")
        elif action == "read" and uuid == _READ_ORDER[2 + self._read]:
            self._read = (self._read + 1) % 3
            return _READS[uuid]
        elif action == "write":
            release = uuid == self.motor and data == (b"\xff" if self.basic else b"\x00\xff")
            if not release and self._last_write is not None and now_ms - self._last_write < 100:
                raise ValueError("VMAT ordinary writes require a gap after delivery")
            self._last_write = now_ms
            if release:
                self.release()
                self._pending = None
            elif self.held is not None or self.releases:
                if uuid != self.motor or data != self.held:
                    raise ValueError("VMAT changes a held packet only after release")
            elif self.basic and uuid == _MOTOR and len(data) == 1 and data[0] in self.moves:
                self.held = data
                self.toggle ^= 0x80
            elif self.basic and self.floor and uuid == _LIGHT and len(data) == 3:
                if data[0] not in self._levels or data[1] or data[2] > 60:
                    raise ValueError("Invalid VMAT basic light level or timer")
            elif uuid == _CBI and len(data) >= 2:
                self._command(data, notify)
            else:
                raise ValueError(f"Invalid VMAT write {uuid} {data.hex()}")
        else:
            raise ValueError(f"Invalid VMAT operation {action} {uuid}")
        return b""

    def _command(self, data: bytes, notify: Notify) -> None:
        high, opcode, *args = data
        if self.floor and not self.basic and opcode == 0x11 and high in (0, 0x80):
            if len(args) != 2 or args[0] not in self._levels or args[1] > 60:
                raise ValueError("Invalid VMAT CBI light level or timer")
            self.toggle = high  # A light toggle flips first, then both builders flip twice.
            return
        if self.stores == 4:
            if args or high:
                raise ValueError("VMAT's slot write has no toggle bit")
            self.store(opcode)
        elif self._pending is not None:
            if args or high != self.toggle or opcode != self._pending:
                raise ValueError("VMAT sync action must match the pending reply")
            self._status = opcode == 0x18
            self._pending = None
            self.held = data
        elif self.sync and data == bytes((self.toggle, 0x3D, 0x3F)):
            self._pending = 0x19 if self._status else 0x18
            notify(_RESPONSE, bytes.fromhex("203f40" if self._status else "3f0000"))
        elif not self.basic and high == self.toggle and not args and opcode == 0x0D:
            self.store(opcode)
        elif not self.basic and not self.stores and high == self.toggle and not args and (
            opcode in self.moves or opcode in _SLOTS
        ):
            self.held = data
        elif not self.accessories or not self._accessory(high, opcode, bytes(args)):
            raise ValueError(f"Invalid VMAT CBI command {data.hex()}")
        self.toggle ^= 0x80

    def _accessory(self, high: int, opcode: int, args: bytes) -> bool:
        group = 0 if self.basic else 0x10
        if opcode == 0x77 and not args:
            return high == 0x10 | self.toggle
        if high != group | self.toggle:
            return False
        if opcode == 0x77:
            return (
                len(args) == 5 and args[:2] == b"\x01\x00" and args[2:] in self._palette
                or len(args) == 2 and args[0] == 8 and args[1] in (1, 2, 3)
                or len(args) == 2 and args[0] == 9 and args[1] in range(2, 19, 2)
            )
        return opcode == 0x34 and args == b"\x00" or (
            opcode == 0x30 and len(args) == 8 and args[0] <= 4
            and args[1] in range(1, 6) and max(args[2:4]) <= 5 and args[4:] == bytes(4)
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "save:refused" and detail == "Confirm this action before sending it."
        ):
            return "Replacing a stored VMAT position requires confirmation."
        if error != "ValueError":
            return None
        if name in _ZONE_KEYS and detail == "This massage control is not available in the current massage mode":
            return "The attempted zone action needs an active individual zone or automatic massage."
        if name in _WAVES and detail == "Wave needs automatic massage and a wave option from 1 to 4":
            return "Wave selection needs automatic massage."
        if declared:
            return None
        if name in ("head_up", "head_down", "feet_up", "feet_down") and detail == (
            "This bed model does not offer that control"
        ):
            return "The selected VMAT remote has no control for this section."
        if self.basic and name in ("memory_recall_1", "memory_program_1") and detail == (
            "Memory slot must be an integer from 1 to 0"
        ):
            return "Basic VMAT remotes have no memory slots."
        if not self.floor and name in ("lights_toggle", "lights_on", "lights_off") and detail == (
            "This bed model has no floor light"
        ):
            return "The selected VMAT remote has no floor light."
        return None


class Riposa(_Buttons):
    """riposa remote P1: type 6, or type 7 with a feet motor and a light.

    The app shows no position. Its only answer while in use is the sync status.
    """

    loss_deadline_ms = 207  # The app's gap before a press, its 7 ms write, then the gap before the refresh.
    _levels = (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0, 0xE0, 0xFA)

    def __init__(self, control: str) -> None:
        super().__init__()
        self.four_motors = control == "7"
        self._info = 0
        self._sync = False
        self._pending: int | None = None
        self._lost = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._lost = self.held in (b"\x00\x0b", b"\x80\x0b")
            self.subscribed = False
            self.held = self._pending = None  # The bit goes on over a reconnect.
        elif action == "before":
            self.boundary()
            if self._info or self._pending is not None:
                raise ValueError("Unfinished information or sync exchange")
        elif action == "subscribe" and uuid == _RESPONSE:
            self.subscribed = True
        elif not self.subscribed:
            raise ValueError("The app enables responses before anything else")
        elif action == "read":
            self.boundary()
            if uuid != _READ_ORDER[2 + self._info]:
                raise ValueError("Out-of-order information read")
            self._info = (self._info + 1) % 3
            return _READS[uuid]
        elif action != "write" or uuid != _CBI:
            raise ValueError("Wrong app operation or endpoint")
        elif data == b"\x00\xff":
            self.release()
            self._pending = None
        elif self.releases or self.held:
            if data != self.held:
                raise ValueError("Missing app release or changed held packet")
        else:
            self._command(data, notify)
        return b""

    def _command(self, data: bytes, notify: Notify) -> None:
        high, opcode = data[:2]
        if self.stores == 4:
            if len(data) != 2 or high != 0 or opcode not in _SLOTS[:4]:
                raise ValueError("A save ends in one of the app's four memories, without toggle")
            self.store(opcode)
            self.toggle ^= 0x80
        elif opcode == 0x11 and self.four_motors:
            if len(data) != 4 or data[2] not in self._levels or data[3] > 60 or high & 0x7F:
                raise ValueError("Invalid light level or timer")
            # The light button flips the bit first; every light frame flips it twice.
            self.toggle = high
        elif high != self.toggle:
            raise ValueError(f"Wrong toggle bit {data.hex()}")
        elif self._pending is not None:
            if len(data) != 2 or opcode != self._pending:
                raise ValueError("Wrong sync action for the last status")
            self._sync = opcode == 0x18
            self._pending = None
            self.held = data
            self.toggle ^= 0x80
        elif data[1:] == b"\x3d\x3f":
            self._pending = 0x19 if self._sync else 0x18
            self.toggle ^= 0x80
            notify(_RESPONSE, bytes.fromhex("203f40" if self._sync else "3f0000"))
        elif len(data) == 2 and opcode == 0x0D:
            self.store(opcode)
            self.toggle ^= 0x80
        elif len(data) == 2 and not self.stores and (
            opcode in (0x00, 0x02, 0x03, 0x08, 0x09, 0x0A, 0x0B, 0x10, *_SLOTS)
            or self.four_motors and opcode in (0x04, 0x05)
        ):
            self.held = data
            self.toggle ^= 0x80
        else:
            raise ValueError(f"Not a command of this remote {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self._lost and declared and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "Not connected")
        ):
            return "The link dropped while a motor was held, before its next refresh and release."
        if detail == "Confirm this action before sending it.":
            return "Saving over a memory needs a confirmation."
        if declared or error != "ValueError":
            return None
        if name in _ZONE_KEYS:
            return "The app has no massage controls."
        if self.four_motors:
            return None
        if name in ("feet_up", "feet_down") and detail == "This bed model does not offer that control":
            return "The first remote has no feet motor."
        if name in ("lights_toggle", "lights_on", "lights_off") and detail == (
            "This bed model has no floor light"
        ):
            return "The first remote has no light."
        return None


def _vmat(receiver: Vmat) -> Recipe:
    extra = {}
    if not receiver.basic:
        extra["save:refused"] = method("program_memory", 1)
    if receiver.sync:
        extra["sync:again"] = press("vibradorm_app_sync")
    if receiver.floor:
        for minutes in (1, 60):
            extra[f"floor:{minutes}"] = steps(
                method("set_light_timer", "Off"),
                press("vibradorm_app_floor_timer_toggle"),
                set_value("number", "vibradorm_app_floor_timer_minutes", minutes),
                method("set_light_level", 8),
            )
    if receiver.accessories:
        extra["massage:automatic"] = press("vibradorm_app_massage_automatic")
        for wave in ("1", "2", "3", "4"):
            extra[f"massage:wave:{wave}"] = set_value("select", "vibradorm_app_massage_wave", wave)
        extra["massage:individual"] = press("vibradorm_app_massage_individual")
        for zone in ("head", "foot"):
            for action in ("toggle", "up", "down"):
                extra[f"massage:{zone}:{action}"] = method(f"massage_{zone}_{action}")
        extra["massage:off"] = press("vibradorm_app_massage_individual")
    return Recipe(receiver, renew=(1200, 800), extra=extra)


def _riposa(control: str) -> Recipe:
    extra = {"save:refused": method("program_memory", 1)}
    for slot in range(1, 5):
        extra[f"save:{slot}"] = method("program_memory_confirmed", slot)
        extra[f"recall:{slot}"] = method("hold_control", f"memory_{slot}", 100)
    for key in ("anti_snore", "zero_g", "all_up", "all_down"):
        extra[f"held:{key}"] = method("hold_control", key, 100)
    # The vector's 250 ms hold, then the opposite direction from the other phase.
    extra["held:back_up"] = method("hold_control", "back_up", 250)
    extra["held:back_down"] = method("hold_control", "back_down", 100)
    extra["sync:again"] = method("hold_control", "sync", 350)
    if control == "7":
        for minutes in (0, 1, 60):
            timer = f"{minutes} min" if minutes else "Off"
            extra[f"light:{minutes}:timer"] = method("set_light_timer", timer)
            for level in range(1, 9):
                extra[f"light:{minutes}:{level}"] = method("set_light_level", level)
            extra[f"light:{minutes}:off"] = method("lights_off")
            extra[f"light:{minutes}:on"] = method("lights_on")
    extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
    extra["sync:reconnect"] = method("hold_control", "sync", 350)
    return Recipe(Riposa(control), renew=(1200, 800), loss_after_ms=135, extra=extra)


def _lattoflex() -> Recipe:
    return Recipe(
        Lattoflex(),
        renew=(1200, 800),
        observe_after={
            "button:lattoflex_reset_position": ("bed", "engine"),
            "button:lattoflex_undo_position": ("engine",),
            "drawing:apply": ("engine",),
            "drawing:undo": ("engine",),
        },
        extra={
            # V-undo's source positions, followed by V-draw with inverted foot.
            # Long enough to get there: this bed only moves while the target repeats.
            "drawing:initial": method("apply_drawing", (25, 50, 75, 100, 125), 9000),
            "drawing:apply": method("apply_drawing", (50, 100, 150, 200, 250)),
            "drawing:undo": press("lattoflex_undo_position"),
            "hold:flat": method("hold_control", "flat", 3000),
            "lamp:stock": press("lattoflex_lamp_memory"),
            "heat:stock_off": press("lattoflex_heating_memory"),
        },
    )


def _remote(control: str) -> Recipe:
    extra = {}
    diagnostics: dict[str, tuple[str, ...]] = {}
    if control != "2":
        extra["floor:timer"] = method("set_light_timer", "1 min")
        extra["floor:apply"] = method("lights_on")
    if control == "6":
        diagnostics = {
            "massage_foot_down": ("massage_intent",),
            "select:vibradorm_app_massage_wave=1": ("massage_intent",),
            "automatic:wave:4": ("massage_intent",),
        }
        for zone in ("head", "foot"):
            for action in ("toggle", "up", "down"):
                extra[f"individual:{zone}:{action}"] = method(f"massage_{zone}_{action}")
        extra["automatic:activate"] = press("vibradorm_app_massage_automatic")
        for wave in range(1, 5):
            extra[f"automatic:wave:{wave}"] = set_value(
                "select", "vibradorm_app_massage_wave", str(wave)
            )
    if control == "7":
        # The regular sequence enters every save with T set. Save and
        # immediately recall each slot from the opposite phase.
        for slot in range(1, 7):
            extra[f"save:{slot}"] = method("program_memory", slot)
            extra[f"recall:{slot}"] = method("hold_control", f"memory_{slot}", 100)
        for minutes in (0, 1, 60):
            timer = f"{minutes} min" if minutes else "Off"
            extra[f"floor:{minutes}:timer"] = method("set_light_timer", timer)
            for level in range(1, 9):
                extra[f"floor:{minutes}:{level}"] = method("set_light_level", level)
            extra[f"floor:{minutes}:on"] = method("lights_on")
            extra[f"floor:{minutes}:off"] = method("lights_off")
        extra.update(
            {
                "all:up": method("hold_control", "all_up", 100),
                "all:down": method("hold_control", "all_down", 100),
                "sync:again": method("hold_control", "sync", 350),
                "fault:link_loss": method("hold_control", "feet_up", 1000),
                "sync:reconnect": method("hold_control", "sync", 350),
                "feet:retry": method("hold_control", "feet_up", 100),
            }
        )
    return Recipe(
        Remote(control),
        renew=(1200, 800),
        loss_after_ms=135 if control == "7" else None,
        extra=extra,
        observe_after=diagnostics,
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    channels = set(services.get(_SERVICE, ()))
    props = route.layout.get("properties", {})
    default = props.get("*", ())
    data = route.entry_data
    if route.variant not in (None, "auto"):
        return None
    if _RESPONSE in channels and "notify" not in props.get(_RESPONSE, ()):
        return None
    if route.bed_type == "lattoflex":
        if (
            {_CBI, _RESPONSE} <= channels
            and "write-without-response" in props.get(_CBI, ())
            and data.get("lattoflex_receiver")
            and data["lattoflex_receiver"] == data.get("address")
        ):
            return _lattoflex()
    elif route.bed_type == "vibradorm":
        if (
            {_MOTOR, _LIGHT, _CBI, _RESPONSE} <= channels
            and data.get("motor_count", 2) == 2
            and all(
                {"write", "write-without-response"}.intersection(props.get(uuid, default))
                for uuid in (_MOTOR, _LIGHT, _CBI)
            )
        ):
            return Recipe(
                Legacy(),
                finite=FiniteProbe(cover("back", "open"), 650, 350),
                extra={
                    "position:raised": method("read_positions"),
                    "memory:save": method("program_memory", 1),
                    "memory:lower": method("move_back_down"),
                    "position:lowered": method("read_positions"),
                    "memory:restore": method("preset_memory", 1),
                    "position:restored": method("read_positions"),
                    "vibration:off": method("massage_toggle"),
                },
            )
    elif route.bed_type == "vibradorm_app":
        control = data.get("vibradorm_control_type")
        profile = data.get("vibradorm_app_profile")
        flags = tuple(
            data.get(key, False)
            for key in (
                "vibradorm_restored",
                "vibradorm_floor_light",
                "vibradorm_light_extension",
                "vibradorm_rgb",
                "has_massage",
            )
        )
        if profile == "vmat":
            selection = data.get("vibradorm_vmat_remote")
            if not isinstance(selection, str) or selection not in {f"{n:02d}" for n in range(14)}:
                return None
            remote = int(selection)
            receiver = Vmat(remote)
            expected_control = "2" if receiver.basic else "8" if receiver.floor else "9" if receiver.sync else "1"
            if (
                control == expected_control
                and flags == (False, receiver.floor, receiver.accessories, receiver.accessories, receiver.accessories)
                and {_CBI, _RESPONSE} <= channels
                and "write-without-response" in props.get(_CBI, ())
                and (
                    not receiver.basic or {_MOTOR, _LIGHT} <= channels
                    and all("write" in props.get(uuid, ()) for uuid in (_MOTOR, _LIGHT))
                )
                and _MANAGEMENT in services.get("00001527" + _VENDOR, ())
                and set(_READ_ORDER[2:]) <= set(services.get("0000180a" + _STANDARD, ()))
            ):
                return _vmat(receiver)
            return None
        if profile == "riposa":
            if (
                isinstance(control, str)
                and (control, flags)
                in (("6", (False,) * 5), ("7", (False, True, False, False, False)))
                and "write-without-response" in props.get(_CBI, ())
                and {_CBI, _RESPONSE} <= channels
                and _MANAGEMENT in services.get("00001527" + _VENDOR, ())
                and set(_READ_ORDER[2:]) <= set(services.get("0000180a" + _STANDARD, ()))
            ):
                return _riposa(control)
            return None
        if not isinstance(control, str) or (profile, control, flags) not in (
            ("caresse", "2", (False, False, False, False, False)),
            ("caresse", "6", (True, True, True, True, True)),
            ("werkmeister", "7", (False, True, False, False, False)),
        ):
            return None
        tx = _MOTOR if control == "2" else _CBI
        if (
            tx in channels
            and "write" in props.get(tx, ())
            and (control == "2" or _RESPONSE in channels)
            and _NAME in services.get("00001800" + _STANDARD, ())
            and set(_READ_ORDER[1:]) <= set(services.get("0000180a" + _STANDARD, ()))
            and all("read" in props.get(uuid, default) for uuid in _READS)
        ):
            return _remote(control)
    return None
