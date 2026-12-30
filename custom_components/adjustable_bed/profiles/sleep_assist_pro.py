"""Sleep Assist Pro saved-ID routes and explicitly configured remote controls."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, cast

from ..codec import keeson
from ..codec.sleep_assist_pro import Route
from ..const import CONF_BLE_DEVICE_NAME, CONF_HAS_LIGHT, CONF_PRODUCT_TYPE
from ..execution import STREAM_HOLD, ExecutionCapabilities
from .sleep_assist_pro_catalog import (
    BUNDLED_MODELS,
    MASSAGE_TAGS,
    MODEL_TAGS,
    PICKER_CHOICES,
    PickerModel,
    controls_for,
)

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

CONF_CONTROLS: Final = "sleep_assist_pro_controls"
CONF_MODEL: Final = "sleep_assist_pro_model"
CONF_SLEEP_LAYOUT: Final = "sleep_assist_pro_sleep_layout"
CONF_RECORDING_SIDE: Final = "sleep_assist_pro_recording_side"
CONF_MODEL_TAGS: Final = "sleep_assist_pro_model_tags"
CONF_MASSAGE_TAGS: Final = "sleep_assist_pro_massage_tags"
CONF_RGB: Final = "sleep_assist_pro_rgb"
CONF_LEGACY: Final = "sleep_assist_pro_legacy"
type SleepLayout = Literal["off", "single", "split"]
SLEEP_LAYOUTS: Final = {"off": "Off", "single": "One sleeper", "split": "Both sides separately"}
type RecordingSide = Literal["left", "right", "both"]
RECORDING_SIDES: Final = {
    "none": "One sleeper or side unknown",
    "left": "Left sleeper",
    "right": "Right sleeper",
    "both": "Both sleepers",
}
CUSTOM_MODEL: Final = "custom"
TAG_LAYOUT: Final = "custom-tags"
MOTION_INTERVAL_MS: Final = 250
P5_MOTION_INTERVAL_MS: Final = 500
PRESET_INTERVAL_MS: Final = 200
GATT_OPERATION_TIMEOUT_SECONDS: Final = 5

NORDIC_0001: Final = keeson.TRANSPORTS["ksbt"]
NORDIC_0020: Final = keeson.Transport(
    "6e400020-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400021-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400022-b5a3-f393-e0a9-e50e24dcca9e",
)
FFE5: Final = keeson.Transport(
    "0000ffe5-0000-1000-8000-00805f9b34fb",
    "0000ffe9-0000-1000-8000-00805f9b34fb",
    "0000ffe4-0000-1000-8000-00805f9b34fb",
)
A00A: Final = keeson.TRANSPORTS["json"]
EE00: Final = keeson.Transport(
    "000000ee-0000-1000-8000-00805f9b34fb",
    "0000ff04-0000-1000-8000-00805f9b34fb",
    "0000ff02-0000-1000-8000-00805f9b34fb",
)

TRANSPORTS: Final[dict[Route, tuple[keeson.Transport, ...]]] = {
    "p1": (NORDIC_0001, NORDIC_0020, FFE5),
    "p2": (NORDIC_0001, NORDIC_0020, FFE5),
    "p3": (NORDIC_0001,),
    "p4": (A00A,),
    "p5": (EE00,),
}

WORDS: Final = {
    "head_up": 0x01,
    "head_down": 0x02,
    "feet_up": 0x04,
    "feet_down": 0x08,
    "tilt_up": 0x10,
    "tilt_down": 0x20,
    "lumbar_up": 0x40,
    "lumbar_down": 0x80,
    "bed_up": 0x50,
    "bed_down": 0xA0,
    "flat": 0x08000000,
    "zero_g": 0x1000,
    "anti_snore": 0x8000,
    "music": 0x10000,
    "relax": 0x2000,
    "tv": 0x4000,
    "demonstration": 0x80000000,
    "bed_in": 0x40000000,
    "sleep_routine": 0x40000000,
    "bed_out": 0x80000000,
    "massage_all": 0x100,
    "massage_timer": 0x200,
    "massage_feet_up": 0x400,
    "massage_head_up": 0x800,
    "massage_head_toggle": 0x800,
    "massage_feet_toggle": 0x400,
    "massage_head_down": 0x800000,
    "massage_feet_down": 0x1000000,
    "light_toggle": 0x20000,
}

PRESETS: Final = {
    "anti_snore": "Anti-snore",
    "music": "Music",
    "relax": "Relax / Read",
    "tv": "TV",
}
MASSAGE: Final = {
    "massage_all": "All-zone massage",
    "massage_timer": "Massage timer",
    "massage_head_up": "Head massage up or cycle",
    "massage_feet_up": "Foot massage up or cycle",
    "massage_head_down": "Head massage down",
    "massage_feet_down": "Foot massage down",
}
PICKER_MASSAGE: Final = {
    **MASSAGE,
    "massage_head_toggle": "Cycle head massage",
    "massage_feet_toggle": "Cycle foot massage",
}
CONTROL_CHOICES: Final = {
    "head": "Head movement",
    "feet": "Foot movement",
    "tilt": "Head tilt",
    "side_b": "Side B head movement (double-head layout)",
    "lumbar": "Lumbar",
    "flat": "Flat",
    "zero_g": "Zero gravity",
    **PRESETS,
    "demonstration": "Demonstration",
    "sleep_routine": "Sleep routine",
    **MASSAGE,
    "dawnhouse": "DawnHouse bed up / down and in / out controls",
    "rgb": "RGB under-bed light",
    "dimmer": "ErgoSportive light dimmer",
}


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    prefix: str
    controls: frozenset[str]
    light: bool = False


_HEAD_FLAT: Final = frozenset({"head", "flat"})
_HEAD_FOOT: Final = _HEAD_FLAT | {"feet", "zero_g", "anti_snore"}
MASSAGE_ZONES: Final = frozenset({"massage_timer", "massage_head_up", "massage_feet_up"})
MODELS: Final = {
    "64": Model("Ergo Premium 5620", "ksbt03cz",
                _HEAD_FOOT | MASSAGE_ZONES | {"lumbar", "relax", "tv"}, True),
    "69": Model("ErgoBalance 100", "ksbtobd2", _HEAD_FLAT),
    "74": Model("ErgoBalance 200", "ksbt0qc1", _HEAD_FOOT | {"relax", "tv"}),
    "75": Model("ErgoBalance 300", "ksbt0rc1",
                _HEAD_FOOT | MASSAGE_ZONES | {"relax", "demonstration"}),
    "73": Model("ErgoBalance 400", "ksbtobd1",
                _HEAD_FOOT | MASSAGE_ZONES | {"side_b"}, True),
    "76": Model("ErgoBalance 500", "ksbt0rc2",
                _HEAD_FOOT | MASSAGE_ZONES | {"lumbar", "relax", "demonstration"}, True),
}
_BUNDLED_CHOICES: Final = {
    key: f"{model.name} ({key}, bundled 1.2.0)" for key, model in MODELS.items()
}
_MANUAL_CHOICES: Final = {
    CUSTOM_MODEL: "Other (choose controls)",
    TAG_LAYOUT: "Other (enter model and massage tags)",
}
_PICKER_LABELS: Final = {
    key: (
        f"{choice.model.name} ({key.split(':')[1]}, {key.split(':')[0].replace('-', ' ')}, "
        f"{' / '.join(route.upper() for route in choice.routes)})"
    )
    for key, choice in PICKER_CHOICES.items()
}
MODEL_CHOICES: Final = _BUNDLED_CHOICES | _PICKER_LABELS | _MANUAL_CHOICES


def detected_model(device_id: object) -> str | None:
    """Suggest a bundled model when its full scan rule matches."""
    if not isinstance(device_id, str) or route_for_id(device_id) != "p2":
        return None
    return next(
        (key for key, model in MODELS.items() if device_id.lower().startswith(model.prefix)),
        None,
    )


def route_for_id(device_id: object) -> Route | None:
    """Use the saved ID, with the length Java String.length() reports."""
    if not isinstance(device_id, str):
        return None
    name = device_id.lower()
    size = len(device_id.encode("utf-16-le", errors="surrogatepass")) // 2
    if name.startswith(("base-i4", "base-i5")):
        return "p1"
    if name.startswith("ksbt"):
        if size == 13:
            return "p3"
        if size == 16:
            return "p2"
    if name.startswith("kswf") and size == 16:
        return "p4"
    if name.startswith(("kspsbed", "ksslbed")):
        return "p5"
    return None


@dataclass(frozen=True, slots=True)
class Profile:
    route: Route
    device_id: str
    controls: frozenset[str]
    light: bool
    ergosportive: bool
    model: Model | None = None
    sleep_layout: SleepLayout = "off"
    recording_side: RecordingSide | None = None
    legacy: bool = False
    picker: PickerModel | None = None
    firmware_gated: frozenset[str] = frozenset()

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def indication(self) -> bool:
        return self.route == "p4" or self.route == "p5" and self.legacy

    @property
    def motion_interval_ms(self) -> int:
        if self.legacy:
            return PRESET_INTERVAL_MS
        return P5_MOTION_INTERVAL_MS if self.route == "p5" else MOTION_INTERVAL_MS


def gatt_roles(
    services: BleakGATTServiceCollection, profile: Profile,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic, bool] | None:
    """Select the same writer and notification mode during setup and connection."""
    route = profile.route
    candidates = {item.service_uuid: item for item in TRANSPORTS[route]}
    for service in services:
        transport = candidates.get(service.uuid)
        if transport is None:
            if route in ("p1", "p2") and service.uuid.startswith("6e4000"):
                break
            continue
        write = service.get_characteristic(transport.write_uuid)
        receive = service.get_characteristic(transport.notify_uuid)
        if write is None or receive is None or not {"write", "write-without-response"}.intersection(
            write.properties
        ):
            break
        indicate = profile.indication or (route == "p5" and "notify" not in receive.properties)
        if ("indicate" if indicate else "notify") not in receive.properties:
            break
        return write, receive, indicate
    return None


def _tags(data: Mapping[str, object], field: str, accepted: frozenset[str]) -> tuple[str, ...]:
    values = data.get(field, ())
    if not isinstance(values, (list, tuple)) or any(
        not isinstance(tag, str) or tag not in accepted for tag in values
    ):
        raise ValueError(field)
    return tuple(values)


def selected(data: Mapping[str, object]) -> Profile:
    device_id = data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(device_id, str) or (route := route_for_id(device_id)) is None:
        raise ValueError(CONF_BLE_DEVICE_NAME)
    saved_layout = data.get(CONF_SLEEP_LAYOUT, "off")
    if not isinstance(saved_layout, str) or saved_layout not in SLEEP_LAYOUTS:
        raise ValueError(CONF_SLEEP_LAYOUT)
    layout = cast("SleepLayout", saved_layout)
    if layout != "off" and route != "p5":
        raise ValueError(CONF_SLEEP_LAYOUT)
    model_key = data.get(CONF_MODEL, CUSTOM_MODEL)
    if not isinstance(model_key, str) or model_key not in MODEL_CHOICES:
        raise ValueError(CONF_MODEL)
    side = data.get(CONF_RECORDING_SIDE, "none")
    if side == "none":
        recording_side = None
    elif side in ("left", "right", "both") and route == "p3":
        recording_side = cast("RecordingSide", side)
    else:
        raise ValueError(CONF_RECORDING_SIDE)
    if (model := MODELS.get(model_key)) is not None:
        return Profile(
            route, device_id, model.controls, model.light, False, model, layout, recording_side,
            picker=BUNDLED_MODELS[model_key] if route in ("p1", "p2") else None,
        )
    choice = PICKER_CHOICES.get(model_key)
    if choice is not None or model_key == TAG_LAYOUT:
        if choice is not None:
            if route not in choice.routes:
                raise ValueError(CONF_MODEL)
            picker, legacy = choice.model, choice.legacy
        else:
            picker = PickerModel(
                str(data.get(CONF_PRODUCT_TYPE, "")), 0,
                _tags(data, CONF_MODEL_TAGS, MODEL_TAGS),
                frozenset(_tags(data, CONF_MASSAGE_TAGS, MASSAGE_TAGS)),
                data.get(CONF_HAS_LIGHT) is True, data.get(CONF_RGB) is True,
            )
            legacy = data.get(CONF_LEGACY) is True
        if legacy and layout != "off":
            raise ValueError(CONF_SLEEP_LAYOUT)
        limits = controls_for(picker, route)
        return Profile(
            route, device_id, limits.remote | limits.shortcuts, limits.light, limits.ergosportive,
            sleep_layout=layout, recording_side=recording_side, legacy=legacy,
            picker=picker, firmware_gated=limits.firmware_gated,
        )
    values = data.get(CONF_CONTROLS, ())
    if not isinstance(values, (list, tuple)) or any(
        not isinstance(value, str) or value not in CONTROL_CHOICES for value in values
    ):
        raise ValueError(CONF_CONTROLS)
    controls: frozenset[str] = frozenset(values)
    light = data.get(CONF_HAS_LIGHT) is True
    name = str(data.get(CONF_PRODUCT_TYPE, "")).lower()
    legacy = data.get(CONF_LEGACY) is True
    if legacy and layout != "off":
        raise ValueError(CONF_SLEEP_LAYOUT)
    ergosportive = route == "p3" and "ergosportive" in name
    if (
        (not controls and not light)
        or {"tilt", "side_b"} <= controls
        or "sleep_routine" in controls
        and (route == "p3" or "dawnhouse" in controls)
        or "dawnhouse" in controls
        and (
            route not in ("p4", "p5")
            or not any(token in name for token in ("dawnhouse", "dawn house"))
        )
        or "rgb" in controls
        and (not light or route in ("p4", "p5"))
        or "dimmer" in controls
        and (not light or not ergosportive)
    ):
        raise ValueError(CONF_CONTROLS)
    return Profile(
        route, device_id, controls, light, ergosportive,
        sleep_layout=layout, recording_side=recording_side, legacy=legacy,
    )
