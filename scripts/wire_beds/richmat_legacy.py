"""One ASCII character per Nordic UART write on the sampled legacy screens.

SleepEvolution 3.5.5 (com.richmat.nu503, repaired), W.Silver Products 3.3.7
(com.richmat.silver) and 3.5.6 (com.richmat.wsilver), ZERO G 1.1 (com.remfit.kk,
corrected), MLILY 3.3.5 (com.richmat.mlily) and RMControl 5 (com.richmat.rmcontrol).
The frozen command tables and gestures in the Richmat guide describe attempted writes.
The latch checks, GATT properties and U5 link loss are synthetic. The apps
consume no bed reports. The LED flag is local to the session.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_calls import Description, method, press

from . import Notify, Recipe, Route

BED_TYPES = (
    "sleep_evolution", "wsilver_legacy", "zero_g", "mlily_legacy", "rmcontrol_legacy", "gmcontrol",
)
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"


@dataclass(frozen=True)
class _Screen:
    keys: bytes
    head_up: str
    wake: bool = False
    triples: bytes = b""
    # The keys that need the wake byte, on a screen that mixes both starts.
    woken: bytes = b""
    # The light's toggle and off commands are sent on their own, not in turn.
    free_light: bool = False


# Each row excludes the wake (m) and release (n) bytes. BE includes its
# massage screen. GV has a different alphabet in each of the two apps, and in
# each version of W.Silver Products. RMControl numbers its keys per screen.
_A1 = _Screen(b"$%&'*+,-./0123456789:", "h26_hdup", triples=b"./0")
_6B = _Screen(b"$%&')*", "iv_post1", wake=True)
_BE = _Screen(b"$%&'1<?@ABEHLMNOXY^_c", "h26_hdup", wake=True)
_SCREENS = {
    "sleep_evolution": {
        "A1": _A1,
        "A2": _Screen(b"$%&')*+,-./023456789:", "h26_hdup", triples=b"./0"),
        "6B": _6B,
        "A6": _Screen(b"$%&'1Ef", "iv_post1", triples=b"1E"),
        "B6": _Screen(b"$%&')*", "iv_post1"),
        "BE": _BE,
        "GV": _Screen(b"123456789ABCDEFG", "btn_posup@0", wake=True),
        "ON": _Screen(b"!#$%&'.123456789:<", "hdup", wake=True),
        "U3": _Screen(b"$%&'+,./1<?@ABHLNY_acqr", "h26_hdup", triples=b"./Y"),
        "U5": _Screen(b"$%&'+,./1<?@ABEFHLNX^_acdfiu", "h26_hdup", triples=b"./EFX<u"),
        "X1": _Screen(b"$%&'1EFfi", "iv_post1", triples=b"EF"),
    },
    "wsilver_legacy": {
        "A1": _A1,
        "GV": _Screen(b"$%&'123<ELMNOXY", "btn_posup@0", wake=True),
        "GV2": _Screen(b"123456789ABCDEFG", "btn_posup@0", wake=True),
        "T1": _Screen(b"$%&'+,./<?@AB", "h26_hdup", triples=b"+,./"),
        # The app's press sends 2 for the light, and its repeat timer <.
        "TL": _Screen(b"$%&')*<", "iv_post1", woken=b"$%&')*"),
        "U5": _Screen(
            b"$%&'+,./1<?@ABEFHLNX^_acdfiu", "h26_hdup", triples=b"./EFX<u", free_light=True
        ),
    },
    "mlily_legacy": {
        "6B": _Screen(b"$%&')*", "iv_post1"),
        "LP": _Screen(b"123456789ABCDEFGHI", "hdup", wake=True),
        "M4": _Screen(
            b"$%&'1<?@ABEHLNXY_acdef", "h26_hdup", triples=b"EXY", woken=b"$%&'?@AB"
        ),
        "M9": _Screen(b"$%&'+.1bjk", "h26_hdup", triples=b".k"),
        "TH": _Screen(b"$%&')*./0<23456789:", "hdup", wake=True),
        # The app stores zero gravity under memory 3's key (-); f is its own.
        "Y2": _Screen(b"$%&'1<Efo", "iv_post1", triples=b"E"),
    },
    "rmcontrol_legacy": {
        "6B": _Screen(b"46789A", "head_up", wake=True),
        "BE": _Screen(b"12345678ABCDEFGHIJKLMN", "head_up", wake=True),
        "GV": _Screen(b"123456789ABCDEFG", "head_up", wake=True),
        "LP": _Screen(b"123456789ABCDEFGHI", "head_up", wake=True),
        "ON": _Screen(b"123456789ABCDEFGHIJK", "head_up"),
        "R2": _Screen(b"123456789ABCDEFHIJKLMNP", "head_up"),
        "TL": _Screen(b"1246789A", "head_up", woken=b"146789A"),
        "YT": _Screen(b"123456789ABCDEFHIJKLMN", "head_up"),
    },
    "zero_g": {
        "6B": _6B,
        "02": _Screen(b"$%&'+,./145<?@EHXY_acdef", "h26_hdup", wake=True, triples=b"EXY"),
        "BE": _BE,
        "LP": _Screen(b"123456789ABCDEFGHI", "h26_lounge", wake=True),
        # The app shows no key for % and ', which its command table lists.
        "T3": _Screen(b"$%&'<?EHLNXY_def", "h26_hdup", wake=True, triples=b"EXY"),
        "TW": _Screen(b"$%&')*1", "iv_post1", wake=True),
        "V1": _Screen(b"$%&'+.1EFXYdefi", "h26_hdup", triples=b".XY"),
    },
}


class Legacy:
    loss_deadline_ms = 234
    loss_write_count = 3

    def __init__(self, prefix: str, screen: _Screen) -> None:
        self.prefix = prefix
        self.screen = screen
        self.entry = prefix == "V1"
        self.marked = False
        self.active = b""
        self.count = 0
        self.second_release = False
        self.next_led = b"<"
        self.dropped = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.entry:
                raise ValueError("Missing V1 entry marker")
            # U3's tilt selector sends exactly YYY with no release. Its
            # separate Lounge control sends YYYn.
            if self.prefix == "U3" and self.active == b"Y" and self.count == 3:
                self.active = b""
            if self.active or self.marked or self.second_release:
                raise ValueError("Missing legacy release before next command")
        elif action == "disconnect":
            self.dropped = (
                self.prefix == "U5" and self.active == b"$" and self.count == self.loss_write_count
            )
            self.entry = self.prefix == "V1"
            self.marked = self.second_release = False
            self.active = b""
            self.next_led = b"<"
        elif action == "write" and uuid == _TX and len(data) == 1:
            self._write(data)
        else:
            raise ValueError("Expected one character on the Nordic UART writer")
        return b""

    def _write(self, key: bytes) -> None:
        if self.entry:
            if key != b"m":
                raise ValueError("Expected V1 entry marker")
            self.entry = False
            return
        if key == b"n":
            if self.active and self.active in self.screen.triples and self.count != 3:
                raise ValueError("Expected three separate legacy writes")
            if self.prefix == "U5" and self.active in (b"<", b"u"):
                self.next_led = b"u" if self.active == b"<" else b"<"
            self.second_release = self.prefix == "A6" and self.active == b"E"
            self.marked = False
            self.active = b""
            return
        if self.second_release:
            raise ValueError("A6 short Zero gravity requires a second release")
        if key == b"m":
            # V1's positioning sequence refreshes the marker mid-stage.
            if self.prefix == "V1" and self.active in (b"1", b"$", b"&") and self.marked:
                return
            if (
                self.active
                or self.marked
                or not (self.screen.wake or self.screen.woken)
                and self.prefix not in ("U3", "U5", "V1")
            ):
                raise ValueError("Unexpected legacy wake marker")
            self.marked = True
            return
        if key not in self.screen.keys:
            raise ValueError(f"Unknown {self.prefix} key {key.hex()}")
        if self.active and key != self.active:
            raise ValueError("Changed legacy key before release")
        needs_wake = (
            self.screen.wake or key in self.screen.woken or self.prefix == "V1" and key in b"$%&'"
        )
        if self.marked != needs_wake and not (self.prefix == "V1" and key == b"1"):
            raise ValueError("Wrong legacy wake sequence")
        if (
            self.prefix == "U5"
            and key in b"<u"
            and key != self.next_led
            and not self.screen.free_light
        ):
            raise ValueError("Wrong U5 LED request")
        self.count = self.count + 1 if self.active else 1
        self.active = key

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if self.prefix == "GV" and (name, error, detail) == (
            "side:right",
            "ValueError",
            "This bed has no sides. Leave out the side",
        ):
            return "GV selects the head or foot axis and has no side field"
        if self.prefix == "V1" and (name, error, detail) == (
            "save:unconfirmed",
            "ServiceValidationError",
            "Turn on the confirmation to save the bed position.",
        ):
            return "Saving the V1 Zero gravity position requires confirmation"
        if self.prefix in ("M4", "T1") and (name, error, detail) == (
            "save:unconfirmed",
            "ServiceValidationError",
            "Turn on the confirmation to save the bed position.",
        ):
            return "Saving a position requires confirmation"
        if self.prefix == "M9" and (name, error, detail) == (
            "reset:unconfirmed",
            "ServiceValidationError",
            "Turn on the confirmation to reset the bed.",
        ):
            return "A factory reset requires confirmation"
        if self.dropped and (name, error, detail) == (
            "fault:link_loss",
            "ConnectionError",
            "The physical bed session changed",
        ):
            return "The U5 link dropped during head refreshes"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type == "gmcontrol":
        from . import _gmcontrol

        return _gmcontrol.build(route)
    prefix = route.variant
    if prefix in (None, "auto"):
        prefix = route.entry_data.get("protocol_variant", "")
    if not isinstance(prefix, str) or not (screen := _SCREENS.get(route.bed_type, {}).get(prefix)):
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    modes = props.get(_TX, props.get("*", ("write", "write-without-response")))
    if _TX not in chars or not ("write" in modes or "write-without-response" in modes):
        return None

    extra: dict[str, Description] = {}
    if prefix == "A1":
        # The app's counter has a gap between short recall and the first save.
        gap = 1700 if route.bed_type == "sleep_evolution" else 1500
        extra["memory:gap"] = method("action", "h26_lounge", duration_ms=gap)
    if route.bed_type in ("mlily_legacy", "rmcontrol_legacy") or prefix in ("GV2", "T1"):
        # Two and a half ticks: 300 ms screens, then the 100 ms ones.
        slow = route.bed_type == "mlily_legacy" and prefix in ("LP", "M9", "TH")
        extra["sample:two_ticks"] = method("hold_control", screen.head_up, 750 if slow else 250)
    elif route.bed_type == "zero_g" or prefix in ("6B", "A6"):
        # End between timer events. A6 also writes on DOWN.
        duration = {"A6": 250, "TW": 125, "V1": 250}.get(prefix, 500)
        extra["sample:two_ticks"] = method("hold_control", screen.head_up, duration)
    if prefix == "BE" and route.bed_type == "sleep_evolution":
        extra["sample:massage_30"] = method("action", "massage_h26_min30", duration_ms=375)
    if prefix == "GV2":
        extra["sample:foot"] = method("hold_control", "btn_posup@1", 250)
    if prefix in ("M4", "T1"):
        save = "h26_lounge" if prefix == "M4" else "h26_m1"
        extra["save:unconfirmed"] = method("action", save, program=True)
    if prefix == "M9":
        extra["reset:unconfirmed"] = method("action", "h26_moff")
    if prefix == "GV" and route.bed_type != "rmcontrol_legacy":
        window = 50 if route.bed_type == "sleep_evolution" else 125
        extra["sample:head"] = method("hold_control", "btn_posup@0", window)
        extra["sample:foot"] = method("hold_control", "btn_posup@1", window)
        if route.bed_type == "wsilver_legacy":
            extra["gesture:off"] = method("action", "btn_poweroff")
        extra["side:right"] = {**method("hold_control", screen.head_up, 1000), "side": "right"}
    if prefix == "V1":
        extra["save:unconfirmed"] = method("action", "h26_zg1", program=True)
    if prefix in ("U3", "U5"):
        extra["gesture:release"] = method("action", "h26_mhdec")
    if prefix == "U3":
        extra["select:tilt"] = method("action", "h26_lounge")
        extra["selected:up"] = method("hold_control", "h26_tiltup", 100)
    if prefix == "U5" and route.receiver_options.get("drop_during_hold"):
        extra["fault:link_loss"] = method("move_head_up")
        extra["reconnected:light"] = press("richmat_legacy_h26_mhinc")
        extra["light:alternate"] = press("richmat_legacy_h26_mhinc")
    extra["session:end"] = method("stop_notify")
    return Recipe(
        Legacy(prefix, screen),
        connect=("async_on_connect",),
        renew=(1200, 800),
        lease_control=screen.head_up,
        extra=extra,
        loss_after_ms=150 if "fault:link_loss" in extra else None,
    )
