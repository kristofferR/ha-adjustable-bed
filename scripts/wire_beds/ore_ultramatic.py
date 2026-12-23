"""com.ore.ultramatic 1.0.5 (ULTRA-A001) and com.ore.LevaSleep 1.0.2.

The two reports' movement tables, alarm builders and FFE4 parser vectors
define the routes. ATT properties, initial alarms, delivery on query or
massage changes, alarm persistence and the dropped connection are synthetic.
Neither app decodes positions. FFF0 selects P1 independently of the parents
of FFE9 and FFE4.
"""

from __future__ import annotations

from datetime import datetime, time

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("keeson",)
_SUFFIX = "-0000-1000-8000-00805f9b34fb"
_P1 = "0000fff0" + _SUFFIX
_TX = "0000ffe9" + _SUFFIX
_RX = "0000ffe4" + _SUFFIX
_P1_KEYS = {
    *(base + slot for base in (0x01000000, 0x20000000) for slot in (1, 2, 8, 9)),
    0x31000000,
    0x31000001,
    *(base + level for base in (0x10000010, 0x11000010, 0x10000020) for level in range(4)),
}
_P2_QUERY = bytes.fromhex("e28003009a")


class OreUltramatic:
    # A disconnect between the first write and refresh also runs the cleanup delay.
    loss_deadline_ms = 207

    def __init__(self, *, leva: bool, p1: bool, motors: int) -> None:
        self.leva = leva
        self.p1 = p1
        self.app = "Leva Sleep" if leva else "ORE Ultramatic"
        self.held_keys = {1, 2, 4, 8}
        self.held_keys.update((0x10, 0x20) if p1 or motors != 2 else (5, 10))
        if motors == 4:
            self.held_keys.update((0x40, 0x80))
        if p1:
            # V82 / V081
            self.alarm = bytes.fromhex("e2fe1623060083ffff08" if leva else "e2fe161e070082ffff08")
        else:
            self.held_keys.update((0x100, 0x200, 0x400, 0x800, 0x10000000, 0x1000, 0x08000000))
            self.held_keys.update((0x10000, 0x40000) if leva else (0x4000, 0x8000))
            # V85 / V083
            self.alarm = bytes.fromhex("ed800306238311" if leva else "ed8003071e820f") + bytes(9)
        self.subscribed = False
        self.held = 0
        self.lost_hold = False
        self.clock_sent = False
        self.awaiting_query = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held:
                raise ValueError("ORE hold missing zero release")
            if self.awaiting_query:
                raise ValueError("ORE alarm mutation missing readback")
            self.clock_sent = False
        elif action == "disconnect":
            self.lost_hold = self.held == 1
            self.held = 0
            self.subscribed = self.clock_sent = self.awaiting_query = False
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("ORE expects FFE4 subscription and FFE9 writes")
        elif sum(data) & 255 != 255:
            raise ValueError("ORE complement checksum")
        elif self.held and data[0] not in (0xE5, 0xE6):
            raise ValueError("ORE hold missing zero release")
        elif self.awaiting_query and data[0] != 0xE2:
            raise ValueError("ORE alarm mutation missing readback")
        elif self.p1:
            self._p1(data, notify)
        else:
            self._p2(data, notify)
        return b""

    def _control(self, key: int, notify: Notify) -> None:
        if self.held and key not in (self.held, 0):
            raise ValueError("ORE changed key without release")
        if not key:
            # One report per gesture, not per refresh. V87/V088 split 20 + 3.
            if self.held == 0x200:
                level = 0xA4 if self.leva else 4
                notify(_RX, b"\xf4\xfe\x16" + bytes(8) + bytes([level]) + bytes(7) + b"\x02")
                notify(_RX, bytes(3))
            elif self.held == 0x800:
                # V86 / V085
                notify(
                    _RX,
                    bytes.fromhex(
                        "00000000000000a60000000000009300"
                        if self.leva
                        else "0000000000000005000000000000f300"
                    ),
                )
            self.held = 0
        elif key in self.held_keys:
            self.held = key
        elif self.p1 and 0x10000030 <= key <= 0x10000032:
            notify(_RX, bytes(8) + bytes((key - 0x1000002F, 0)))
        elif key not in (_P1_KEYS if self.p1 else {0x20000}):
            raise ValueError("ORE control unavailable on this layout")

    def _p1(self, data: bytes, notify: Notify) -> None:
        if data[:3] == b"\xe5\xfe\x16" and len(data) == 8:
            self._control(int.from_bytes(data[3:7], "big"), notify)
            return
        if data[:3] == b"\xe2\xfe\x16" and len(data) == 8 and data[6] <= 6:
            time(data[5], data[4], data[3])
            self.awaiting_query = False
            notify(_RX, self.alarm)
            return
        if data[:3] != b"\xeb\xfe\x16" or len(data) != 14 or data[8] > 6:
            raise ValueError("invalid ORE P1 frame")
        time(data[5], data[4], data[3])
        wake = data[10:13]
        if data[6:8] == b"\xff\xff":
            if data[9:13] != b"\xff" * 4:
                raise ValueError("invalid P1 alarm disable")
        else:
            time(data[7], data[6])
            if wake not in (b"\xff\xff\xff", b"\xff\xff\x08", b"\xff\xff\x09", b"\x11\x11\xff"):
                raise ValueError("invalid P1 alarm action")
        if wake == b"\x11\x11\xff":
            wake = b"\x01\x01\xff"  # Both returned strengths must be in 1..5.
        self.alarm = b"\xe2\xfe\x16" + data[6:8] + b"\x00" + data[9:10] + wake
        self.awaiting_query = True

    def _p2(self, data: bytes, notify: Notify) -> None:
        if data[:3] == b"\xe6\xfe\x16" and len(data) == 9 and not data[7]:
            self._control(int.from_bytes(data[3:7], "little"), notify)
        elif data == _P2_QUERY:
            self.awaiting_query = False
            notify(_RX, self.alarm)
        elif data[:3] == b"\xe7\x80\x01" and len(data) == 10:
            datetime(1900 + data[3], data[4] + 1, data[5], data[6], data[7], data[8])
            self.clock_sent = True
        elif data[:3] == b"\xed\x80\x03" and len(data) == 16 and not any(data[7:15]):
            if not self.clock_sent:
                raise ValueError("P2 alarm requires a clock in the same command")
            time(data[3], data[4])
            actions = (0, 9, 0x11, 0x13) if self.leva else (9, 0x0D, 0x0F)
            if any(data[3:7]) and data[6] not in actions:
                raise ValueError("invalid P2 alarm action")
            self.clock_sent = False
            self.alarm = data[:7] + bytes(9)
            self.awaiting_query = True
        else:
            raise ValueError("invalid ORE P2 frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if self.lost_hold and (name, error, detail) == (
                "fault:link_loss",
                "ConnectionError",
                f"{self.app} operation belongs to a previous BLE session",
            ):
                return (
                    "The injected link loss prevents the next held refresh on the old connection."
                )
            return None
        if self.p1:
            if (
                not self.leva
                and name in ("preset_tv", "preset_anti_snore")
                and (error, detail) == ("KeyError", repr(name.removeprefix("preset_")))
            ):
                return "Ultramatic lists TV and anti-snore only on P2."
            if (name, error, detail) == (
                "lights_toggle",
                "ValueError",
                "P1 uses explicit light on/off",
            ):
                return "P1 sends separate light on and off keys."
            if (name, error, detail) == (
                "sync_clock",
                "ValueError",
                "This bed sets its clock together with its alarm. Set the alarm instead",
            ):
                return "P1 includes local time in its alarm frames."
        elif error == "ValueError":
            if name in {"lights_on", "lights_off"} and detail == "P2 light is toggle-only":
                return "P2 has one light toggle key."
            if name == "massage_off" and detail == "P2 has no discrete massage off":
                return "P2 has a held massage toggle."
            save = name == "memory_program_1" or (self.leva and name == "memory_program_2")
            if save and detail == f"{self.app} P2 has no programmable presets":
                return "Neither app has a P2 memory save key."
            if (
                not self.leva
                and name == "memory_recall_1"
                and detail == "This memory slot is unavailable"
            ):
                return "Ultramatic P2 offers TV and anti-snore in place of memory slots."
        return None


def _alarm(hour: int, minute: int, days: list[int], action: str) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": hour,
                "minute": minute,
                "weekdays": days,
                "wake_action": action,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "keeson" or route.variant not in {"ore_ultramatic", "leva_sleep"}:
        return None
    # The original :3/:4 fixtures only changed entry data, leaving the captured
    # coordinator on bedding2. Keep their combined-key probes alongside real layouts.
    motors = (
        2
        if route.receiver_options.get("legacy_two_motor")
        else route.entry_data.get("motor_count", 2)
    )
    if motors not in (2, 3, 4):
        return None
    p1 = _P1 in route.layout["services"]
    leva = route.variant == "leva_sleep"
    drop = route.receiver_options.get("drop_hold", False)
    extra: dict[str, Description] = {}
    if p1:
        extra["preset:double_tap"] = steps(method("preset_flat"), method("preset_flat"))
        extra["massage:mid_levels"] = steps(
            *(
                set_value("number", f"ore_comfort_massage_{zone}", 2)
                for zone in ("wave", "head", "foot")
            ),
            press("ore_comfort_massage_start"),
        )
    if not leva:
        extra["alarm:once"] = _alarm(2, 45, [], "massage")
    extra["alarm:alternate"] = (
        _alarm(6, 35, [0, 6], "memory_2")
        if leva
        else _alarm(7, 30, [0], "memory_2" if p1 else "zero_g")
    )
    if drop:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back"] = method("move_back_down")
        extra["after_reconnect:alarm"] = press("ore_ultramatic_alarm_refresh")
    return Recipe(
        OreUltramatic(leva=leva, p1=p1, motors=motors),
        connect=("async_discover_capabilities", "async_on_connect"),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=50 if drop else None,
    )
