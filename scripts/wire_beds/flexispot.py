"""P1 for com.loctek.flexispotpro 1.1 (2) V0–V3 and com.loctek.ghostbed 1.3 (4).

Both reports trace FFF0/FFF2 writes and unsolicited FFF1 settings. Neither
reports travel or confirms a command. The GATT properties, status schedule,
initial settings, persistence across loss and relative level changes are
synthetic. A restore is observable as a key only. Its effects are unknown.
GhostBed's F1 correction applies to settings-screen refresh. BLE parsing
continues during that period. Only the fixed screen and left controls are live.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press

from . import Notify, Recipe, Route, _bevmarks

BED_TYPES = ("flexispot", "ghostbed", "bevmarks")
_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
# Motor IDs and writable memories. Zero G is recall only.
_LAYOUTS = {
    "eb632": ((1, 2), (1, 2, 3, 4)),
    "eb703": ((1, 2, 4), (2, 4)),
    "eb704": ((1, 2, 3, 4), (2, 4)),
    "eb803": ((1, 2, 3), (2, 3, 0x82, 0x83)),
    "ghostbed": ((1, 2), (1, 2, 3, 4)),
}
_AXIS_PROBES = {
    f"{axis}_{direction}"
    for axis in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
    for direction in ("up", "down", "stop")
}
_UNAVAILABLE = (
    "Choose a control and value offered by the selected Flexispot model "
    "(holds must be 1 to 30,000 milliseconds)."
)


def _crc(body: bytes) -> bytes:
    result = 0xFFFF
    for value in body:
        result ^= value
        for _ in range(8):
            result = (result >> 1) ^ (0xA001 if result & 1 else 0)
    return result.to_bytes(2, "little")


class Loctek:
    loss_deadline_ms = 300  # Next 200 ms tick and 100 ms release delay.

    def __init__(self, product: str) -> None:
        self.product = product
        self.ghost = product == "ghostbed"
        self.split = product == "eb803"
        self.motors, writable = _LAYOUTS[product]
        self.presets = {
            5: (2, 10, 0x82) if self.split else (2, 10),
            6: writable,
            7: writable + ((5, 0x85) if self.split else (5,)),
        }
        self.subscribed = self.lost_held = False
        self.active: tuple[int, int] | None = None
        # Flexispot notification-layout. GhostBed starts with two empty banks.
        self.lamp, self.upper, self.feet = 1, 6, 5
        self.right = 0 if self.ghost else 2
        self.minutes, self.mode = 30, 2
        self.mask, self.pairs = 3, 0x95
        self.alarms = [bytes(8), bytes(8)] if self.ghost else [bytes.fromhex("061eff01072d8002")]

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.lost_held = self.active == (1, 1)
            self.active = None
            self.subscribed = False
        elif action == "before" and self.subscribed:
            if self.active:
                raise ValueError("Motor action ended before release")
            for bank, alarms in enumerate(self.alarms):
                notify(_NOTIFY, self._report(bank, alarms))
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data)
            # 04 is light-only. GhostBed records this event as raw data.
            if data[2] == 4:
                notify(_NOTIFY, bytes((0x9B, 0, 4, self.lamp)) + bytes(15) + b"\x9d")
        else:
            raise ValueError("Unexpected Loctek GATT operation")
        return b""

    def _report(self, bank: int, alarms: bytes) -> bytes:
        body = (
            bytes(
                (
                    0x26 if self.lost_held else 0x27,
                    bank << 7 | self.lamp,
                    self.upper << 4 | self.feet,
                    self.minutes,
                    self.mode,
                )
            )
            + alarms
            + bytes((self.right << 4 | self.mask, self.pairs))
        )
        # Flexispot's parser fixture leaves CRC zero. Neither app checks RX CRC.
        return b"\x9b\x00" + body + (_crc(body) if self.ghost else b"\x00\x00") + b"\x9d"

    def _write(self, frame: bytes) -> None:
        if len(frame) != 20 or frame[0] != 0x9B or frame[-1] != 0x9D:
            raise ValueError("Invalid Loctek envelope")
        if _crc(frame[2:17]) != frame[17:19]:
            raise ValueError("Invalid Loctek CRC")
        bank, op, key = frame[1:4]
        if op != 0x34 and bank:
            raise ValueError("Unexpected selected slot")
        if self.active and (op, key) not in (self.active, (3, self.active[1])):
            raise ValueError("Expected release of the active motor")
        if op == 0x34:
            self._schedule(bank, key, frame[4:17])
            return
        if op == 0x35 and (self.split or self.ghost) and not any(frame[5:17]):
            pair = frame[4]
            if self.split and not pair and key in (0, 3):
                # A global switch supplies no levels. Retain the previous pair.
                self.mask = key
                return
            if key <= (1 if self.ghost else 3) and 1 <= pair >> 4 <= 9 and 1 <= pair & 15 <= 9:
                self.mask, self.pairs = key, pair
                return
        if any(frame[4:17]):
            raise ValueError("Unexpected Loctek data")
        if op in (1, 2, 3) and key in self.motors:
            self.active = None if op == 3 else (op, key)
        elif op == 4 and self.product != "eb703" and key in (1, 2):
            self.lamp = key
        elif key in self.presets.get(op, ()):
            return
        elif op in (0x0C, 0x12) and (key == 0 or (self.split and key == 0x80)):
            level = self.right if key else self.upper
            level = max(0, min(6, level + (1 if op == 0x0C else -1)))
            if key:
                self.right = level
            else:
                self.upper = level
        elif op in (0x11, 0x0D) and not key:
            self.feet = max(0, min(6, self.feet + (1 if op == 0x11 else -1)))
        elif op == 0x0E and key in (0, 1):
            return  # No power field in the report.
        elif op == 0x0F and key <= (60 if self.ghost or self.split else 59):
            self.minutes = key
        elif op == 0x10 and key < 4:
            self.mode = key
        else:
            raise ValueError(f"Unknown {self.product} key {op:02x}/{key:02x}")

    def _schedule(self, bank: int, key: int, data: bytes) -> None:
        if self.ghost and bank == 0 and key == 3:
            h, m, s, weekday = data[:4]
            if h >= 24 or m >= 60 or s >= 60 or not 1 <= weekday <= 7 or any(data[4:]):
                raise ValueError("Invalid GhostBed local clock")
            return
        if any(data[8:]):
            raise ValueError("Unexpected alarm padding")
        for start in (0, 4):
            hour, minute, flags, mode = data[start : start + 4]
            if hour >= 24 or minute >= 60 or mode > 2 or (mode == 0 and (hour or minute or flags)):
                raise ValueError("Invalid Loctek alarm")
        if self.ghost:
            if (bank, key) not in ((1, 1), (2, 1), (4, 0x34)):
                raise ValueError("Invalid GhostBed alarm bank")
        elif not self.split or bank not in (1, 2) or key != (1 if (data[2] | data[6]) & 128 else 2):
            raise ValueError("Invalid Flexispot alarm selector")
        else:
            other = slice(4, 8) if bank == 1 else slice(0, 4)
            if data[other] != self.alarms[0][other]:
                raise ValueError("Flexispot write changed the unselected alarm")
        self.alarms[int(bank == 4)] = data[:8]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                name == "fault:link_loss"
                and self.lost_held
                and error == "BedNotConnectedError"
                and detail
                == "The bed is not connected. Check that it is powered on and in range, then try again."
            ):
                return "Back motion lost its link before the second tick. A replacement link cannot carry the old release."
            if name == "alarm:overlap" and error == "ServiceValidationError":
                if (
                    self.ghost
                    and detail == "Choose alarms more than 30 minutes apart on shared repeat days."
                ):
                    return "GhostBed includes an inactive alarm exactly 30 minutes away on Monday."
                if (
                    self.split
                    and detail
                    == "Wake-up alarms on overlapping weekdays must be more than 20 minutes apart. Change the time or weekdays."
                ):
                    return "The EB803 daily alarm is exactly 20 minutes away."
            return None
        if error == "unsupported" and not detail:
            if name in _AXIS_PROBES:
                if name.startswith("lumbar_") and 4 in self.motors:
                    return "Lumbar uses the model's motor 4 cover."
                if name.startswith("neck_") and self.product == "eb704":
                    return "The EB704 exposes motor 3 as Head."
                return f"The {self.product} layout has no such motor."
            if name == "preset_zero_g":
                return "Zero G uses a dedicated recall button."
            if name == "preset_tv":
                return (
                    "TV uses a named button."
                    if 4 in self.motors or self.split
                    else "No TV preset on this layout."
                )
            if name == "preset_anti_snore":
                return "No direct anti-snore position preset."
            if name == "lights_toggle":
                return (
                    "V1 has no light."
                    if self.product == "eb703"
                    else "The light has discrete on and off commands."
                )
            if name == "massage_toggle":
                return "Massage uses a power switch with separate on and off commands."
        if error == "ServiceValidationError" and detail == _UNAVAILABLE:
            if self.product == "eb703" and name in ("lights_on", "lights_off"):
                return "V1 has no under-bed light control."
            if self.product in ("eb703", "eb704", "eb803") and name in (
                "memory_recall_1",
                "memory_program_1",
            ):
                return "These layouts use named preset controls instead of numbered memory 1."
        return None


def _alarm(
    slot: int,
    hour: int,
    minute: int,
    days: tuple[int, ...],
    *,
    pro: bool = False,
    enabled: bool = True,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "enabled": enabled,
                "time_provided": bool(days),
                "wake_action": "wake_mode_2" if pro else "wake_mode_1",
                "record_identity": None,
                "reference_time": "local_start",
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type == "bevmarks":
        return _bevmarks.build(route)
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    ghost = route.bed_type == "ghostbed"
    product = "ghostbed" if ghost else route.entry_data.get("product_type")
    props = route.layout.get("properties", {})
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    modes = {"write", "write-without-response"}
    if (
        not isinstance(product, str)
        or product not in _LAYOUTS
        or (not ghost and product == "ghostbed")
        or not {_WRITE, _NOTIFY}.issubset(chars)
        or modes.isdisjoint(props.get(_WRITE, props.get("*", modes)))
        or "notify" not in props.get(_NOTIFY, props.get("*", ("notify",)))
    ):
        return None
    bed = Loctek(product)
    daily = tuple(range(7))
    extra: dict[str, Description] = {}
    observe = {}
    if ghost:
        extra = {
            "alarm:third": _alarm(3, 9, 15, (6,)),
            "alarm:first": _alarm(1, 7, 30, daily),
            "alarm:second": _alarm(2, 8, 1, (0,), pro=True, enabled=False),
            "alarm:overlap": _alarm(1, 7, 31, (0,)),
            "alarm:fourth": _alarm(4, 10, 0, (0, 6), pro=True),
            "alarm:disable_first": _alarm(1, 0, 0, (), enabled=False),
            "alarm:compact": press("delete_alarm_2"),
        }
        observe["lights_off"] = ("raw_status",)
        observe["after_reconnect:feet_down"] = ("alarms",)
    elif bed.split:
        extra = {
            "alarm:second": _alarm(2, 7, 45, daily, pro=True),
            "alarm:first": _alarm(1, 6, 30, daily),
            "alarm:overlap": _alarm(2, 6, 50, daily),
            "alarm:sunday": _alarm(1, 23, 59, (6,), pro=True),
            "alarm:saturday": _alarm(2, 0, 0, (5,)),
            "alarm:disable_second": _alarm(2, 0, 0, (), enabled=False),
            "alarm:disable_first": _alarm(1, 0, 0, (), enabled=False),
            "alarm:restore_second": _alarm(2, 0, 0, (5,)),
            "alarm:disable_last": _alarm(2, 0, 0, (), enabled=False),
        }
        observe["after_reconnect:feet_down"] = ("status",)
    extra["fault:link_loss"] = method("move_back_up")
    extra["after_reconnect:feet_down"] = method("move_feet_down")
    return Recipe(
        bed,
        lease_control="right_back_up" if bed.split else "back_up",
        renew=(1200, 800),
        loss_after_ms=150,
        extra=extra,
        observe_after=observe,
    )
