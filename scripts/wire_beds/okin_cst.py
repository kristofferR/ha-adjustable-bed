"""Okin CST, one link per receiver, from the individual P1 command tables.

Cluster 011 (com.okin.bedding): rizemf900 1.1.2, rizeResident, rizeSanctuary,
rizeaviada, rizebob, rizeiicarefree and rizeiiclarity 1.0.1, rizecontempo
1.0.2 and support 1.0.4. Nectar Move is nectarmotion 1.0.1, report 003,
audit 001. Support broadcasts the same unaddressed frame on separate links.

The apps leave write type to Android. The layout models HA's acknowledged
writes. The association of reports with presses, padding, status changes,
timer cycling, reply timing and link loss are synthetic. No position
feedback or confirmation of physical storage is implied.
"""

from scripts.wire_calls import cover, method

from . import Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"

# P1's two big-endian words. In particular, the two zone-down keys can
# occupy the first word, the second word, or both depending on the app.
type Key = tuple[int, int]

_STOP = (0, 0)
_HEAD_UP = (1, 0)
_TIMER = (0x200, 0)
_WAVE_1 = (0, 0x80000)
_MASSAGE_OFF = (0x02000000, 0)
_INCREASE = (0xC00, 0)
_DECREASE = (0x01800000, 0)
_TOGGLE = (0x20000, 0)
_INCLINE = (0x4000, 0)
_LOUNGE = (0x2000, 0)

_BASE = {
    _HEAD_UP,
    (2, 0),
    (4, 0),
    (8, 0),
    (0x08000000, 0),
    (0x8000, 0),
    (0x1000, 0),
    (0x08001000, 0),
}
_LUMBAR = {(0x10, 0), (0x20, 0)}
_READING = {_LOUNGE, (0x08002000, 0)}
_TV = {_INCLINE, (0x08004000, 0)}
_DISCRETE = {(0, 0x40), (0, 0x80)}
_LIGHTS = {_TOGGLE, *_DISCRETE}
_WAVES = {_WAVE_1, (0, 0x100000), (0, 0x200000), _MASSAGE_OFF}
_GLOBAL = {_INCREASE, _DECREASE}
_ZONE_UP = {(0x800, 0), (0x400, 0)}
_ZONE_DOWN = {(0x800000, 0), (0x01000000, 0)}
_FULL_BODY = (0, 0x100)
_STANDARD = _BASE | _READING | _TV | _LIGHTS | _WAVES
_ZONED = _BASE | _READING | _WAVES | _ZONE_UP
_MIRRORED_DOWN = {(0x800000, 0x800000), (0x01000000, 0x01000000)}
_LIVE = {
    "cst_mf900": _STANDARD | _LUMBAR | _GLOBAL,
    "cst_aviada": _STANDARD | _LUMBAR | _GLOBAL,
    "cst_contempo": _STANDARD | _LUMBAR | _GLOBAL,
    "cst_clarity": _STANDARD | _GLOBAL,
    "cst_carefree": _BASE | _LIGHTS,
    "cst_nectar_move": _BASE | _READING | {_TOGGLE, _INCREASE},
    "cst_resident": _ZONED | _TV | _ZONE_DOWN | {_TIMER, (0x10000, 0), (0x08010000, 0)},
    "cst_sanctuary": _ZONED | _LIGHTS | _ZONE_DOWN | {_FULL_BODY},
    "cst_bob": _ZONED | _LIGHTS | _GLOBAL | _MIRRORED_DOWN | {_FULL_BODY},
    "cst_support": _STANDARD | _LUMBAR | _ZONE_UP | {(0x800000, 0x800000), (0, 0x01000000)},
}
_SAVES = {(0x08001000, 0), (0x08002000, 0), (0x08004000, 0), (0x08010000, 0)}

# The original plan also calls unadvertised methods directly. Preserve only
# these extra writes, without simulating a feature or producing a reply.
_PROBES = {
    "cst_resident": _LUMBAR | _LIGHTS | _GLOBAL,
    "cst_sanctuary": _LUMBAR | _GLOBAL | {_INCLINE},
    "cst_bob": _LUMBAR | {_INCLINE},
    "cst_carefree": _LUMBAR | _GLOBAL | {_LOUNGE, _INCLINE, _MASSAGE_OFF},
    "cst_clarity": _LUMBAR,
    "cst_support": _GLOBAL,
    "cst_nectar_move": _LUMBAR | _DISCRETE | {_INCLINE, _MASSAGE_OFF, _DECREASE, _WAVE_1},
}


class Cst:
    # Loss between pulses. The next pulse notices at 107 ms, release tries
    # the same disconnected link after the first 100 ms STOP delay.
    loss_deadline_ms = 207

    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.subscribed = False
        self.pressed: Key | None = None
        self.pulses = 0
        self.stops = 0
        self.status = 0
        self.timer = 0
        self.lost_head_up = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_head_up = self.pressed == _HEAD_UP and self.pulses == 1
            self.subscribed = False
            self.pressed = None
            self.pulses = self.stops = self.status = 0
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.pressed is not None or self.stops % 2:
                raise ValueError("CST press ended without its STOP pair")
            self.stops = 0
        elif action == "write" and uuid == _WRITE and self.subscribed:
            if len(data) != 14 or data[:2] != b"\x0c\x02" or data[10:] != bytes(4):
                raise ValueError("invalid CST frame")
            key = int.from_bytes(data[2:6]), int.from_bytes(data[6:10])
            if key == _STOP:
                self.pressed = None
                self.pulses = 0
                self.stops += 1
            elif self.stops or self.pressed not in (None, key):
                raise ValueError("unexpected CST command change during a press or release")
            elif self.pressed is None:
                if key in _LIVE[self.profile]:
                    self._press(key, notify)
                elif key not in _PROBES.get(self.profile, ()):
                    raise ValueError(f"unexpected {self.profile} key {data.hex()}")
                self.pressed = key
                self.pulses = 1
            else:
                self.pulses += 1
        else:
            raise ValueError("CST requires its notification subscription and write characteristic")
        return b""

    def _press(self, key: Key, notify: Notify) -> None:
        if key == _TIMER:
            # Resident R26, byte 10 drives the 10/20/30 minute indicators.
            self.timer = self.timer % 3 + 1
            self.status = self.timer
        elif key in _SAVES:
            if self.profile in {"cst_carefree", "cst_clarity"}:
                # These two parsers require A0 and a positive signed byte.
                notify(_NOTIFY, bytes(6) + b"\xa0\0\0\0\x01")
                return
            if self.profile == "cst_mf900":
                # MFirm TV14 (short) and the TV13 / TV15 signed status payloads.
                if not self.status:
                    notify(_NOTIFY, bytes(10))
                self.status = 0xFF if self.status == 9 else 9
            else:
                if self.profile == "cst_nectar_move":
                    # PV3 (short), then PV2 (unchanged) on the next save.
                    stale = bytes([self.status]) if self.status else b""
                    notify(_NOTIFY, bytes(10) + stale)
                self.status = 0 if self.status == 0xFF else 0xFF
        else:
            return
        notify(_NOTIFY, bytes(10) + bytes([self.status]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_head_up
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after one head-up pulse, before the next refresh and release."
        return None


def build(route: Route) -> Recipe | None:
    """Auto selects MFirm 900 - O. Shared OKIN names and UUIDs do not select an app."""
    profile = "cst_mf900" if route.variant in (None, "auto") else route.variant
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_cst"
        or profile not in _LIVE
        or route.layout.get("services", {}).get(_SERVICE) != [_WRITE, _NOTIFY]
        or props.get(_WRITE) != ["write"]
        or props.get(_NOTIFY) != ["notify"]
        or route.layout.get("descriptors", {}).get(_NOTIFY) != [_CCCD]
    ):
        return None

    extra = {}
    if profile == "cst_resident":
        # The stock next/previous probes leave wave 3 selected. Mode steps the timer.
        extra["wave:2"] = method("massage_wave_previous")
        extra["timer:second"] = method("massage_mode_step")
        extra["timer:third"] = method("massage_mode_step")
    elif _WAVE_1 in _LIVE[profile]:
        extra["wave:2"] = method("massage_mode_step")
        extra["wave:3"] = method("massage_mode_step")
    extra["fault:link_loss"] = cover("head", "open")
    extra["after_reconnect:head_up"] = cover("head", "open")
    extra["after_reconnect:save"] = method("program_memory", 1)
    return Recipe(
        bed=Cst(profile),
        extra=extra,
        observe_after={
            "head_up": ("cst_profile", "cst_motors", "cst_massage_style"),
            "after_reconnect:head_up": ("cst_profile",),
        },
        pulse_lease=True,
        renew=(1200, 800),
        loss_after_ms=50,
    )
