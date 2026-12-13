"""Ultramatic 1.0.5 and Leva Sleep 1.0.2 FFE4/FFE9 session.

Seed alarm and fragmented massage state from the two apps' frozen parser
vectors. The reply schedule and changes to the alarm are simulated. Neither
app has a position report, handshake or inbound checksum requirement.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

BED_TYPES = ("keeson",)

_SUFFIX = "-0000-1000-8000-00805f9b34fb"
_P1 = "0000fff0" + _SUFFIX
_TX = "0000ffe9" + _SUFFIX
_RX = "0000ffe4" + _SUFFIX


class OreUltramatic:
    def __init__(self, variant: str, services: list[str]) -> None:
        self.leva = variant == "leva_sleep"
        self.p1 = _P1 in services
        self.subscribed = False
        self.active = 0
        self.clock: bytes | None = None
        if self.p1:
            # Leva V82 and Ultramatic V081.
            self.alarm = bytes.fromhex(
                "e2fe1623060083ffff08" if self.leva else "e2fe161e070082ffff08"
            )
        else:
            # Leva V85 and Ultramatic V083.
            self.alarm = bytes.fromhex("ed800306238311" if self.leva else "ed8003071e820f") + bytes(9)

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "subscribe" and uuid == _RX:
            self.subscribed = True
            # Leva V87 and Ultramatic V088. Only Leva publishes on the prefix.
            notify(_RX, bytes.fromhex("f4fe16") + bytes(8) + bytes([0xA4 if self.leva else 4])
                   + bytes(7) + b"\x02")
            notify(_RX, bytes(3))
        if action == "disconnect":
            self.subscribed = False
            self.active = 0
            self.clock = None
        if action != "write":
            return b""
        if uuid != _TX or not self.subscribed or sum(data) & 255 != 255:
            raise ValueError("invalid ORE endpoint, subscription or checksum")
        if self.p1:
            self._p1(data, notify)
        else:
            self._p2(data, notify)
        return b""

    def _p1(self, frame: bytes, notify: Notify) -> None:
        if frame[1:3] != b"\xfe\x16":
            raise ValueError("expected P1 frame")
        if frame[0] == 0xE5 and len(frame) == 8:
            self.active = int.from_bytes(frame[3:7], "big")
            if 0x10000030 <= self.active <= 0x10000032:
                notify(_RX, bytes(8) + bytes([self.active - 0x1000002F, 0]))
        elif frame[0] == 0xE2 and len(frame) == 8:
            notify(_RX, self.alarm)
        elif frame[0] == 0xEB and len(frame) == 14:
            # minute, hour, reserved, repeat, head/foot strength and preset.
            self.alarm = (b"\xe2\xfe\x16" + frame[6:8] + b"\0" + frame[9:10]
                          + bytes(1 if v == 0x11 else v for v in frame[10:12]) + frame[12:13])
        else:
            raise ValueError("unknown P1 operation")

    def _p2(self, frame: bytes, notify: Notify) -> None:
        if frame[:3] == b"\xe6\xfe\x16" and len(frame) == 9 and not frame[7]:
            self.active = int.from_bytes(frame[3:7], "little")
        elif frame == bytes.fromhex("e28003009a"):
            notify(_RX, self.alarm)
        elif frame[:3] == b"\xe7\x80\x01" and len(frame) == 10:
            self.clock = frame[3:9]
        elif frame[:3] == b"\xed\x80\x03" and len(frame) == 16:
            allowed = {0, 9, 17, 19} if self.leva else {0, 9, 13, 15}
            if self.clock is None or frame[6] not in allowed or any(frame[7:15]):
                raise ValueError("P2 alarm requires a clock and a route-specific action")
            self.alarm = frame[:7] + bytes(9)
            self.clock = None
        else:
            raise ValueError("unknown P2 operation")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            return None
        if self.p1:
            if error == "KeyError" and not self.leva and name in {"preset_tv", "preset_anti_snore"}:
                if detail == repr(name.removeprefix("preset_")):
                    return "Ultramatic offers this preset only on P2"
            if error == "ValueError":
                if name == "lights_toggle" and detail == "P1 uses explicit light on/off":
                    return "P1 light uses separate on and off keys"
                if name == "sync_clock" and detail.startswith("This bed sets its clock together"):
                    return "P1 sends the clock with its alarm"
        elif error == "ValueError":
            if name in {"lights_on", "lights_off"} and detail == "P2 light is toggle-only":
                return "P2 only has a light toggle"
            if name == "massage_off" and detail == "P2 has no discrete massage off":
                return "P2 has a held massage toggle"
            if name in {"memory_program_1", "memory_program_2"} and detail.endswith("P2 has no programmable presets"):
                return "P2 has no memory save key"
            if not self.leva and name == "memory_recall_1" and detail == "This memory slot is unavailable":
                return "Ultramatic P2 offers TV and anti-snore instead of memory slots"
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in {"ore_ultramatic", "leva_sleep"}:
        return None
    services = list(route.layout.get("services") or route.layout.get("pool", ()))
    return Recipe(OreUltramatic(route.variant, services), startup=("settle_notifications",), renew=(1250, 750))
