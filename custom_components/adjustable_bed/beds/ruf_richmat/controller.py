"""Direct BLE controllers for the five explicit RUF/Richmat app catalogs."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from copy import copy
from dataclasses import replace
from functools import cached_property
from typing import TYPE_CHECKING, Any, Final, Literal

from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError
from ...alarm import AlarmRequest as SharedAlarm
from ...card import CARD_AUDIO, CARD_MASSAGE, CARD_UTILITY, CardPlacement, CardRole, CardSection
from ...codec import richmat as codec
from ...command_scheduler import (
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
    recheck_next_frame,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ..base import require_controller
from ..catalog_buttons import MUSIC_LOCK_CODE, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from ..richmat_mh.controller import (
    _ALARM_POSITIONS,
    ALARM_STATUS_KEY,
    ANGLE_KEYS,
    AXIS_LABELS,
    INTENSITY_KEYS,
    LIGHT_TIMER_KEY,
    LIGHT_TIMER_MINUTES_KEY,
    MEMORY_ARRIVAL_KEY,
    MOTOR_MODE_KEY,
    SNORE_KEY,
    SNORE_OPTIONS,
    Axis,
    Control,
    Features,
    Model,
    RichmatMhController,
    SessionFlags,
    Tap,
    _invoke,
)
from ..richmat_mh.protocol import (
    ALARM_OPTIONS,
    ANGLE_SEND_DELAY_S,
    BUFFER_RESET_LEN,
    CALLBACK_FUNCTION_SNORE,
    DATA_TABLE_LEN,
    EXTENDED_ANGLE_QUERY,
    INIT_VER0,
    INIT_VER1,
    INIT_VER2,
    MOTOR_MODE_BITS,
    RX_ALARM,
    RX_ALARM_MULTI,
    RX_AROMA,
    RX_CALLBACK_PREFIX,
    RX_DETECTION,
    RX_HEAD_DETECTION,
    RX_HEAD_ERROR,
    RX_HEAD_MASSAGE,
    RX_HEAD_MEMORY_ARRIVAL,
    RX_HEAD_MOTOR_ANGLE,
    RX_HEAD_MOTOR_MODE,
    RX_LED,
    RX_MATTRESS,
    RX_SNORE_PREFIX,
    RX_SPEECH,
    STOP_DELAY_S,
    TX_ALARM,
    TX_AROMA,
    TX_DETECTION,
    TX_EXIT_ONE_MIN,
    TX_LED,
    TX_MATTRESS,
    TX_MOTOR_ANGLES,
    TX_SNORE,
    TX_SPEECH,
    TX_VERSION,
    WAIST_SIDES,
    Classifier,
    Event,
    ResultType,
    angle_frame,
    chk_sum,
    clock_frames,
    control_frame,
    detection_event,
    finalize,
    massage_intensity_frame,
    mattress_frame,
    motor_mode_frame,
    reported_version,
    stop_frame,
    waist_reply_pieces,
)
from . import wsilver
from .profiles import Field, fields, legacy_command_modes, profiles
from .protocol import AlarmRequest

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator

VER2 = "0002"
MUSIC_QUERY = codec.function(1, action="deviceFunctionItemCheckMusic")


def _map(value: Field) -> dict[str, Field]:
    return value if isinstance(value, dict) else {}


def _ints(value: Field) -> tuple[int, ...]:
    return tuple(int(str(v), 16) for v in value) if isinstance(value, list) else ()


def _feature(app: str, model: str, key: str) -> Field:
    return fields(app, model.removesuffix("_mattress")).get(key)


def _entity_map(app: str, model: str, name: str, extended: bool = False) -> dict[str, Field]:
    return _map(_feature(app, model, name + ("2" if extended else "")))


def _alarm_entries(alarm_map: dict[str, Field]) -> tuple[tuple[str | None, int], ...]:
    return tuple(
        (str(e.get("name")) if e.get("name") else None, int(str(e["code"]), 16))
        for value in alarm_map.values()
        for item in (value if isinstance(value, list) else [value])
        if (e := _map(item)).get("code") and re.fullmatch("[0-9a-fA-F]{2}", str(e["code"]))
    )


def load_app_model(app: str, model_id: str) -> Model | None:
    """Read one app's own bindings; a normal mattress is an explicit setup choice."""
    base_id = model_id.removesuffix("_mattress")
    row = profiles(app).get(base_id)
    if row is None or (
        model_id != base_id and app not in ("wsilver2", "americanstar", "tx")
    ):
        return None
    f = row["fields"]
    alarm_call = _alarm_entries(_map(f.get("alarmMap")))
    feature = Features(
        bool(f.get("hasLed")),
        bool(f.get("hasBtnLed")),
        bool(f.get("hasAroma")),
        bool(f.get("hasSnore")),
        bool(f.get("hasMusic")),
        bool(f.get("hasSleep")),
        str(f["sleepType"]) if f.get("sleepType") else None,
        bool(f.get("hasSpeech")),
        bool(f.get("hasSmartSetLock")),
        bool(f.get("hasSmartLightLock")),
        bool(f.get("isNewAlarm", f.get("newAlarm"))),
        _ints(f.get("alarmList")),
        _ints(f.get("snoreList")),
        alarm_call,
        (),
        (),
        (),
        bool(f.get("motorMap")),
    )
    return Model(app, model_id, tuple(Control(*c) for c in row["controls"]), feature)


MUSIC_STATUS: Final = StateKey[str]("ruf_richmat_music_status")
MUSIC_VALUES: Final = StateKey[dict[str, object]]("ruf_richmat_music_values")
USB_MUSIC: Final = StateKey[bool | None]("wsilver_usb_music")
CALENDAR_ALARMS: Final = StateKey[dict[int, dict[str, int]]]("ruf_richmat_calendar_alarms")
CALENDAR_ALARM_COUNT: Final = StateKey[int]("ruf_richmat_calendar_alarm_count")
CALL_ALARM_RESULTS: Final = StateKey[dict[int, str]]("wsilver_call_alarm_results")
ANGLE_RANGES: Final = StateKey[dict[int, tuple[int, int]]]("wsilver_angle_ranges")
WSILVER_SNAPSHOT_POLICY: Final = CapabilitySnapshotPolicy(
    reconcile_on_persistent_link=True, include_temporary_links=True,
)


def _mattress_alarm_key(side: str) -> StateKey[str | None]:
    return StateKey[str | None](f"ruf_richmat_mattress_{side}_alarm")


def _mattress_setting_key(side: str, setting: str) -> StateKey[str | None]:
    return StateKey[str | None](f"ruf_richmat_mattress_{side}_{setting}")


_WSILVER_RECORD_HEADS: Final = (
    "6e90", "6e07", "6e09", "6e20", "5e01", "5e02", "5e03", "5e1a", "5e1b",
    RX_LED, RX_AROMA, RX_SPEECH, RX_SNORE_PREFIX, RX_CALLBACK_PREFIX,
)


def _wsilver_record_boundary(tail: str) -> bool:
    return tail.startswith(_WSILVER_RECORD_HEADS) or any(
        head.startswith(tail) for head in _WSILVER_RECORD_HEADS
    )


def _wsilver_mattress_reply_size(buf: str, alarm_size: int) -> int | None:
    """Size of a short mattress setting or a longer alarm readback, in hex digits."""
    if len(buf) < 10 or buf[4:6] != "0b":
        return 10
    short = chk_sum(buf[:10])
    long = len(buf) >= alarm_size and chk_sum(buf[:alarm_size])
    if short and long:
        short_boundary = _wsilver_record_boundary(buf[10:])
        long_boundary = _wsilver_record_boundary(buf[alarm_size:])
        if short_boundary == long_boundary:
            return None
        return 10 if short_boundary else alarm_size
    if long:
        return alarm_size
    if short or buf.startswith(_WSILVER_RECORD_HEADS, 10):
        return 10
    # Five bytes without a valid short checksum can still start an alarm report.
    return alarm_size


def _wsilver_diagnostic_size(buf: str) -> int | None:
    """Find a verified diagnostic boundary within its supported length range."""
    boundaries = [
        end for end in range(10, min(DATA_TABLE_LEN, len(buf) - 9), 2)
        if buf.startswith(_WSILVER_RECORD_HEADS, end) and chk_sum(buf[:end])
    ]
    if boundaries:
        # The checksum can also validate the concatenation when a frame ends
        # in zero. Multiple plausible splits leave the length unknown.
        return boundaries[0] if len(boundaries) == 1 else None
    return len(buf) if 10 <= len(buf) < DATA_TABLE_LEN and chk_sum(buf) else 10


class _UsbModeAlreadySet(Exception):
    """The receiver already reports the requested USB music mode."""


class AppClassifier(Classifier):
    """The app-specific additions to the legacy classifier, with bounded input guards."""

    def __init__(self, app: str) -> None:
        super().__init__("revive", extended_versions=app == "ruf")
        self.app = app
        self.music = False
        self.diagnostics_enabled = False
        self._countdown_intent: dict[int, int] = {}
        self._receipts: dict[tuple[int, int], Literal["alarm", "snore", "ambiguous"]] = {}

    def expect_result(self, kind: ResultType) -> None:
        if self.app == "wsilver2" and kind == "SNORE":
            # Anti-snore shares the slot-one countdown cancel receipt.
            self._expect_receipt((1, 2), "snore")
        else:
            super().expect_result(kind)

    def expect_countdown(self, slot: int, *, enabled: bool) -> None:
        """Track the latest setting and any distinct outcomes still in flight."""
        outcome = 1 if enabled else 2
        self._countdown_intent[slot] = outcome
        self._expect_receipt((slot, outcome), "alarm")

    def _expect_receipt(self, key: tuple[int, int], kind: Literal["alarm", "snore"]) -> None:
        self._receipts[key] = "ambiguous" if key in self._receipts else kind

    def _wsilver_receipt(self, frame: str) -> Event | None:
        slot, outcome = bytes.fromhex(frame)[2:4]
        key = (slot, outcome)
        kind = self._receipts.get(key)
        # There is no request ID to resolve overlapping identical receipts.
        # A notification cannot make this key unique again on this link.
        if kind is None or kind == "ambiguous":
            return None
        del self._receipts[key]
        if kind == "snore" or self._countdown_intent[slot] == outcome:
            return Event(kind, frame)
        return None

    def feed(self, data: bytes) -> list[Event]:
        if self.app == "wsilver2":
            return self._feed_wsilver(data)
        if self.app == "ruf":
            if self.buffer and self._is_complete_ruf_feedback(data.hex()):
                self.buffer = ""
            return super().feed(data)
        buf = self.buffer + data.hex()
        if self.app in ("bailey2", "americanstar"):
            if version := reported_version(buf):
                self.buffer = ""
                return [Event("version", version)]
            # The app's 0002 init never sets INIT, so it keeps this reply buffered and
            # misses every extended reply behind it. Consume it as an init reply.
            if self.rx_type == "NONE" and buf in (RX_ALARM, RX_ALARM_MULTI):
                self.buffer = ""
                return [Event("init", buf)]
        if buf.startswith("6e90b") or (self.music and buf.startswith("6e90d")):
            self.music = True
            self.buffer = ""
            return [Event("music", buf[i : i + 10]) for i in range(0, len(buf) - 9, 10)]
        if buf.startswith("6e20"):
            # 6e20 uses the declared whole-frame length; never read a partial header.
            if len(buf) < 6:
                self.buffer = buf
                return []
            size = int(buf[4:6], 16)
            if len(buf) < size * 2:
                self.buffer = buf
                return []
            self.buffer = ""
            frame = bytes.fromhex(buf)
            if len(frame) != size or size < 8:
                return []
            return [Event("extended", buf)]
        return super().feed(data)

    def _feed_wsilver(self, data: bytes) -> list[Event]:
        """Frame the replies with known boundaries before dispatching their callbacks."""
        incoming = data.hex()
        # A recognized fresh header can replace an abandoned fragment. A
        # payload or checksum byte equal to 5e or 6e can also be a continuation.
        if incoming.startswith(_WSILVER_RECORD_HEADS) and (
            len(incoming) >= 10 or self.buffer in ("6e", "5e")
        ):
            self.buffer = ""
        buf = self.buffer + incoming
        self.buffer = ""
        events: list[Event] = []
        while buf:
            event = None
            if buf.startswith("6e9000"):
                end = next((i for i in range(8, len(buf), 2) if buf[i:i + 2] == "ff"), None)
                if end is None:
                    self.buffer = buf if len(buf) < DATA_TABLE_LEN else ""
                    break
                size = end + 2
                if version := reported_version(buf[:size]):
                    event = Event("version", version)
            elif buf.startswith("6e20"):
                size = int(buf[4:6], 16) * 2 if len(buf) >= 6 else 16
                if size < 16:
                    break
                if len(buf) >= size:
                    event = Event("extended", buf[:size])
            elif buf.startswith("5e1a"):
                size = 56
                if len(buf) >= size and buf[6:8] == "01" and chk_sum(buf[:size]):
                    events.append(Event("init", RX_MATTRESS))
                    event = Event("mattress_init", buf[:size])
            elif buf.startswith("5e1b"):
                size = 62
                if len(buf) >= size and buf[6:8] == "01" and chk_sum(buf[:size]):
                    event = Event("waist_init", buf[:size])
            elif buf.startswith(("5e01", "5e02", "5e03")):
                waist = buf.startswith("5e03")
                boundary = _wsilver_mattress_reply_size(buf, 18 if waist else 16)
                if boundary is None:
                    break
                size = boundary
                if len(buf) >= size and chk_sum(buf[:size]):
                    event = Event("waist" if waist else "mattress", buf[:size])
            elif buf.startswith("6e09"):
                size = 10
                if buf[:size] in (RX_ALARM, RX_ALARM_MULTI):
                    event = Event("init", buf[:size])
            elif buf.startswith("6e07"):
                size = 10
                if len(buf) < size:
                    if self._receipts:
                        self.buffer = buf
                    break
                if chk_sum(buf[:size]):
                    event = self._wsilver_receipt(buf[:size])
            elif buf.startswith("6e90b") or (self.music and buf.startswith("6e90d")):
                size = 10
                if len(buf) >= size:
                    self.music = True
                    event = Event("music", buf[:size])
            elif buf.startswith((RX_LED, RX_AROMA, RX_SPEECH, RX_SNORE_PREFIX, RX_CALLBACK_PREFIX)):
                size = 10
                if len(buf) >= size and chk_sum(buf[:size]):
                    event = Event("init", buf[:size])
            elif buf.startswith(RX_HEAD_DETECTION) and (
                self.diagnostics_enabled or self.rx_type == "INIT"
            ):
                boundary = _wsilver_diagnostic_size(buf)
                if boundary is None:
                    break
                size = boundary
                if len(buf) >= size and chk_sum(buf[:size]):
                    event = detection_event(buf[:size])
                    self.diagnostics_enabled |= event.kind == "detection_available"
                elif len(buf) < DATA_TABLE_LEN:
                    self.buffer = buf
                    break
            elif buf.startswith((
                RX_HEAD_MOTOR_MODE, RX_HEAD_MOTOR_ANGLE, RX_HEAD_MASSAGE,
                RX_HEAD_MEMORY_ARRIVAL, RX_HEAD_ERROR,
            )):
                size = 10
                if len(buf) >= size:
                    events.extend(super().feed(bytes.fromhex(buf[:size])))
            else:
                received = super().feed(bytes.fromhex(buf))
                if len(self.buffer) > BUFFER_RESET_LEN:
                    self.buffer = ""
                events.extend(received)
                break
            if len(buf) < size:
                self.buffer = buf
                break
            if event is not None:
                events.append(event)
            buf = buf[size:]
        return events

    def _is_complete_ruf_feedback(self, notification: str) -> bool:
        """Keep a fresh feedback frame separate so its own checksum is checked."""
        if notification.startswith(RX_HEAD_DETECTION):
            return 10 <= len(notification) < DATA_TABLE_LEN
        if notification.startswith("5e1b"):
            return len(notification) == 62
        if notification.startswith("5e03"):
            pieces = waist_reply_pieces(notification)
            return bool(pieces) and all(piece.startswith("5e03") for piece in pieces)
        return False

    def _bed(self, buf: str) -> None:
        if self.app != "ruf":
            super()._bed(buf)
        elif buf.startswith("6e20"):
            self._ruf_extended(buf)
        elif buf.startswith(RX_HEAD_DETECTION):
            # The capability can arrive late. Exact capability and checksummed
            # feedback survive independent changes to the legacy receive type.
            if 10 <= len(buf) < DATA_TABLE_LEN:
                if chk_sum(buf):
                    self.diagnostics_enabled |= buf == RX_DETECTION
                    if self.diagnostics_enabled:
                        self.events.append(detection_event(buf))
                self._done(reset_type=False)
        elif buf.startswith(("6e90b", "6e90d")):
            self._ruf_music(buf)
        elif self.rx_type in ("NONE", "MUSIC") and buf in (RX_ALARM, RX_ALARM_MULTI):
            # The alarm query reply can arrive after another startup report.
            self.events.append(Event("init", buf))
            self._done(reset_type=False)
        elif self.rx_type == "MUSIC" and len(buf) >= 10:
            self._done(reset_type=False)
        else:
            super()._bed(buf)

    def _ruf_music(self, buf: str) -> None:
        if len(buf) >= 10 and buf.startswith("6e90b"):
            self.rx_type = "MUSIC"
        if self.rx_type == "MUSIC":
            for offset in range(0, len(buf) - 9, 10):
                frame = buf[offset : offset + 10]
                if frame.startswith(("6e90b", "6e90d1", "6e90d2")):
                    self.events.append(Event("music", frame))
        # These packets carry whole samples. A short tail must not consume
        # bytes from a later notification.
        self._done(reset_type=False)

    def _ruf_extended(self, buf: str) -> None:
        if len(buf) < 10:
            return
        device, kind = buf[6:8], buf[8:10]
        minimum = {
            ("01", "03"): 18,
            ("01", "04"): 14,
        }.get((device, kind), 10)
        if device == "0b":
            minimum = 16
        elif (device, kind) == ("05", "01"):
            if len(buf) < 12:
                return
            if buf[10:12] in ("02", "03"):
                minimum = 24
        if len(buf) < minimum:
            return
        resets_type = device in ("02", "0b") or (device == "01" and kind in ("03", "04", "05"))
        self.events.append(Event("extended", buf))
        self._done(reset_type=resets_type)


def waist_init(frame: str, *, positional: bool = False) -> dict[str, int]:
    """Warmth routes by its keys; pressure and duration retain their reported keys."""
    raw = bytes.fromhex(frame)
    values: dict[str, int] = {"mode": raw[5]}
    keys = {
        2: "left_heat",
        3: "right_heat",
        4: "both_heat",
        5: "left_pressure",
        6: "right_pressure",
        7: "both_pressure",
        8: "left_duration",
        9: "right_duration",
        10: "both_duration",
    }
    for offset in range(6, 24, 2):
        code = raw[offset]
        if positional:
            if offset < 12 and code not in (2, 3, 4):
                continue
            if offset >= 12:
                side = tuple(WAIST_SIDES)[((offset - 12) // 2) % 3]
                if code not in WAIST_SIDES[side][:3]:
                    continue
        if key := keys.get(code):
            values[key] = raw[offset + 1]
    return values


class RufRichmatController(RichmatMhController):
    """One physical receiver, explicit app/model, and response-gated extra controls."""

    _app_groups = dict.fromkeys(("ruf", "wsilver2", "americanstar", "bailey2", "tx"), "revive")
    normal_requires_legacy_version = True

    @property
    def normal_settings(self) -> dict[str, tuple[int, dict[str, int]]]:
        from .protocol import NORMAL_SETTINGS

        if self._app == "wsilver2":
            return {**NORMAL_SETTINGS, "mode": (5, {**NORMAL_SETTINGS["mode"][1], "lumbar": 5})}
        return NORMAL_SETTINGS

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app: str,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        super().__init__(
            coordinator, app=app, protocol_variant=protocol_variant, device_name=device_name
        )
        self._esrn_alarm_mode = app == "wsilver2" and self._base_model == "esrn"
        if app == "wsilver2":
            # Interrupting a preset repeats a motor key at the app's KEEP cadence.
            self.tap_repeat_s = wsilver.KEEP_MS / 1000
            self.motor_release_s = STOP_DELAY_S
            options = dict(wsilver.ADDITIONAL_ALARM_OPTIONS)
            if self._esrn_alarm_mode:
                options[wsilver.ALARM_MODE_CODE] = wsilver.ALARM_MODE
            self._alarm_options = {**ALARM_OPTIONS, **options}
            self._alarm_option_codes = {option: code for code, option in self._alarm_options.items()}
            self._alarm_positions = {**_ALARM_POSITIONS, **{option: option for option in options.values()}}
        self._classifier = AppClassifier(app)
        self._ruf_notification_client: BleakClient | None = None
        self._normal_selected = bool(protocol_variant and protocol_variant.endswith("_mattress"))
        if self._stored_snapshot.get("app") != app:
            self._stored_snapshot = {}
            self._version, self._call_page = "0000", False
            self._dev, self._waist, self._detection = {}, False, False
        self._normal_ready = (
            bool(self._stored_snapshot.get("normal_ready")) and self._normal_selected
        )
        self._normal_snapshot = self._normal_ready
        self._normal_values: dict[tuple[int, int], int] = {}
        self._ranges: dict[int, tuple[int, int]] = {}
        self._version_reply = asyncio.Event()
        self._early_events: list[Event] | None = None
        self._late_setup: asyncio.Task[None] | None = None
        self._late_setup_version: str | None = None
        self._late_queries_incomplete = False
        self._late_version_repeated = False
        self._capability_session: tuple[int, SessionFlags] | None = None
        self._usb_music_on: bool | None = None
        self._usb_music_revision = 0
        self._calendar_alarms: dict[int, dict[str, int]] = {}
        self._call_alarm_results: dict[int, str] = {}
        self._music_values: dict[str, object] = {}

    def capability_snapshot(self):
        snapshot = super().capability_snapshot()
        if snapshot is not None:
            snapshot.update(app=self._app, normal_ready=self._has_normal_mattress)
        return snapshot

    @property
    def _has_normal_mattress(self) -> bool:
        # Preserve the last confirmed mattress layout while offline (like
        # _version and _dev); live commands and replies still require _normal_ready.
        if self._app == "wsilver2" and self._gatt_client is None:
            return self._normal_ready or self._normal_snapshot
        return self._normal_ready

    @property
    def controller_entity_discovery_complete(self) -> bool:
        # Keep the last confirmed offline capabilities authoritative while
        # initial setup is still probing a new connection.
        return self._app != "wsilver2" or not (
            self._pending is not None and self._capability_session is None
        )

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        return WSILVER_SNAPSHOT_POLICY if self._app == "wsilver2" else None

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self._app == "wsilver2"

    @property
    def has_dynamic_buttons(self) -> bool:
        # A speech or version reply can change the button layout after setup.
        return self._app == "wsilver2"

    @property
    def route(self) -> str:
        if self._app == "ruf":
            return "L"
        version, call_page = self._version, self._call_page
        if self._app == "wsilver2":
            if self._pending is not None:
                version, call_page = self._pending.version, self._pending.call_page
            if version == VER2:
                return "D" if self._base_model in wsilver.SHORT_MODELS else "L"
            if version == "0001" and call_page and self.model and any(c.route == "C" for c in self.model.controls):
                return "C"
            return "L"
        if version == VER2 and call_page:
            return (
                "D"
                if self.model
                and self.model.model_id.removesuffix("_mattress") in ("2i", "3i", "4i")
                else "C"
            )
        return "C" if version == "0001" and call_page else "L"

    @property
    def _base_model(self) -> str:
        return self.model.model_id.removesuffix("_mattress") if self.model else ""

    @property
    def _model_has_call_alarm(self) -> bool:
        return bool(self.model and any(
            _feature(self._app, self._base_model, key) for key in ("alarmMap", "alarmMap2")
        ))

    def _call_alarm_entries(self, version: str) -> tuple[tuple[str | None, int], ...]:
        if not self.model:
            return ()
        extended = version == VER2 and self._base_model in wsilver.SHORT_MODELS
        return _alarm_entries(_entity_map(self._app, self._base_model, "alarmMap", extended))

    def _controls(self) -> tuple[Control, ...]:
        if self.model is None:
            return ()
        route = self.route
        controls = tuple(c for c in self.model.controls if c.route == route)
        if self._app != "wsilver2":
            return controls
        if route == "L" and self._base_model in wsilver.MUSIC_LOCK_MODELS:
            # The signed D9 tap has no dedicated result or established effect.
            controls = tuple(
                c for c in controls
                if not (c.code == MUSIC_LOCK_CODE and c.kind == "press" and not c.keep_ms)
            )
        dev = self._pending.dev if self._pending is not None else self._dev
        if dev.get("speech"):
            input_route = "T" if route == "D" else "S"
            used = {c.code for c in controls}
            controls += tuple(
                c._replace(route=route) for c in self.model.controls
                if c.route == input_route and c.code not in used
            )
        return tuple(c._replace(keep_ms=wsilver.KEEP_MS) if c.keep_ms else c for c in controls)

    def _legacy_command_mode_table(self, model_id: str) -> Mapping[str, int]:
        return legacy_command_modes(self._app, model_id)

    def _axes(self) -> tuple[Axis, ...]:
        pairs: dict[str, dict[str, Control]] = {}
        for c in self._controls():
            if c.area == "motor":
                pairs.setdefault(c.group, {})[c.kind] = c
        axes = []
        for group, pair in pairs.items():
            if "up" not in pair or "down" not in pair:
                continue
            key = re.sub(r"[^a-z0-9]+", "_", group.lower()).strip("_")
            key = {
                "back": "head",
                "foot": "feet",
                "back_foot_both": "head_feet",
                "head_foot_both": "head_feet",
                # Bailey's catalog labels the motor 6 group (codes 115/116) "115".
                "115": "motor6",
            }.get(key, key)
            # Every catalog motor group has a named cover; covers carry no placeholder.
            translation = {
                "head": "back",
                "feet": "feet",
                "pillow": "pillow",
                "lumbar": "lumbar",
                "lumbar1": "lumbar",
                "lumbar2": "richmat_mh_lumbar_2",
                "head_feet": "head_feet",
                "motor3": "motor_3",
                "motor4": "motor_4",
                "motor5": "richmat_mh_motor_5",
                "motor6": "richmat_mh_motor_6",
                "pillow_lumbar_both": "richmat_mh_pillow_lumbar",
                "pillow_lumbar_both_tilt": "tilt",
                "tilt": "tilt",
                "all_motor": "all_motors",
                "lift": "ruf_richmat_lift",
            }[key]
            if key in ("pillow", "lumbar"):
                # Some remotes have the other one's tab here.
                translation = AXIS_LABELS[pair["up"].label.lower()]
            axes.append(Axis(key, translation, pair["up"], pair["down"]))
        return tuple(axes)

    @property
    def _features(self) -> Features | None:
        result = super()._features
        if result and self.route == "D":
            return result._replace(alarm_call=_alarm_entries(self._map("alarmMap")))
        return result

    def _map(self, name: str) -> dict[str, Field]:
        return (
            _entity_map(self._app, self.model.model_id, name, self.route == "D")
            if self.model
            else {}
        )

    @property
    def motor_mode_options(self) -> tuple[str, ...]:
        if self.route == "L" or not self.model:
            return ()
        modes = _map(_feature(self._app, self.model.model_id, "motorModeMap"))
        values = modes.get("20" if self.route == "D" else "2")
        names = {"01": "mode1", "02": "mode2", "03": "mode3", "11": "left", "12": "right"}
        return (
            tuple(names[str(v)] for v in values if str(v) in names)
            if isinstance(values, list)
            else ()
        )

    def _angles(self) -> tuple[tuple[int, str, int, int, int], ...]:
        if self.route == "L":
            return ()
        rows = []
        for value in self._map("motorMap").values():
            e = _map(value)
            r = _map(e.get("angleRange"))
            code = e.get("codeCall")
            if not r or not isinstance(code, str):
                continue
            # Legacy binToHex weights each decimal digit; the extended format uses its raw byte.
            bits = (
                int(code, 16)
                if self.route == "D"
                else sum(int(c) << i for i, c in enumerate(reversed(code)))
            )
            name = str(e.get("name", ""))
            if name.lower() not in ANGLE_KEYS:
                continue
            low, high = self._ranges.get(
                bits, (int(str(r.get("min", 0))), int(str(r.get("max", 0))))
            )
            rows.append((bits, name, low, high, int(str(r.get("offset", 0)))))
        return tuple(rows)

    def _intensities(self) -> tuple[tuple[str, str | None, int, int], ...]:
        if self.route == "L":
            return ()
        rows = []
        for value in self._map("massageMap").values():
            for item in value if isinstance(value, list) else [value]:
                e = _map(item)
                r = _map(e.get("msgRange"))
                if not r:
                    continue
                zone = {"4c": "head", "4e": "foot"}.get(str(e.get("code", "")).lower())
                if zone:
                    rows.append(
                        (
                            zone,
                            str(e.get("name", zone)),
                            int(str(r.get("min", 0))),
                            int(str(r.get("max", 0))),
                        )
                    )
        return tuple(rows)

    def _light_page(self):
        if self._app == "ruf":
            return None
        if self.route != "L":
            return "led" if self._dev.get("led") else None
        f = self._features
        if not f:
            return None
        # Each constructor's page requires the corresponding device reply.
        if f.led and self._dev.get("led"):
            return "led"
        return "btn_led" if f.btn_led and self._dev.get("led") else None

    def _snore_options(self) -> tuple[str, ...]:
        from ..richmat_mh.controller import SNORE_OPTIONS

        f = self._features
        if self.route != "L" or not f or not f.snore or not self.model:
            return ()
        if not self._dev.get("snore") and self.model.model_id.removesuffix("_mattress") not in (
            "a5rn",
            "garm",
            "afrn",
        ):
            return ()
        options = tuple(SNORE_OPTIONS[c] for c in f.snore_list if c in SNORE_OPTIONS)
        return ("off", *options) if options else ()

    async def set_snore(self, option: str) -> None:
        if self._app != "wsilver2":
            await super().set_snore(option)
            return
        if option not in self._snore_options():
            raise invalid("option_unavailable")
        code = 0 if option == "off" else next(code for code, name in SNORE_OPTIONS.items() if name == option)

        def expect_cancel() -> None:
            self._classifier.expect_result("SNORE")

        with self.sent_state(SNORE_KEY(option)):
            await self._write_richmat_command(
                codec.frame(0x6E, 0x13, self._legacy_mode, code),
                on_submit=expect_cancel if code == 0 else None,
            )

    def _smart_light_lock(self) -> bool:
        return self._app == "wsilver2" and super()._smart_light_lock()

    def _detection_page(self) -> bool:
        return self._detection and (self.route == "L" or self._app == "ruf")

    def _smart_set_lock(self) -> bool:
        return self._app != "ruf" and super()._smart_set_lock()

    def _alarm_page(self) -> bool:
        if self._app == "wsilver2" and self._version in ("0001", VER2):
            if self._esrn_alarm_mode and self._version == "0001" and self.route == "L":
                return super()._alarm_page()
            return self._silver_call_alarm()
        return self._app != "ruf" and super()._alarm_page()

    def _silver_call_alarm(self) -> bool:
        return (
            self._app == "wsilver2"
            and self._version in ("0001", VER2)
            and self._call_page
            and bool(self._dev.get("alarm"))
            and bool(self._call_alarm_entries(self._version))
        )

    def _multi_alarm(self) -> bool:
        if self._silver_call_alarm():
            return self._base_model in wsilver.THREE_SLOT_MODELS
        return super()._multi_alarm()

    @property
    def richmat_mh_alarm_positions(self) -> tuple[str, ...]:
        if not self._silver_call_alarm():
            return super().richmat_mh_alarm_positions
        if self._multi_alarm():
            return ()
        return tuple(self._alarm_options[code] for _, code in self._call_alarm_entries(self._version))

    @property
    def richmat_mh_alarm_massages(self) -> tuple[str, ...]:
        # No signed call map supplies the massage section.
        return () if self._silver_call_alarm() else super().richmat_mh_alarm_massages

    def _call_clock(self) -> bool:
        return self._silver_call_alarm()

    @property
    def supports_clock_sync(self) -> bool:
        return self._app == "wsilver2" and (self._call_clock() or self._calendar_page())

    @cached_property
    def _fixed_wsilver_actions(self) -> frozenset[str]:
        """Controls with the same meaning on every page of this model."""
        # Project the existing entity builders onto each possible layout.
        # No session data is written back to the connected controller.
        page = copy(self)
        page._pending = None
        page._normal_ready = False
        page._normal_snapshot = False
        layouts: list[set[tuple[str, str | None]]] = []
        # Any capability response can open the VER1 call page. Speech
        # separately adds commands, so check that page without it too.
        for version, call_page in (("0000", False), ("0001", False), ("0001", True), (VER2, False)):
            for speech in (False, True):
                if version == "0001" and speech and not call_page:
                    continue
                page._version = version
                page._call_page = call_page
                page._dev = {"speech": speech}
                keys: set[tuple[str, str | None]] = {
                    (f"button:{spec.key}", spec.name) for spec in page.controller_button_specs
                    if spec.key_code is not None
                }
                if page._flat():
                    keys.add(("button:preset_flat", None))
                if page.supports_light_toggle_control:
                    keys.add(("button:toggle_light", None))
                keys.update((f"button:preset_{name}", None) for name in page._presets())
                for slot, name in enumerate(page.memory_slot_names, 1):
                    # The default name and a literal "Memory 1" mean the
                    # same slot. "Reading" on another page does not.
                    name = name or f"Memory {slot}"
                    keys.add((f"button:preset_memory_{slot}", name))
                    if page.is_memory_slot_programmable(slot):
                        keys.add((f"button:program_memory_{slot}", name))
                for spec in page.motor_control_specs:
                    keys.add((f"motor:{spec.key}:up", spec.translation_key))
                    if not spec.opens_only:
                        keys.add((f"motor:{spec.key}:down", spec.translation_key))
                layouts.append(keys)
        return frozenset(key for key, _ in set.intersection(*layouts))

    def memory_slot_requires_live(self, slot: int, *, saving: bool) -> bool:
        if self._app != "wsilver2":
            return super().memory_slot_requires_live(slot, saving=saving)
        action = "program" if saving else "preset"
        return self.command_capabilities_require_live(f"button:{action}_memory_{slot}")

    def motor_press_requires_live(self, motor: str, direction: str) -> bool:
        if self._app != "wsilver2":
            return super().motor_press_requires_live(motor, direction)
        return self.command_capabilities_require_live(f"motor:{motor}:{direction}")

    @property
    def timed_move_owns_release(self) -> bool:
        return self._app == "wsilver2"

    def command_capabilities_require_live(self, action: str) -> bool:
        if action == "alarm":
            return self.alarm_capability_requires_live
        if self._app == "wsilver2" and (action.startswith(("button:", "motor:")) or action in ("memory", "hold")):
            if action == "button:wsilver_toggle_light_lock" or (
                self.model and any(
                    c.route == "B" and action == f"button:richmat_mh_{c.code:02x}"
                    for c in self.model.controls
                )
            ):
                return True
            if action.startswith("motor:ruf_richmat_mattress_"):
                return True
            # A sequential pair can press a fixed key, even on a model
            # whose version report changes other parts of the layout.
            return bool(
                self.model and any(c.route in ("C", "D", "S", "T") for c in self.model.controls)
            ) and action not in self._fixed_wsilver_actions
        if self._app == "wsilver2" and action in ("richmat_mh_aroma", "richmat_mh_light_color"):
            return True
        # The calendar clock is model-defined. The call-page clock depends on
        # both the version and the alarm capability of this session.
        return action == "clock" and self._app == "wsilver2" and self._model_has_call_alarm

    @property
    def command_capability_session(self) -> object | None:
        session = self._capability_session
        if session is not None and session[0] == self._coordinator.ready_connection_generation:
            return session
        return None

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise NotImplementedError
        now = dt_util.now()
        client, generation = self._gatt_client, self._coordinator.connection_generation
        if self._call_clock():
            for frame in clock_frames(now.hour, now.minute, now.second):
                self._require_wsilver_link(client, generation)
                await self.write_command(frame)
        else:
            from .protocol import calendar_clock

            first, second = calendar_clock(now)
            await self.write_command(first)
            await asyncio.sleep(0.2)
            self._require_wsilver_link(client, generation)
            await self.write_command(second)

    def _require_wsilver_link(self, client: BleakClient | None, generation: int) -> None:
        if client is None or not self._owns_gatt(client) or self._coordinator.connection_generation != generation:
            raise BedNotConnectedError

    async def _write_countdown(
        self, frames: Sequence[bytes], sleep_s: float, *, slot: int, enabled: bool,
    ) -> None:
        if self._app != "wsilver2":
            await super()._write_countdown(frames, sleep_s, slot=slot, enabled=enabled)
            return
        classifier = self._classifier
        assert isinstance(classifier, AppClassifier)
        await self._write_wsilver_sequence(
            frames, sleep_s, on_last_submit=lambda: classifier.expect_countdown(slot, enabled=enabled),
        )

    async def _write_sequence(self, frames: Sequence[bytes], sleep_s: float) -> None:
        if self._app == "wsilver2":
            await self._write_wsilver_sequence(frames, sleep_s)
        else:
            await super()._write_sequence(frames, sleep_s)

    async def _write_wsilver_sequence(
        self, frames: Sequence[bytes], sleep_s: float, *, on_last_submit: Callable[[], None] | None = None,
    ) -> None:
        client, generation = self._gatt_client, self._coordinator.connection_generation
        for index, frame in enumerate(frames):
            if index:
                await asyncio.sleep(sleep_s)
            self._require_wsilver_link(client, generation)
            if on_last_submit is not None and index == len(frames) - 1:
                await self._write_richmat_command(frame, cancel_event=asyncio.Event(), on_submit=on_last_submit)
            else:
                await self.write_command(frame, cancel_event=asyncio.Event())

    def _silver_usb_control(self) -> Control | None:
        if self._app != "wsilver2" or self._base_model not in wsilver.USB_MODELS:
            return None
        return next((c for c in self._controls() if c.code == wsilver.USB_CODE), None)

    def _taps(self) -> tuple[Tap, ...]:
        taps = super()._taps()
        hidden = {wsilver.USB_CODE} if self._silver_usb_control() else set()
        if self._silver_combined_up():
            hidden.add(0x29)
        return tuple(tap for tap in taps if tap.code not in hidden)

    def _silver_combined_up(self) -> Control | None:
        if self._app != "wsilver2" or (self._base_model, self.route) not in (("4i", "D"), ("elrn", "L")):
            return None
        return next((row for row in self._controls() if row.code == 0x29), None)

    async def move_axis(self, key: str, direction: Literal["up", "down"]) -> None:
        # A paired press can span the two-way and up-only layouts. Resolve
        # the command against this side's current version at dispatch.
        if key != "head_feet" or (control := self._silver_combined_up()) is None:
            await super().move_axis(key, direction)
            return
        if direction != "up":
            raise invalid("option_unavailable")
        count = self.leased_hold_refreshes(control.keep_ms) or self._coordinator.motor_pulse_count
        await self._run_control(control, repeat_count=count)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        if self._app != "wsilver2":
            return specs
        if self._smart_light_lock():
            specs = (*specs, ControllerButtonSpec(
                "wsilver_toggle_light_lock",
                "Toggle under-bed light lock",
                lambda ctrl: _invoke(ctrl, "toggle_light_lock"),
                icon="mdi:lock-outline",
                cancel_movement=False,
            ))
        names = {code: name for _, name, code in wsilver.SPECIAL_TAPS.get(self._base_model, ())}
        if not names:
            return specs
        # The shared audio naming is opcode-based. These two surfaces give
        # the same opcodes to their swing widgets instead.
        return unique_buttons(tuple(
            catalog_button(
                spec.key, names[spec.key_code], spec.press_fn, key_code=spec.key_code,
            ) if spec.key_code in names else spec
            for spec in specs
        ))

    async def toggle_light_lock(self) -> None:
        if not self._smart_light_lock():
            raise invalid("option_unavailable")
        await self.write_command(control_frame(0xC0))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self._app == "wsilver2" and self._light_page() == "btn_led":
            rgb_color = wsilver.BUTTON_LIGHT_COLORS.get(rgb_color, rgb_color)
        await super().set_light_color(rgb_color)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = super().controller_switch_specs
        if not self._silver_usb_control():
            return specs
        return (*specs, ControllerSwitchSpec(
            str(USB_MUSIC),
            str(USB_MUSIC),
            lambda ctrl, on: require_controller(ctrl, RufRichmatController).set_usb_music(on),
            USB_MUSIC,
            icon="mdi:usb",
            card=CARD_AUDIO,
            entity_registry_enabled_default=False,
        ))

    def _show_usb_music(self, on: bool | None) -> None:
        self._usb_music_revision += 1
        self._usb_music_on = on
        self.forward_controller_state_updates(USB_MUSIC(on))

    async def set_usb_music(self, on: bool) -> None:
        control = self._silver_usb_control()
        if control is None:
            raise invalid("option_unavailable")
        revision: int | None = None

        def check_mode() -> None:
            nonlocal revision
            if self._usb_music_on is None:
                note_frame_skipped()
                raise invalid("wsilver_usb_music_unknown")
            if self._usb_music_on == on:
                raise _UsbModeAlreadySet
            revision = self._usb_music_revision

        try:
            await self._run_legacy_control(
                control, 1, self._legacy_mode if control.route == "L" else 0,
                wsilver.ONCE_END_S, check_press=check_mode,
            )
        except _UsbModeAlreadySet:
            return
        except (Exception, asyncio.CancelledError):
            if revision == self._usb_music_revision:
                self._show_usb_music(None)
            raise
        if revision == self._usb_music_revision:
            self._show_usb_music(None if self._coordinator.cancel_command.is_set() else on)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = super().controller_number_specs
        if self._light_page() != "btn_led":
            return specs
        return tuple(s for s in specs if s.key != LIGHT_TIMER_KEY) + (
            ControllerNumberSpec(
                LIGHT_TIMER_MINUTES_KEY,
                LIGHT_TIMER_MINUTES_KEY,
                LIGHT_TIMER_MINUTES_KEY,
                0,
                15,
                1,
                lambda ctrl, v: _invoke(ctrl, "write_light_timer", int(v) * 60, int(v)),
                native_unit_of_measurement="min",
                card=CardPlacement(CardSection.LIGHTING, CardRole.TIMER_MINUTES),
            ),
        )

    def _press_controls(self) -> tuple[Control, ...]:
        controls = self._controls()
        if self._app == "wsilver2" and self._light_page() == "btn_led" and self.model:
            controls += tuple(c._replace(route="L") for c in self.model.controls if c.route == "B")
        return controls

    async def tap(self, code: int) -> None:
        control = next((c for c in self._press_controls() if c.code == code), None)
        if control is None:
            raise ValueError("This command is not on the selected app/model page")
        count = self._coordinator.motor_pulse_count if control.keep_ms else 1
        await self._run_control(control, repeat_count=count)

    async def _run_control(self, control: Control, *, repeat_count: int) -> None:
        bailey_once = self._app == "bailey2" and not control.keep_ms
        modes = self._legacy_command_modes if control.route == "L" else {}
        if self._app == "wsilver2":
            await self._run_legacy_control(
                control, repeat_count, self._legacy_mode if control.route == "L" else 0,
                STOP_DELAY_S if control.keep_ms else wsilver.ONCE_END_S,
            )
            return
        if modes and control.area in ("motor", "motor_btn", "memory", "massage"):
            mode = modes[self._legacy_command_mode] if self._legacy_command_mode else 0
            await self._run_legacy_control(
                control, repeat_count, mode, 0.1 if bailey_once else STOP_DELAY_S
            )
            return
        if not bailey_once:
            await super()._run_control(control, repeat_count=repeat_count)
            return
        try:
            await self.write_command(control_frame(control.code), repeat_count=repeat_count)
        finally:
            await self._release_after(
                0.1, lambda: self.write_command(stop_frame(), cancel_event=asyncio.Event())
            )

    async def _run_legacy_control(
        self, control: Control, repeat_count: int, mode: int, release_delay: float,
        *, check_press: Callable[[], None] | None = None,
    ) -> None:
        client, characteristic = self.client, self._write_char
        if client is None or characteristic is None or not client.is_connected:
            raise BedNotConnectedError
        generation = self._coordinator.connection_generation
        response = self._write_with_response
        submitted = False
        # The original un-moded W.Silver path sends END even when a move is
        # already cancelled when it reaches the writer.
        release_cancelled = (
            self._app == "wsilver2"
            and control.area == "motor"
            and not self._legacy_command_modes
            and self._coordinator.cancel_command.is_set()
        )

        def same_session() -> bool:
            return (
                self.client is client
                and client.is_connected
                and self._write_char is characteristic
                and self._coordinator.connection_generation == generation
            )

        def require_session() -> None:
            if not same_session():
                raise BedNotConnectedError

        def before_press() -> None:
            nonlocal submitted
            require_session()
            # A version report during the GATT wait can reassign the same
            # opcode to a different motor. Check each refresh, never END.
            if self._app == "wsilver2" and (control not in self._press_controls() or mode != self._legacy_mode):
                raise invalid("option_unavailable")
            if check_press is not None:
                check_press()
            # A cancelled or failed GATT write may already have reached the bed.
            submitted = True

        async def release() -> None:
            if not same_session():
                return
            try:
                await self._write_gatt_with_retry(
                    characteristic.uuid,
                    stop_frame(mode),
                    cancel_event=asyncio.Event(),
                    response=response,
                    characteristic=characteristic,
                    expected_client=client,
                    before_write=require_session,
                    track_command_write=False,
                )
            except ConnectionError:
                if same_session():
                    raise

        try:
            await self._write_gatt_with_retry(
                characteristic.uuid,
                control_frame(control.code, mode),
                repeat_count=repeat_count,
                repeat_delay_ms=control.keep_ms or 100,
                response=response,
                wall_clock_pacing=True,
                characteristic=characteristic,
                expected_client=client,
                before_write=before_press,
            )
        finally:
            if submitted or release_cancelled:
                await self._release_after(release_delay, release)

    async def _release_with_mode(self, mode: int) -> None:
        if self._app == "ruf":
            # RUF's remote releases at once.
            await self.write_command(stop_frame(mode), cancel_event=asyncio.Event())
        else:
            await super()._release_with_mode(mode)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._app == "wsilver2":
            self._classifier = AppClassifier(self._app)
            events = self._early_events = []
            try:
                await super().start_notify(callback)
            finally:
                if self._early_events is events:
                    self._early_events = None
            return
        if self._app == "ruf":
            # Every subscription owns its own receive type and partial frame.
            self._classifier = AppClassifier(self._app)
            self._ruf_notification_client = self.client
        await super().start_notify(callback)

    async def stop_notify(self) -> None:
        self._ruf_notification_client = None
        self._cancel_late_setup()
        await super().stop_notify()

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        if self._app == "ruf":
            client = self._ruf_notification_client
            if (
                client is None or not client.is_connected or client is not self.client
                or self._coordinator.controller is not self
            ):
                return
        super()._handle_notification(sender, data)

    async def _run_session_setup(self) -> None:
        pending = self._pending = SessionFlags()
        self._capability_session = None
        self._normal_ready = False
        self._normal_values.clear()
        self._version_reply.clear()
        early, self._early_events = self._early_events, None
        for event in early or ():
            self._apply(event)
        try:
            await asyncio.sleep(0.3 if self._app == "tx" else 0.1)
            await self._write_query(TX_VERSION)
            if self._app == "wsilver2":
                try:
                    await asyncio.wait_for(self._version_reply.wait(), 0.3)
                except TimeoutError:
                    pass  # No version reply: run the legacy list.
            else:
                await asyncio.sleep(0.3)
            await self._run_init_queries(pending)
        finally:
            if self._pending is pending:
                self._pending = None
        self._publish_setup(pending)

    def _init_frames(self, version: str) -> tuple[tuple[bytes, ...], float]:
        if version == VER2 and self._app in ("ruf", "bailey2", "americanstar", "wsilver2"):
            tasks, delay = INIT_VER2, 0.3
        elif version == "0001":
            tasks, delay = INIT_VER1 + (() if self._app == "tx" else (MUSIC_QUERY,)), 0.4
        elif self._app == "wsilver2":
            # Ask for the reports required by this model or explicit mattress selection.
            features = self._features
            queries = []
            if features:
                if features.alarm and not self._calendar_page():
                    queries.append(TX_ALARM)
                if features.led or features.btn_led:
                    queries.append(TX_LED)
                if features.aroma:
                    queries.append(TX_AROMA)
                if features.snore and self._base_model not in wsilver.SNORE_WITHOUT_REPORT:
                    queries.append(TX_SNORE)
            if self._normal_selected:
                queries.append(TX_MATTRESS)
            if self.model and any(control.route == "S" for control in self.model.controls):
                queries.append(TX_SPEECH)
            tasks, delay = (TX_EXIT_ONE_MIN, *queries, TX_DETECTION), 0.3
        else:
            tasks, delay = INIT_VER0 + (() if self._app == "tx" else (MUSIC_QUERY,)), 0.3
        if self._app == "wsilver2" and self._base_model in wsilver.USB_MODELS and MUSIC_QUERY not in tasks:
            tasks = (*tasks, MUSIC_QUERY)
        return tasks, delay

    async def _run_init_queries(self, pending: SessionFlags) -> None:
        while True:
            version = pending.version
            tasks, delay = self._init_frames(version)
            if version != VER2:
                self._classifier.rx_type = "INIT"
            for frame in tasks:
                if self._app == "wsilver2" and pending.version != version:
                    break
                await self._write_query(frame)
                await asyncio.sleep(delay)
            if self._app != "wsilver2" or pending.version == version:
                return

    def _publish_setup(self, pending: SessionFlags) -> None:
        self._version, self._call_page = pending.version, pending.call_page
        self._dev, self._waist, self._detection = pending.dev, pending.waist, pending.detection
        if self._app == "wsilver2":
            self._normal_snapshot = self._normal_ready
            self._capability_session = (self._coordinator.connection_generation, pending)
        self._persist_snapshot()

    def _cancel_late_setup(self) -> None:
        self._late_setup_version = None
        self._late_queries_incomplete = False
        self._late_version_repeated = False
        if self._late_setup is not None:
            self._late_setup.cancel()
            self._late_setup = None

    @staticmethod
    def _wsilver_shared_flags(session: SessionFlags | None) -> dict[str, bool]:
        # Both layouts use the same speech report. Relearn page-specific
        # features such as alarms and lighting under the new version.
        return {"speech": True} if session and session.dev.get("speech") else {}

    def _schedule_late_setup(self, version: str) -> None:
        """Queue a version transition behind any current command on this link."""
        if self._late_setup_version in (version, VER2):
            return
        client = self._gatt_client
        if client is None or not self._owns_gatt(client):
            return
        self._cancel_late_setup()
        self._late_setup_version = version
        self._late_queries_incomplete = True
        generation = self._coordinator.connection_generation
        # The new version takes effect now. A command or STOP can preempt
        # the follow-up queries, but cannot put the receiver on its old page.
        if self._version != version:
            shared = self._wsilver_shared_flags(self._capability_session_snapshot())
            self._normal_ready = False
            self._normal_snapshot = False
            self._normal_values.clear()
            self._ranges.clear()
            self._measured_angles.clear()
            self._publish_setup(SessionFlags(
                version=version, waist=self._waist, dev=shared,
                call_page=version == "0001" and bool(shared),
            ))

        def current() -> bool:
            return self._owns_gatt(client) and self._coordinator.connection_generation == generation

        async def initialize(_controller: object) -> None:
            if not current() or (session := self._capability_session_snapshot()) is None:
                return
            # Include replies delivered while the queries waited for the lane.
            pending = self._pending = replace(session, dev=dict(session.dev))
            try:
                await self._run_init_queries(pending)
                if self._pending is pending and current():
                    self._late_queries_incomplete = False
            finally:
                if self._pending is pending:
                    self._pending = None
                    if current() and pending != session:
                        self._publish_setup(pending)

        async def run_when_idle() -> None:
            try:
                await self._coordinator.command_scheduler.async_wait_for_stop_settlement()
                if not current():
                    return
                await self._coordinator.async_execute_controller_command(
                    initialize, cancel_running=False, read_positions_after_operation=False,
                    expected_controller=self, admit_if=current,
                )
            finally:
                if current() and self._late_setup_version == version:
                    self._late_setup = None
                    self._late_setup_version = None
                    # A repeated announcement can arrive between STOP
                    # admission and cancellation of the current query.
                    if self._late_queries_incomplete and self._late_version_repeated:
                        self._schedule_late_setup(self._version)

        self._late_setup = self._coordinator.hass.async_create_background_task(
            run_when_idle(), "W.Silver version initialization",
        )

    def _angle_queries(self) -> tuple[tuple[bytes, ...], float]:
        # The same list and spacing as this firmware's connection setup.
        if self._version == VER2:
            return (TX_MOTOR_ANGLES[0], EXTENDED_ANGLE_QUERY), 0.3
        return TX_MOTOR_ANGLES, 0.4

    def _apply(self, event: Event) -> None:
        if self._early_events is not None:
            self._early_events.append(event)
            return
        if self._app == "wsilver2" and event.kind == "version":
            version = self._pending.version if self._pending else self._version
            # A STOP may have cancelled the queries after publishing the page.
            if version == event.data:
                if self._late_queries_incomplete:
                    if self._late_setup_version is None:
                        self._schedule_late_setup(version)
                    elif self._coordinator.command_scheduler.has_admitted_stops:
                        self._late_version_repeated = True
                return
            if version == VER2:
                return
            if self._pending is None:
                self._schedule_late_setup(event.data)
                return
            self._pending.version = event.data
            self._pending.dev = self._wsilver_shared_flags(self._pending)
            self._pending.call_page = event.data == "0001" and bool(self._pending.dev)
            self._ranges.clear()
            self._measured_angles.clear()
            self._normal_ready = False
            self._normal_snapshot = False
            self._normal_values.clear()
            self._version_reply.set()
            return
        if self._pending is None and event.kind in (
            "version",
            "init",
            "waist_init",
            "detection_available",
        ):
            pending = self._pending = SessionFlags(
                self._version, self._call_page, dict(self._dev), self._detection, self._waist
            )
            try:
                self._apply(event)
            finally:
                self._pending = None
            if pending != self._capability_session_snapshot():
                self._publish_setup(pending)
            return
        if event.kind == "version":
            if self._pending:
                self._pending.version = event.data
                if self._app == "wsilver2" and event.data in ("0001", VER2):
                    self._version_reply.set()
            return
        if event.kind == "waist_init":
            if self._pending:
                self._pending.waist = True
            self._apply_waist(waist_init(event.data, positional=self._app == "ruf"))
            # Alarm begins at byte24: command, repeat, side, intensity, hour, minute.
            from ..richmat_mh.protocol import parse_waist_piece

            alarm = finalize(bytes.fromhex("5e03" + event.data[48:60] + "00"))
            self._apply_waist(parse_waist_piece(alarm.hex()))
            return
        if event.kind == "mattress_init":
            self._normal_init(bytes.fromhex(event.data))
            self._persist_snapshot()
            return
        if event.kind == "mattress":
            self._normal_reply(bytes.fromhex(event.data))
            return
        if event.kind == "music":
            raw = bytes.fromhex(event.data)
            values: dict[str, object] = {}
            if raw[2] >> 4 == 0x0B:
                if self._silver_usb_control() and finalize(raw).hex() == event.data:
                    self._show_usb_music(bool(raw[2] & 1))
                bits = f"{((raw[2] & 15) << 8) | raw[3]:012b}"
                values = {
                    name: bits[index] == "1"
                    for index, name in enumerate(("switch", "play", "mode", "on"), 3)
                }
            elif raw[2] in (0xD1, 0xD2):
                values["volume" if raw[2] == 0xD1 else "intensity"] = (
                    raw[3] - 256 if raw[3] > 127 else raw[3]
                )
            if self._app == "wsilver2":
                self._music_values.update(values)
                values = dict(self._music_values)
            self.forward_controller_state_updates(MUSIC_STATUS("reported"), MUSIC_VALUES(values))
            return
        if event.kind == "extended":
            self._extended(bytes.fromhex(event.data))
            return
        if self._app == "wsilver2":
            if event.kind == "alarm" and self._silver_call_alarm():
                slot, result = bytes.fromhex(event.data)[2:4]
                if slot in range(1, 4 if self._multi_alarm() else 2) and result in (1, 2):
                    state = "set" if result == 1 else "cancelled"
                    self._call_alarm_results[slot] = state
                    self.forward_controller_state_updates(
                        ALARM_STATUS_KEY(state), CALL_ALARM_RESULTS(dict(self._call_alarm_results))
                    )
                return
            if event.kind == "init" and event.data.startswith(RX_CALLBACK_PREFIX):
                self._apply_lock(event.data[6:8], event.data[4:6])
                if event.data[6:8] == CALLBACK_FUNCTION_SNORE:
                    self._apply_snore(event.data)
                return
            if event.kind == "memory_arrival" and self.route == "D":
                self._arrivals += 1
                for members in self._memory_groups():
                    recall = members[0]
                    if recall.kind == "recall" and int(event.data, 16) == recall.code:
                        self.forward_controller_state_update(MEMORY_ARRIVAL_KEY, recall.label)
                        break
                return
        super()._apply(event)

    def _capability_session_snapshot(self) -> SessionFlags | None:
        session = self._capability_session
        if session is not None and session[0] == self._coordinator.connection_generation:
            return session[1]
        return None

    def _apply_init(self, rx: str) -> None:
        # RUF uses the shared parser/cache but never mounts generic control pages.
        if self._app == "wsilver2" and self._pending:
            pending = self._pending
            if rx == RX_SPEECH:
                pending.dev["speech"] = True
            if pending.version != VER2:
                flag = {RX_LED: "led", RX_AROMA: "aroma", RX_MATTRESS: "mattress"}.get(rx)
                if flag is not None:
                    pending.dev[flag] = True
                if rx.startswith(RX_SNORE_PREFIX):
                    pending.dev["snore"] = True
            if pending.version == "0001":
                pending.call_page = True
            if rx == RX_ALARM or (pending.version != VER2 and rx == RX_ALARM_MULTI):
                pending.dev["alarm"] = True
                if pending.version == VER2:
                    pending.call_page = bool(self._call_alarm_entries(pending.version))
            return
        super()._apply_init(rx)
        if self._pending and self._pending.version == VER2:
            self._pending.call_page = True

    def _extended(self, frame: bytes) -> None:
        device, prop = frame[3:5]
        if self._app == "wsilver2":
            sizes = {(1, 3): (10, 13), (1, 5): (17,), (2, 1): (9, 11)}
            if (device, prop) in sizes and len(frame) not in sizes[device, prop]:
                return
            if device in (1, 2, 0x0B) and self.route != "D":
                return
        if self._app != "wsilver2" and self._pending and self._pending.version == VER2:
            self._pending.call_page = True
        if device == 1 and prop == 3:
            if self._app == "ruf":
                self._apply_angle(frame[6], str(int.from_bytes(frame[7:8], signed=True)))
                return
            for offset in (6, 9) if len(frame) == 13 else (6,):
                if offset + 2 < len(frame) - 1:
                    self._apply_angle(frame[offset], str(frame[offset + 2]))
        elif device == 1 and prop == 5 and len(frame) == 17:
            for offset in (6, 11):
                motor = frame[offset]
                self._ranges[motor] = (0, frame[offset + 4])
                if self._app == "wsilver2" and (value := self._measured_angles.get(motor)) is not None:
                    self._apply_angle(motor, value)
            if self._app == "wsilver2":
                self.forward_controller_state_update(ANGLE_RANGES, dict(self._ranges))
        elif device == 1 and prop == 4:
            self._apply_motor_mode(format(frame[6] + 1, "02b"))
        elif device == 0x0B and prop == 2:
            self._apply_motor_mode(format(frame[7] + 1, "02b"))
        elif device == 5 and prop == 1 and len(frame) >= (12 if self._app == "ruf" else 13) and frame[5] in (2, 3):
            try:
                slot, bed = int(f"{frame[6]:02x}"), int(f"{frame[7]:02x}")
            except ValueError:
                return
            self._calendar_alarms[slot] = {
                "bed": bed,
                "hour": frame[8],
                "minute": frame[9],
                "mode": frame[10],
                "week": frame[11],
            }
            self._publish_calendar_alarms()
        elif device == 2 and prop == 1 and len(frame) in (9, 11):
            values = dict(self._intensity)
            combined = len(frame) == 11
            for index, offset in enumerate((6, 8) if combined else (6,)):
                channel = index + 1 if self._app == "wsilver2" and combined else frame[offset]
                zone = {1: "head", 2: "foot"}.get(channel)
                if zone:
                    values[zone] = frame[offset + 1] if frame[offset + 1] <= 7 else 1
            self._apply_intensity(values)

    def _publish_calendar_alarms(self) -> None:
        self.forward_controller_state_updates(
            CALENDAR_ALARMS(dict(self._calendar_alarms)),
            CALENDAR_ALARM_COUNT(len(self._calendar_alarms)),
        )

    async def set_angle(self, bits: int, angle: int) -> None:
        def validate_range(*, final_check: bool = False) -> None:
            spec = next((x for x in self._angles() if x[0] == bits), None)
            if spec is not None and spec[2] <= angle <= spec[3]:
                return
            if final_check:
                note_frame_skipped()
                if spec is None:
                    raise invalid("option_unavailable")
                raise invalid("value_out_of_range", min=spec[2], max=spec[3], step=1)
            raise ValueError("Angle is outside the selected model's reported range")

        def frame() -> bytes:
            if self._app == "wsilver2":
                validate_range(final_check=True)
            if self.route == "D":
                return codec.record_20_len(1, 3, 1, bytes((bits, 0, abs(angle))))
            return angle_frame(bits, angle)

        validate_range()
        client, generation = self._gatt_client, self._coordinator.connection_generation
        await asyncio.sleep(ANGLE_SEND_DELAY_S)
        if self._app == "wsilver2":
            self._require_wsilver_link(client, generation)
            # Both encodings start autonomous travel. The final range check can still refuse it.
            await self._write_richmat_command(
                b"", command_factory=frame, on_submit=lambda: self._position_started(self._scoped_side()),
            )
        else:
            await self.write_command(frame())
        await self.follow_autonomous_move()

    async def set_motor_mode(self, option: str) -> None:
        if option not in self.motor_mode_options:
            raise ValueError("Mode is not offered by this model")
        name = {"left": "LEFT", "right": "RIGHT"}.get(option, option.capitalize())
        bits = MOTOR_MODE_BITS[name]
        frame = (
            codec.record_20_len(0x0B, 2, 1, bytes((0, bits - 1)))
            if self.route == "D"
            else motor_mode_frame(bits)
        )
        await self.write_command(frame)
        self._motor_mode = option
        self.forward_controller_state_update(MOTOR_MODE_KEY, option)

    async def write_massage_intensity(self, zone: str, value: int) -> None:
        def frame() -> bytes:
            spec = next((x for x in self._intensities() if x[0] == zone), None)
            if spec is None or not spec[2] <= value <= spec[3]:
                if self._app == "wsilver2":
                    note_frame_skipped()
                raise ValueError("Intensity is outside the selected model's range")
            if self.route == "D":
                return codec.record_20_len(2, 1, 1, bytes((1 if zone == "head" else 2, value)))
            values = {**self._intensity, zone: value}
            return massage_intensity_frame(values["head"], values["foot"])

        if self._app != "wsilver2":
            values = {**self._intensity, zone: value}
            await self.write_command(frame())
            self._intensity = values
            self.forward_controller_state_update(INTENSITY_KEYS[zone], value)
            return

        client, generation = self._gatt_client, self._coordinator.connection_generation
        await asyncio.sleep(wsilver.MASSAGE_SEND_DELAY_S)
        self._require_wsilver_link(client, generation)

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._intensity[zone] = value
                self.forward_controller_state_update(INTENSITY_KEYS[zone], value)

        with delivered(show):
            await self._write_richmat_command(b"", command_factory=frame)

    # The normal mattress's saved Boolean is represented by an explicit HA variant.
    # A fresh model or a waist reply alone never grants these controls.
    def _normal_init(self, raw: bytes) -> None:
        version = self._pending.version if self._pending else self._version
        if (
            not self._normal_selected
            or self.normal_requires_legacy_version and version in ("0001", VER2)
            or len(raw) != 28 or raw[3] != 1
        ):
            return
        body = raw[2:-1]
        side = body[17]
        if side not in (1, 2):
            return
        self._normal_ready = True
        self._normal_snapshot = True
        if self._app == "wsilver2":
            # The selected side is byte 19, embedded in the property/value table.
            for offset in range(4, 22, 2):
                self._normal_values[side, raw[offset]] = raw[offset + 1]
        else:
            for offset in range(0, 20, 2):
                self._normal_values[side, body[offset]] = body[offset + 1]
        if body[20] == 0x0B:
            self._normal_reply(finalize([0x5E, side, *body[20:25], 0]))
        self._publish_normal(side_number=side if self._app == "wsilver2" else None)

    def _normal_reply(self, raw: bytes) -> None:
        if not self._normal_ready or len(raw) not in (5, 8) or raw[1] not in (1, 2):
            return
        self._normal_values[raw[1], raw[2]] = raw[3]
        if raw[2] == 0x0B:
            time_set = len(raw) == 8 and raw[3] != 0
            if self._app == "wsilver2":
                time_set = time_set and raw[3] != 0x10 and raw[5] < 24 and raw[6] < 60
            self.forward_controller_state_update(
                _mattress_alarm_key("left" if raw[1] == 1 else "right"),
                f"{raw[5]:02d}:{raw[6]:02d}" if time_set else "off",
            )
        if self._app == "wsilver2":
            self._publish_normal(side_number=raw[1], property_code=raw[2])
        else:
            self._publish_normal()

    def _publish_normal(
        self, *, side_number: int | None = None, property_code: int | None = None,
    ) -> None:
        values: list[StateUpdate] = []
        for side, side_no in (("left", 1), ("right", 2)):
            if side_number is not None and side_no != side_number:
                continue
            for setting, (code, options) in self.normal_settings.items():
                if property_code is not None and code != property_code:
                    continue
                raw = self._normal_values.get((side_no, code))
                values.append(
                    _mattress_setting_key(side, setting)(
                        next((name for name, value in options.items() if value == raw), None)
                    )
                )
        if values:
            self.forward_controller_state_updates(*values)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = list(super().controller_state_sensor_specs)
        if self._silver_call_alarm() and self._multi_alarm():
            specs = [
                replace(spec, attribute_keys=(CALL_ALARM_RESULTS,))
                if spec.key == ALARM_STATUS_KEY else spec
                for spec in specs
            ]
        if self._app == "wsilver2" and self.route == "D" and self._memory_groups():
            specs.append(ControllerStateSensorSpec(
                MEMORY_ARRIVAL_KEY, MEMORY_ARRIVAL_KEY, MEMORY_ARRIVAL_KEY, "mdi:map-marker-check",
                entity_registry_enabled_default=False,
            ))
        if self._app != "ruf":
            specs.append(
                ControllerStateSensorSpec(
                    "ruf_richmat_music_status",
                    "ruf_richmat_music_status",
                    MUSIC_STATUS,
                    "mdi:music",
                    attribute_keys=(MUSIC_VALUES,),
                    card=CARD_UTILITY,
                    entity_registry_enabled_default=False,
                )
            )
        if self._calendar_page():
            specs.append(
                ControllerStateSensorSpec(
                    "ruf_richmat_calendar_alarms",
                    "ruf_richmat_calendar_alarms",
                    CALENDAR_ALARM_COUNT,
                    "mdi:alarm",
                    attribute_keys=(CALENDAR_ALARMS,),
                    card=CARD_UTILITY,
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        if self._has_normal_mattress:
            for side in ("left", "right"):
                key = _mattress_alarm_key(side)
                specs.append(
                    ControllerStateSensorSpec(
                        key,
                        key,
                        key,
                        "mdi:alarm",
                        card=CARD_UTILITY,
                        entity_registry_enabled_default=True,
                        entity_category=None,
                    )
                )
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = list(super().controller_select_specs)
        if self._has_normal_mattress:
            for side in ("left", "right"):
                for setting, (_code, options) in self.normal_settings.items():
                    key = _mattress_setting_key(side, setting)
                    translation = (
                        f"wsilver_mattress_{side}_legs_duration"
                        if self._app == "wsilver2" and setting == "pillow_duration" else key
                    )
                    specs.append(
                        ControllerSelectSpec(
                            key,
                            translation,
                            key,
                            tuple(options),
                            lambda ctrl, option, s=side, f=setting: _invoke(
                                ctrl, "normal_setting", s, f, option
                            ),
                            # Each side's settings drive one mattress pad; its mode is
                            # the dashboard control, the other settings are there to enable.
                            card=CARD_MASSAGE,
                            entity_category=None if setting == "mode" else EntityCategory.CONFIG,
                            entity_registry_enabled_default=setting == "mode",
                        )
                    )
        return tuple(specs)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if self._silver_combined_up():
            specs = (*specs, MotorControlSpec(
                key="head_feet",
                translation_key="head_feet",
                open_fn=lambda ctrl: _invoke(ctrl, "move_axis", "head_feet", "up"),
                close_fn=lambda ctrl: _invoke(ctrl, "stop_all"),
                stop_fn=lambda ctrl: _invoke(ctrl, "stop_all"),
                scheduler_resource="*",
                opens_only=True,
                key_codes=(0x29, None),
            ))
        if not self._has_normal_mattress:
            return specs
        return specs + tuple(
            MotorControlSpec(
                key=f"ruf_richmat_mattress_{side}_pillow",
                translation_key=(
                    f"wsilver_mattress_{side}_legs" if self._app == "wsilver2"
                    else f"ruf_richmat_mattress_{side}_pillow"
                ),
                open_fn=lambda ctrl, s=side: _invoke(ctrl, "normal_pillow", s, 1),
                close_fn=lambda ctrl, s=side: _invoke(ctrl, "normal_pillow", s, 2),
                stop_fn=lambda ctrl, s=side: _invoke(ctrl, "normal_pillow_stop", s),
                scheduler_resource="*",
            )
            for side in ("left", "right")
        )

    async def normal_setting(self, side: str, setting: str, option: str) -> None:
        spec = self.normal_settings.get(setting)
        if (
            not self._normal_ready
            or side not in ("left", "right")
            or spec is None
            or option not in spec[1]
        ):
            raise ValueError("The selected mattress has not reported this setting")
        frame = mattress_frame(1 if side == "left" else 2, spec[0], spec[1][option])
        if self._app != "wsilver2":
            await self.write_command(frame)
            return
        with self.sent_state(_mattress_setting_key(side, setting)(option)):
            await self.write_command(frame)

    async def normal_pillow_stop(self, side: str) -> None:
        if side not in ("left", "right"):
            raise ValueError("The selected mattress has no initialized pillow")
        if not self._normal_ready:
            context = current_command_context()
            if (
                self._app == "wsilver2"
                and context is not None
                and any(
                    owner.cleanup_stop_sent
                    and owner.cleanup_stop_session == (self._coordinator.connection_generation, side)
                    for owner in context.preempted_contexts
                )
            ):
                return
            raise ValueError("The selected mattress has no initialized pillow")
        await self.write_command(
            mattress_frame(1 if side == "left" else 2, 6, 0), cancel_event=asyncio.Event()
        )

    async def normal_pillow(self, side: str, direction: int) -> None:
        if not self._normal_ready or side not in ("left", "right") or direction not in (1, 2):
            raise ValueError("The selected mattress has no initialized pillow")
        side_no = 1 if side == "left" else 2
        cancel = self._coordinator.cancel_command
        if self._app != "wsilver2":
            try:
                await self.write_command(mattress_frame(side_no, 6, direction))
                # One DOWN packet, no refresh. HA bounds the user's hold by its configured pulse window.
                count, delay = self.motor_pulse_settings()
                try:
                    await asyncio.wait_for(cancel.wait(), count * delay / 1000)
                except TimeoutError:
                    pass
            finally:
                await self.normal_pillow_stop(side)
            return

        client, characteristic = self._gatt_client, self._write_char
        if characteristic is None:
            raise ConnectionError("Richmat MH write role is not resolved")
        if client is None or not self._owns_gatt(client):
            raise BedNotConnectedError
        generation = self._coordinator.connection_generation
        response = self._write_with_response
        submitted = False
        release_cancelled = cancel.is_set()

        def same_session() -> bool:
            return (
                self._owns_gatt(client)
                and self._write_char is characteristic
                and self._coordinator.connection_generation == generation
            )

        def require_session() -> None:
            if not same_session():
                raise BedNotConnectedError

        def before_press() -> None:
            nonlocal submitted
            require_session()
            if not self._normal_ready:
                raise invalid("option_unavailable")
            # A cancelled or failed GATT write may already have reached the bed.
            submitted = True

        async def release() -> None:
            if not same_session():
                return
            try:
                await self._write_gatt_with_retry(
                    characteristic.uuid,
                    mattress_frame(side_no, 6, 0),
                    cancel_event=asyncio.Event(),
                    response=response,
                    characteristic=characteristic,
                    expected_client=client,
                    before_write=require_session,
                    track_command_write=False,
                )
            except ConnectionError:
                if same_session():
                    raise
            else:
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True
                    context.cleanup_stop_session = (generation, side)

        try:
            await self._write_gatt_with_retry(
                characteristic.uuid,
                mattress_frame(side_no, 6, direction),
                response=response,
                wall_clock_pacing=True,
                characteristic=characteristic,
                expected_client=client,
                before_write=before_press,
            )
            require_session()
            # One DOWN packet, no refresh. HA bounds the user's hold by its configured pulse window.
            count, delay = self.motor_pulse_settings()
            try:
                await asyncio.wait_for(cancel.wait(), count * delay / 1000)
            except TimeoutError:
                pass
        finally:
            if submitted or release_cancelled:
                await self._release_after(0, release)

    @property
    def supports_ruf_richmat_alarms(self) -> bool:
        return self._has_normal_mattress or self._calendar_page()

    @property
    def supports_wsilver_fixed_alarm(self) -> bool:
        """AMRN has a second alarm page alongside its released weekly alarm."""
        return self._base_model == "amrn" and self._silver_call_alarm() and self._multi_alarm()

    async def set_wsilver_fixed_alarm(self, alarm: SharedAlarm) -> None:
        if not self.supports_wsilver_fixed_alarm:
            raise invalid("option_unavailable")
        await super().configure_alarm(alarm)

    def _calendar_page(self) -> bool:
        return bool(
            self.model
            and self._app in ("wsilver2", "americanstar", "bailey2", "tx")
            and _feature(self._app, self.model.model_id, "hasNewAlarm")
            and _feature(self._app, self.model.model_id, "alarmList")
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        # These countdown pages depend on the current link's Check Clock reply.
        return self._app == "wsilver2" and (
            self._normal_selected
            or not self._calendar_page() and (
                self._model_has_call_alarm or bool(self._features and self._features.alarm)
            )
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        inherited = super().alarm_capability
        if inherited is not None and wsilver.ALARM_MODE in inherited.wake_actions:
            inherited = replace(
                inherited, wake_actions=("none", wsilver.ALARM_MODE), requires_wake_action=True,
                confirm_actions=frozenset({wsilver.ALARM_MODE}),
            )
        calendar, mattress = self._calendar_page(), self._has_normal_mattress
        if not calendar and not mattress:
            return inherited
        model = self.model
        if calendar and model is not None:
            # The calendar page replaces the single bed alarm on these models.
            codes = set(_ints(_feature(self._app, model.model_id, "alarmList")))
            wake_actions = tuple(
                action
                for action, option in self._alarm_positions.items()
                if self._alarm_option_codes[option] in codes
            )
            bed = AlarmCapability(wake_actions=wake_actions, slots=7)
        elif inherited is not None:
            bed = AlarmCapability(
                wake_actions=inherited.wake_actions,
                slots=inherited.slots,
                massage=inherited.massage,
                massage_zones=inherited.massage_zones,
                confirm_actions=inherited.confirm_actions,
                requires_wake_action=inherited.requires_wake_action,
            )
        else:
            bed = AlarmCapability()
        sides = ("left", "right") if mattress else inherited.mattress_sides if inherited else ()
        return replace(
            bed,
            # Turning a calendar slot off first reads it from every bed.
            live_check=calendar,
            # The app asks for a position before saving a calendar alarm.
            requires_wake_action=calendar or bed.requires_wake_action,
            weekdays=True,
            mattress_sides=sides,
            massage_intensities=3 if sides else 0,
        )

    def _alarm_fields(self, alarm: SharedAlarm) -> dict[str, Any]:
        if alarm.enabled and alarm.wake_action == wsilver.ALARM_MODE and not alarm.confirm_custom_position:
            raise invalid("alarm_confirmation_required", device_name=self._coordinator.name)
        return super()._alarm_fields(alarm)

    def _app_alarm(self, alarm: SharedAlarm) -> AlarmRequest | None:
        """Return this app's own request, or None for the inherited bed alarm."""
        if alarm.mattress_side is not None:
            if not self._normal_ready:
                return None
            if alarm.wake_action != "none" or alarm.massage:
                raise AlarmError(
                    "alarm_mattress_vibrates_only",
                    "The mattress alarm only vibrates; remove the wake action and massage",
                )
            return AlarmRequest(
                family="mattress",
                enabled=alarm.enabled,
                hour=alarm.hour,
                minute=alarm.minute,
                mattress_side="left" if alarm.mattress_side == "left" else "right",
                repeat=self._waist_repeat(alarm),
                intensity=alarm.massage_intensity,
            )
        if not self._calendar_page():
            return None
        if not alarm.enabled:
            return self._disabled_calendar_slot(alarm.slot)
        option = self._alarm_positions.get(alarm.wake_action)
        if option is None:
            raise ValueError("Choose a wake position from this bed's alarm list")
        return AlarmRequest(
            family="calendar",
            enabled=alarm.enabled,
            hour=alarm.hour,
            minute=alarm.minute,
            slot=alarm.slot,
            mode=self._alarm_option_codes[option],
            weekdays=alarm.weekdays,
        )

    def _disabled_calendar_slot(self, slot: int) -> AlarmRequest:
        """Turn a slot off while preserving its last reported settings."""
        observed = self._calendar_alarms.get(slot)
        if observed is None:
            raise AlarmError("alarm_refresh_needed", "Refresh the bed alarms, then try again")
        return AlarmRequest(
            family="calendar",
            enabled=False,
            hour=observed["hour"],
            minute=observed["minute"],
            slot=slot,
            mode=observed["mode"],
            weekdays=tuple(day for day in range(7) if observed["week"] & (1 << (7 - day))),
            bed=observed["bed"],
        )

    def validate_alarm(self, alarm: SharedAlarm) -> None:
        if self._calendar_disable(alarm) and alarm.slot not in self._calendar_alarms:
            return  # check_alarm reads the slot from the bed before any bed is written.
        request = self._app_alarm(alarm)
        if request is None:
            super().validate_alarm(alarm)
        else:
            self.validate_ruf_richmat_alarm(request)

    def _calendar_disable(self, alarm: SharedAlarm) -> bool:
        return alarm.mattress_side is None and not alarm.enabled and self._calendar_page()

    async def _read_calendar_slot(self, alarm: SharedAlarm) -> None:
        """Read an unknown slot before turning it off, so its settings are kept."""
        if not self._calendar_disable(alarm) or alarm.slot in self._calendar_alarms:
            return
        # The app's calendar query; replies fill the slot records.
        await self.write_command(codec.record_20_len(5, 1, 0, (0,)))
        for _ in range(30):
            if alarm.slot in self._calendar_alarms:
                return
            await asyncio.sleep(0.1)
        raise AlarmError("alarm_refresh_needed", "Refresh the bed alarms, then try again")

    async def check_alarm(self, alarm: SharedAlarm) -> None:
        await self._read_calendar_slot(alarm)

    async def configure_alarm(self, alarm: SharedAlarm) -> None:
        # Read again if a reconnect between the check and the write lost the slot.
        await self._read_calendar_slot(alarm)
        request = self._app_alarm(alarm)
        if request is not None:
            await self.ruf_richmat_alarm(request)
            return
        start = alarm.reference_time
        if (
            self._esrn_alarm_mode and alarm.enabled and alarm.wake_action == wsilver.ALARM_MODE
            and (alarm.hour, alarm.minute) == (start.hour, start.minute)
        ):
            # ESRN uses a fixed full-day delay for matching clock readings.
            now = dt_util.now().replace(second=0, microsecond=0).timestamp()
            chosen = start.replace(second=0, microsecond=0).timestamp()
            minutes = max(1, 1440 - round((now - chosen) / 60))
            await self.richmat_mh_alarm(minutes=minutes, **self._alarm_fields(alarm))
            return
        await super().configure_alarm(alarm)

    def validate_ruf_richmat_alarm(self, request: AlarmRequest) -> None:
        request.validate()
        if request.family == "calendar" and not request.delete and self.model:
            if request.mode not in _ints(_feature(self._app, self.model.model_id, "alarmList")):
                raise ValueError("Choose an alarm position from this model's alarm list")
        if request.family == "mattress" and not self._normal_ready:
            raise ValueError(
                "This alarm needs the normal mattress model. Choose it in Reconfigure, then wait until the bed has started up"
            )
        if request.family == "calendar" and not self._calendar_page():
            raise ValueError("The bed has not reported an alarm yet. Reconnect it and try again")

    async def ruf_richmat_alarm(self, request: AlarmRequest) -> None:
        from .protocol import alarm_frame, calendar_clock

        self.validate_ruf_richmat_alarm(request)
        client, generation = self._gatt_client, self._coordinator.connection_generation

        async def write(frame: bytes) -> None:
            if self._app == "wsilver2":
                self._require_wsilver_link(client, generation)
            await self.write_command(frame)

        now = dt_util.now()
        if request.family == "calendar":
            await write(codec.record_20_len(5, 1, 0, (0,)))
            for frame in calendar_clock(now):
                await asyncio.sleep(0.2)
                await write(frame)
        if request.family == "calendar":
            request = replace(
                request, bed=self._calendar_alarms.get(request.slot, {}).get("bed", 0)
            )
        recheck_next_frame()
        if self._app == "wsilver2" and request.family == "calendar" and not request.enabled and not request.delete:
            slot = request.slot
            self._require_wsilver_link(client, generation)
            await self._write_richmat_command(
                b"", command_factory=lambda: alarm_frame(self._disabled_calendar_slot(slot), now),
            )
        else:
            await write(alarm_frame(request, now))
        if request.family == "calendar":
            await asyncio.sleep(0.3)
            # Rebuild the list from readback so absent slots do not survive a deletion.
            self._calendar_alarms.clear()
            self._publish_calendar_alarms()
            await write(codec.record_20_len(5, 1, 0, (0,)))

    async def write_light_timer(self, seconds: int, shown: int) -> None:
        await super().write_light_timer(seconds, shown)
        if self._light_page() == "btn_led":
            self.forward_controller_state_update(LIGHT_TIMER_MINUTES_KEY, shown)

    def on_disconnect(self) -> None:
        self._ruf_notification_client = None
        self._early_events = None
        self._cancel_late_setup()
        super().on_disconnect()
        self._capability_session = None
        self._normal_ready = False
        self._normal_values.clear()
        self._ranges.clear()
        if self._app == "wsilver2":
            self._call_alarm_results.clear()
            # The next write needs a current reply. Keep the last reported
            # schedule visible while the receiver is idle.
            self._calendar_alarms.clear()
            self._music_values.clear()
            self.forward_controller_state_updates(CALL_ALARM_RESULTS({}))
        if self._silver_usb_control():
            self._show_usb_music(None)


