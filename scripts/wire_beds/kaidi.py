"""Kaidi mesh receiver for older Seat routes, Floyd, Rize, ComfyDS and KomfyD.

Sources: accepted Isleep 1.6.3 (E-SESSION/E-BUILDER/E-PARSERS), Floyd
1.0.7 (E5/E6/E9 and exported-alarm-vectors), Rize 1.4.2 (E-FRAME/E-PARSE/
E-POWER and audit001), ComfyDS 1.0.0 (E04/E06–09/E16) and KomfyD 1.0.9
(E06/E07/E10–12/E19). The generic Seat routes retain older Rize 1.3-era
traffic. Isleep supports the common framing, but neither current app audit
proves the entire legacy command set.

The service wrapper, room/node addresses, incoming report timing, lock
owner, power source and elapsed motion are synthetic. None of these apps
reports positions or has a bed clock or alarm protocol. On Floyd and Rize
the phone's alarm dispatches ordinary presets. No frame is synthesized for
phone schedules, write-only controls, or transport errors.
"""

from __future__ import annotations

from scripts.wire_calls import Description, cover, method

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("kaidi", "comfyds", "komfyd", "rize")

_WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
_MAC = bytes.fromhex("ffeeddccbbaa")
_BROADCAST = bytes.fromhex("ffffffff")
_COMFY = {"comfyds", "komfyd"}
_JOIN = b"\x01\x16\x01"
_PASSWORD = b"1122"
_LOCKED = "The bed's control panel is locked. Unlock it and try again"

# Triplets are starts (up/down) and release for an independently addressed axis.
_SEAT_AXES = ((1, 4, 7), (10, 13, 16), (19, 22, 25))
_RIZE_EXTENDED_AXES = (122, 131, 140, 149)
_COMFY_PRESETS = ((31, 34, 28), (32, 35, 29), (33, 36, 30))
# Only the legacy capture uses these bytes. Do not ascribe current app or
# physical behavior to them: e.g. 1c/1d are used as global STOP by the legacy
# controller, but are Flat in the Isleep and Rize 1.4.2 reports.
_LEGACY_COMPATIBILITY = {28, 29, 40, 44, 48, 52, 56, 60, 104, 105, 158, 159, 160, 161, 162, 163}


class Kaidi:
    def __init__(
        self,
        app: str,
        room: int,
        product: int,
        seat: str,
        *,
        target: int,
        battery_from_ms: int | None = None,
        delay_first_recall: bool = False,
        fresh_room: bool = False,
    ) -> None:
        self.app = app
        self.room = room.to_bytes(4, "little", signed=room < 0)
        self.product = product
        self.seat = seat
        self.target = target.to_bytes(4, "little")
        self.own = {
            "legacy": _BROADCAST,
            "floyd": bytes(4),
            "rize": b"\x01\x00\x00\x00",
        }.get(app, bytes.fromhex("44332211"))
        self.joined = False
        self.subscribed = False
        self.motion: dict[int, tuple[int, int]] = {}
        self.last_travel: dict[int, int] = {}
        self.memory: dict[int, dict[int, int]] = {}
        self.lock_owner = 0
        self.battery = False
        self.battery_from_ms = battery_from_ms
        self.delay_first_recall = delay_first_recall
        self.pending_recall: int | None = None
        self.enrollment_probe = fresh_room
        self.room_assigned = not fresh_room
        self.enrolling = False
        self.awaiting_ack = False
        self.roster_sent = False
        self.floyd_parameter = 0
        self.legacy_opcodes: set[int] = set()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.joined = self.subscribed = False
            self.roster_sent = self.enrolling = False
            self.motion.clear()
            self.pending_recall = None
            return b""
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _WRITE or not self.subscribed:
            raise ValueError(f"Kaidi {self.app}: unexpected GATT {action} on {uuid}")

        if self.enrolling:
            raise ValueError("Rize enrollment must finish by disconnecting")
        if data.startswith(_JOIN):
            self.joined = self.room_assigned and data == _JOIN + self.room + _PASSWORD
            notify(_NOTIFY, b"\x02\x16" + bytes((0 if self.joined else 1,)))
            if self.joined and self.app in _COMFY | {"rize"}:
                notify(_NOTIFY, b"\x01\x0a" + self.own)
        elif (
            self.app == "rize"
            and not self.room_assigned
            and data == (b"\x01\x03" + self.room + _PASSWORD + bytes(4))
        ):
            self.room_assigned = True
            self.enrolling = self.awaiting_ack = True
            notify(_NOTIFY, bytes.fromhex("020300"))
        elif not self.joined:
            raise ValueError(f"Kaidi {self.app}: write before a successful join")
        elif data == b"\x03" + _BROADCAST + b"\xfe" + self.own:
            self.roster_sent = True
            notify(_NOTIFY, b"\x03" + _BROADCAST + b"\xff" + _MAC + self.target)
            if self.app == "floyd":
                # An unsolicited N5 mains report is observed during roster setup.
                self._status(166, int(self.battery), notify)
        elif len(data) == 14 and data[:11] == b"\x03" + self.target + b"\x20" + self.own + b"\x01":
            if self.app == "rize" and (self.awaiting_ack or data[11] == 0x45):
                if not (self.awaiting_ack and self.roster_sent and data[11:] == b"\x45\0\0"):
                    raise ValueError("Expected a single Rize enrollment acknowledgment after ping")
                self.awaiting_ack = False
                return b""
            self._control(data[11], data[12], data[13], now_ms, notify)
        else:
            raise ValueError(
                f"Kaidi {self.app}: invalid destination, sender or frame shape: {data.hex()}"
            )
        return b""

    def _status(self, code: int, value: int, notify: Notify) -> None:
        # Exact 8-byte channel-20 payload with the node's source in bytes 6..9.
        notify(_NOTIFY, b"\x03" + self.own + b"\x20" + self.target + bytes((1, code, value, 0)))

    def _control(self, code: int, arg: int, tail: int, now_ms: int, notify: Notify) -> None:
        if (self.app != "rize" and tail) or (self.app in _COMFY and arg):
            raise ValueError(f"Kaidi {self.app}: unexpected control parameter")
        if self.app == "legacy":
            lanes = {"seat_1": (0,), "seat_2": (1,), "seat_3": (2,), "seat_1_2": (0, 1)}
            axes = tuple(axis for lane in lanes[self.seat] for axis in _SEAT_AXES[lane])
        elif self.app in _COMFY and self.product == 130:
            axes = sum(_SEAT_AXES, ())
        elif self.app == "rize" and self.product in {135, 136, 137, 138, 140}:
            axes = (*_SEAT_AXES[0][:2], *_RIZE_EXTENDED_AXES)
        else:
            axes = _SEAT_AXES[0]

        for start in axes:
            if not start <= code <= start + 2:
                continue
            if self.app != "floyd" and (arg or tail):
                raise ValueError(f"Kaidi {self.app}: motion carries an unexpected parameter")
            if code != start + 2 and self.lock_owner:
                raise ValueError(f"Kaidi {self.app}: motor start while locked")
            if code == start and self.battery:
                raise ValueError(f"Kaidi {self.app}: motor raise on battery")
            if code == start + 2:
                if start in self.motion:
                    _, started = self.motion.pop(start)
                    self.last_travel[start] = now_ms - started
            elif start not in self.motion:
                self.motion[start] = (code, now_ms)
            elif self.app != "legacy" or self.motion[start][0] != code:
                raise ValueError(f"Kaidi {self.app}: restarted motor without a release")
            return

        if self.app in _COMFY:
            self._comfy_control(code, now_ms, notify)
        elif self.app == "floyd":
            self._floyd_control(code, arg)
        elif self.app == "rize":
            if code == 166 and self.battery_from_ms is not None:
                self.battery = now_ms >= self.battery_from_ms
            self._rize_control(code, arg, tail, notify)
        else:
            self._legacy_control(code, arg)

    def _comfy_control(self, code: int, now_ms: int, notify: Notify) -> None:
        for zero, flat, release in _COMFY_PRESETS if self.product == 130 else _COMFY_PRESETS[:1]:
            if code in (zero, flat):
                self.motion[release] = (code, now_ms)
                return
            if code == release:
                self.motion.pop(release, None)
                return
        if 37 <= code <= 40:
            self.memory[code - 36] = self.last_travel.copy()
        elif 41 <= code <= 44:
            # The accepted apps cancel recall on a 37..60 response. Use the
            # chosen slot to form a success event, without claiming a pose.
            # The split ComfyDS case loses its first M1 acknowledgment.
            if code == 41 and self.delay_first_recall and self.pending_recall is None:
                self.pending_recall = now_ms
            else:
                if self.pending_recall is not None:
                    if code != 41 or now_ms - self.pending_recall < 1000:
                        raise ValueError(
                            "ComfyDS recall retried a different slot or before one second"
                        )
                    self.pending_recall = None
                    self.delay_first_recall = False
                self._status(code, 0, notify)
        elif 61 <= code <= 63:
            self.lock_owner = 0xAB
            self._status(code, self.lock_owner, notify)
        elif 64 <= code <= 66:
            self.lock_owner = 0
        elif code == 70:
            self._status(code, self.lock_owner, notify)
        elif code not in {71, 72, 74, 75, 77, 78, 80, 81, 83, 84, 86, 87, *range(89, 116)}:
            raise ValueError(f"Unknown {self.app} control {code:02x}")

    def _floyd_control(self, code: int, arg: int) -> None:
        if code == 167 and arg in (1, 4):
            self.floyd_parameter = arg
            return
        if arg != self.floyd_parameter:
            raise ValueError("Floyd lost its retained parameter")
        if 37 <= code <= 39:
            self.memory[code - 36] = self.last_travel.copy()
        elif code not in {
            28,
            29,
            30,
            41,
            42,
            43,
            49,
            50,
            51,
            57,
            58,
            59,
            69,
            92,
            93,
            98,
            99,
            100,
            101,
            102,
            103,
        }:
            raise ValueError(f"Unknown Floyd control {code:02x}")

    def _rize_control(self, code: int, arg: int, tail: int, notify: Notify) -> None:
        if code == 166 and not arg and not tail:
            self._status(166, int(self.battery), notify)
        elif 37 <= code <= 39 and not arg and not tail:
            self.memory[code - 36] = self.last_travel.copy()
        elif (code in {77, 79} and arg <= 100 and not tail) or (
            code == 167
            and (
                (arg in (1, 4, 7, 10) and not tail)
                or (self.product == 140 and arg == 1 and tail in (1, 4))
            )
        ):
            return
        elif (
            code
            not in {
                28,
                41,
                42,
                43,
                71,
                72,
                83,
                84,
                85,
                92,
                93,
                98,
                101,
                107,
                110,
                113,
                116,
                119,
                158,
                161,
                164,
                165,
            }
            or arg
            or tail
        ):
            raise ValueError(f"Unknown Rize control {code:02x}/{arg:02x}/{tail:02x}")

    def _legacy_control(self, code: int, arg: int) -> None:
        if code in _LEGACY_COMPATIBILITY or code in {77, 78, 79, 80} and arg <= 100:
            self.legacy_opcodes.add(code)
        elif (
            code
            not in {
                37,
                38,
                39,
                41,
                42,
                43,
                *range(45, 52),
                *range(53, 60),
                *range(71, 75),
                *range(83, 89),
                *range(92, 104),
            }
            or arg
        ):
            raise ValueError(f"Unknown legacy Kaidi control {code:02x}/{arg:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.app in _COMFY:
            if name == "comfy:locked_raise" and error == "ValueError" and detail == _LOCKED:
                return f"{self.app} rejects a new motor press while the control panel is locked."
            if declared and (error, detail) == ("unsupported", ""):
                return {
                    "massage_toggle": "The app offers H/F steps and no whole-massage toggle.",
                    "massage_off": "The app offers zone-specific H/F decreases and no whole-massage off.",
                    "massage_mode_step": "The app offers H/F steps and no massage-pattern selector.",
                }.get(name)
        if self.app == "rize" and error == "ValueError":
            if (
                not self.enrollment_probe
                and name == "button:rize_enroll"
                and detail
                == ("Enrollment requires this bed's live unprovisioned mode09 advertisement")
            ):
                return "Rize enrollment requires a live mode09 device. This capture uses an existing room."
            if self.product == 129:
                for axis in ("head", "lumbar", "neck"):
                    if name in {f"{axis}_{direction}" for direction in ("up", "down", "stop")} and (
                        detail == f"Rize product 129 has no {axis} control"
                    ):
                        return f"Rize product 129's layout has no separate {axis} control."
                for action, preset in (("preset_tv", "Reading"), ("preset_lounge", "Leisure")):
                    if name == action and detail == f"This bed model has no {preset} preset":
                        return f"Rize product 129's layout omits {preset}."
            if self.product == 140:
                if name in {"head_up", "head_down", "head_stop"} and detail == (
                    "Rize product 140 has no head control"
                ):
                    return "Rize product 140's layout offers upper, feet, lumbar and neck controls."
                if name == "rize:battery_raise" and detail == (
                    "Rize reports battery mode; raising is disabled"
                ):
                    return "Rize E-POWER disables raising after the battery-mode report."
                if name == "rize:unconfirmed_reading" and detail == (
                    "Choose a preset this bed can save and turn on Confirm"
                ):
                    return "Rize requires confirmation before programming the Reading preset."
        if self.app == "floyd" and (name, error, detail) == (
            "floyd:unconfirmed_overwrite",
            "ValueError",
            "Set Preset page to First and turn on Confirm configuration write",
        ):
            return "Floyd confirms preset overwrite before emitting opcode a7."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    seat = route.variant or "seat_1"
    if route.bed_type == "kaidi":
        app = "floyd" if seat == "floyd" else "legacy"
    else:
        app = route.bed_type
    room = int(route.entry_data.get("kaidi_room_id", route.receiver_options.get("room", 0)))
    product = int(route.entry_data["product_type"]) if app in _COMFY | {"rize"} else 0
    target = int(route.receiver_options.get("target", 0x01020304))
    battery_from_ms = route.receiver_options.get("battery_from_ms")
    bed = Kaidi(
        app,
        room,
        product,
        seat,
        target=target,
        battery_from_ms=battery_from_ms,
        delay_first_recall=route.receiver_options.get("delay_first_recall", False),
        fresh_room=route.receiver_options.get("fresh_room", False),
    )

    extra: dict[str, Description] = {}
    if app in _COMFY:
        extra.update(
            {
                "comfy:lock": method("control", "lock"),
                "comfy:locked_query": method("control", "query"),
                "comfy:locked_raise": method("move_back_up"),
                "comfy:unlock": method("control", "unlock"),
                "comfy:unlocked_query": method("control", "query"),
                "comfy:unlocked_raise": method("move_back_up"),
            }
        )
    if app == "floyd":
        extra.update(
            {
                "floyd:alarm_both_zero_g": method("floyd_action", "zero_g", "both", False, None),
                "floyd:unconfirmed_overwrite": method(
                    "floyd_action", "save_zero_g", "first", False, None
                ),
                "floyd:overwrite": method("floyd_action", "save_zero_g", "first", True, None),
                "floyd:retained_parameter": method("preset_flat"),
            }
        )
    if app == "rize" and product == 140:
        extra.update(
            {
                "rize:unconfirmed_reading": method("program_preset", "book", False),
                "rize:program_reading": method("program_preset", "book", True),
            }
        )
    if app == "rize" and battery_from_ms is not None:
        extra.update(
            {
                "rize:power_on_battery": {
                    **method("async_refresh_diagnostics"),
                    "before": {"wait_ms": battery_from_ms},
                },
                "rize:battery_raise": method("move_back_up"),
                "rize:battery_lower": method("move_back_down"),
            }
        )
    finite = FiniteProbe(cover("back", "open"), 180, 90) if seat in {"floyd", "seat_1_2"} else None
    return Recipe(
        bed,
        first_command="button:rize_enroll" if bed.enrollment_probe else None,
        observe_after={
            "button:rize_enroll": ("pending_enrollment_ack",),
            "back_up": ("pending_enrollment_ack", "authenticated", "live_roster"),
        }
        if bed.enrollment_probe
        else {},
        extra=extra,
        finite=finite,
        renew=None if finite else (1200, 800),
        stop_ms=None if finite else 1375,
    )
