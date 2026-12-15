"""Ordinary P1/P2 in com.richmat.mily 1.0.3 (4), 2026-12-01 report.

ANALYSIS.md gives the GATT roles and Settings parser. The Dec 5 ADDENDUM.md
gives the faceplate gates, gestures and two-part alarm. The simulated receiver
has an alarm, an LED initially on, and aroma installed. Accessory presence,
initial values, immediate replies and the Y6RM mid-press disconnect are
synthetic. The app provides no bed position feedback, device clock sync or
stored alarm time readback. Link loss does not establish physical stopping.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route

_P1 = "d44bc439-abfd-45a2-b575-92541612960"
_P2 = "6e40000{}-b5a3-f393-e0a9-e50e24dcca9e"
# Only the fixed W1 and Nordic UART layouts are present in these scenarios.
_LINKS = {
    "0000fee9-0000-1000-8000-00805f9b34fb": (_P1 + "0", _P1 + "1", True),
    _P2.format(1): (_P2.format(2), _P2.format(3), False),
}
_QUERIES = {
    (0x08, 1, 1): bytes.fromhex("6e09010078"),
    (0x1A, 0, 0): bytes.fromhex("6e1a000189"),
}
_POPUP_TIMERS = frozenset({0x5E, 0x5F, 0x63, 0x61})
# ADDENDUM Q4. Only the sliders have off-tick callbacks for progress 1 and 4.
_SLIDER_TIMERS = frozenset({0x01, 0x5F, 0x63, 0x04, 0x61})
_P2_DIRECT_TIMERS = {
    "Y6RM": _POPUP_TIMERS,
    "D1RM": _SLIDER_TIMERS | {0x5E},
    "D9RM": _SLIDER_TIMERS | {0x8B},
}
_GVRM_P2_ONLY = {
    "preset_flat",
    "preset_zero_g",
    "preset_tv",
    "preset_lounge",
    "hold_flat",
    "hold_zero_g",
    "hold_tv",
    "hold_lounge",
    "lights_toggle",
    "massage_off",
}
_P1_SELECTORS = {
    "BTRM": {f"select:mlily_classic_mode=mode_{mode}" for mode in (1, 2, 3)},
    "FNRM": {"select:mlily_classic_side=left", "select:mlily_classic_side=right"},
}


def _faceplates(codes: str) -> frozenset[str]:
    return frozenset(codes.split())


# LAYOUTS.json, restricted to the sampled faceplates. Use the loaded short
# and long bindings. The old-short TV, lounge and light keys on GVRM follow
# the artwork, as do the FCRM, U3RM and UNRM massage-off buttons. Transport
# exceptions are checked separately. Never infer absence from HA declarations.
_FACEPLATES = _faceplates(
    "6BRM 6CRM 6DRM 6ERM 6FRM A3RM A6RM A7RM A8RM AARM AJRM AKRM AORM APRM AQRM ATRM AVRM AZRM "
    "B0RM B5RM B6RM B7RM B8TT BARM BBRM BFRM BGRM BKRM BPRM BQRM BRRM BTRM BXRM C1RM C3RM C8RM "
    "CERM CHRM CRRM CXRM D1RM D6RM D8RM D9RM DBRM DGRM DURM DVRM DXRM DYRM E3RM EGRM EIRM EJRM "
    "EQRM ERRM EYRM FBRM FCRM FNRM FSRM FURM FVRM FXRM FYRM G2RM G8RM GMRM GVRM I3RM IPRM IQRM "
    "M4RM M7RM MARM MLRM O0RM OORM P3RM P9RM SARM T6RM T8RM TBRM TCRM TLRM TWRM U3RM U6RM UCRM "
    "UDRM UIRM UMRM UNRM UQRM UURM UWRM UXRM V1RM V3RM V5RM VBRM VHRM VJRM VQRM VWRM W1RM W4RM "
    "W5RM W6RM W8RM WGRM WPRM WRRM WURM WVRM WZRM X1RM X2RM X5RM X6RM X8RM XBRM XERM XRRM XURM "
    "Y0RM Y5RM Y6RM Y7RM Y9RM YBRM YCRM YDRM YFRM YGRM YIRM YKRM YXRM YYRM Z0RM Z1RM Z7RM ZBRM "
    "ZCRM ZDRM ZPRM ZQRM ZR00 ZR10 ZR12 ZR20 ZR30 ZR40 ZR60 ZRA1 ZRA2 ZURM ZXRM ZYRM ZZRM"
)
_BINDINGS = {
    **dict.fromkeys(
        ["head_up", "head_down", "back_up", "back_down"], _FACEPLATES - {"D6RM", "DYRM"}
    ),
    **dict.fromkeys(
        ["feet_up", "feet_down", "legs_up", "legs_down"], _FACEPLATES - {"D6RM", "DYRM", "GVRM"}
    ),
    **dict.fromkeys(
        ["memory_program_1", "memory_recall_1"],
        _FACEPLATES
        - _faceplates(
            "6BRM 6CRM 6DRM 6ERM 6FRM A6RM A8RM AARM AKRM AORM B0RM B5RM B6RM B7RM B8TT BARM BBRM BFRM "
            "BGRM BQRM CHRM D6RM D8RM DGRM DXRM DYRM EYRM FXRM FYRM G2RM GMRM GVRM IPRM M4RM MARM P3RM "
            "SARM TLRM TWRM UCRM UDRM UWRM V5RM W8RM WGRM WZRM X1RM X2RM X5RM X6RM YCRM YDRM YXRM Z0RM "
            "Z1RM Z7RM ZCRM ZQRM ZR00 ZR20 ZR30 ZR40 ZRA1 ZXRM ZZRM"
        ),
    ),
    **dict.fromkeys(
        ["memory_program_2", "memory_recall_2"],
        _faceplates(
            "A3RM AJRM APRM AQRM BKRM BPRM BRRM BXRM C8RM CERM CRRM CXRM D1RM D9RM DBRM DVRM E3RM EGRM "
            "EIRM EJRM EQRM ERRM FBRM I3RM IQRM P9RM T6RM T8RM TBRM UIRM UMRM UNRM UQRM UXRM VBRM VWRM "
            "W5RM W6RM WPRM WURM X8RM XURM Y5RM Y6RM YBRM YFRM YGRM YYRM ZBRM ZDRM ZR12 ZRA2 ZYRM"
        ),
    ),
    "preset_zero_g": _FACEPLATES
    - _faceplates(
        "6BRM 6CRM 6FRM A7RM AARM AQRM AVRM AZRM B0RM B6RM B7RM BARM BBRM BPRM BQRM BTRM BXRM D6RM "
        "D8RM DXRM DYRM E3RM EJRM EQRM ERRM FVRM GMRM IPRM M4RM M7RM MARM OORM P9RM T6RM T8RM TLRM "
        "TWRM V3RM V5RM VJRM W1RM W4RM W8RM WGRM WPRM WRRM WZRM XBRM Y0RM Y5RM YBRM YFRM Z0RM Z1RM "
        "Z7RM ZCRM ZPRM ZQRM ZR00 ZR20 ZR30 ZRA1 ZXRM ZZRM"
    ),
    "preset_tv": _faceplates(
        "A3RM APRM ATRM B5RM BFRM BGRM BKRM BRRM CERM CXRM DBRM DURM DVRM EIRM FCRM FSRM FXRM FYRM "
        "G8RM GVRM I3RM P3RM TBRM TCRM U3RM UCRM UIRM UMRM UNRM UQRM UWRM VBRM VHRM VWRM W6RM WPRM "
        "WURM WVRM X5RM X6RM XERM XURM YGRM YIRM YYRM ZBRM ZDRM ZR10 ZR12 ZURM"
    ),
    "preset_lounge": _faceplates(
        "A3RM AORM ATRM BFRM BGRM BKRM DVRM EGRM G8RM GVRM I3RM IQRM TBRM TCRM U3RM UCRM UIRM UMRM "
        "UQRM UXRM VBRM VWRM W6RM X5RM XERM XURM YIRM YXRM ZR12 ZURM"
    ),
    "preset_flat": _FACEPLATES
    - _faceplates(
        "6BRM AVRM B6RM BARM BBRM BQRM D6RM DYRM E3RM EJRM GMRM M4RM MARM T8RM TLRM V3RM W8RM WGRM "
        "WPRM YYRM ZBRM ZDRM ZQRM ZR00 ZR20 ZR30 ZRA1 ZZRM"
    ),
    "preset_anti_snore": _faceplates(
        "6DRM 6ERM AJRM AKRM APRM BFRM BGRM BRRM C3RM CERM CXRM D1RM D9RM DBRM DGRM DURM DVRM EGRM "
        "EIRM EQRM EYRM FBRM FCRM FNRM FSRM FURM FXRM FYRM G2RM G8RM I3RM MLRM O0RM P3RM SARM TBRM "
        "TCRM U3RM U6RM UCRM UDRM UIRM UNRM UURM UWRM UXRM V1RM VBRM VHRM VWRM WURM WVRM X1RM X5RM "
        "XERM XURM Y6RM Y7RM Y9RM YDRM YGRM YIRM YYRM ZDRM ZR40 ZRA2 ZURM ZYRM"
    ),
    "lights_toggle": _faceplates(
        "6ERM 6FRM A3RM A8RM AARM APRM AQRM BRRM BXRM C3RM CXRM D1RM D8RM D9RM DBRM E3RM FCRM FNRM "
        "FSRM G2RM GVRM M7RM MARM MLRM O0RM OORM TBRM TCRM TLRM U3RM UMRM UNRM UQRM UWRM V3RM V5RM "
        "VBRM VWRM W5RM W6RM WURM WVRM X8RM XERM Y6RM YFRM YGRM YIRM ZBRM ZR10 ZR12 ZR60 ZURM ZXRM "
        "ZYRM"
    ),
    "child_lock_toggle": {"AORM", "FNRM"},
    **dict.fromkeys(["set_synchro_on", "set_synchro_off"], {"DXRM", "E3RM"}),
    "massage_head_up": _faceplates(
        "AARM AJRM APRM BGRM D1RM D9RM FNRM GVRM M7RM MARM MLRM O0RM TBRM TCRM U3RM UNRM VBRM VQRM "
        "VWRM W5RM W6RM WURM X2RM XBRM XERM Y6RM YGRM YIRM YYRM ZURM"
    ),
    "massage_foot_up": _faceplates(
        "AARM AJRM APRM B8TT BGRM D1RM D9RM FNRM M7RM MARM MLRM O0RM TBRM TCRM U3RM UNRM VBRM VQRM "
        "VWRM W5RM W6RM WURM XBRM XERM Y6RM YGRM YIRM YYRM ZURM"
    ),
    "massage_head_down": {"APRM", "GVRM", "MLRM", "O0RM", "VQRM", "W5RM", "YGRM"},
    "massage_foot_down": {"APRM", "B8TT", "MLRM", "O0RM", "VQRM", "W5RM", "YGRM"},
    "massage_head_toggle": {"GVRM", "OORM"},
    "massage_foot_toggle": {"OORM"},
    **dict.fromkeys(["massage_intensity_up", "massage_intensity_down"], {"A3RM", "OORM"}),
    "massage_off": _faceplates(
        "AARM APRM BGRM D1RM D9RM FCRM FNRM GVRM M7RM MARM MLRM O0RM TCRM U3RM UNRM VBRM VWRM W6RM "
        "WURM XERM YGRM YIRM YYRM ZURM"
    ),
    "massage_mode_step": _faceplates(
        "A3RM AARM AJRM APRM BGRM FNRM M7RM MARM MLRM TBRM TCRM U3RM UNRM VBRM VWRM W5RM W6RM WURM "
        "XERM Y6RM YGRM YIRM YYRM ZURM"
    ),
    "massage_toggle": {"Y6RM"},
}
_RECALL_KEYS = {
    "preset_flat": "flat",
    "preset_zero_g": "zero_g",
    "preset_tv": "tv",
    "preset_lounge": "lounge",
    "preset_anti_snore": "anti_snore",
    "memory_recall_1": "memory_1",
    "memory_recall_2": "memory_2",
}


def _unpack(packet: bytes) -> tuple[int, int, int]:
    if len(packet) != 5 or packet[0] != 0x6E or sum(packet[:4]) & 0xFF != packet[4]:
        raise ValueError("invalid MLILY Settings or P1 frame")
    return packet[1], packet[2], packet[3]


class MlilyClassic:
    loss_write_count = 2
    loss_deadline_ms = 350  # Next Y6RM refresh at 300 ms, then the 50 ms cleanup wait.

    def __init__(self, faceplate: str, write: str, reply: str, *, framed: bool) -> None:
        self.faceplate = faceplate
        self.write = write
        self.reply = reply
        self.framed = framed
        self.subscribed = False
        self.initialized = False
        self.active_control: tuple[int, int] | None = None
        self.lost_head_up = False
        self.alarm_low: int | None = None
        self.alarm: tuple[int, int] | None = None
        self.rgb: tuple[int, int, int] | None = None
        self.led_on = True
        self.led_seconds = 0
        self.aroma: dict[int, int] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid != self.reply:
                raise ValueError("MLILY notification on the wrong characteristic")
            self.subscribed = True
        elif action == "disconnect":
            self.initialized = self.subscribed = False
            self.lost_head_up = self.faceplate == "Y6RM" and self.active_control == (0, 0x24)
            self.active_control = self.alarm_low = None
        elif action == "read":
            raise ValueError("MLILY Settings uses notifications for feedback")
        elif action == "write":
            if uuid != self.write or not self.subscribed:
                raise ValueError("MLILY write requires the current subscribed link")
            if self.framed and not self.initialized:
                if data != bytes.fromhex("6e02010071"):
                    raise ValueError("P1 initialization required")
                self.initialized = True
            elif not self.framed and len(data) == 1:
                self._control(0, data[0])
            else:
                self._frame(data, notify)
        return b""

    def _control(self, mode: int, key: int) -> None:
        # One toggle per press. On the two old-short layouts, 46 is the
        # under-bed light. Other layouts use that byte for anti-snore.
        toggle = 0x46 if not self.framed and self.faceplate in {"A3RM", "GVRM"} else 0x3C
        if (
            self.active_control is None
            and key == toggle
            and self.faceplate in _BINDINGS["lights_toggle"]
            and not (self.framed and self.faceplate == "GVRM")
        ):
            self.led_on = not self.led_on
        self.active_control = None if key == 0x6E else (mode, key)

    def _frame(self, data: bytes, notify: Notify) -> None:
        kind, a, b = _unpack(data[:5])
        if kind != 0x0C and len(data) != 5:
            raise ValueError("unexpected compound MLILY write")
        if kind == 1:
            if not self.framed:
                # Y6RM popup and D1RM/D9RM sliders bypass the bare command queue.
                if a or b not in _P2_DIRECT_TIMERS.get(self.faceplate, ()):
                    raise ValueError("P2 uses a bare control byte outside the direct timer helper")
                return
            if a > 2 or (
                b == 0x6E and self.active_control is not None and self.active_control[0] != a
            ):
                raise ValueError("unexpected MLILY mode or release")
            self._control(a, b)
        elif (kind, a, b) == (0x0A, 0, 1):
            notify(self.reply, bytes.fromhex("6e0e00037f" if self.led_on else "6e0e00017d"))
        elif (reply := _QUERIES.get((kind, a, b))) is not None:
            notify(self.reply, reply)
        elif kind == 5 and b == 0:
            self.alarm_low = a
        elif kind == 6 and self.alarm_low is not None:
            minutes = a * 256 + self.alarm_low
            self.alarm_low = None
            if minutes > 1440 or bool(minutes) != bool(b):
                raise ValueError("invalid alarm countdown or action")
            self.alarm = (minutes, b) if minutes else None
            notify(self.reply, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif kind == 0x0B and a * 256 + b <= 300:
            self.led_seconds = a * 256 + b
        elif kind == 0x0C and a == 0xFF:
            other, green, blue = _unpack(data[5:])
            if other != 0x0D:
                raise ValueError("incomplete RGB setting")
            self.rgb = b, green, blue
        elif kind in (0x1B, 0x1C, 0x1D):
            self.aroma[kind] = a * 256 + b
        else:
            raise ValueError("unknown or out-of-order MLILY setting")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_head_up
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic link loss interrupts Y6RM head-up before its next refresh"
        if self.faceplate not in _FACEPLATES:
            return None
        absent = name in _BINDINGS and self.faceplate not in _BINDINGS[name]
        if (
            absent
            and not declared
            and name in {"memory_program_1", "memory_program_2"}
            and error == "ValueError"
            and detail == "This memory slot is unavailable"
        ):
            return "No save key for this memory on the selected faceplate"
        if error != "ServiceValidationError":
            return None
        if self.faceplate == "GVRM" and self.framed and name in _GVRM_P2_ONLY:
            if detail == "Contract Test Bed does not support this remote control on a P1 receiver.":
                return "GVRM supplies this key only on P2"
        if not self.framed and name in _P1_SELECTORS.get(self.faceplate, ()):
            if detail == "The bed no longer offers this option. Reload the bed, then try again.":
                return "P2 has no mode or side byte"
        if declared or not absent:
            return None
        if (
            name not in _RECALL_KEYS
            and not name.startswith("memory_program_")
            and detail == "Contract Test Bed does not support this remote control."
        ):
            return "No matching key on the selected faceplate"
        if (
            key := _RECALL_KEYS.get(name)
        ) and detail == f"Contract Test Bed does not support {key}.":
            return "No recall key for this preset on the selected faceplate"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "mlily_classic" or not route.variant:
        return None
    link = next((_LINKS[uuid] for uuid in _LINKS if uuid in route.layout["services"]), None)
    if link is None:
        return None
    write, reply, framed = link
    bed = MlilyClassic(route.variant, write, reply, framed=framed)
    observed = ("settings_replies",)
    if route.variant == "DYRM":
        # This faceplate has two one-shot opposed arrows.
        move = {"entity": "button", "key": "mlily_classic_head_up_legs_down", "action": "press"}
        return Recipe(bed, finite=FiniteProbe(move, 90, 40), observe_after_notify=observed)
    if route.receiver_options.get("drop_head_up"):
        return Recipe(
            bed,
            renew=(1200, 800),
            observe_after_notify=observed,
            observe_after={"fault:link_loss": observed, "after_reconnect:head_down": observed},
            extra={
                "fault:link_loss": method("move_head_up"),
                "after_reconnect:head_down": method("move_head_down"),
                "after_reconnect:settings": method("async_refresh_diagnostics"),
            },
            loss_after_ms=225,
        )
    return Recipe(bed, renew=(1200, 800), observe_after_notify=observed)
