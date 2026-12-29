"""Adjustable bed (Lumbar) and Adjustable bed, from two independent reports.

com.okin.bedding.adjustablelumbar 1.2.1 (43) and com.okin.bedding.adjustbed
1.2.1 (33, 43) agree on the common P1/P3 keys and P2 head and foot.
Only Lumbar has P2 touch lumbar keys. Adjustable bed uses the voice pair instead.
Lumbar P2 reports massage state. Build 43 P2 dispatches massage and light status.
Neither app reports motor positions.

Names, 2A29 inputs, loss and rebind timing, and tracking a held motor are synthetic.
The explicit 5A override is a capture of manual selection even with an empty read.
"""

from __future__ import annotations

from pathlib import Path

from scripts.wire_calls import cover, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("adjustable_lumbar", "adjustable_bed")
_CONFIRMED_SAVES = ("save_anti_snore", "save_incline", "save_lounge", "save_zero_g")
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_STAR = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_OKIN = (
    "62741523-52f9-8864-b1ab-3b3a8d65950b",
    "62741525-52f9-8864-b1ab-3b3a8d65950b",
    "62741625-52f9-8864-b1ab-3b3a8d65950b",
)

_LONG_MOTORS = {
    "08020000000100000000",
    "08020000000200000000",
    "08020000000400000000",
    "08020000000800000000",
    "08020000001000000000",
    "08020000002000000000",
}
_LONG_CONTROLS = {
    "08020800000000000000",
    "08020000800000000000",
    "08020000200000000000",
    "08020000400000000000",
    "08020000100000000000",
    "08020800800000000000",
    "08020800200000000000",
    "08020800400000000000",
    "08020800100000000000",
    "08020002000000000000",
    "08020000000000080000",
    "08020000000000100000",
    "08020000000000200000",
    "08020200000000000000",
    "080200000c0000000000",
    "08020180000000000000",
    "08020000010000000000",
    "0204",
}
_SHORT_MOTORS = {"5a0103103000a5", "5a0103103001a5", "5a0103103002a5", "5a0103103003a5"}
_TOUCH_LUMBAR = {"5a0103103006a5", "5a0103103007a5"}
_VOICE_MOTORS = {
    "5a0103104000a5",
    "5a0103104001a5",
    "5a0103104002a5",
    "5a0103104003a5",
    "5a0103104006a5",
    "5a0103104007a5",
}
_SHORT_CONTROLS = {
    "5a0103103010a5",
    "5a0103103016a5",
    "5a0103103012a5",
    "5a0103103011a5",
    "5a0103103013a5",
    "5a0103103093a5",
    "5a0103103091a5",
    "5a0103103092a5",
    "5a0103103090a5",
    "5a0103103071a5",
    "5a0103103052a5",
    "5a0103103053a5",
    "5a0103103054a5",
    "5a010310306fa5",
    "5a0103104060a5",
    "5a0103104061a5",
    "5ab000a5",
}
_LUMBAR_THREE_LONG = {"08020001000000000000", "08020004000000000000", "080200"}
_LUMBAR_THREE_SHORT = {
    "5a010310301aa5",
    "5a010310301ba5",
    "5a0103103094a5",
    "5a0103103095a5",
    "5a0103104037a5",
    "5a0103103060a5",
    "5a0103103061a5",
    "5a0103103062a5",
    "5a0103103063a5",
    "5a0103103058a5",
    "5a0103103073a5",
    "5a0103103074a5",
    "5a0103103080a5",
    "5a0103103081a5",
    "5ae00407010000a5",
    "5ae00407020000a5",
    "5ae00407030000a5",
}
_VOICE_STOP = "5a010310301fa5"

_VECTORS = Path(__file__).resolve().parents[2] / "tests/fixtures/adjustable_bed_43_vectors.tsv"
_LAYOUTS = {"auto": "normal", "base": "normalBaseMotor", "massage": "normalTwoMotor"}
_MOTOR_KEYS = frozenset({
    "ordinary.headUp", "ordinary.headDown", "ordinary.footUp", "ordinary.footDown",
    "ordinary.lumbarUp", "ordinary.lumbarDown", "ordinary.hfUp", "ordinary.hfDown",
    "ordinary.leftHeadUp", "ordinary.leftHeadDown", "ordinary.rightHeadUp", "ordinary.rightHeadDown",
    "ordinary.leftHeadUpVoice", "ordinary.leftHeadDownVoice",
    "ordinary.rightHeadUpVoice", "ordinary.rightHeadDownVoice", "voice.allUp", "voice.allDown",
    "voice.headUp", "voice.headDown", "voice.footUp", "voice.footDown",
    "voice.lumbarUp", "voice.lumbarDown",
})
_STATUS = bytes.fromhex("a50b0000006403520000000000000000")


def _vectors() -> dict[tuple[str, str], dict[str, str]]:
    vectors: dict[tuple[str, str], dict[str, str]] = {}
    for row in _VECTORS.read_text().splitlines():
        table, key, layout, _, frame = row.split("\t")
        vectors.setdefault((table, layout), {})[frame] = key
    return vectors


_APP_VECTORS = _vectors()


class Adjustable:
    loss_deadline_ms = 300

    def __init__(self, route: Route, *, star: bool) -> None:
        self.lumbar_app = route.bed_type == "adjustable_lumbar"
        self.star = star
        self.three = (
            self.lumbar_app
            and star
            and route.entry_data.get("ble_device_name", "").lower().startswith("star254201")
        )
        self.status_queries = 0
        self.white_selected = False
        _, self.writer, self.report = _STAR if star else _OKIN
        name = route.entry_data.get("ble_device_name", "").lower()
        choice = route.entry_data.get("product_type")
        self.layout = "legacy"
        if star and choice in _LAYOUTS:
            if name.startswith("star252202"):
                self.layout = _LAYOUTS[choice]
            elif name.startswith("star254205"):
                self.layout = "split"
        self.fixed = route.variant == "adjustable_bed_star_5a"
        self.manufacturer = route.receiver_options.get("manufacturer", "").encode("ascii")
        self.rebind = route.receiver_options.get("after_reconnect")
        self.has_reader = _MANUFACTURER in route.layout["services"][_INFO]
        self.read = self.subscribed = False
        self.interrupted: str | None = None
        self.motor: str | None = None
        self.last: str | None = None
        self.state_queries = 0

    @property
    def short(self) -> bool:
        return self.fixed or (self.star and self.has_reader and self.manufacturer == b"STAR")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motor is not None:
                raise ValueError("previous motor command ended without STOP")
            self.last = None
            return b""
        if action == "disconnect":
            self.read = self.subscribed = False
            self.interrupted = self.motor
            self.motor = self.last = None
            self.status_queries = 0
            self.white_selected = False
            if self.rebind is not None:
                self.manufacturer = self.rebind.encode("ascii")
        elif action == "read" and uuid == _MANUFACTURER and self.has_reader:
            self.read = True
            return self.manufacturer
        elif action == "subscribe" and uuid == self.report:
            if not self.read and (not self.star or self.has_reader):
                raise ValueError("expected manufacturer read before subscription")
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            if self.lumbar_app:
                self._command(data.hex(), notify)
            else:
                self._app_command(data.hex(), notify)
        else:
            raise ValueError(f"unexpected Adjustable bed operation {action} on {uuid}")
        return b""

    def _command(self, frame: str, notify: Notify) -> None:
        if self.lumbar_app:
            state_query = "5a0b00a5" if self.short else "000b" if self.star else "00"
            if frame == state_query or (self.short and frame == "5ab000a5"):
                if self.short:
                    # Report one interval, wave 3, head level 2 and foot level 4.
                    # The first query also requests the automatic white selection.
                    light = 0x10 if self.status_queries == 0 else 0x20
                    self.status_queries += 1
                    notify(
                        self.report,
                        bytes.fromhex("a50b00000258a34200000000000000") + bytes((light,)),
                    )
                return
            if self.short and frame == "5a0103103089a5":
                if self.status_queries == 0 or self.white_selected or self.motor is not None:
                    raise ValueError("white selection must follow this link's status report")
                self.white_selected = True
                return
        stops = {"5a010310300fa5", _VOICE_STOP} if self.short else {"08020000000000000000"}
        if frame in stops:
            self.motor = None
        elif self.motor is not None and self.motor != frame:
            raise ValueError("motor changed before STOP")
        elif self.short and frame in _VOICE_MOTORS:
            if self.last != _VOICE_STOP:
                raise ValueError("P2 speech motor requires a voice pre-STOP")
            self.motor = frame
        elif frame in (_SHORT_MOTORS if self.short else _LONG_MOTORS) or (
            self.short and self.lumbar_app and frame in _TOUCH_LUMBAR
        ):
            self.motor = frame
        elif frame not in (_SHORT_CONTROLS if self.short else _LONG_CONTROLS) and not (
            self.three and frame in (_LUMBAR_THREE_SHORT if self.short else _LUMBAR_THREE_LONG)
        ):
            raise ValueError(f"unexpected Adjustable bed command {frame}")
        self.last = frame

    def _app_command(self, frame: str, notify: Notify) -> None:
        if self.short:
            table = "35_22_01"
        else:
            table = "25_42_02" if self.star else "36_33_04a"
        vectors = _APP_VECTORS[(table, self.layout)]
        key = vectors.get(frame)
        if self.short and frame == "5ab000a5":
            notify(self.report, _STATUS)
        if self.short and frame == "5a0b00a5":
            self.state_queries += 1
            if self.state_queries == 2:
                notify(self.report, _STATUS[:-1] + b"\x10")
        if self.short and key == "ordinary.massageStop":
            # Report fresh receiver status after an off write. It is distinct
            # from the app's local timer reset and may reflect the other side.
            notify(self.report, _STATUS)
        if key is None:
            raise ValueError(f"unexpected Adjustable bed command {frame} on {table}/{self.layout}")
        if key in {"ordinary.stop", "voice.stop"}:
            self.motor = None
        elif key in _MOTOR_KEYS:
            if self.motor and self.motor != frame:
                raise ValueError("motor changed before STOP")
            speech = key.startswith("voice.") or key.endswith("Voice")
            if speech and self.motor is None and vectors.get(self.last or "") != "voice.stop":
                raise ValueError("P2 speech motor requires a voice pre-STOP")
            self.motor = frame
        self.last = frame

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not self.lumbar_app
            and declared
            and name.removeprefix("hold_") in _CONFIRMED_SAVES
            and name.startswith("hold_")
            and error == "ServiceValidationError"
            and detail == "Confirm this action before sending it."
        ):
            return "Adjustable bed requires confirmation before overwriting a preset."
        if not self.lumbar_app and not declared and error == "ServiceValidationError":
            shared = self.layout in ("massage", "split")
            unavailable = {
                **({"head_up": "split head movement", "head_down": "split head movement",
                    "back_up": "split head movement", "back_down": "split head movement"}
                   if self.layout == "split" and not self.short else {}),
                **({"lumbar_up": "lumbar movement", "lumbar_down": "lumbar movement",
                    "massage_intensity_down": "overall massage intensity",
                    "massage_intensity_up": "overall massage intensity"}
                   if self.layout != "legacy" else {}),
                **({"memory_recall_1": "memory position", "memory_recall_2": "memory position"}
                   if not shared else {}),
                **({"memory_program_1": "saving memory positions", "memory_program_2": "saving memory positions"}
                   if not (shared and self.short) else {}),
                **({"lights_on": "light on", "lights_off": "light off"}
                   if self.layout == "legacy" or not self.short else {}),
                **({"massage_head_up": "head massage intensity", "massage_head_down": "head massage intensity",
                    "massage_foot_up": "foot massage intensity", "massage_foot_down": "foot massage intensity"}
                   if not (shared and self.short) else {}),
                **({"massage_mode_step": "massage mode"} if not shared else {}),
                **({"massage_off": "massage", "preset_lounge": "this preset", "preset_incline": "this preset"}
                   if self.layout in {"normal", "normalBaseMotor"} else {}),
            }
            feature = unavailable.get(name)
            if feature and detail == f"Contract Test Bed does not support {feature}.":
                return f"The selected receiver and layout do not expose {feature}."
        if (
            self.lumbar_app
            and self.star
            and self.interrupted == "5a0103103007a5"
            and self.rebind is not None
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic disconnect interrupts lumbar travel before its next refresh."
        if self.lumbar_app and not declared:
            if (
                name.startswith("memory_recall_")
                and not self.three
                and error == "ValueError"
                and detail == "This memory slot is unavailable"
            ):
                return "The legacy layout exposes no numbered memories."
            if (
                (name.startswith("memory_program_") or name in {"lights_on", "lights_off"})
                and not (self.three and self.short)
                and error == "ServiceValidationError"
                and detail
                == "The bed no longer offers this option. Reload the bed, then try again."
            ):
                return "The selected layout and table do not expose this command."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    if route.variant in (None, "auto"):
        name = route.entry_data.get("ble_device_name", "").lower()
        if not name.startswith(("star", "okin")):
            return None
        star = name.startswith("star")
    elif route.variant in (f"{route.bed_type}_star", f"{route.bed_type}_okin"):
        star = route.variant.endswith("_star")
    elif route.bed_type == "adjustable_bed" and route.variant == "adjustable_bed_star_5a":
        star = True
    else:
        return None
    services = route.layout.get("services", {})
    service, tx, rx = _STAR if star else _OKIN
    properties = route.layout.get("properties", {})
    if (
        _INFO not in services
        or (not star and _MANUFACTURER not in services[_INFO])
        or not {tx, rx} <= set(services.get(service, ()))
        or ("write-without-response" if star else "write") not in properties.get(tx, ())
        or not {"notify", "indicate"}.intersection(properties.get(rx, ()))
    ):
        return None

    bed = Adjustable(route, star=star)
    diagnostics = (f"{route.bed_type}_table", f"{route.bed_type}_manufacturer")
    observe = {("feet_up" if bed.layout == "split" else "head_up"): diagnostics}
    extra = {}
    if bed.three and bed.short:
        for minutes in (10, 20, 30):
            extra[f"timer:{minutes}"] = method("set_massage_timer", minutes)
    if not bed.lumbar_app and bed.layout == "legacy":
        extra.update(
            (f"hold_{action}", method("hold_control", action, 1000)) for action in _CONFIRMED_SAVES
        )
    if bed.rebind is not None:
        extra["fault:link_loss"] = method("move_lumbar_down")
        extra["after_reconnect:lumbar_up"] = method("move_lumbar_up")
        observe["after_reconnect:lumbar_up"] = diagnostics
    if not bed.lumbar_app and bed.layout == "split" and not bed.short:
        extra["stop:after_preset"] = steps(method("preset_flat"), method("stop_all"))
    if not bed.lumbar_app and bed.layout == "split" and bed.short:
        extra["right:feet"] = steps(
            set_value("select", "adjustable_bed_side", "Right"), cover("feet", "open"),
        )
        extra["right:timer"] = steps(
            set_value("select", "adjustable_bed_side", "Right"), method("set_massage_timer", 30),
        )
        extra["right:fixed_left_head"] = steps(
            set_value("select", "adjustable_bed_side", "Right"), press("adjustable_bed_left_head_up"),
        )
        extra["left:fixed_right_save"] = steps(
            set_value("select", "adjustable_bed_side", "Left"), press("adjustable_bed_voice_right_save_memory_1"),
        )
    # Lumbar's 5A table has finite pulses only in HA. The other app declares a
    # latched voice action on 5A. Both long tables stream.
    finite = bed.lumbar_app and bed.short
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect"),
        startup=({"wait_ms": 25},) if bed.lumbar_app and bed.short else (),
        first_command="select:adjustable_bed_side=Right" if route.receiver_options.get("right_first") else None,
        observe_after=observe,
        extra=extra,
        loss_after_ms=155 if bed.rebind is not None else None,
        finite=FiniteProbe(cover("lumbar", "open"), 450, 250) if finite else None,
        lease_control=None if finite else "lumbar_up" if bed.layout == "legacy" else "feet_up",
        renew=None if finite else (1200, 800),
    )
