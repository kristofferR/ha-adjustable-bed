"""Kaidi mesh receiver for older Seat routes, Floyd, Rize, ComfyDS and KomfyD.

Sources: Floyd Home 1.0.7 (accepted report-sol-001, E5/E6/E9/E16), Rize
Beds 1.4.2 (E-SESSION/E-MOVE/E-POWER and repair001), ComfyDS 1.0.0
(E04/E06–09/E15–17) and KomfyD 1.0.9 (E06/E07/E10–12/E18–19).
KomfyD 1.1.0 confirms the same bed controls (WIRE, KEYS, MEM, LOCK, RX).
The legacy Rize 1.3 Seat routes use docs/beds/kaidi.md and the frozen
Seat vectors. ISleep 1.6.3 revision 002 corroborates the mesh envelope
and distinguishes Flat from an axis release. Legacy hardware is unverified.

The service wrapper, room/node addresses, incoming report timing, lock
owner, dropped acknowledgment, link loss and power transition are synthetic.
These apps report no motor positions. The model tracks press duration only.
The phone dispatches ordinary presets for Floyd and Rize alarms. No bed
clock or alarm programming, position reply or write-only ACK is inferred.
"""

from __future__ import annotations

from scripts.wire_calls import Description, cover, method

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("kaidi", "comfyds", "komfyd", "komfyd_seating", "rize")

_WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
_MAC = bytes.fromhex("ffeeddccbbaa")
_BROADCAST = bytes.fromhex("ffffffff")
_COMFY = {"comfyds", "komfyd"}
_JOIN = b"\x01\x16\x01"
_PASSWORD = b"1122"
_LOCKED = "The bed's control panel is locked. Unlock it and try again"

# Base opcode of each up/down/release triple on these routes.
_SEAT_AXES = ((1, 4, 7), (10, 13, 16), (19, 22, 25))
# Floyd E5/E16 includes the extra preset banks reached by phone alarms.
_FLOYD_KEYS = {28, 29, 30, 37, 38, 39, 41, 42, 43, 49, 50, 51, 57, 58, 59, 92, 93, *range(98, 104)}
_RIZE_KEYS = {
    28,
    37,
    38,
    39,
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
}
_RIZE_AXES = {
    129: (1, 4, 7),
    132: (122, 4, 1, 131, 7),
    140: (1, 4, 131, 140, 149),
}
_COMFY_PRESETS = ((31, 34, 28), (32, 35, 29), (33, 36, 30))
# Legacy product 129 has two axes on the first two banks. Product 134 adds the
# pillow end (122) and the waist (131). Only Seat 3 has a waist on product 129.
# Its memory, light and Book/Leisure keys also have their own bank.
_LEGACY_LANES = {"seat_1": (0,), "seat_2": (1,), "seat_3": (2,), "seat_1_2": (0, 1)}
_LEGACY_KEYS = (
    {28, *range(37, 45), 71, 72, 83, 84, 85, 92, 93, 98, 101, 119, 158, 161},
    {29, *range(45, 53), 73, 74, 86, 87, 88, 94, 95, 99, 102, 120, 159, 162},
    {30, *range(53, 61), 75, 76, 89, 90, 91, 96, 97, 100, 103, 121, 160, 163},
)


class Kaidi:
    loss_deadline_ms = 7

    def __init__(
        self,
        app: str,
        room: int,
        product: int,
        seat: str,
        *,
        target: bytes,
        own: bytes | None = None,
        battery_from_ms: int | None = None,
        delay_first_recall: bool = False,
        fresh_room: bool = False,
        link_loss: bool = False,
    ) -> None:
        self.app = app
        self.room = room.to_bytes(4, "little", signed=room < 0)
        self.product = product
        self.seat = seat
        self.target = target
        self.own = own or {
            "legacy": _BROADCAST,
            "floyd": bytes(4),
            "rize": b"\x01\x00\x00\x00",
        }.get(app, bytes.fromhex("44332211"))
        self.link_loss = link_loss
        self.joined = False
        self.subscribed = False
        self.motion: dict[int, tuple[int, int]] = {}
        self.last_travel: dict[int, int] = {}
        self.lock_owner = 0
        self.reported_lock = False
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

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.joined = self.subscribed = False
            self.roster_sent = self.enrolling = False
            self.motion.clear()
            self.pending_recall = None
            if self.app == "floyd" and self.link_loss:
                # A second Floyd session uses the report’s synthetic vector addresses.
                self.own = bytes.fromhex("04030201")
                self.target = bytes.fromhex("78563412")
            return b""
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _WRITE or not self.subscribed:
            raise ValueError(f"Kaidi {self.app}: unexpected GATT {action} on {uuid}")

        if self.enrolling:
            raise ValueError("Rize enrollment must finish by disconnecting")
        if len(data) == 11 and data.startswith(_JOIN):
            self.roster_sent = False
            self.joined = self.room_assigned and data == _JOIN + self.room + _PASSWORD
            notify(_NOTIFY, b"\x02\x16" + bytes((0 if self.joined else 1,)))
            if self.joined and self.app != "legacy" and self.own != bytes(4):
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
            if self.app != "legacy" and not self.roster_sent:
                raise ValueError("Kaidi app control before the node answered a ping")
            if self.app == "rize" and (self.awaiting_ack or data[11] == 0x45):
                if not (self.awaiting_ack and data[11:] == b"\x45\0\0"):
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

    def _axes(self) -> tuple[int, ...]:
        if self.app == "legacy":
            # Seat 3's waist keys start at 137. 25 to 27 move the whole bed.
            extra = (122, 131) if self.product == 134 else ()
            return tuple(
                start
                for lane in _LEGACY_LANES[self.seat]
                for start in (
                    (19, 22, 137)
                    if lane == 2
                    else (*_SEAT_AXES[lane][:2], *(base + 3 * lane for base in extra))
                )
            )
        if self.app == "rize":
            return _RIZE_AXES[self.product]
        if self.app in _COMFY and self.product == 130:
            return sum(_SEAT_AXES, ())
        return _SEAT_AXES[0]

    def _control(self, code: int, arg: int, tail: int, now_ms: int, notify: Notify) -> None:
        if (self.app != "rize" and tail) or (self.app in _COMFY and arg):
            raise ValueError(f"Kaidi {self.app}: unexpected control parameter")
        if self.app == "floyd" and code != 167 and arg != self.floyd_parameter:
            raise ValueError("Floyd lost its retained parameter")
        for start in self._axes():
            if not start <= code <= start + 2:
                continue
            if tail or (self.app != "floyd" and arg):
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
            if code == 167 and arg in (1, 4):
                self.floyd_parameter = arg
            elif code not in _FLOYD_KEYS:
                raise ValueError(f"Unknown Floyd control {code:02x}")
        elif self.app == "rize":
            self._rize_control(code, arg, tail, now_ms, notify)
        else:
            for lane in _LEGACY_LANES[self.seat]:
                if code in _LEGACY_KEYS[lane] and not arg:
                    return
                if code in ((77, 79), (78, 80), (81, 82))[lane] and arg <= 100:
                    return
            raise ValueError(f"Unknown legacy Kaidi control {code:02x}/{arg:02x}")

    def _comfy_control(self, code: int, now_ms: int, notify: Notify) -> None:
        for zero, flat, release in _COMFY_PRESETS if self.product == 130 else _COMFY_PRESETS[:1]:
            if code in (zero, flat):
                if self.lock_owner or release in self.motion:
                    raise ValueError("Comfy preset while locked or already moving")
                self.motion[release] = (code, now_ms)
                return
            if code == release:
                if release not in self.motion:
                    raise ValueError("Comfy preset release without a matching press")
                self.motion.pop(release)
                return
        if 41 <= code <= 44:
            # A 37..60 reply cancels the recall callback. Drop one response
            # when requested to exercise the one-second repeat.
            if code == 41 and self.delay_first_recall and self.pending_recall is None:
                self.pending_recall = now_ms
                return
            if self.pending_recall is not None:
                if code != 41 or now_ms - self.pending_recall < 1000:
                    raise ValueError("Comfy recall retried a different slot or before one second")
                self.pending_recall = None
                self.delay_first_recall = False
            self._status(code, 0, notify)
        elif 61 <= code <= 63:
            self.lock_owner = 0xAB
            self._status(code, self.lock_owner, notify)
        elif 64 <= code <= 66:
            self.lock_owner = 0
        elif code == 70:
            if self.lock_owner:
                self.reported_lock = True
            self._status(code, self.lock_owner, notify)
        elif code not in {37, 38, 39, 40, 71, 72, 77, 78, *range(89, 96), 110, 111} and not (
            self.product == 130
            and code in {74, 75, 80, 81, 83, 84, 86, 87, *range(96, 110), *range(112, 116)}
        ):
            raise ValueError(f"Unknown {self.app} control {code:02x}")

    def _rize_control(self, code: int, arg: int, tail: int, now_ms: int, notify: Notify) -> None:
        if code == 77 and arg <= 100 and not tail:
            return
        if self.product == 140:
            if code == 166 and not (arg or tail):
                self.battery = self.battery_from_ms is not None and now_ms >= self.battery_from_ms
                self._status(166, int(self.battery), notify)
                return
            if code == 79 and arg <= 100 and not tail:
                return
            if code == 167 and (
                (arg in (1, 4, 7, 10) and not tail) or (arg == 1 and tail in (1, 4))
            ):
                return
            if code in (158, 161, 164, 165) and not (arg or tail):
                return
        if arg or tail or code not in _RIZE_KEYS:
            raise ValueError(f"Unknown Rize control {code:02x}/{arg:02x}/{tail:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.app in _COMFY:
            if (
                self.reported_lock
                and declared
                and (name, error, detail) == ("comfy:locked_raise", "ValueError", _LOCKED)
            ):
                return f"{self.app} rejects a new motor press while the control panel is locked."
            if declared and (error, detail) == ("unsupported", ""):
                return {
                    "massage_toggle": "The app offers H/F steps and no whole-massage toggle.",
                    "massage_off": "The app offers zone-specific H/F decreases and no whole-massage off.",
                    "massage_mode_step": "The app offers H/F steps and no massage-pattern selector.",
                }.get(name)
        if self.app == "rize" and error == "ValueError":
            if (
                declared
                and not self.enrollment_probe
                and name == "button:rize_enroll"
                and detail
                == ("Enrollment requires this bed's live unprovisioned mode09 advertisement")
            ):
                return "Rize enrollment requires a live mode09 device. This capture uses an existing room."
            if not declared:
                absent = {129: ("head", "lumbar", "neck"), 132: ("neck",), 140: ("head",)}
                for axis in absent[self.product]:
                    if name in {f"{axis}_{direction}" for direction in ("up", "down", "stop")} and (
                        detail == f"Rize product {self.product} has no {axis} control"
                    ):
                        return (
                            f"Rize product {self.product}'s layout has no separate {axis} control."
                        )
                if self.product in (129, 132):
                    for action, preset in (("preset_tv", "Reading"), ("preset_lounge", "Leisure")):
                        if name == action and detail == f"This bed model has no {preset} preset":
                            return f"Rize product {self.product}'s layout omits {preset}."
            if declared and self.product == 140:
                if (
                    self.battery
                    and name == "rize:battery_raise"
                    and detail == ("Rize reports battery mode; raising is disabled")
                ):
                    return "Rize E-POWER disables raising after the battery-mode report."
                if name == "rize:unconfirmed_reading" and detail == (
                    "Choose a preset this bed can save and turn on Confirm"
                ):
                    return "Rize requires confirmation before programming the Reading preset."
        if (
            self.app == "floyd"
            and declared
            and self.link_loss
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "GATT link lost during write")
        ):
            return "The injected drop interrupts the Floyd light write before delivery."
        if (
            self.app == "floyd"
            and declared
            and (name, error, detail)
            == (
                "floyd:unconfirmed_overwrite",
                "ValueError",
                "Set Preset page to First and turn on Confirm configuration write",
            )
        ):
            return "Floyd confirms preset overwrite before emitting opcode a7."
        return None


# Ordinary seating rows from KomfyD 1.1.0. The receiver sees wire groups
# and opcodes; seat selection and the meaning of a graphic stay in HA.
_SEATING_BUTTONS = (
    (1,), (1, 3), (1, 3), (1,), (1, 2, 3), (1, 2), (1, 2, 3), (1, 3),
    (1,), (1, 2), (1, 3), (1, 2, 3), (1, 2, 3), (1, 2, 3), (1, 2, 3),
)


class KaidiSeating(Kaidi):
    def __init__(self, route: Route) -> None:
        options = route.receiver_options
        super().__init__(
            "komfyd", int(route.entry_data["kaidi_room_id"]), int(route.entry_data["product_type"]),
            "seating", target=bytes.fromhex(options.get("target", "78563412")),
        )
        self.choices = _SEATING_BUTTONS[self.product - 1]
        self.acu = int(route.entry_data["kaidi_sofa_acu_no"])
        self.delay_first_recall = options.get("delay_first_recall", False)

    def _axes(self) -> tuple[int, ...]:
        axes = set()
        for bank in self.choices:
            layout_bank = 2 if bank == 3 and self.product < 5 else bank
            layout = self.acu >> ((layout_bank - 1) * 4) & 15
            if layout != 1:
                axes.update((1 + 9 * (layout_bank - 1), 4 + 9 * (layout_bank - 1)))
                if layout != 2:
                    axes.add(7 + 9 * (bank - 1))
        return tuple(sorted(axes))

    def _comfy_control(self, code: int, now_ms: int, notify: Notify) -> None:
        for bank in self.choices:
            upright, recline, release = _COMFY_PRESETS[bank - 1]
            if code in (upright, recline):
                if self.lock_owner or release in self.motion:
                    raise ValueError("Seating preset while locked or already moving")
                self.motion[release] = (code, now_ms)
                return
            if code == release:
                self.motion.pop(release)
                return
            save = 0x25 + (bank - 1) * 8
            if save <= code < save + 4 and self.acu & 0xF000 and not self.lock_owner:
                return
            if save + 4 <= code < save + 8 and not self.lock_owner:
                if self.delay_first_recall:
                    self.pending_recall = now_ms
                    self.delay_first_recall = False
                    return
                if self.pending_recall is not None:
                    if now_ms - self.pending_recall < 1000:
                        raise ValueError("KomfyD seat recall repeated before one second")
                    self.pending_recall = None
                self._status(code, 0, notify)
                return
            if code == 0x3C + bank:
                self.lock_owner = 0xAB
                self._status(code, self.lock_owner, notify)
                return
            if code == 0x3F + bank:
                self.lock_owner = 0
                return
        if code != 0x46:
            raise ValueError(f"Unexpected KomfyD seating opcode {code:02x}")
        self._status(code, self.lock_owner, notify)


def _seating_recipe(route: Route) -> Recipe:
    bed = KaidiSeating(route)
    bank = route.receiver_options.get("seat", 1)
    extra = {}
    if bank != 1:
        extra["seating:select"] = method("select_bank", str(bank))
        extra["seating:recall"] = method("preset_memory", 2)
        extra["seating:lock"] = method("seat_lock", "lock")
        extra["seating:unlock"] = method("seat_lock", "unlock")
        if bed.acu & 0xF000:
            extra["seating:save"] = method("program_memory_confirmed", 4)
        for axis in route.receiver_options.get("seat_axes", ()):
            extra[f"seating:{axis}_open"] = method("move_seat", bank, axis, True)
            extra[f"seating:{axis}_close"] = method("move_seat", bank, axis, False)
    return Recipe(
        bed,
        extra=extra,
        lease_control="upright",
        renew=(1200, 800),
        stop_ms=1375,
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    if route.bed_type == "komfyd_seating":
        return _seating_recipe(route)
    seat = route.variant or "seat_1"
    if route.bed_type == "kaidi":
        if seat != "floyd" and seat not in _LEGACY_LANES:
            return None
        app = "floyd" if seat == "floyd" else "legacy"
    else:
        app = route.bed_type
    options = route.receiver_options
    room = int(route.entry_data.get("kaidi_room_id", options.get("room", 0)))
    product = int(route.entry_data["product_type"]) if app in _COMFY | {"rize"} else options.get("product", 0)
    if app == "rize" and product not in _RIZE_AXES:
        return None
    if app in _COMFY and product not in (129, 130, 131):
        return None
    battery_from_ms = options.get("battery_from_ms")
    bed = Kaidi(
        app,
        room,
        product,
        seat,
        target=bytes.fromhex(options.get("target", "04030201")),
        own=bytes.fromhex(options["own"]) if "own" in options else None,
        battery_from_ms=battery_from_ms,
        delay_first_recall=options.get("delay_first_recall", False),
        fresh_room=options.get("fresh_room", False),
        link_loss=options.get("link_loss", False),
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
        if bed.link_loss:
            extra["fault:link_loss"] = {**method("lights_on"), "before": {"wait_ms": 100}}
            extra["after_reconnect:raise"] = method("move_back_up")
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
                "rize:cancel_mode4": method("set_pattern", 4),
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
        loss_after_ms=3 if bed.link_loss else None,
        finite=finite,
        renew=None if finite else (1200, 800),
        stop_ms=None if finite else 1375,
    )
