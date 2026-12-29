"""Richmat MH app profiles: Revive Control, Best Mattress, Blvd Home, HARMONY, Idealbed.

All five apps ship one BLE
library; their per-model catalogs, version-dependent pages and a few callbacks
differ. The app selects the model from the first four characters of the raw
Bluetooth name (``qrrm`` asks the user), or from its own model picker.

The app's version reply chooses the page set: ``VER0`` shows the legacy motor,
memory and massage pages built from the model's function list; ``VER1`` shows
the model's entity pages. Replies to the connection-time queries add the alarm,
light, aroma, snore and diagnostic pages. Home Assistant stores the result as a
capability snapshot and reloads when it changes. Hardware is unverified.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError, AlarmRequest
from ...card import (
    CARD_CLIMATE,
    CARD_MASSAGE,
    CardPlacement,
    CardRole,
    CardSection,
    motor_card,
)
from ...command_scheduler import command_frames_counted
from ...const import (
    CONF_BLE_DEVICE_NAME,
    RICHMAT_MH_APP_CATALOGS,
    RICHMAT_MH_APPS,
    RUF_RICHMAT_APPS,
    VARIANT_AUTO,
)
from ...controller_state import StateKey, StateUpdate
from ...detection import is_mac_like_name
from ...errors import BedNotConnectedError, invalid
from ...profiles import doctor_sleep, fafacasa, rmbed
from ...profiles import richmat_mh_tabs as tabs
from ...profiles.posh_lavish import APP as POSH_LAVISH
from ...profiles.richmat import RICHMAT_MH, RichmatProfile
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...profiles.richmat_thomas import APP as THOMAS_APP
from ...profiles.richmat_thomas import LAYOUTS as THOMAS_LAYOUTS
from ...profiles.richmat_thomas import MOTOR_GROUP as THOMAS_MOTOR_GROUP
from ...state_keys import HEAT_LEVEL, MASSAGE_TIMER_MINUTES, massage_intensity
from ..base import BedController, ProfileExecution
from ..builder import BuildContext
from ..catalog_buttons import MUSIC_KEYS, Kind, catalog_button, own_label, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from ..family_actions import YogaPresetActions
from ..richmat.key_names import KeyNames, key_names
from ..richmat.labels import MH_CODES, preset_name, richmat_mh_name, richmat_mh_timer_minutes
from ..richmat_stop import RichmatStop, ends_position
from ..ruf_richmat.models import MODEL_IDS as RUF_RICHMAT_MODEL_IDS
from . import catalog
from .models import RICHMAT_MH_MODEL_CHOICES
from .protocol import (
    ALARM_MASSAGE_CODES,
    ALARM_OPTION_CODES,
    ALARM_OPTIONS,
    ALARM_TASK_SLEEP_S,
    ANGLE_SEND_DELAY_S,
    AROMA_FUNCTIONS,
    AROMA_TASK_SLEEP_S,
    CALLBACK_FUNCTION_LOCK,
    CALLBACK_FUNCTION_SNORE,
    CALLBACK_LOCKED,
    CALLBACK_UNLOCKED,
    DETECTION_DEVICE_TYPES,
    DETECTION_STATUS,
    FALLBACK_SKIPPED_PREFIXES,
    GATT_MAPS,
    INIT_DELAY_S,
    INIT_TASK_SLEEP_S,
    INIT_VER0,
    INIT_VER1,
    LEFT_RIGHT_MODES,
    MOTOR_MODE_BITS,
    MULTI_ALARM_SLEEP_S,
    MULTI_ALARM_SLOTS,
    NUMBERED_MODES,
    RX_ALARM,
    RX_ALARM_DEL_SUCCESS,
    RX_ALARM_MULTI,
    RX_ALARM_SET_SUCCESS,
    RX_AROMA,
    RX_CALLBACK_PREFIX,
    RX_LED,
    RX_MATTRESS,
    RX_SNORE_PREFIX,
    RX_SPEECH,
    SMART_SET_LOCK_CODE,
    STOP_DELAY_S,
    TX_ALARM_CANCEL,
    TX_MOTOR_ANGLES,
    TX_START_DETECTION,
    TX_STOP_DETECTION,
    TX_VERSION,
    WAIST_ALARM,
    WAIST_ALARM_REPEAT,
    WAIST_DURATION,
    WAIST_HEAT,
    WAIST_MODE,
    WAIST_MODES,
    WAIST_PRESSURE,
    WAIST_SIDES,
    AppGroup,
    Classifier,
    Event,
    alarm_action,
    alarm_delete_frames,
    alarm_frames,
    angle_frame,
    aroma_frame,
    clock_frames,
    control_frame,
    light_timer_frame,
    massage_intensity_frame,
    motor_mode_frame,
    parse_waist_init,
    parse_waist_piece,
    rgb_frame,
    snore_frame,
    stop_frame,
    waist_alarm_frame,
    waist_frame,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

App = Literal["revive", "best_mattress", "blvd_home", "harmony", "idealbed"]
APP_GROUPS: Final[dict[str, AppGroup]] = {
    "revive": "revive",
    "blvd_home": "revive",
    "harmony": "revive",
    "best_mattress": "legacy",
    "idealbed": "legacy",
}
MODEL_VARIANT_PREFIX: Final = "model_"
SNAPSHOT_NAMESPACE: Final = "richmat_mh"
VER0: Final = "0000"
VER1: Final = "0001"
COOL_TOUCH: Final = "cool touch"  # Idealbed's scan dialog asks for the model.

# Snore intervention positions (SnoreFragAdapter) and the clear option.
SNORE_OFF: Final = "off"
SNORE_OPTIONS: Final = {0x45: "zero_g", 0x46: "anti_snore"}
# Each controller-state key doubles as its entity key.
ANGLE_KEYS: Final = {
    axis: StateKey[int | None](f"richmat_mh_{axis}_angle") for axis in ("back", "foot", "pillow")
}
LIGHT_TIMER_KEY: Final = StateKey[int | None]("richmat_mh_light_timer")
LIGHT_TIMER_MINUTES_KEY: Final = StateKey[int | None]("richmat_mh_light_timer_minutes")
INTENSITY_KEYS: Final = {
    zone: StateKey[int | None](f"richmat_mh_{zone}_massage_intensity") for zone in ("head", "foot")
}
SNORE_KEY: Final = StateKey[str | None]("richmat_mh_snore")
MOTOR_MODE_KEY: Final = StateKey[str | None]("richmat_mh_motor_mode")
DETECTION_KEY: Final = StateKey[str]("richmat_mh_detection")
DETECTION_RESULTS_KEY: Final = StateKey[dict[str, object]]("richmat_mh_detection_results")
ALARM_STATUS_KEY: Final = StateKey[str]("richmat_mh_alarm")
MEMORY_ARRIVAL_KEY: Final = StateKey[str]("richmat_mh_memory_arrival")
SMART_SET_LOCK_KEY: Final = StateKey[bool | None]("richmat_mh_smart_set_lock")
SMART_LIGHT_LOCK_KEY: Final = StateKey[bool | None]("richmat_mh_smart_light_lock")
WAIST_MODE_KEY: Final = StateKey[str | None]("richmat_mh_waist_mode")
# Waist page selects per side and field, with their option lists.
WAIST_FIELDS: Final = {"heat": WAIST_HEAT, "pressure": WAIST_PRESSURE, "duration": WAIST_DURATION}
WAIST_ALARM_KEYS: Final = {
    side: StateKey[str](f"richmat_mh_waist_{side}_alarm") for side in WAIST_SIDES
}
WAIST_ALARM_REPEAT_KEYS: Final = {
    side: StateKey[str | None](f"{key}_repeat") for side, key in WAIST_ALARM_KEYS.items()
}
WAIST_ALARM_INTENSITY_KEYS: Final = {
    side: StateKey[int | None](f"{key}_intensity") for side, key in WAIST_ALARM_KEYS.items()
}


def _waist_setting_key(side: str, field: str) -> StateKey[str | None]:
    return StateKey[str | None](f"richmat_mh_waist_{side}_{field}")


# Tap kinds the card shows outside its utility section.
_TAP_KINDS: Final = {
    "richmat_mh_preset": Kind.PRESET,
    "richmat_mh_memory": Kind.MEMORY,
    "richmat_mh_massage": Kind.MASSAGE,
    "richmat_mh_save": Kind.SAVE,
}
# Angle targets sit with the cover of the motor each angle number names.
_ANGLE_MOTORS: Final = {"back": "back", "foot": "feet", "pillow": "pillow"}

CALLBACK_FUNCTION_LED: Final = "0a"  # EPack.LED function: the light-page lock switch


class Control(NamedTuple):
    """One effective app control from the generated catalog."""

    route: str  # L legacy page, C VER1 entity page, B dedicated button-light page
    kind: str  # up | down | recall | save | press
    area: str  # motor | motor_btn | memory | massage | btn_led
    group: str
    label: str
    code: int
    keep_ms: int


class Features(NamedTuple):
    """The model constructor's flags and entity ranges (catalog FEATURES row)."""

    led: bool
    btn_led: bool
    aroma: bool
    snore: bool
    music: bool
    sleep: bool
    sleep_type: str | None
    speech: bool
    smart_set_lock: bool
    smart_light_lock: bool
    new_alarm: bool
    alarm: tuple[int, ...]
    snore_list: tuple[int, ...]
    alarm_call: tuple[tuple[str | None, int], ...]
    angles: tuple[tuple[int, str, int, int, int], ...]
    intensity: tuple[tuple[str, str | None, int, int], ...]
    motor_modes: tuple[str, ...]
    call: bool


@dataclass(frozen=True, slots=True)
class Model:
    """A resolved app model: its full layout and constructor features."""

    app: str
    model_id: str
    controls: tuple[Control, ...]
    features: Features


def load_model(app: str, model_id: str) -> Model | None:
    """Return an app model with the motor tabs its app shows, or None if it has no such model."""
    model = _load_catalog_model(app, model_id)
    return model if model is None else replace(model, controls=_as_tabs(model))


def _as_tabs(model: Model) -> tuple[Control, ...]:
    """Give Pillow and Lumbar the name and keys of the tab an owner sees.

    Each section keeps its group, and so its entity.
    """
    base = model.model_id.removesuffix("_mattress")
    two_lumbars = base in tabs.TWO_LUMBARS.get(model.app, ())
    if not two_lumbars and base not in tabs.EXCHANGED.get(model.app, ()):
        return model.controls

    def is_section(c: Control) -> bool:
        return c.route == "L" and c.area == "motor" and c.group in ("PILLOW", "LUMBAR")

    single = len({c.group for c in model.controls if is_section(c)}) == 1

    def as_tab(c: Control) -> Control:
        if two_lumbars:
            return c._replace(label="Lumbar2") if c.group == "PILLOW" else c
        pillow = base in tabs.PILLOW_ONLY if single else c.group == "PILLOW"
        keys = tabs.PILLOW if pillow else tabs.LUMBAR
        return c._replace(label="Pillow" if pillow else "Lumbar", code=keys[c.kind == "down"])

    return tuple(as_tab(c) if is_section(c) else c for c in model.controls)


def _load_catalog_model(app: str, model_id: str) -> Model | None:
    if app == THOMAS_APP:
        from .thomas import load_model as load_thomas_model

        return load_thomas_model(model_id)
    if app == POSH_LAVISH or app in RICHMAT_MH_APP_CATALOGS.values():
        from .app_catalog import load_model as load_mh_app_model

        return load_mh_app_model(app, model_id)
    if app in ("ruf", "wsilver2", "americanstar", "bailey2", "tx"):
        from ..ruf_richmat.controller import load_app_model

        return load_app_model(app, model_id)
    row = catalog.MODELS.get(app, {}).get(model_id)
    if row is None:
        return None
    layout, feature = row
    return Model(
        app,
        model_id,
        tuple(Control(*catalog.CONTROLS[i]) for i in catalog.LAYOUTS[layout]),
        Features(*catalog.FEATURES[feature]),
    )


def selectable_models(app: str) -> tuple[str, ...]:
    """Model identifiers the app's picker, setup wizard or manual route offers."""
    return tuple(model for model, _label in RICHMAT_MH_MODEL_CHOICES[app])


def _model_is_known(app: str, model: str) -> bool:
    """Validate new app selectors from static IDs without loading a catalog on HA's loop."""
    if app == THOMAS_APP:
        return model in THOMAS_LAYOUTS
    if app == POSH_LAVISH or app in RICHMAT_MH_APP_CATALOGS.values():
        from ...profiles.richmat_mh_apps import APPS, models

        base = model.removesuffix("_mattress")
        return base in models(app) and (base == model or APPS[app].normal_mattress)
    if models := RUF_RICHMAT_MODEL_IDS.get(app):
        base = model.removesuffix("_mattress")
        return base in models and (model == base or app in ("wsilver2", "americanstar", "tx"))
    return load_model(app, model) is not None


ModelProblem = Literal["no_name", "choose_model", "unknown_model"]


def resolve_model(
    app: str, protocol_variant: str | None, name: str | None
) -> tuple[str | None, ModelProblem | None]:
    """Apply the app's selection: an explicit picker model, else the name rule.

    The scanner accepts a name of at least four characters; its first four,
    lowercased, name the model class. ``qrrm`` is the app's "ask the user"
    sentinel (Idealbed also asks for names starting with ``Cool Touch``), and a
    prefix without a live model is reported as invalid.
    """
    if app in (doctor_sleep.APP, fafacasa.APP, *rmbed.BUILDS) and protocol_variant not in (None, VARIANT_AUTO) and not protocol_variant.startswith(MODEL_VARIANT_PREFIX):
        return None, "unknown_model"
    if app in RICHMAT_MH_APP_CATALOGS.values() and protocol_variant == "sleep":
        return "sleep", None
    if app == "ruf":
        return ("bqrm", None) if protocol_variant in (None, VARIANT_AUTO, "model_bqrm") else (None, "unknown_model")
    if app == POSH_LAVISH and protocol_variant in (None, VARIANT_AUTO):
        # A scan-admissible four-character identifier does not pick the wizard model.
        return None, "choose_model"
    if protocol_variant and protocol_variant.startswith(MODEL_VARIANT_PREFIX):
        model = protocol_variant[len(MODEL_VARIANT_PREFIX) :]
        if model.removesuffix("_mattress") in selectable_models(app) and _model_is_known(app, model):
            return model, None
        return None, "unknown_model"
    if not name or len(name) < 4:
        return None, "no_name"
    if app in ("idealbed", "wsilver2", "americanstar", "bailey2", "tx", "bedtech_classic", doctor_sleep.APP, THOMAS_APP) and len(name) >= 10 and name[:10].lower() == COOL_TOUCH:
        return None, "choose_model"
    if app in rmbed.BUILDS:
        return rmbed.model_for_name(app, name)
    prefix = name[:4].lower()
    if prefix == "qrrm":
        if app == fafacasa.APP:
            # Its product dialog has one layout, whatever the choice.
            return fafacasa.AIR_MATTRESS, None
        return None, "choose_model"
    if not _model_is_known(app, prefix):
        return None, "unknown_model"
    if app == doctor_sleep.APP and prefix in doctor_sleep.UNNUMBERED:
        return f"{prefix}_plain", None
    return prefix, None


# Canonical app labels that map a recall code onto a standard capability.
_MEMORY_SLOTS: Final = {0x2E: 1, 0x2F: 2, 0x30: 3, 0xB2: 4, 0xF4: 5}
_MEMORY_SAVES: Final = {0x2B: 1, 0x2C: 2, 0x2D: 3, 0xB3: 4, 0xF5: 5}
# Motor-page moves the app shows as one button, by their code.
_MOTOR_BUTTONS: Final = {
    0x29: "Head and foot up",
    0x3F: "Pillow up",
    0x5B: "Pillow and lumbar tilt up",
    0x5C: "Pillow and lumbar tilt down",
}
_GENERIC_MEMORY_LABELS: Final = {
    1: {"memory1", "m1", "memory"},
    2: {"memory2", "m2"},
    3: {"memory3", "m3"},
    4: {"memory4", "m4"},
    5: {"memory5", "m5"},
}
_PRESETS: Final[dict[int, tuple[str, frozenset[str]]]] = {
    0x45: ("zero_g", frozenset({"zero gravity", "zero gravity mode", "zg"})),
    0x46: ("anti_snore", frozenset({"anti-snore", "anti snore", "snore"})),
    0x58: ("tv", frozenset({"tv"})),
    0x59: ("lounge", frozenset({"lounge"})),
    0xF0: ("yoga", frozenset({"yoga", "yoga mode"})),
}
FLAT_CODE: Final = 0x31
# The heat levels a layout's heat page sets.
_HEAT_LEVELS: Final = {"off": 0x9C, "low": 0x9D, "medium": 0x9E, "high": 0x9F}
# Massage intensity levels 1, 2 and 3, as every catalog names them.
_INTENSITY_LEVELS: Final = {1: 0x67, 2: 0xAF, 3: 0x68}
FACTORY_RESET_CODE: Final = 0x62
LIGHT_TOGGLE_CODE: Final = 0x3C
# Motor-page icons carry no text; name them after their app command keys.
_BUTTON_GROUP_NAMES: Final = {
    "FLAT": "Flat",
    "UBL1": "Light",
    "UBL2": "Light off",
    "LOCK": "Smart set lock on/off",
    "SYNC": "Sync",
    "UBL": "Light",
    "BTN_LED": "Button light off",
    "Back Foot Both": "Back and foot up",
}
# Motor groups: stable entity key, translation by group.
_AXES: Final = {
    "ALL_MOTORS": ("all_motors", "all_motors"),
    "LIFT": ("lift", "lift"),
    "HEAD": ("head", "head"),
    "Back": ("head", "back"),
    "FOOT": ("feet", "feet"),
    "Foot": ("feet", "feet"),
    "PILLOW": ("pillow", "pillow"),
    "Pillow": ("pillow", "pillow"),
    "LUMBAR": ("lumbar", "lumbar"),
    "Lumbar": ("lumbar", "lumbar"),
    "HEAD_FOOT_BOTH": ("head_feet", "head_feet"),
    "Back Foot Both": ("head_feet", "head_feet"),
    "MOTOR5": ("motor_5", "richmat_mh_motor_5"),
    "MOTOR6": ("motor_6", "richmat_mh_motor_6"),
    "PILLOW_LUMBAR_BOTH": ("pillow_lumbar", "richmat_mh_pillow_lumbar"),
    "PILLOW_LUMBAR_BOTH_TILT": ("tilt", "tilt"),
}
# Shown labels that rename an axis (e.g. a pillow tab titled "Lumbar").
AXIS_LABELS: Final = {
    "back": "back",
    "head": "head",
    "foot": "feet",
    "pillow": "pillow",
    "lumbar": "lumbar",
    "lumbar2": "richmat_mh_lumbar_2",
    "back foot both": "head_feet",
}


def _clean_label(label: str) -> str:
    return " ".join(label.replace("\\n", " ").replace("\n", " ").split())


@dataclass(frozen=True, slots=True)
class Axis:
    key: str
    translation_key: str
    up: Control
    down: Control


@dataclass(frozen=True, slots=True)
class Tap:
    """A button: one app control sent as a tap (frame, then STOP 120 ms later)."""

    key: str
    name: str
    code: int
    translation_key: str
    # False where the catalogs do not establish what the control does.
    clear: bool = True


LightPage = Literal["led", "btn_led"]


@dataclass(slots=True)
class SessionFlags:
    """Replies one connection's setup collects before they replace the published pages."""

    version: str = VER0
    call_page: bool = False
    dev: dict[str, bool] = field(default_factory=dict)
    detection: bool = False
    waist: bool = False


# Shared wake actions and the alarm page options they select.
_ALARM_POSITIONS: Final = {
    "tv": "tv",
    "zero_g": "zero_g",
    "anti_snore": "anti_snore",
    "lounge": "lounge",
    "memory_1": "memory_1",
    "memory_2": "memory_2",
    "memory_3": "memory_3",
    "memory_4": "memory_4",
    "memory_5": "memory_5",
    "yoga": "yoga",
    "wake_mode_1": "alarm_mode_1",
    "wake_mode_2": "alarm_mode_2",
    "head_massage": "head_massage",
    "foot_massage": "foot_massage",
    "massage": "head_foot_massage",
    "heat": "heat",
    "sleep_aid": "sleep_aid",
    "light": "light",
    "reading": "reading",
}
# The legacy motor page's command-mode rows for one receiver (MotorFrag's
# single-group motorModeMap): Left/Right send mode 0/1, Mode 1-3 send 0/1/2 as
# the mode byte of every legacy command and its STOP.
LEGACY_COMMAND_MODE: Final = StateKey[str | None]("ruf_richmat_legacy_command_mode")
_REVIVE_MODES: Final = {
    **dict.fromkeys(("6hrm", "dirm", "fnrm", "ghrm", "gsrm", "h4rm", "j7rm", "jmrm"), LEFT_RIGHT_MODES),
    "7irm": NUMBERED_MODES,
}
_LEGACY_COMMAND_MODES: Final[Mapping[str, Mapping[str, Mapping[str, int]]]] = {
    "revive": _REVIVE_MODES,
    "harmony": _REVIVE_MODES,
    "best_mattress": dict.fromkeys(("6hrm", "dirm", "fnrm", "ghrm", "h4rm"), LEFT_RIGHT_MODES),
    "blvd_home": {
        **dict.fromkeys(
            ("6hrm", "dirm", "fnrm", "ghrm", "gsrm", "h4rm", "j7rm", "jmrm", "kurm", "l7rm"),
            LEFT_RIGHT_MODES,
        ),
        **dict.fromkeys(("7irm", "btrm", "ktrm", "kwrm", "l5rm", "lkrm", "lprm"), NUMBERED_MODES),
    },
    "idealbed": dict.fromkeys(("6hrm", "dirm", "ghrm", "h4rm"), LEFT_RIGHT_MODES),
}
# Wake massage zones and the legacy alarm page's massage options.
_ALARM_MASSAGE_ZONES: Final = {
    "head": ("head_massage",),
    "feet": ("foot_massage",),
    "both": ("head_foot_massage",),
}


class RichmatMhController(ProfileExecution[RichmatProfile], RichmatStop, YogaPresetActions):
    """Faithful Richmat MH app controls for one selected model."""

    _alarm_positions: Mapping[str, str] = _ALARM_POSITIONS
    _alarm_options: Mapping[int, str] = ALARM_OPTIONS
    _alarm_option_codes: Mapping[str, int] = ALARM_OPTION_CODES
    _app_groups: Mapping[str, AppGroup] = APP_GROUPS
    _wire_profiles: Mapping[str, RichmatProfile] = RICHMAT_MH

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app: str,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        if app not in self._app_groups:
            raise ValueError(f"Unknown Richmat MH app: {app}")
        self._app = app
        self.profile = self._wire_profiles[app]
        data = coordinator.entry.data
        stored_name = data.get(CONF_BLE_DEVICE_NAME)
        name = device_name if not is_mac_like_name(device_name) else None
        if name is None and isinstance(stored_name, str) and not is_mac_like_name(stored_name):
            name = stored_name
        model_id, problem = resolve_model(app, protocol_variant or VARIANT_AUTO, name)
        self._model_problem: ModelProblem | None = problem
        self._model = load_model(app, model_id) if model_id else None
        snapshot = (data.get("capabilities") or {}).get(SNAPSHOT_NAMESPACE)
        snapshot = snapshot if isinstance(snapshot, Mapping) and snapshot.get("model") == model_id else {}
        self._stored_snapshot: dict[str, Any] = dict(snapshot)
        self._version: str = str(snapshot.get("version", VER0))
        self._dev: dict[str, bool] = {k: bool(v) for k, v in (snapshot.get("dev") or {}).items()}
        self._call_page: bool = bool(snapshot.get("call_page", False))
        self._detection: bool = bool(snapshot.get("detection", False))
        self._waist: bool = bool(snapshot.get("waist", False))
        # Replies of a running setup; the published flags above (the stored
        # snapshot) keep the entities and command gates until it completes.
        self._pending: SessionFlags | None = None
        self._classifier = Classifier(self._app_groups[app])
        self._gatt_client: BleakClient | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._notify_chars: list[BleakGATTCharacteristic] = []
        self._subscription: object | None = None
        self._init_task: asyncio.Task[None] | None = None
        self._motor_mode: str | None = None
        self._legacy_command_mode: str | None = None
        self._legacy_command_mode_restored = False
        # Slider progress the app keeps between writes; RangeEntity starts at 0.
        self._intensity: dict[str, int] = {"head": 0, "foot": 0}
        self._detection_results: dict[str, str] = {}
        # What the bed last reported: each motor's angle and how many recalls arrived.
        self._measured_angles: dict[int, str] = {}
        self._arrivals = 0

    # ------------------------------------------------------------------ profile

    @property
    def key_names(self) -> KeyNames | None:
        return key_names(self._model.model_id if self._model else None, words=True, flat=self._flat() is not None)

    @property
    def app(self) -> str:
        return self._app

    @property
    def has_stored_capabilities(self) -> bool:
        """Whether a stored session snapshot for this model gates the pages offline."""
        return self._model is not None and bool(self._stored_snapshot)

    @property
    def model(self) -> Model | None:
        return self._model

    @property
    def version(self) -> str:
        return self._version

    @property
    def route(self) -> str:
        """``C`` when the app shows the VER1 entity pages, else ``L``."""
        if self._version != VER1:
            return "L"
        # Best Mattress and Idealbed rebuild pages from the version reply itself;
        # the other apps do it on the first initialization reply.
        return "C" if self._app_groups[self._app] == "legacy" or self._call_page else "L"

    def _controls(self) -> tuple[Control, ...]:
        if self._model is None:
            return ()
        route = self.route
        return tuple(c for c in self._model.controls if c.route == route)

    @property
    def control_characteristic_uuid(self) -> str:
        if self._write_char is not None:
            return self._write_char.uuid
        return GATT_MAPS[1][1]

    @property
    def requires_notification_channel(self) -> bool:
        # Connection setup, the version reply and every page gate need replies.
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        # The app's mode byte selects its own device groups, not bed sides.
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            "richmat_mh_app": self._app,
            "richmat_mh_model": self._model.model_id if self._model else None,
            "richmat_mh_model_problem": self._model_problem,
            "richmat_mh_version": self._version,
            "richmat_mh_route": self.route,
            "richmat_mh_device_flags": dict(self._dev),
            "richmat_mh_detection": self._detection,
            "richmat_mh_waist": self._waist,
            "richmat_mh_write_uuid": self._write_char.uuid if self._write_char else None,
        }

    def capability_snapshot(self) -> dict[str, Any] | None:
        if self._model is None:
            return None
        return {
            "model": self._model.model_id,
            "version": self._version,
            "call_page": self._call_page,
            "dev": dict(sorted(self._dev.items())),
            "detection": self._detection,
            "waist": self._waist,
        }

    # -------------------------------------------------------------------- pages

    @property
    def _features(self) -> Features | None:
        return self._model.features if self._model is not None else None

    def _alarm_page(self) -> bool:
        """``ALARM`` (legacy) or ``ALARM_CALL`` (VER1), both gated on the alarm reply."""
        f = self._features
        if f is None or not self._dev.get("alarm", False):
            return False
        return bool(f.alarm) if self.route == "L" else bool(f.alarm_call)

    def _multi_alarm(self) -> bool:
        """The VER1 alarm page shows three fixed slots for ``isNewAlarm`` models."""
        f = self._features
        return self.route == "C" and f is not None and f.new_alarm and self._alarm_page()

    def _light_page(self) -> LightPage | None:
        f = self._features
        if f is None:
            return None
        if self.route == "C":
            # VER1 shows the LED page for any model whose bed answered the query.
            return "led" if self._dev.get("led", False) else None
        if self._app == "harmony" and not self._dev.get("led", False):
            # Only Revive/Blvd Home's flavor branch and the Best Mattress and
            # Idealbed handler add the page from the constructor flag alone.
            return None
        if f.led:
            return "led"
        return "btn_led" if f.btn_led else None

    def _aroma_page(self) -> bool:
        f = self._features
        return self.route == "L" and f is not None and f.aroma and self._dev.get("aroma", False)

    def _snore_options(self) -> tuple[str, ...]:
        f = self._features
        if self.route != "L" or f is None or not f.snore:
            return ()
        if self._app not in ("revive", "blvd_home") and not self._dev.get("snore", False):
            return ()
        options = tuple(SNORE_OPTIONS[c] for c in f.snore_list if c in SNORE_OPTIONS)
        return (SNORE_OFF, *options) if options else ()

    def _detection_page(self) -> bool:
        return self.route == "L" and self._detection

    @property
    def waist_fields(self) -> Mapping[str, Mapping[str, int]]:
        return WAIST_FIELDS

    def _smart_set_lock(self) -> bool:
        f = self._features
        return self.route == "L" and f is not None and f.smart_set_lock

    def _angles(self) -> tuple[tuple[int, str, int, int, int], ...]:
        f = self._features
        return f.angles if f is not None and self.route == "C" else ()

    def _intensities(self) -> tuple[tuple[str, str | None, int, int], ...]:
        f = self._features
        return f.intensity if f is not None and self.route == "C" else ()

    # ---------------------------------------------------------------- catalog

    def _axes(self) -> tuple[Axis, ...]:
        pairs: dict[str, dict[str, Control]] = {}
        for c in self._controls():
            if c.area == "motor":
                pairs.setdefault(c.group, {})[c.kind] = c
        axes = []
        for group, roles in pairs.items():
            key, translation = _AXES[group]
            translation = AXIS_LABELS.get(roles["up"].label.lower(), translation)
            axes.append(Axis(key, translation, roles["up"], roles["down"]))
        return tuple(axes)

    def _memory_groups(self) -> list[list[Control]]:
        groups: dict[str, list[Control]] = {}
        for c in self._controls():
            if c.area == "memory":
                groups.setdefault(c.group, []).append(c)
        return list(groups.values())

    def _memory_slots(self) -> dict[int, tuple[Control, Control | None]]:
        """Contiguous memory slots from recall codes, with their save buttons."""
        recall: dict[int, Control] = {}
        saves: dict[int, Control] = {}
        for members in self._memory_groups():
            first = members[0]
            slot = _MEMORY_SLOTS.get(first.code)
            if first.kind != "recall" or slot is None or slot in recall:
                continue
            recall[slot] = first
            for member in members[1:]:
                if member.kind == "save":
                    saves[slot] = member
        slots: dict[int, tuple[Control, Control | None]] = {}
        for slot in range(1, 6):
            if slot not in recall:
                break
            slots[slot] = (recall[slot], saves.get(slot))
        return slots

    def _presets(self) -> dict[str, tuple[Control, Control | None]]:
        """Standard preset buttons where the app shows the canonical label."""
        presets: dict[str, tuple[Control, Control | None]] = {}
        for members in self._memory_groups():
            first = members[0]
            spec = _PRESETS.get(first.code)
            if first.kind != "recall" or spec is None:
                continue
            name, labels = spec
            if _clean_label(first.label).lower() not in labels or name in presets:
                continue
            save = next((m for m in members[1:] if m.kind == "save"), None)
            presets[name] = (first, save)
        return presets

    def _flat(self) -> Control | None:
        return next(
            (c for c in self._controls() if c.area == "motor_btn" and c.code == FLAT_CODE), None
        )

    def _light_toggle(self) -> Control | None:
        return next(
            (c for c in self._controls() if c.area == "motor_btn" and c.code == LIGHT_TOGGLE_CODE),
            None,
        )

    @property
    def _massage_timer_codes(self) -> dict[int, int]:
        """The layout's fixed massage timer controls, by their minutes.

        They are one timer select; a layout with a single duration keeps its button.
        """
        timers: dict[int, int] = {}
        for c in self._controls():
            minutes = richmat_mh_timer_minutes(c.code, c.label) if c.area == "massage" else None
            if minutes is not None:
                timers.setdefault(minutes, c.code)
        return timers if len(timers) > 1 else {}

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self._massage_timer_codes)

    @property
    def auto_enable_massage(self) -> bool:
        # The app always shows the layout's massage timers and intensity levels.
        return (
            super().auto_enable_massage
            or self.supports_massage_timer
            or self.supports_massage_intensity_control
        )

    @property
    def _intensity_level_codes(self) -> dict[int, int]:
        """The layout's massage intensity 1, 2 and 3 controls, when it has all three.

        They are one intensity number; a layout missing a level keeps its buttons.
        """
        codes = {c.code for c in self._controls() if c.area == "massage"}
        return dict(_INTENSITY_LEVELS) if set(_INTENSITY_LEVELS.values()) <= codes else {}

    @property
    def _heat_level_codes(self) -> dict[str, int]:
        """The layout's heat off, low, medium and high controls, when it has all four.

        They are one heat level select; a layout missing a level keeps its buttons.
        """
        heat = {
            c.code
            for c in self._controls()
            if c.area == "massage" and richmat_mh_name(c.code, c.label, massage_page=True)[1]
        }
        return dict(_HEAT_LEVELS) if set(_HEAT_LEVELS.values()) <= heat else {}

    async def set_heat_level(self, level: str) -> None:
        code = self._heat_level_codes.get(level)
        if code is None:
            raise ValueError("Choose a heat level this layout offers")
        # The bed reports no heat level.
        with self.sent_state(HEAT_LEVEL(level)):
            await self.tap(code)

    @property
    def supports_massage_intensity_control(self) -> bool:
        return bool(self._intensity_level_codes)

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["all"] if self._intensity_level_codes else []

    @property
    def massage_intensity_max(self) -> int:
        return 3

    def massage_intensity_min(self, zone: str) -> int:
        # No level control turns the massage off.
        return 1

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        code = self._intensity_level_codes.get(level) if zone == "all" else None
        if code is None:
            raise ValueError("Choose a massage intensity this layout offers")
        # The bed reports no level.
        with self.sent_state(massage_intensity(zone)(level)):
            await self.tap(code)

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(self._massage_timer_codes)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        # No timer control turns the timer off.
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        code = self._massage_timer_codes.get(minutes)
        if code is None:
            raise ValueError("Choose a massage timer this bed model offers")
        # The bed reports no timer.
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self.tap(code)

    def _taps(self) -> tuple[Tap, ...]:
        """Every remaining app control, one button per opcode."""
        # The massage timer select and intensity number send these controls.
        timers = self._massage_timer_codes
        used: set[int] = {
            *self._intensity_level_codes.values(),
            *self._heat_level_codes.values(),
        }
        for recall, save in self._memory_slots().values():
            used.add(recall.code)
            if save is not None:
                used.add(save.code)
        for recall, save in self._presets().values():
            used.add(recall.code)
            if save is not None:
                used.add(save.code)
        if (flat := self._flat()) is not None:
            used.add(flat.code)
        if (light := self._light_toggle()) is not None:
            used.add(light.code)
        controls = self._controls()
        taps: list[Tap] = []
        group_labels: dict[str, str] = {}
        for c in controls:
            if c.area == "memory" and c.kind == "recall":
                group_labels[c.group] = preset_name(c.label, slot=_MEMORY_SLOTS.get(c.code))
        for c in controls:
            if c.area == "motor" or c.code in used:
                continue
            if c.area == "massage" and (minutes := richmat_mh_timer_minutes(c.code, c.label)) is not None:
                # A different widget (for example massage off) can share the timer's opcode.
                if timers.get(minutes) == c.code:
                    continue
            used.add(c.code)
            key = f"richmat_mh_{c.code:02x}"
            if c.area == "memory":
                base = group_labels.get(c.group) or preset_name(c.label, slot=_MEMORY_SAVES.get(c.code))
                if c.kind == "save":
                    taps.append(Tap(key, f"Save {base}", c.code, "richmat_mh_save"))
                elif c.group in ("FACTORY_RESET", "Factory Reset"):
                    taps.append(Tap(key, base, c.code, "richmat_mh_action"))
                elif base.startswith("Memory "):
                    # A memory slot outside the contiguous ones: recall and save share its card slot.
                    taps.append(Tap(key, base, c.code, "richmat_mh_memory"))
                else:
                    taps.append(Tap(key, base, c.code, "richmat_mh_preset"))
            elif c.area == "massage":
                name, clear = richmat_mh_name(c.code, c.label, massage_page=True)
                taps.append(Tap(key, name, c.code, "richmat_mh_massage", clear))
            elif (named := _BUTTON_GROUP_NAMES.get(c.group) or _MOTOR_BUTTONS.get(c.code)) is not None:
                taps.append(Tap(key, named, c.code, "richmat_mh_action"))
            elif c.code in MH_CODES:
                name, clear = richmat_mh_name(c.code, c.label)
                taps.append(Tap(key, name, c.code, "richmat_mh_action", clear))
            elif c.kind == "save" or re.search(r"\s(?:set|save)$", c.label, re.IGNORECASE):
                taps.append(Tap(key, f"Save {preset_name(c.label)}", c.code, "richmat_mh_save"))
            else:
                taps.append(Tap(key, preset_name(c.label), c.code, "richmat_mh_action"))
        if self._light_page() == "btn_led":
            # Only Revive and Best Mattress have an emitting button-light OFF row; it is
            # dead in HARMONY and has no writer in Blvd Home or Idealbed.
            for c in self._model.controls if self._model is not None else ():
                if c.route == "B" and c.code not in used:
                    used.add(c.code)
                    taps.append(Tap(f"richmat_mh_{c.code:02x}", "Button light off", c.code,
                                    "richmat_mh_action"))
        return tuple(taps)

    # ------------------------------------------------------------ capabilities

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Every release writes the same global STOP, so the axes share a resource.
        return tuple(
            MotorControlSpec(
                key=axis.key,
                translation_key=axis.translation_key,
                open_fn=lambda ctrl, k=axis.key: _invoke(ctrl, "move_axis", k, "up"),
                close_fn=lambda ctrl, k=axis.key: _invoke(ctrl, "move_axis", k, "down"),
                stop_fn=lambda ctrl: _invoke(ctrl, "stop_all"),
                scheduler_resource="*",
                key_codes=(axis.up.code, axis.down.code),
            )
            for axis in self._axes()
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        """The pulse count bounds a hold; the app's own interval is per control."""
        return self._coordinator.motor_pulse_count, 100

    @property
    def supports_preset_flat(self) -> bool:
        return self._flat() is not None

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self._presets()

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self._presets()

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self._presets()

    @property
    def supports_preset_lounge(self) -> bool:
        return "lounge" in self._presets()

    @property
    def supports_preset_yoga(self) -> bool:
        return "yoga" in self._presets()

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self._memory_slots())

    @property
    def memory_slot_count(self) -> int:
        return len(self._memory_slots())

    @property
    def supports_memory_programming(self) -> bool:
        return any(save is not None for _, save in self._memory_slots().values())

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        slot = self._memory_slots().get(memory_num)
        return slot is not None and slot[1] is not None

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        names: list[str | None] = []
        for slot, (recall, _save) in sorted(self._memory_slots().items()):
            label = _clean_label(recall.label)
            names.append(
                None if label.lower() in _GENERIC_MEMORY_LABELS[slot] else preset_name(label)
            )
        return tuple(names)

    @property
    def supports_lights(self) -> bool:
        return self._light_toggle() is not None or self._light_page() is not None

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._light_toggle() is not None

    @property
    def supports_light_color_control(self) -> bool:
        # A Home Assistant light needs on and off. The light pages only write colour
        # and timeout, so only the motor-page light toggle makes this a light; a
        # page without it offers colour through the richmat_mh_light_color action.
        return self._light_page() is not None and self._light_toggle() is not None

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def supports_richmat_mh_light_color(self) -> bool:
        # The LED and button-light pages both write the 10-byte colour frame.
        return self._light_page() is not None

    @property
    def supports_stop_all(self) -> bool:
        return bool(self._axes())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = []
        for _name, (recall, save) in self._presets().items():
            if save is not None:
                label = f"Save {preset_name(recall.label)}"
                specs.append(
                    catalog_button(
                        f"richmat_mh_{save.code:02x}",
                        label,
                        _tap_action(save.code),
                        kind=Kind.SAVE,
                        icon="mdi:content-save",
                        key_code=save.code,
                    )
                )
        for tap in self._taps():
            spec = catalog_button(
                tap.key,
                tap.name,
                _tap_action(tap.code),
                kind=_TAP_KINDS.get(tap.translation_key),
                icon="mdi:content-save" if tap.translation_key == "richmat_mh_save" else "mdi:gesture-tap",
                # The speaker's keys start disabled, as they did under the app's labels.
                enabled=tap.clear and tap.code not in MUSIC_KEYS,
                key_code=tap.code,
            )
            # A control the catalogs do not explain keeps the app's words, never a shared name.
            specs.append(spec if tap.clear or spec is None else own_label(spec))
        if self._smart_set_lock():
            # One toggle command: a switch could unlock when the state is unknown.
            specs.append(
                ControllerButtonSpec(
                    "richmat_mh_toggle_smart_set_lock",
                    "Toggle smart set lock",
                    lambda ctrl: _invoke(ctrl, "toggle_smart_set_lock"),
                    icon="mdi:lock-outline",
                    translation_key="richmat_mh_toggle_smart_set_lock",
                    cancel_movement=False,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_confirmed=True,
                )
            )
        if self._detection_page():
            for key, method, icon in (
                ("richmat_mh_start_detection", "start_detection", "mdi:stethoscope"),
                ("richmat_mh_stop_detection", "stop_detection", "mdi:stop-circle-outline"),
            ):
                specs.append(
                    ControllerButtonSpec(
                        key,
                        key.removeprefix("richmat_mh_").replace("_", " ").capitalize(),
                        lambda ctrl, m=method: _invoke(ctrl, m),
                        icon=icon,
                        translation_key=key,
                        cancel_movement=False,
                        # The bed's self-test is maintenance: there to enable.
                        diagnostic=True,
                    )
                )
        return unique_buttons(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self.route == "L" and (modes := self._legacy_command_modes):
            specs.append(
                ControllerSelectSpec(
                    LEGACY_COMMAND_MODE,
                    LEGACY_COMMAND_MODE,
                    LEGACY_COMMAND_MODE,
                    tuple(modes),
                    _select_legacy_command_mode,
                    local_select_fn=self._select_legacy_command_mode,
                )
            )
        if heat := self._heat_level_codes:
            specs.append(
                ControllerSelectSpec(
                    key=HEAT_LEVEL,
                    translation_key=HEAT_LEVEL,
                    state_key=HEAT_LEVEL,
                    options=tuple(heat),
                    select_fn=lambda ctrl, option: _invoke(ctrl, "set_heat_level", option),
                    card=CARD_CLIMATE,
                )
            )
        if options := self.motor_mode_options:
            specs.append(
                ControllerSelectSpec(
                    key=MOTOR_MODE_KEY,
                    translation_key=MOTOR_MODE_KEY,
                    state_key=MOTOR_MODE_KEY,
                    options=options,
                    select_fn=lambda ctrl, option: _invoke(ctrl, "set_motor_mode", option),
                    # Settings, not dashboard controls: there to enable.
                    entity_category=EntityCategory.CONFIG,
                    entity_registry_enabled_default=False,
                )
            )
        if options := self._snore_options():
            specs.append(
                ControllerSelectSpec(
                    key=SNORE_KEY,
                    translation_key=SNORE_KEY,
                    state_key=SNORE_KEY,
                    options=options,
                    select_fn=lambda ctrl, option: _invoke(ctrl, "set_snore", option),
                    entity_category=EntityCategory.CONFIG,
                    entity_registry_enabled_default=False,
                )
            )
        if self._waist:
            specs.append(
                ControllerSelectSpec(
                    key=WAIST_MODE_KEY,
                    translation_key=WAIST_MODE_KEY,
                    state_key=WAIST_MODE_KEY,
                    options=WAIST_MODES,
                    select_fn=lambda ctrl, option: _invoke(ctrl, "set_waist_mode", option),
                    card=CARD_MASSAGE,
                )
            )
            for side in WAIST_SIDES:
                for field, options in self.waist_fields.items():
                    key = _waist_setting_key(side, field)
                    specs.append(
                        ControllerSelectSpec(
                            key=key,
                            translation_key=key,
                            state_key=key,
                            options=tuple(options),
                            select_fn=lambda ctrl, option, s=side, f=field: _invoke(
                                ctrl, "set_waist_setting", s, f, option
                            ),
                            # The mode never turns the heat on: these are the waist controls too.
                            card=CARD_MASSAGE,
                        )
                    )
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        page = self._light_page()
        if page == "btn_led" and self._app in ("blvd_home", "thomas"):
            # The button-light slider counts minutes (0-15) and sends seconds.
            specs.append(
                ControllerNumberSpec(
                    LIGHT_TIMER_MINUTES_KEY, LIGHT_TIMER_MINUTES_KEY, LIGHT_TIMER_MINUTES_KEY,
                    0, 15, 1, lambda ctrl, v: _invoke(ctrl, "write_light_timer", int(v) * 60, int(v)),
                    native_unit_of_measurement="min",
                    card=CardPlacement(CardSection.LIGHTING, CardRole.TIMER_MINUTES),
                )
            )
        elif page is not None:
            specs.append(
                ControllerNumberSpec(
                    LIGHT_TIMER_KEY, LIGHT_TIMER_KEY, LIGHT_TIMER_KEY,
                    0, 300, 1, lambda ctrl, v: _invoke(ctrl, "write_light_timer", int(v), int(v)),
                    native_unit_of_measurement="s",
                    card=CardPlacement(CardSection.LIGHTING, CardRole.TIMER),
                )
            )
        for bits, name, low, high, _offset in self._angles():
            key = ANGLE_KEYS[name.lower()]
            specs.append(
                ControllerNumberSpec(
                    key, key, key, low, high, 1,
                    lambda ctrl, v, b=bits: _invoke(ctrl, "set_angle", b, int(v)),
                    native_unit_of_measurement="°",
                    card=motor_card(_ANGLE_MOTORS[name.lower()]),
                )
            )
        for zone, _name, low, high in self._intensities():
            key = INTENSITY_KEYS[zone]
            specs.append(
                ControllerNumberSpec(
                    key, key, key, low, high, 1,
                    lambda ctrl, v, z=zone: _invoke(ctrl, "write_massage_intensity", z, int(v)),
                    card=CARD_MASSAGE,
                )
            )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs: list[ControllerStateSensorSpec] = []
        if self._detection_page():
            specs.append(
                ControllerStateSensorSpec(
                    DETECTION_KEY, DETECTION_KEY, DETECTION_KEY, "mdi:stethoscope",
                    attribute_keys=(DETECTION_RESULTS_KEY,),
                    entity_registry_enabled_default=False,
                )
            )
        if self._alarm_page():
            specs.append(
                ControllerStateSensorSpec(ALARM_STATUS_KEY, ALARM_STATUS_KEY, ALARM_STATUS_KEY, "mdi:alarm", entity_registry_enabled_default=False)
            )
        if self.route == "C" and self._memory_groups():
            specs.append(
                ControllerStateSensorSpec(
                    MEMORY_ARRIVAL_KEY, MEMORY_ARRIVAL_KEY, MEMORY_ARRIVAL_KEY, "mdi:map-marker-check",
                    entity_registry_enabled_default=False,
                )
            )
        if self._waist:
            for side, key in WAIST_ALARM_KEYS.items():
                specs.append(
                    ControllerStateSensorSpec(
                        key, key, key, "mdi:alarm",
                        attribute_keys=(
                            WAIST_ALARM_REPEAT_KEYS[side], WAIST_ALARM_INTENSITY_KEYS[side]
                        ),
                        entity_registry_enabled_default=False,
                    )
                )
        return tuple(specs)

    def _smart_light_lock(self) -> bool:
        """The light page shows its lock switch; no listener sends from it in these apps."""
        f = self._features
        return f is not None and f.smart_light_lock and self._light_page() is not None

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs: list[ControllerStateBinarySensorSpec] = []
        if self._smart_set_lock():
            specs.append(
                ControllerStateBinarySensorSpec(
                    SMART_SET_LOCK_KEY, SMART_SET_LOCK_KEY, SMART_SET_LOCK_KEY, "mdi:lock",
                    entity_registry_enabled_default=False,
                )
            )
        if self._smart_light_lock():
            specs.append(
                ControllerStateBinarySensorSpec(
                    SMART_LIGHT_LOCK_KEY, SMART_LIGHT_LOCK_KEY, SMART_LIGHT_LOCK_KEY, "mdi:lock",
                    entity_registry_enabled_default=False,
                )
            )
        return tuple(specs)

    def _legacy_command_mode_table(self, model_id: str) -> Mapping[str, int]:
        return _LEGACY_COMMAND_MODES.get(self._app, {}).get(model_id, {})

    @property
    def _legacy_command_modes(self) -> Mapping[str, int]:
        # A paired child's data describes one side, so check the entry view too.
        from ...coordinator import ChildEntryView
        from ...pairing import is_paired

        entry = self._coordinator.entry
        if self.model is None or isinstance(entry, ChildEntryView) or is_paired(entry.data):
            return {}
        return self._legacy_command_mode_table(self.model.model_id.removesuffix("_mattress"))

    @property
    def _legacy_mode(self) -> int:
        """The mode byte the selected legacy command mode puts in each legacy frame."""
        modes = self._legacy_command_modes if self.route == "L" else {}
        return modes.get(self._legacy_command_mode or "", 0)

    @property
    def persisted_app_state_key(self) -> str | None:
        return self.model.model_id if self.model is not None and self._legacy_command_modes else None

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        if not self._legacy_command_modes:
            return None
        return {"legacy_command_mode": self._legacy_command_mode} if self._legacy_command_mode else {}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        modes = self._legacy_command_modes
        option = state.get("legacy_command_mode")
        self._legacy_command_mode = option if isinstance(option, str) and option in modes else None
        self._legacy_command_mode_restored = bool(modes)
        # Existing entries use mode zero, even on Bailey where the app starts on Left.
        default = next((name for name, mode in modes.items() if mode == 0), None)
        self.forward_controller_state_update(
            LEGACY_COMMAND_MODE, self._legacy_command_mode or default
        )

    def on_app_state_replaced(self) -> None:
        self._legacy_command_mode_restored = False

    @property
    def retain_live_controller_offline(self) -> bool:
        return bool(self._legacy_command_modes)

    def _select_legacy_command_mode(self, option: str) -> None:
        if self.route != "L" or option not in self._legacy_command_modes:
            raise invalid("option_unavailable")
        if not self._legacy_command_mode_restored:
            # A cancelled startup can discard this controller before its slot is registered.
            raise invalid("ruf_richmat_legacy_mode_loading")
        self._legacy_command_mode = option
        self.forward_controller_state_update(LEGACY_COMMAND_MODE, option)

    @property
    def motor_mode_options(self) -> tuple[str, ...]:
        """VER1 motor-mode buttons the model shows in the single-device group."""
        f = self._features
        if f is None or self.route != "C" or not f.motor_modes:
            return ()
        return tuple(m.lower() for m in f.motor_modes)

    # ------------------------------------------------------------ alarm/aroma

    @property
    def supports_richmat_mh_alarm(self) -> bool:
        return self._alarm_page()

    @property
    def richmat_mh_alarm_positions(self) -> tuple[str, ...]:
        """Options of the alarm page's single-choice list, in app order."""
        f = self._features
        if f is None or not self._alarm_page() or self._multi_alarm():
            return ()
        codes = f.alarm if self.route == "L" else tuple(code for _label, code in f.alarm_call)
        return tuple(dict.fromkeys(self._alarm_options[c] for c in codes if c in self._alarm_options))

    @property
    def richmat_mh_alarm_massages(self) -> tuple[str, ...]:
        """Options of the legacy alarm page's massage list (``AlarmMsgFragAdapter``)."""
        f = self._features
        if f is None or self.route != "L" or not self._alarm_page():
            return ()
        return tuple(self._alarm_options[c] for c in f.alarm if c in ALARM_MASSAGE_CODES)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return self._countdown_capability()

    def _countdown_capability(self) -> AlarmCapability | None:
        alarm, waist = self._alarm_page(), self._waist
        if not alarm and not waist:
            return None
        positions = self.richmat_mh_alarm_positions
        zones = tuple(zone for zone in _ALARM_MASSAGE_ZONES if self._massage_options(zone))
        wake_actions = tuple(a for a, option in self._alarm_positions.items() if option in positions)
        return AlarmCapability(
            wake_actions=("none", *wake_actions) if wake_actions else (),
            slots=len(MULTI_ALARM_SLOTS) if self._multi_alarm() else 1,
            massage=bool(zones),
            massage_zones=zones,
            # The waist mattress repeats once or every day.
            weekdays=waist,
            massage_intensities=3 if waist else 0,
            mattress_sides=tuple(WAIST_SIDES) if waist else (),
        )

    def _alarm_fields(self, alarm: AlarmRequest) -> dict[str, Any]:
        position = None if alarm.wake_action == "none" else self._alarm_positions[alarm.wake_action]
        massage = (
            self._massage_options(alarm.massage_zone)
            if alarm.massage and alarm.massage_zone
            else ()
        )
        if alarm.weekdays:
            raise AlarmError(
                "alarm_runs_once", "The bed alarm runs once; repeating days apply to the mattress alarm"
            )
        return {
            "enabled": alarm.enabled,
            "position": position,
            "massage": massage,
            "slot": alarm.slot if self._multi_alarm() else None,
        }

    def _massage_options(self, zone: str) -> tuple[str, ...]:
        """The page options that run ``zone``; both may be head and foot together."""
        massages = self.richmat_mh_alarm_massages
        options = _ALARM_MASSAGE_ZONES[zone]
        if all(option in massages for option in options):
            return options
        if zone == "both" and {"head_massage", "foot_massage"} <= set(massages):
            return ("head_massage", "foot_massage")
        return ()

    @staticmethod
    def _waist_repeat(alarm: AlarmRequest) -> Literal["once", "daily"]:
        if not alarm.weekdays:
            return "once"
        if len(alarm.weekdays) == 7:
            return "daily"
        raise AlarmError(
            "alarm_once_or_daily",
            "The mattress alarm runs once or every day; select no days or all seven",
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.mattress_side is not None:
            if alarm.wake_action != "none" or alarm.massage:
                raise AlarmError(
                    "alarm_mattress_vibrates_only",
                    "The mattress alarm only vibrates; remove the wake action and massage",
                )
            self._waist_repeat(alarm)
            return
        if alarm.massage_intensity != 1:
            raise AlarmError(
                "alarm_option_not_supported",
                "The bed alarm has no massage intensity; it applies to the mattress alarm",
                device_name="This bed",
                option="massage_intensity",
            )
        self.validate_richmat_mh_alarm(**self._alarm_fields(alarm))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        # The app reads the phone clock when it builds each frame.
        now = dt_util.now()
        if alarm.mattress_side is not None:
            await self.richmat_mh_waist_alarm(
                enabled=alarm.enabled,
                waist_side=alarm.mattress_side,
                hour=alarm.hour,
                minute=alarm.minute,
                now_hour=now.hour,
                now_minute=now.minute,
                repeat=self._waist_repeat(alarm),
                intensity=alarm.massage_intensity,
            )
            return
        # The bed counts down to the occurrence selected when the call arrived.
        minutes = alarm.minutes_until(now) if alarm.enabled else 0
        await self.richmat_mh_alarm(minutes=minutes, **self._alarm_fields(alarm))

    def validate_richmat_mh_alarm(
        self,
        *,
        enabled: bool,
        position: str | None,
        massage: Sequence[str],
        slot: int | None,
    ) -> None:
        self._alarm_request(enabled=enabled, position=position, massage=massage, slot=slot)

    def _alarm_request(
        self, *, enabled: bool, position: str | None, massage: Sequence[str], slot: int | None
    ) -> int | None:
        """Return the action opcode for a set request (None when cancelling)."""
        if not self._alarm_page():
            raise ValueError("The bed has not reported an alarm page for this model")
        if self._multi_alarm():
            if slot not in MULTI_ALARM_SLOTS:
                raise ValueError("This model's alarm page has slots 1, 2 and 3; choose a slot")
            if position is not None or massage:
                raise ValueError("Each alarm slot recalls its own memory; omit position and massage")
            return MULTI_ALARM_SLOTS[slot] if enabled else None
        if slot is not None:
            raise ValueError("This model has a single alarm; omit the slot")
        if not enabled:
            if position is not None or massage:
                raise ValueError("Cancelling the alarm takes no position or massage")
            return None
        positions, massages = self.richmat_mh_alarm_positions, self.richmat_mh_alarm_massages
        if position is not None and position not in positions:
            raise ValueError(f"Position '{position}' is not on this model's alarm page")
        unknown = [m for m in massage if m not in massages]
        if unknown or len(set(massage)) != len(massage):
            raise ValueError("Massage choices must be distinct options from this model's alarm page")
        if position is None and not massage:
            raise ValueError("Choose a position or a massage for the alarm")
        # The app reads the selected massage rows in their page order.
        ordered = tuple(self._alarm_option_codes[m] for m in massages if m in massage)
        action = alarm_action(self._alarm_option_codes[position] if position else None, ordered)
        if action is None:
            raise ValueError("This bed has no alarm for that position and massage combination. Choose another")
        return action

    async def richmat_mh_alarm(
        self,
        *,
        enabled: bool,
        minutes: int,
        position: str | None,
        massage: Sequence[str],
        slot: int | None,
    ) -> None:
        action = self._alarm_request(enabled=enabled, position=position, massage=massage, slot=slot)
        if self._multi_alarm():
            assert slot is not None
            frames = (
                alarm_frames(minutes, action, slot) if action is not None else alarm_delete_frames(slot)
            )
            sleep_s = MULTI_ALARM_SLEEP_S
        else:
            frames = TX_ALARM_CANCEL if action is None else alarm_frames(minutes, action)
            sleep_s = ALARM_TASK_SLEEP_S
        with command_frames_counted():
            await self._write_countdown(frames, sleep_s, slot=slot or 1, enabled=enabled)

    async def _write_countdown(
        self, frames: Sequence[bytes], sleep_s: float, *, slot: int, enabled: bool,
    ) -> None:
        self._classifier.expect_result("ALARM")
        await self._write_sequence(frames, sleep_s)

    @property
    def supports_richmat_mh_aroma(self) -> bool:
        return self._aroma_page()

    async def richmat_mh_aroma(
        self, mode2_startup_minutes: int, mode3_startup_minutes: int, mode3_pause_hours: int
    ) -> None:
        if not self._aroma_page():
            raise ValueError("The bed has not reported an aroma page for this model")
        values = (mode2_startup_minutes, mode3_startup_minutes, mode3_pause_hours)
        for value, high in zip(values, (60, 60, 12), strict=True):
            if not 1 <= value <= high:
                raise ValueError("Aroma startup times are 1-60 minutes and the pause 1-12 hours")
        frames = tuple(aroma_frame(fn, value) for fn, value in zip(AROMA_FUNCTIONS, values, strict=True))
        with command_frames_counted():
            await self._write_sequence(frames, AROMA_TASK_SLEEP_S)

    @property
    def supports_richmat_mh_waist_alarm(self) -> bool:
        return self._waist

    async def richmat_mh_waist_alarm(
        self,
        *,
        enabled: bool,
        waist_side: str,
        hour: int,
        minute: int,
        now_hour: int,
        now_minute: int,
        repeat: str,
        intensity: int,
    ) -> None:
        """WaistMattressAlarmDialog: save (time, repeat, intensity) or cancel one side."""
        if not self._waist:
            raise ValueError("The bed has not reported a waist mattress page")
        codes = WAIST_SIDES.get(waist_side)
        if codes is None or repeat not in WAIST_ALARM_REPEAT or not 1 <= intensity <= 3:
            raise ValueError("Choose a waist side, once or daily, and intensity 1-3")
        if enabled:
            frame = waist_alarm_frame(
                WAIST_ALARM_REPEAT[repeat], codes[4], intensity, hour, minute, now_hour, now_minute
            )
        else:
            frame = waist_frame(WAIST_ALARM, codes[3])
        with command_frames_counted():
            await self.write_command(frame, cancel_event=asyncio.Event())

    async def _write_sequence(self, frames: Sequence[bytes], sleep_s: float) -> None:
        """The app's task list: each frame, then its fixed sleep before the next."""
        for index, frame in enumerate(frames):
            if index:
                await asyncio.sleep(sleep_s)
            await self.write_command(frame, cancel_event=asyncio.Event())

    # --------------------------------------------------------------- transport

    async def async_discover_capabilities(self) -> None:
        """Resolve the app's GATT roles; reject a name the app cannot resolve."""
        client = self.client
        if client is None:
            raise ConnectionError("Richmat MH bed is not connected")
        if self._model is None:
            raise ValueError(_problem_message(self._model_problem))
        services = list(client.services or ())
        by_uuid = {s.uuid.lower(): s for s in services}
        write = notify = None
        selected_service = None
        notifies: list[BleakGATTCharacteristic] = []
        for service_uuid, write_uuid, notify_uuid in GATT_MAPS:
            service = by_uuid.get(service_uuid)
            if service is None:
                continue
            selected_service = service
            chars = {c.uuid.lower(): c for c in service.characteristics}
            w, n = chars.get(write_uuid), chars.get(notify_uuid)
            if w is None or n is None:
                # The app dereferences both fixed characteristics and aborts the selection.
                raise ValueError("The Richmat MH app's known service lacks its fixed characteristics")
            if {"write", "write-without-response"} & set(w.properties):
                write = w
            if {"notify", "indicate"} & set(n.properties):
                notify = n
                notifies.append(n)
            break  # The app stops at the first known service, complete or not.
        if write is None or notify is None:
            # Fallback: the first service other than generic access/attribute keeps
            # the roles already found; the last writable characteristic wins, else a
            # notifier does, and every notifier is subscribed.
            for service in services:
                if service.uuid.lower()[:8] in FALLBACK_SKIPPED_PREFIXES:
                    continue
                selected_service = service
                for c in service.characteristics:
                    props = set(c.properties)
                    if {"write", "write-without-response"} & props:
                        write = c
                    elif {"notify", "indicate"} & props:
                        notify = c
                        if c not in notifies:
                            notifies.append(c)
                break
        if write is None or notify is None:
            raise ValueError("The Richmat MH app needs a writable and a notifying characteristic")
        if self.app in (POSH_LAVISH, doctor_sleep.APP, *rmbed.BUILDS) and (
            selected_service is None or write not in selected_service.characteristics
        ):
            raise ValueError("The selected Richmat MH service has no matching write characteristic")
        self._subscription = None
        self._gatt_client = client
        self._write_char = write
        self._notify_chars = notifies

    def _owns_gatt(self, client: BleakClient) -> bool:
        return self._gatt_client is client and self.client is client and client.is_connected

    # Nothing assigns the write mode here; it follows the characteristic.
    @property
    def _write_with_response(self) -> bool:  # ty: ignore[incompatible-property-override]
        # The app keeps the characteristic's own write type (Android defaults
        # to write-without-response only when that is the advertised property).
        props = set(self._write_char.properties) if self._write_char is not None else set()
        return "write-without-response" not in props

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_richmat_command(command, repeat_count, repeat_delay_ms, cancel_event)

    async def _write_richmat_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        command_factory: Callable[[], bytes] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        client, characteristic = self._gatt_client, self._write_char
        if characteristic is None:
            raise ConnectionError("Richmat MH write role is not resolved")
        if client is None:
            raise BedNotConnectedError
        generation = self._coordinator.connection_generation

        def require_link() -> None:
            if (
                not self._owns_gatt(client)
                or self._write_char is not characteristic
                or self._coordinator.connection_generation != generation
            ):
                raise BedNotConnectedError

        require_link()
        await self._write_gatt_with_retry(
            characteristic.uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
            wall_clock_pacing=True,
            characteristic=characteristic,
            expected_client=client,
            before_write=require_link,
            command_factory=command_factory,
            on_submit=on_submit,
        )
        require_link()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client = self._gatt_client
        if client is None or not self._owns_gatt(client):
            raise BedNotConnectedError
        subscription = self._subscription = object()
        generation = self._coordinator.connection_generation

        def current_subscription() -> bool:
            return (
                self._subscription is subscription
                and self._coordinator.connection_generation == generation
                and self._owns_gatt(client)
            )

        def notify(sender: Any, data: bytearray) -> None:
            if current_subscription():
                self._handle_notification(sender, data)

        try:
            for char in self._notify_chars:
                async with self._ble_lock:
                    if not current_subscription():
                        raise BedNotConnectedError
                    await client.start_notify(char, notify)
            if not current_subscription():
                raise BedNotConnectedError
        except BaseException:
            if self._subscription is subscription:
                self._subscription = None
            raise
        # The coordinator subscribes inside its connect lock, and every command
        # waits for that lock, so awaiting the session here keeps the link up
        # until the snapshot is stored and keeps user frames out of the queries.
        task = self._start_session()
        try:
            await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            # A disconnect or stop_notify abandoned the session; the link is gone.

    async def stop_notify(self) -> None:
        self._subscription = None
        self._notify_callback = None
        self._cancel_session()
        client = self._gatt_client
        if client is None:
            return
        for char in self._notify_chars:
            async with self._ble_lock:
                if not self._owns_gatt(client):
                    return
                await client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._subscription = None
        self._gatt_client = None
        self._cancel_session()

    def _start_session(self) -> asyncio.Task[None]:
        self._cancel_session()
        task = self._init_task = asyncio.get_running_loop().create_task(self._run_session_setup())
        return task

    def _cancel_session(self) -> None:
        task, self._init_task = self._init_task, None
        self._pending = None  # An abandoned session publishes nothing.
        if task is not None and not task.done():
            task.cancel()

    async def _run_session_setup(self) -> None:
        """``handleProtocol``: version query, then the version's init list.

        The replies are collected for this session and published together when
        it completes, so a reply that stops arriving removes its page again. Until
        then (and after a failed session) the stored snapshot stays in effect.
        """
        pending = self._pending = SessionFlags()
        try:
            await asyncio.sleep(INIT_DELAY_S)
            await self._write_query(TX_VERSION)
            await asyncio.sleep(INIT_DELAY_S)
            tasks = INIT_VER1 if pending.version == VER1 else INIT_VER0
            self._classifier.rx_type = "INIT"
            clock_sent = False
            for frame in tasks:
                await self._write_query(frame)
                await asyncio.sleep(INIT_TASK_SLEEP_S)
                if not clock_sent and self._pending_alarm_call_page(pending):
                    # AlarmCallFrag sends the phone clock when its page is created,
                    # even if a later reply removes the page again.
                    clock_sent = True
                    await self._send_clock()
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.debug("Richmat MH connection setup failed", exc_info=True)
            return
        finally:
            if self._pending is pending:
                self._pending = None
        self._version = pending.version
        self._call_page = pending.call_page
        self._dev = pending.dev
        self._detection = pending.detection
        self._waist = pending.waist
        self._persist_snapshot()

    def _pending_alarm_call_page(self, pending: SessionFlags) -> bool:
        """Whether the session's replies so far mount the VER1 alarm call page."""
        f = self._features
        if f is None or pending.version != VER1 or not f.alarm_call:
            return False
        if self._app_groups[self._app] != "legacy" and not pending.call_page:
            return False
        return pending.dev.get("alarm", False)

    async def _send_clock(self) -> None:
        now = dt_util.now()
        for frame in clock_frames(now.hour, now.minute, now.second):
            await self.write_command(frame, cancel_event=asyncio.Event())

    async def _write_query(self, frame: bytes) -> None:
        await self.write_command(frame, cancel_event=asyncio.Event())

    def _persist_snapshot(self) -> None:
        snapshot = self.capability_snapshot()
        if snapshot is None or snapshot == self._stored_snapshot:
            return
        self._stored_snapshot = dict(snapshot)
        self._coordinator.remember_richmat_mh_snapshot(snapshot)

    # ------------------------------------------------------------ notifications

    def _handle_notification(self, sender: Any, data: bytearray) -> None:
        uuid = getattr(sender, "uuid", None) or (self._notify_chars[0].uuid if self._notify_chars else "")
        self.forward_raw_notification(str(uuid), bytes(data))
        for event in self._classifier.feed(bytes(data)):
            self._apply(event)

    def _apply(self, event: Event) -> None:
        kind = event.kind
        if kind == "version":
            if self._pending is not None:
                self._pending.version = VER1
        elif kind == "init":
            # Bed Tech VER1 rebuilds its pages on every INIT. Dispatch the lock
            # to the page that received it before that page can disappear.
            if event.data.startswith(RX_CALLBACK_PREFIX):
                self._apply_lock(event.data[6:8], event.data[4:6])
            self._apply_init(event.data)
        elif kind == "detection_available":
            if self._pending is not None:
                self._pending.detection = True
        elif kind == "detection_started":
            self._detection_results = {}
            self.forward_controller_state_updates(
                DETECTION_KEY("running"), DETECTION_RESULTS_KEY({})
            )
        elif kind == "detection_stopped":
            self.forward_controller_state_update(DETECTION_KEY, "stopped")
        elif kind == "detection_result":
            device_type, number, code = event.extra
            stem = DETECTION_DEVICE_TYPES.get(device_type)
            if stem is not None:
                self._detection_results[f"{stem}_{number}"] = DETECTION_STATUS.get(code, code)
                self.forward_controller_state_updates(
                    DETECTION_RESULTS_KEY(dict(self._detection_results))
                )
        elif kind == "waist_init":
            if self._pending is not None:
                self._pending.waist = True
            self._apply_waist(parse_waist_init(event.data))
        elif kind == "waist":
            self._apply_waist(parse_waist_piece(event.data))
        elif kind == "motor_mode":
            self._apply_motor_mode(event.data)
        elif kind == "motor_angle":
            self._apply_angle(int(event.data, 2), event.extra[0])
        elif kind == "massage":
            # onChangeMassage: bits 6-8 are the foot slider, 9-11 the head slider.
            self._apply_intensity({"foot": int(event.data[6:9], 2), "head": int(event.data[9:12], 2)})
        elif kind == "memory_arrival":
            self._apply_memory_arrival(event.data)
        elif kind == "alarm":
            if event.data == RX_ALARM_SET_SUCCESS:
                self.forward_controller_state_update(ALARM_STATUS_KEY, "set")
            elif event.data == RX_ALARM_DEL_SUCCESS:
                self.forward_controller_state_update(ALARM_STATUS_KEY, "cancelled")
        elif kind == "snore":
            self._apply_snore(event.data)

    def _apply_init(self, rx: str) -> None:
        """``ControlFrag.onReceiverEvent`` capability flags, collected by the session.

        Replies outside a setup session (later callbacks) do not rebuild pages.
        """
        session = self._pending
        if session is None:
            return
        dev = session.dev
        multi = self._app_groups[self._app] == "revive"
        if session.version == VER1:
            # VER1 resets these five flags before every reply (snore is kept).
            for key in ("alarm", "led", "aroma", "mattress", "speech"):
                dev[key] = False
            session.call_page = True
        if rx == RX_ALARM or (multi and rx == RX_ALARM_MULTI):
            dev["alarm"] = True
        elif rx == RX_LED:
            dev["led"] = True
        elif rx == RX_AROMA:
            dev["aroma"] = True
        elif rx == RX_MATTRESS:
            dev["mattress"] = True
        elif rx == RX_SPEECH:
            dev["speech"] = True
        elif session.version != VER1 and rx.startswith(RX_SNORE_PREFIX):
            dev["snore"] = True

    def _apply_lock(self, function: str, value: str) -> None:
        """Lock switches follow ``6e 23 v 84`` (motor page) and ``6e 23 v 0a`` (light page)."""
        if function == CALLBACK_FUNCTION_LOCK and self._smart_set_lock():
            key = SMART_SET_LOCK_KEY
        elif function == CALLBACK_FUNCTION_LED and self._smart_light_lock():
            key = SMART_LIGHT_LOCK_KEY
        else:
            return
        if value == CALLBACK_LOCKED:
            self.forward_controller_state_update(key, True)
        elif value == CALLBACK_UNLOCKED:
            self.forward_controller_state_update(key, False)

    def _apply_snore(self, rx: str) -> None:
        """SnoreFrag: cancel confirmation and the ``6e 23 code 21`` callback."""
        if not self._snore_options():
            return
        if rx == RX_ALARM_DEL_SUCCESS:
            self.forward_controller_state_update(SNORE_KEY, SNORE_OFF)
        elif rx.startswith(RX_CALLBACK_PREFIX) and rx[6:8] == CALLBACK_FUNCTION_SNORE:
            code = int(rx[4:6], 16)
            if code == 0:
                self.forward_controller_state_update(SNORE_KEY, SNORE_OFF)
            elif SNORE_OPTIONS.get(code) in self._snore_options():
                self.forward_controller_state_update(SNORE_KEY, SNORE_OPTIONS[code])

    def _apply_motor_mode(self, bits: str) -> None:
        options = self.motor_mode_options
        if not options:
            return
        value = int(bits, 2)
        # onChangeMode: a LEFT/RIGHT list maps 01/10; Mode1..3 map 01/10/11.
        names = ("left", "right") if options[0] in ("left", "right") else ("mode1", "mode2", "mode3")
        index = value - 1
        if 0 <= index < len(names) and names[index] in options:
            self._motor_mode = names[index]
            self.forward_controller_state_update(MOTOR_MODE_KEY, self._motor_mode)

    def _apply_angle(self, bits: int, value: str) -> None:
        """``onChangeAngle``: clamp the reported angle into the slider's range."""
        self._measured_angles[bits] = value
        for motor, name, low, high, _offset in self._angles():
            if motor == bits:
                try:
                    angle = int(value)
                except ValueError:
                    return
                self.forward_controller_state_update(ANGLE_KEYS[name.lower()], min(max(angle, low), high))
                return

    def _apply_intensity(self, values: Mapping[str, int]) -> None:
        updates: list[StateUpdate] = []
        for zone, _name, low, high in self._intensities():
            value = min(max(values[zone], low), high)
            self._intensity[zone] = value
            updates.append(INTENSITY_KEYS[zone](value))
        if updates:
            self.forward_controller_state_updates(*updates)

    def _apply_waist(self, values: Mapping[str, Any]) -> None:
        """The waist page's bean: mode, per-side settings and alarms."""
        updates: list[StateUpdate] = []
        for reply_field, value in values.items():
            if reply_field == "mode":
                if 0 <= value < len(WAIST_MODES):
                    updates.append(WAIST_MODE_KEY(WAIST_MODES[value]))
            elif reply_field.endswith("_alarm"):
                side = reply_field.removesuffix("_alarm")
                repeat = next((n for n, c in WAIST_ALARM_REPEAT.items() if value and c == value[1]), None)
                updates += [
                    WAIST_ALARM_KEYS[side](value[0] if value else "off"),
                    WAIST_ALARM_REPEAT_KEYS[side](repeat),
                    WAIST_ALARM_INTENSITY_KEYS[side](int(value[2], 16) if value else None),
                ]
            else:
                side, name = reply_field.split("_", 1)
                # A value the dialog cannot select (e.g. pressure off) is unknown.
                option = next((o for o, v in self.waist_fields[name].items() if v == value), None)
                updates.append(_waist_setting_key(side, name)(option))
        if updates:
            self.forward_controller_state_updates(*updates)

    def _apply_memory_arrival(self, code: str) -> None:
        """MemoryCallFrag announces "has reached the <name> position"."""
        if self.route != "C":
            return
        self._arrivals += 1
        for members in self._memory_groups():
            recall = members[0]
            if recall.kind == "recall" and f"{recall.code:02x}" == code.lower():
                self.forward_controller_state_update(MEMORY_ARRIVAL_KEY, _clean_label(recall.label))
                return

    # ------------------------------------------------------------ move feedback

    def _follows_moves(self) -> bool:
        """The VER1 pages show measured angles and a recall's arrival."""
        return bool(self._angles()) or (self.route == "C" and bool(self._memory_groups()))

    def _move_feedback(self) -> object:
        return dict(self._measured_angles), self._arrivals

    def _angle_queries(self) -> tuple[tuple[bytes, ...], float]:
        """The angle queries of connection setup and the sleep after each."""
        return TX_MOTOR_ANGLES, INIT_TASK_SLEEP_S

    async def _ask_move_feedback(self) -> None:
        """Ask for the motor angles as connection setup does; replies are notifications."""
        frames, sleep_s = self._angle_queries()
        for frame in frames:
            await self._write_query(frame)
            await asyncio.sleep(sleep_s)

    async def follow_recall(self, code: int) -> None:
        """Keep the link while the bed finishes a recall or Flat it got as one frame."""
        if code != FACTORY_RESET_CODE and any(
            c.code == code
            and not c.keep_ms
            and (c.area == "memory" and c.kind == "recall" or c.area == "motor_btn" and code == FLAT_CODE)
            for c in self._controls()
        ):
            await self.follow_autonomous_move()

    # --------------------------------------------------------------- controls

    async def _release(self) -> None:
        """STOP 120 ms after the release, attempted even when cancelled."""
        await self._release_with_mode(self._legacy_mode)

    async def _release_with_mode(self, mode: int) -> None:
        """STOP in the mode the command started with, even if the select changed since."""
        await self._release_after(
            STOP_DELAY_S, lambda: self.write_command(stop_frame(mode), cancel_event=asyncio.Event())
        )

    @staticmethod
    async def _release_after(delay: float, write_stop: Callable[[], Awaitable[None]]) -> None:
        delaying = False

        async def release() -> None:
            nonlocal delaying
            delaying = True
            try:
                await asyncio.sleep(delay)
            finally:
                delaying = False
                await write_stop()

        task = asyncio.create_task(release())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
                if delaying:
                    # Skip the remaining delay; never cancel the STOP write itself.
                    task.cancel()
            except Exception:
                break
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def tap(self, code: int) -> None:
        """An app tap: one frame, then STOP 120 ms later.

        A KEEP button (VER1 Flat, Blvd Home's Back Foot Both up) repeats at its
        interval while the app holds it, so it refreshes like a held motor.
        """
        keep = next(
            (c for c in self._controls() if c.code == code and c.area != "motor" and c.keep_ms), None
        )
        if keep is not None:
            count, _ = self.motor_pulse_settings()
            await self._run_control(keep, repeat_count=count)
            return
        mode = self._legacy_mode
        try:
            await self.write_command(control_frame(code, mode))
        finally:
            await self._release_with_mode(mode)

    async def move_axis(self, key: str, direction: Literal["up", "down"]) -> None:
        """Hold an axis: KEEP repeats at the control's interval, then releases."""
        axis = next((a for a in self._axes() if a.key == key), None)
        if axis is None:
            raise NotImplementedError(f"The selected model has no '{key}' motor")
        control = axis.up if direction == "up" else axis.down
        count, _ = self.motor_pulse_settings()
        # A leased hold (#483) repeats KEEP until its lease ends.
        count = self.leased_hold_refreshes(control.keep_ms) or count
        await self._run_control(control, repeat_count=count)

    async def _run_control(self, control: Control, *, repeat_count: int) -> None:
        mode = self._legacy_mode
        try:
            await self.write_command(
                control_frame(control.code, mode),
                repeat_count=repeat_count,
                repeat_delay_ms=control.keep_ms or 100,
            )
        finally:
            await self._release_with_mode(mode)

    async def set_motor_mode(self, option: str) -> None:
        if option not in self.motor_mode_options:
            raise ValueError(f"Unsupported motor mode: {option}")
        name = {"left": "LEFT", "right": "RIGHT"}.get(option, option.capitalize())
        await self.write_command(motor_mode_frame(MOTOR_MODE_BITS[name]), cancel_event=asyncio.Event())
        self._motor_mode = option
        self.forward_controller_state_update(MOTOR_MODE_KEY, option)

    async def set_snore(self, option: str) -> None:
        """SnoreFragAdapter: the selected position's opcode, or 00 to clear."""
        if option not in self._snore_options():
            raise ValueError(f"Unsupported snore intervention option: {option}")
        code = 0 if option == SNORE_OFF else next(c for c, n in SNORE_OPTIONS.items() if n == option)
        self._classifier.expect_result("SNORE")
        await self.write_command(snore_frame(code), cancel_event=asyncio.Event())
        self.forward_controller_state_update(SNORE_KEY, option)

    async def write_light_timer(self, seconds: int, shown: int) -> None:
        """LED/button-light timeout slider: one frame, no STOP."""
        if self._light_page() is None:
            raise ValueError("The bed has not reported a light page for this model")
        await self.write_command(light_timer_frame(seconds), cancel_event=asyncio.Event())
        key = (
            LIGHT_TIMER_MINUTES_KEY
            if self._app in ("blvd_home", "thomas") and self._light_page() == "btn_led"
            else LIGHT_TIMER_KEY
        )
        self.forward_controller_state_update(key, shown)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self._light_page() is None:
            raise NotImplementedError("The bed has not reported a light page for this model")
        r, g, b = (int(v) for v in rgb_color)
        # STOP cannot interrupt this frame, so once written it is the command's.
        with command_frames_counted():
            await self.write_command(rgb_frame(r, g, b), cancel_event=asyncio.Event())

    async def set_angle(self, bits: int, angle: int) -> None:
        """MotorCallFrag: 100 ms after the slider release, one absolute target."""
        spec = next((a for a in self._angles() if a[0] == bits), None)
        if spec is None or not spec[2] <= angle <= spec[3]:
            raise ValueError("Angle is outside the selected motor's range")
        await asyncio.sleep(ANGLE_SEND_DELAY_S)
        await self.write_command(angle_frame(bits, angle), cancel_event=asyncio.Event())
        self.forward_controller_state_update(ANGLE_KEYS[spec[1].lower()], angle)
        await self.follow_autonomous_move()

    async def write_massage_intensity(self, zone: str, value: int) -> None:
        """MassageCallFrag sends both sliders' progress in one frame."""
        spec = next((i for i in self._intensities() if i[0] == zone), None)
        if spec is None or not spec[2] <= value <= spec[3]:
            raise ValueError("Massage intensity is outside the selected zone's range")
        values = {**self._intensity, zone: value}
        await self.write_command(
            massage_intensity_frame(values["head"], values["foot"]), cancel_event=asyncio.Event()
        )
        self._intensity = values
        self.forward_controller_state_update(INTENSITY_KEYS[zone], value)

    async def set_waist_mode(self, option: str) -> None:
        """WaistMattressModeActivity start (the side's mode) or stop (00)."""
        if not self._waist or option not in WAIST_MODES:
            raise ValueError(f"Unsupported waist mattress mode: {option}")
        with self.sent_state(WAIST_MODE_KEY(option)):
            await self.write_command(waist_frame(WAIST_MODE, WAIST_MODES.index(option)), cancel_event=asyncio.Event())

    async def set_waist_setting(self, side: str, field: str, option: str) -> None:
        """Waist heat, pressure and duration dialogs for the selected side."""
        options = self.waist_fields.get(field)
        if not self._waist or side not in WAIST_SIDES or options is None or option not in options:
            raise ValueError(f"Unsupported waist mattress {field}: {option}")
        command = WAIST_SIDES[side][("heat", "pressure", "duration").index(field)]
        with self.sent_state(_waist_setting_key(side, field)(option)):
            await self.write_command(waist_frame(command, options[option]), cancel_event=asyncio.Event())

    async def toggle_smart_set_lock(self) -> None:
        """MotorFrag's smart-set-lock switch: ``6e 01 M 84`` once, no STOP."""
        if not self._smart_set_lock():
            raise NotImplementedError("The selected model has no smart set lock")
        await self.write_command(control_frame(SMART_SET_LOCK_CODE), cancel_event=asyncio.Event())

    async def start_detection(self) -> None:
        await self._detection_command(TX_START_DETECTION)

    async def stop_detection(self) -> None:
        await self._detection_command(TX_STOP_DETECTION)

    async def _detection_command(self, frame: bytes) -> None:
        if not self._detection_page():
            raise NotImplementedError("The bed has not reported a detection page")
        await self._write_query(frame)

    async def _move_group(self, keys: tuple[str, ...], direction: Literal["up", "down"]) -> None:
        key = next((k for k in keys if any(a.key == k for a in self._axes())), keys[0])
        await self.move_axis(key, direction)

    async def move_head_up(self) -> None:
        await self._move_group(("head",), "up")

    async def move_head_down(self) -> None:
        await self._move_group(("head",), "down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self._move_group(("head",), "up")

    async def move_back_down(self) -> None:
        await self._move_group(("head",), "down")

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move_group(("feet",), "up")

    async def move_legs_down(self) -> None:
        await self._move_group(("feet",), "down")

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self._move_group(("feet",), "up")

    async def move_feet_down(self) -> None:
        await self._move_group(("feet",), "down")

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    @property
    def stop_keys(self) -> StopKeys | None:
        # These apps only name 47 "massage off", and none of them stops the bed with it.
        model = self.model.model_id if self.model else ""
        codes = (control.code for control in self._controls())
        return stop_keys(codes, sends_all_off=False, remote=model.removesuffix("_mattress"))

    async def _write_stop_key(self, code: int) -> None:
        await self.write_command(
            control_frame(code, self._legacy_mode), cancel_event=asyncio.Event()
        )

    @ends_position
    async def stop_all(self) -> None:
        await self.write_command(stop_frame(self._legacy_mode), cancel_event=asyncio.Event())

    async def preset_flat(self) -> None:
        flat = self._flat()
        if flat is None:
            raise NotImplementedError("The selected model has no Flat button")
        await self.tap(flat.code)
        await self.follow_recall(flat.code)

    async def _preset(self, name: str) -> None:
        preset = self._presets().get(name)
        if preset is None:
            raise NotImplementedError(f"The selected model has no {name} preset")
        await self.tap(preset[0].code)
        await self.follow_recall(preset[0].code)

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_lounge(self) -> None:
        await self._preset("lounge")

    async def preset_yoga(self) -> None:
        await self._preset("yoga")

    async def preset_memory(self, memory_num: int) -> None:
        slot = self._memory_slots().get(memory_num)
        if slot is None:
            raise NotImplementedError(f"The selected model has no memory {memory_num}")
        await self.tap(slot[0].code)
        await self.follow_recall(slot[0].code)

    async def program_memory(self, memory_num: int) -> None:
        slot = self._memory_slots().get(memory_num)
        if slot is None or slot[1] is None:
            raise NotImplementedError(f"The selected model cannot save memory {memory_num}")
        await self.tap(slot[1].code)

    async def lights_toggle(self) -> None:
        light = self._light_toggle()
        if light is None:
            raise NotImplementedError("The selected model has no light button")
        await self.tap(light.code)


def _problem_message(problem: ModelProblem | None) -> str:
    if problem == "choose_model":
        return (
            "The app resolves this Bluetooth name by asking for the model; choose the "
            "model in the protocol variant"
        )
    if problem == "no_name":
        return "The app selects the model from the Bluetooth name; choose the model explicitly"
    return "The app has no model for this Bluetooth name; choose the model explicitly"


def richmat_mh_target(controller: BedController) -> RichmatMhController:
    """The Richmat MH controller behind an entity or service target."""
    target = controller
    if not isinstance(target, RichmatMhController):
        raise TypeError("This action requires a Richmat MH app profile")
    return target


def _invoke(controller: BedController, method: str, *args: Any) -> Any:
    return getattr(richmat_mh_target(controller), method)(*args)


async def _select_legacy_command_mode(controller: BedController, option: str) -> None:
    richmat_mh_target(controller)._select_legacy_command_mode(option)


def _tap_action(code: int) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        target = richmat_mh_target(controller)
        await target.tap(code)
        await target.follow_recall(code)

    return invoke


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the controller for the app's model.

    The app's name rule picks the model unless the variant fixes it; offline
    controllers must not read the display name.
    """
    if RICHMAT_MH_APPS[ctx.bed_type] == POSH_LAVISH:
        await ctx.preload("richmat_mh.posh_lavish")
        from .posh_lavish import PoshLavishController

        return PoshLavishController(ctx.coordinator, app=POSH_LAVISH, protocol_variant=ctx.variant)
    if ctx.bed_type in RICHMAT_MH_APP_CATALOGS:
        await ctx.preload("richmat_mh.app_controller")
        from .app_controller import build_controller as build_mh_app_controller

        return await build_mh_app_controller(ctx)
    if RICHMAT_MH_APPS[ctx.bed_type] == THOMAS_APP:
        await ctx.preload("richmat_mh.thomas")
        from .thomas import ThomasController

        return ThomasController(
            ctx.coordinator, protocol_variant=ctx.variant, device_name=ctx.live_device_name,
            motor_group=ctx.data.get(THOMAS_MOTOR_GROUP),
        )
    controller_class = RichmatMhController
    if ctx.bed_type in RUF_RICHMAT_APPS:
        await ctx.preload("ruf_richmat.controller")
        from ..ruf_richmat.controller import RufRichmatController
        from ..ruf_richmat.profiles import profiles

        await ctx.coordinator.hass.async_add_executor_job(profiles, RUF_RICHMAT_APPS[ctx.bed_type])
        controller_class = RufRichmatController
    return controller_class(
        ctx.coordinator,
        app=RICHMAT_MH_APPS[ctx.bed_type],
        protocol_variant=ctx.variant,
        device_name=ctx.live_device_name,
    )
