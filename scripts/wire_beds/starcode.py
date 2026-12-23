"""StarCode app senders and notification layouts.

com.starcode.abm5_4 1.0.1 (004-005, affected audit 002), com.starcode.abm5_5
1.2.3 (005-005, scoped repairs 001/002) and com.starcode.adjustablem1x12
1.1.3 (39bdcafa repair 002, audit 004). ABM uses the restored none/BOX3633
and BOX25 paths. Both later apps have separate CB25 and ELEVATE sessions.

Identities, GATT properties, initial state, one point of travel per
100 ms, control effects, reply triggers and link loss are synthetic.
The BOX3633 fixture includes an optional 2A28 to exercise HA's delayed
firmware read. ABM position slots are uncalibrated. Neither ELEVATE parser
provides telemetry. Sequencing checks describe the apps' submissions.
The released ELEVATE route keeps firmware optional as documented in
docs/beds/okin-5a.md. Only the M1X12 selection reads it on the lift.
"""

from __future__ import annotations

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route

BED_TYPES = ("starcode_abm5_4", "starcode_m1x12", "starcode_m5x5", "star_elevate")
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_BOX3633 = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_LEGACY_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_LEGACY_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_WAKE = bytes.fromhex("5a0b00a5")
_QUERY = bytes.fromhex("00b0")
_STOP = bytes.fromhex("05020000000000")
_INTERRUPT = bytes.fromhex("03f0070000")
_PRESETS = {0x1000, 0x2000, 0x4000, 0x8000, 0x10000, 0x08000000, 0x88000000}
_ABM_KEYS = _PRESETS | {0x80001000, 0x80002000, 0x80004000}
_CB25_KEYS = _PRESETS | {0x40000, 0x08001000, 0x08002000, 0x08004000, 0x08010000, 0x08040000}
_STRENGTH = {0x800: (1, 1), 0x800000: (1, -1), 0x400: (2, 1), 0x1000000: (2, -1)}
_BOTH = {0xC00: (3, 1), 0x1800000: (3, -1)}
_AXES = ((1, 2), (4, 8), (16, 32), (64, 128), (0x0310300A, 0x0310300B))


class Starcode:
    # Link loss at 250 ms is observed on the third sender tick.
    loss_deadline_ms = 293

    def __init__(self, *, abm: bool, legacy: bool, m1: bool, elevate: bool) -> None:
        self.abm, self.legacy, self.m1, self.elevate = abm, legacy, m1, elevate
        self._subscribed = self._awake = self._firmware = self._classified = False
        self._active = b""
        self._lost_head = self._toggle_down = False
        self._started = 0
        self._positions = [32, 44, 19, 62, 23, 51]
        self._axes = _AXES[:2] if abm else _AXES if m1 else _AXES[:3]
        self._timer, self._wave = 0, 2
        self._levels = [3, 2]
        self._brightness, self._color = 4, int(abm and not legacy)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._lost_head = self._active == bytes.fromhex("05020000000100")
            if self._active and not self.elevate:
                self._travel(now_ms)
            self._active, self._toggle_down = b"", False
            self._subscribed = self._awake = self._firmware = self._classified = False
        elif action == "before":
            if self._active:
                raise ValueError("missing StarCode motor STOP")
        elif action == "read" and uuid == _FIRMWARE:
            self._firmware = True
            return b"1.07 "
        elif action == "read" and uuid == _MAKER and not self.elevate:
            if not self.abm and not (self._subscribed and self._firmware):
                raise ValueError("CB25 manufacturer read before subscription and firmware")
            self._classified = True
            return b"Star "  # All three selectors compare without trimming.
        elif action == "subscribe" and uuid == _NOTIFY and not self.legacy:
            if self._subscribed or (self.abm and not self._awake):
                raise ValueError("unexpected StarCode subscription")
            self._subscribed = True
            if not self.abm and not self.elevate:
                # Read-only alarm state on subscription. M5X5 R01 uses the
                # first record in C mode. M1X12 P1 reads both records.
                alarm = (
                    "a50c00001304061e000000020508140001"
                    if self.m1
                    else "a50c00007f01173bdd01005509061eee00"
                )
                notify(_NOTIFY, bytes.fromhex(alarm))
        elif action == "write" and uuid == (_LEGACY_WRITE if self.legacy else _WRITE):
            if (
                data == _WAKE
                and not self._awake
                and (
                    (self.abm and not self.legacy and not self._subscribed)
                    or (self.elevate and self._subscribed and (self._firmware or not self.m1))
                )
            ):
                self._awake = True
            elif self.elevate and self._awake:
                self._lift(data)
            elif self._classified and (self.legacy or self._subscribed):
                self._base(data, now_ms, notify)
            else:
                raise ValueError("StarCode session not initialized")
        else:
            raise ValueError("unexpected StarCode GATT role")
        return b""

    def _lift(self, data: bytes) -> None:
        if len(data) != 7 or data[:5] != b"\x5a\x01\x03\x10\x30" or data[-1] != 0xA5:
            raise ValueError("invalid ELEVATE envelope")
        key = data[5]
        if key in (0x0F, 0x4F):
            self._active = b""
        elif self._active and self._active != data:
            raise ValueError("ELEVATE direction changed before STOP")
        elif 0x40 <= key <= 0x45:
            self._active = data
        elif key != 0x46:
            raise ValueError("unknown ELEVATE key")

    def _base(self, data: bytes, now: int, notify: Notify) -> None:
        if self.abm and not self.legacy and data == _INTERRUPT:
            # control_command.dart voiceStop for BOX25. Travel is synthetic, so nothing runs on.
            if self._active:
                raise ValueError("StarCode movement interrupted before STOP")
            return
        if self._active:
            if data == self._active:
                return
            if data != _STOP:
                raise ValueError("StarCode movement changed before STOP")
            self._travel(now)
            self._active = b""
            self._motor(notify)
            return
        if data == _STOP:
            self._toggle_down = False
            return
        if data == _QUERY:
            if not self.legacy:
                notify(_NOTIFY, self._status())
            return
        if len(data) == 6 and data[:2] == b"\x04\xe0" and data[-2:] == bytes(2):
            self._extended(data[2], data[3], notify)
            return
        if self.abm and data == bytes.fromhex("08020002000000000000"):
            self._color = int(not self._color)
            return
        if not self.abm and data in (
            bytes.fromhex("08020000000000000040"),
            bytes.fromhex("08020000000000000080"),
        ):
            self._color = int(data[-1] == 0x40)
            return
        if len(data) != 7:
            raise ValueError("unexpected StarCode control length")
        key = int.from_bytes(data[2:6], "big")
        # M1X12's C branch still uses S frames for Part 16 and intensity.
        framed = self.m1 and key in (*_STRENGTH, *_BOTH, 0x0310300A, 0x0310300B)
        if (data[:2], data[-1]) != ((b"\x5a\x01", 0xA5) if framed else (b"\x05\x02", 0)):
            raise ValueError("wrong StarCode envelope")
        if key in (5, 10) or any(key in pair for pair in self._axes):
            self._active, self._started = data, now
            self._motor(notify)
        elif (
            key in (_ABM_KEYS if self.abm else _CB25_KEYS)
            or (self.legacy and key == 0x20000)
            or (not self.abm and key == 0x20004)  # Special model 252201 light mode.
        ):
            return
        elif key == (0x80000 if self.abm else 0x100):
            if not self._toggle_down:
                self._timer = 0 if self._timer else 600
                self._toggle_down = True
        elif not self.abm and key == 0x2000000:
            self._timer = 0
        elif not self.legacy and key in (0x10000000, 0x4000000):
            self._wave = min(15, max(0, self._wave + (1 if key == 0x10000000 else -1)))
        elif not self.legacy and (key in _STRENGTH or self.m1 and key in _BOTH):
            mask, step = _STRENGTH[key] if key in _STRENGTH else _BOTH[key]
            for i, level in enumerate(self._levels):
                if mask & (1 << i):
                    self._levels[i] = min(15, max(1, level + step))
        else:
            raise ValueError(f"unknown StarCode key {key:08x}")

    def _travel(self, now: int) -> None:
        key = int.from_bytes(self._active[2:6], "big")
        distance = (now - self._started) // 100
        for index, pair in enumerate(self._axes):
            if key in pair or (index < 2 and key in (5, 10)):
                delta = distance if key in (pair[0], 5) else -distance
                self._positions[index] = max(0, min(100, self._positions[index] + delta))

    def _motor(self, notify: Notify) -> None:
        if self.legacy:
            return
        frame = bytearray(19)
        frame[:2] = b"\xa5\x0d"
        offsets = (4, 6, 8) if self.abm else (4, 6, 8, 10, 5, 7)
        for i, offset in enumerate(offsets):
            frame[offset] = self._positions[i]
        frame[17] = int(bool(self._active))
        notify(_NOTIFY, bytes(frame))

    def _extended(self, key: int, value: int, notify: Notify) -> None:
        if key == 7 and 1 <= value <= 3 and not self.legacy:
            self._timer = value * 600
        elif key == 0 and 1 <= value <= 6 and (not self.legacy or value == 2):
            self._brightness = value
            self._color = self._color or 1
        elif (
            key == 1
            and not self.legacy
            and (
                (self.abm and value in (0, 1)) or (not self.abm and not self.m1 and 1 <= value <= 7)
            )
        ):
            self._color = value
        else:
            raise ValueError("unknown StarCode extended control")
        if self.abm and not self.legacy and key != 7:
            notify(_NOTIFY, self._status())

    def _status(self) -> bytes:
        frame = bytearray(20)
        frame[:2] = b"\xa5\x0b"
        frame[4:6] = self._timer.to_bytes(2, "big")
        frame[6] = self._wave
        if self._timer:
            frame[7] = self._levels[1] << 4 | self._levels[0]
        if not self.abm:
            frame[6] |= 0x30
            frame[8:13] = bytes.fromhex("0101234209")
        frame[14] = self._brightness << 4 | self._color
        return bytes(frame)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self._lost_head
            and not self.abm
            and not self.elevate
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == ("M1X12" if self.m1 else "AdjustableM5X5") + " sender is not ready"
        ):
            return "The injected link loss disposed the CB25 sender during head movement."
        if (
            self.elevate
            and not declared
            and error == "ServiceValidationError"
            and detail
            == {
                "memory_recall_1": "Contract Test Bed does not support memory presets.",
                "memory_program_1": "Contract Test Bed does not support saving memory presets.",
            }.get(name)
        ):
            return "ELEVATE exposes lift actuators only. Memory belongs to the separate base."
        if self.legacy and not declared and error == "ValueError":
            if (
                name
                in {"massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down"}
                and detail
                == "Turn on the light or massage first, on a bed model that has it, then try again"
            ):
                return "The restored none selector has no positive massage feedback on BOX3633."
            if (
                name in {"massage_wave_next", "massage_wave_previous"}
                and detail == "Choose a control this bed offers and a duration of up to 60 seconds"
            ):
                return "The restored none selector does not expose wave controls."
        return None


def build(route: Route) -> Recipe | None:
    entry = route.entry_data
    abm = route.bed_type == "starcode_abm5_4"
    elevate = route.bed_type == "star_elevate"
    m1 = route.bed_type == "starcode_m1x12" or route.variant == "adjustable_comfort_m1x12"
    if route.bed_type not in BED_TYPES or (
        route.variant not in (None, "auto")
        and not (elevate and route.variant == "adjustable_comfort_m1x12")
    ):
        return None
    legacy = False
    if abm:
        selectors = (
            entry.get("starcode_abm5_4_command_selector", "none"),
            entry.get("starcode_abm5_4_transport_selector", "BOX3633"),
            entry.get("starcode_abm5_4_ui_selector", "none"),
        )
        legacy = selectors == ("none", "BOX3633", "none")
        if not legacy and selectors != ("BOX25", "BOX25", "BOX25"):
            return None
    elif not elevate:
        # Only the special-model CB25 sender uses the finite 35-tick light mode.
        name = entry.get("ble_device_name", "")
        if (
            entry.get(f"{route.bed_type}_profile", "cb25") != "cb25"
            or not isinstance(name, str)
            or len(name) <= 14
            or name[4:10] not in {"252201", "254202", "352201"}
        ):
            return None

    services = route.layout.get("services", {})
    service, writer, reader = (
        (_BOX3633, _LEGACY_WRITE, _LEGACY_NOTIFY) if legacy else (_UART, _WRITE, _NOTIFY)
    )
    info = services.get(_DIS, ())
    if (
        not {writer, reader}.issubset(services.get(service, ()))
        or (not elevate and _MAKER not in info)
        or ((m1 or route.bed_type == "starcode_m5x5") and _FIRMWARE not in info)
    ):
        return None
    bed = Starcode(abm=abm, legacy=legacy, m1=m1, elevate=elevate)
    renew = (1200, 800)
    if abm:
        # Let the 500 ms status request finish before the first movement.
        return Recipe(
            bed,
            startup=({"wait_ms": 600},),
            # Exercise the high end while the light is on. Level zero shuts it off.
            first_command=None if legacy else "number:starcode_abm5_4_light_level=6",
            lease_control="head_up",
            renew=renew,
            extra={
                "light:on": method("lights_on"),
                "light:readback": press("starcode_abm5_4_refresh"),
            }
            if not legacy
            else {},
        )
    if elevate:
        return Recipe(
            bed,
            lease_control="actuator_1_up" if m1 else None,
            pulse_lease=not m1,
            lease_up=True,
            renew=renew,
        )
    return Recipe(
        bed,
        lease_control="part_1_up" if m1 else None,
        pulse_lease=not m1,
        lease_up=True,
        renew=renew,
        extra={
            "status:latest": method("query_status"),
            "fault:link_loss": method("move_head_up"),
            "after_reconnect:down": method("move_head_down"),
        },
        loss_after_ms=250,
    )
