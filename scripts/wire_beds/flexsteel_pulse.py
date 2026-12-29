"""Flexsteel Pulse furniture, startup-only CB37 and Star receivers."""

from scripts.wire_calls import cover, method, set_value, steps, stop

from . import Notify, Recipe, Route

_NUS = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SONIC = "0000ff99-0000-1000-8000-00805f9b34fb"

_CB37 = bytes.fromhex("2a000005810901ffff00002225124b")
_SOFTWARE = bytes.fromhex("2a0000058200")
_CB37_RESPONSE = bytes.fromhex("2a00000581090301000000000000000000000000")
_STOP = bytes.fromhex("05020000000000")
_LEGACY = {4: (0, 1), 8: (0, -1), 0x40000000: (1, 1), 0x80000000: (1, -1), 1: (2, 1), 2: (2, -1)}
_PALLISER = {1 << i: (i // 2, (-1) ** i) for i in range(6)}
_SONIC_FEEDBACK_TAIL = bytes.fromhex("020100000108000000003232000232320000")


def _reply(address: int, group: int, opcode: int, data: bytes, *, mode: int = 3) -> bytes:
    return bytes((0xA5, 0x5A, 0, address, len(data), group, opcode, mode)) + data


class Receiver:
    """Reported accessories and unreported travel, with independent command decoding."""

    loss_deadline_ms = 250

    def __init__(self, variant: str, options: dict) -> None:
        self.variant = variant
        self.notify_uuid = _SONIC if variant == "dot_sonic" else _NUS
        self.motion: dict[int, tuple[int, int, int]] = {}
        self.positions = {1: [50, 50, 50], 2: [50, 50, 50]}
        self.locked = {1: False, 2: False}
        self.thermal = {(seat, group): 0 for seat in (1, 2) for group in (10, 11, 13)}
        self.levels = self.thermal.copy()
        self.timers = dict.fromkeys(self.thermal, 15)
        self.modes = {1: 1, 2: 1}
        self.sonic_on = dict.fromkeys((1, 2), options.get("sonic_initially_on", True))
        self.have_notify = False
        self.options = options
        self.programming = False
        self.saved: dict[tuple[int, int], list[int]] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid != self.notify_uuid:
                raise ValueError(f"Unexpected subscription {uuid}")
            self.have_notify = True
        elif action in ("unsubscribe", "disconnect"):
            self.have_notify = False
        elif action == "write":
            self._write(data, now_ms, notify)
        elif action not in ("before", "after"):
            raise ValueError(f"Unexpected receiver {action} on {uuid}")
        return b""

    def _publish(self, value: bytes, notify: Notify) -> None:
        if self.have_notify:
            notify(self.notify_uuid, value)

    def _travel(self, seat: int, direction: tuple[int, int] | None, now: int) -> None:
        if (previous := self.motion.pop(seat, None)) is not None:
            motor, way, start = previous
            self.positions[seat][motor] = max(
                0, min(100, self.positions[seat][motor] + way * (now - start))
            )
        if direction:
            self.motion[seat] = *direction, now

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        if self.variant == "cb37":
            if data in (_CB37, bytes.fromhex("2a000005810902ffff00002225124b")):
                page = 1 if data == _CB37 else 2
                reply = bytearray(_CB37_RESPONSE)
                reply[7] = page
                self._publish(bytes(reply), notify)
            elif data == _SOFTWARE:
                self._publish(bytes.fromhex("2a0000058200") + b"CB37.1".ljust(32), notify)
            elif data[:6] != bytes.fromhex("aa0000030108") or len(data) != 14:
                raise ValueError(f"Unexpected CB37 write {data.hex()}")
            return
        if self.variant == "elevate":
            if data != bytes.fromhex("5a0b00a5"):
                raise ValueError(f"Unexpected Elevate write {data.hex()}")
            return
        if self.variant.startswith("dot_0") or self.variant == "palliser":
            self._legacy(data, now, notify)
            return
        if data[:2] != bytes.fromhex("a55a") or len(data) != 8 + data[4]:
            raise ValueError(f"Unexpected seating write {data.hex()}")
        # Divide the polynomial including its leading bit, independently of the encoder.
        remainder = int.from_bytes(data[3:] + data[2:3], "big")
        while remainder.bit_length() > 8:
            remainder ^= 0x107 << (remainder.bit_length() - 9)
        if remainder:
            raise ValueError(f"Invalid seating CRC {data.hex()}")
        seat, _, group, opcode, mode = data[3:8]
        payload = data[8:]
        if seat not in (1, 2) or mode != (2 if group == 2 else 3):
            raise ValueError(f"Unexpected seating destination or mode {data.hex()}")
        if group == 2 and 1 <= opcode <= 6:
            self._travel(seat, ((opcode - 1) // 2, 1 if opcode % 2 else -1), now)
        elif group == 2 and opcode in (9, 0xF0):
            self._travel(seat, (0, -1) if opcode == 9 else None, now)
        elif group == 2 and opcode in (0x11, 0x12):
            if opcode == 0x12:
                self.saved[seat, payload[0]] = self.positions[seat].copy()
        elif group == 1 and opcode == 0x16:
            self._publish(_reply(seat, group, opcode, b"\x12\x34\x08CB.03.30\x02V2"), notify)
        elif group == 1 and opcode in (1, 4):
            if opcode == 4:
                self.locked[seat] = not self.locked[seat]
            self._publish(_reply(seat, group, 1, bytes((self.locked[seat],))), notify)
        elif group in (10, 11, 13):
            self._thermal(seat, group, opcode, payload, notify)
        elif group == 12:
            if opcode == 1:
                mode = 1 if self.variant == "dot_sonic" else 3
                report = bytes((self.sonic_on[seat],)) + _SONIC_FEEDBACK_TAIL
                self._publish(_reply(seat, group, 1, report, mode=mode), notify)
            elif opcode in (6, 7):
                self.sonic_on[seat] = opcode == 6
            elif opcode not in (2, 3, 8, 9, 10, 16, 17, 18, 19, 23, 25, 26, 30, 33, 35):
                raise ValueError(f"Unexpected sound operation {data.hex()}")
        else:
            raise ValueError(f"Unexpected seating operation {data.hex()}")

    def _thermal(self, seat: int, group: int, opcode: int, payload: bytes, notify: Notify) -> None:
        key = seat, group
        if opcode in (2, 3):
            self.thermal[key] = int(opcode == 2)
        elif opcode == 5:
            self.timers[key] = payload[0]
        elif opcode == 6:
            self.levels[key] = payload[0]
        elif opcode == 7 and group == 11:
            self.modes[seat] = payload[0]
        elif opcode != 1:
            raise ValueError(f"Unknown thermal operation {group}/{opcode}")
        status = (self.thermal[key], self.timers[key], self.timers[key], self.levels[key])
        if group == 11:
            status = (*status, self.modes[seat], 1)
        if opcode == 3 and self.options.get("wait_for_thermal_off"):
            return
        self._publish(_reply(seat, group, 1, bytes(status)), notify)

    def _legacy(self, data: bytes, now: int, notify: Notify) -> None:
        if data == b"\x00\xb0":
            self._publish(bytes((0xA5, 0x0B, 0, self.locked[1], 0, self.modes[1], 0, 0)), notify)
            return
        if len(data) != 7 or data[:2] != b"\x05\x02":
            raise ValueError(f"Unexpected legacy write {data.hex()}")
        key, kind = int.from_bytes(data[2:6], "big"), data[6]
        if data == _STOP:
            self._travel(1, None, now)
        elif key in (ways := _PALLISER if self.variant == "palliser" else _LEGACY):
            self._travel(1, ways[key], now)
        elif key == 0x08000000 and self.variant != "palliser":
            self._travel(1, (0, -1), now)
        elif key == 0x20000000 and self.variant != "palliser":
            self.locked[1] = kind == 1
        elif key == 0x20000002 and self.variant == "palliser":
            self.locked[1] = not self.locked[1]
        elif key == 0x1000 and self.variant == "palliser":
            self.programming = True
        elif key in (0x2000, 0x4000):
            if kind or self.programming:
                self.saved[1, key] = self.positions[1].copy()
                self.programming = False
        elif self.variant == "palliser" and key in (0x10000, 0x20000, 0x40000, 0x80000):
            self.modes[1] = (0x10000, 0x20000, 0x40000, 0x80000).index(key)
        else:
            raise ValueError(f"Unknown legacy key {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name.startswith("memory_program_") and detail == "button_confirmation_required":
            return "The action requires explicit confirmation before sending a save."
        if self.variant == "palliser" and name in ("memory_recall_1", "memory_recall_4"):
            if error == "ServiceValidationError":
                return "Palliser exposes recall for Memory 2 and Zero gravity."
        if self.variant == "palliser" and name in ("memory_program_1", "memory_program_4"):
            if error == "ServiceValidationError":
                return "Palliser exposes saves for Memory 2 and Zero gravity."
        if (
            name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and self.variant == "audio"
        ):
            return "The lost link prevents release of the interrupted movement."
        if self.variant == "cb37" and self.options.get("no_tx") and error == "BedNotConnectedError":
            if name == "sync_clock":
                return "The receiver exposes no writer for the clock frame."
        if not declared and error == "ServiceValidationError":
            if self.variant in ("dot_sonic", "cb37", "elevate") and name in (
                "back_up",
                "back_down",
            ):
                return "The receiver has no seat motor interface."
            if self.variant in ("dot_00", "dot_sonic", "cb37", "elevate") and name in (
                "memory_recall_1",
                "memory_program_1",
            ):
                return "The receiver has no memory interface."
        if (
            not declared
            and error == "ServiceValidationError"
            and name
            in (
                "head_up",
                "head_down",
                "legs_up",
                "legs_down",
                "feet_up",
                "feet_down",
                "preset_flat",
                "preset_zero_g",
                "preset_tv",
                "sync_clock",
            )
        ):
            return "This receiver uses its declared seat controls and startup features."
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if variant is None:
        return None
    extra = {}
    if variant in ("audio", "rush", "sofa_okin", "dot_sonic", "dot_air", "kuka"):
        for action in ("play", "pause", "next", "previous", "set_volume"):
            row = {"entity": "media_player", "key": "speaker", "action": action}
            if action == "set_volume":
                row["value"] = 8
            extra[f"speaker:{action}"] = row
        for enabled in (True, False):
            extra[f"speaker:power:{enabled}"] = {
                "entity": "media_player",
                "key": "speaker",
                "action": "set_power",
                "value": enabled,
            }
    if variant == "rush":
        extra["rush:cool_with_heat_active"] = {
            "steps": [
                set_value("switch", "heating_pad", True),
                set_value("switch", "ventilation", True),
            ],
        }
        extra["rush:heat_level_with_cool_active"] = set_value("number", "heating_pad_level", 50)
        if route.receiver_options.get("wait_for_thermal_off"):
            extra["home:activate_heat"] = set_value("switch", "heating_pad", True)
            extra["home:stop_while_waiting"] = stop(
                method("hold_control", "home", 1000),
                scheduled=True,
                after_s=0.15,
            )
    reconnect = variant == "audio" and route.entry_data.get("product_type") == "sofa"
    if reconnect:
        extra["preset:right_then_select_left"] = steps(
            set_value("select", "seat_side", "right"),
            method("preset_memory", 1),
            set_value("select", "seat_side", "left"),
        )
        extra["preset:stop_original_seat"] = cover("recline", "stop")
        extra["sonic:on_then_home"] = steps(
            set_value("switch", "sonic_massage", True),
            method("hold_control", "home", 100),
        )
        extra["hold:recline_minimum"] = method("hold_control", "recline_out", 100)
        extra["reconnect:select_right"] = set_value("select", "seat_side", "right")
        extra["fault:link_loss"] = cover("recline", "open")
        extra["after_reconnect:recline"] = cover("recline", "close")
    if variant == "kuka":
        extra["kuka:game_then_channel"] = steps(
            set_value("select", "flexsteel_playback_mode", "movie"),
            set_value("select", "flexsteel_playback_mode", "game"),
            set_value("number", "flexsteel_sonic_channel_1", 25),
        )
    early_version = variant == "ashley" and route.receiver_options.get("early_version")
    wait = 12200 if variant == "cb37" else 300
    startup = ("async_on_connect",) if early_version else ("async_on_connect", {"wait_ms": wait})
    motor = variant not in ("dot_sonic", "cb37", "elevate")
    return Recipe(
        Receiver(variant, dict(route.receiver_options)),
        startup=startup,
        first_command="cover:recline_open" if early_version else None,
        blocked_hold=not motor,
        lease_control="recline_out" if motor else None,
        renew=(1200, 800) if motor else None,
        extra=extra,
        loss_after_ms=225 if reconnect else None,
    )
