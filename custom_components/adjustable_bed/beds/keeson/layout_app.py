"""Session-safe transport for the explicitly selected Keeson layout app profiles.

The profiles (``profiles/keeson.py``) carry each app's keys, caller gates and
timing; every frame is built by the Keeson codec. A shared UUID never selects
an app profile.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...alarm_table import (
    AlarmTableSchedule,
    AlarmTableScheduleSpec,
    OneTimeAlarmRecord,
    WeeklyAlarmRecord,
    one_time_pending,
)
from ...app_session import app_session
from ...card import CARD_MASSAGE_TIMER
from ...codec import keeson as codec
from ...command_scheduler import (
    Delivery,
    admit_frame,
    delivered,
    fail_on_lost_release,
    note_frame_skipped,
    note_frame_written,
)
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.keeson import MX_SINGLE_QUERIES_MS, AppAction, AppProfile
from ..base import BedController, ProfileExecution
from ..catalog_buttons import Kind, catalog_button, classify, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

# The card keeps a held action running for its declared release delay before
# STOP. Every source-held key stops refreshing on release, so the card adds
# none; MX's delayed 300/600/900 ms release queries belong to _release().
_CARD_RELEASE_DELAY_MS = 0
# Q-Plus P1's A/B/Both selector: Both is the eight-byte E5 frame.
_SIDE_BYTES = {"side_a": 1, "side_b": 2}
# The selector each side of a one-address Q-Plus pair sends.
_PAIR_SELECTORS = {"left": "side_a", "right": "side_b", "both": "both"}


def name_frame(name: str, *, max_units: int = 15) -> bytes:
    """Copy as many UTF-8 bytes as the name has UTF-16 units, as the apps do.

    Android's unnamed default charset is not a firmware encoding declaration.
    Non-ASCII names can end with an incomplete encoded character, as in source.
    """
    units = len(name.encode("utf-16-le")) // 2
    if not name or units > min(max_units, 15):
        raise ValueError(f"Use a name of 1 to {min(max_units, 15)} characters. Emoji count as two")
    return codec.rename(name.encode("utf-8")[:units])


APP_TIMER_STATUS: Final = StateKey[int | None]("app_timer_status")
type _AlarmSlots = dict[int, tuple[WeeklyAlarmRecord | OneTimeAlarmRecord, date | None]]


@dataclass
class _AlarmState:
    slots: _AlarmSlots = field(default_factory=dict)
    needs_both_tables: bool = False


def app_timer_minutes(index: int) -> int | None:
    """The app's massage timer in minutes: off (-1 or 255) is 0, 1-3 are 10-30.

    The apps put 1-600, 601-1200 and 1201-1800 seconds in timers 1, 2 and 3.
    Any other value has no proven duration.
    """
    if index in (-1, 255):
        return 0
    return index * 10 if index in (1, 2, 3) else None


type _Shown = tuple[str, Kind | None]
_POSITION_I: Final[_Shown] = ("Position I", Kind.PRESET)
_POSITION_II: Final[_Shown] = ("Position II", Kind.PRESET)
_POSITION_III: Final[_Shown] = ("Position III", Kind.PRESET)
_HEAD_TILT: Final[dict[str, _Shown]] = {"tilt_up": ("Head tilt up", None), "tilt_down": ("Head tilt down", None)}
_MASSAGE_OFF: Final[_Shown] = ("Massage off", Kind.MASSAGE)

# What each app key is, as the remotes show it: the profile keeps the app's own
# labels. The apps have no save key, so a printed M, MI, M1 or M2 is a preset of
# unverified effect, not a memory slot.
_APP_CONTROLS: Final[dict[str, _Shown]] = {
    "zg": ("Zero G", None),
    "zero_g": ("Zero G", None),
    "zero_gravity": ("Zero G", None),
    "tv": ("TV", None),
    "read": ("Reading", None),
    "lounge": ("Lounge", None),
    "anti_snore": ("Anti-snore", None),
    "m4": ("M4", Kind.PRESET),
    "mx_memory1": ("Memory 1", Kind.PRESET),
    # Lotus Slimflex III.
    "position_i": _POSITION_I,
    "position_ii": _POSITION_II,
    "position_iii": _POSITION_III,
    "memory": ("Memory", Kind.PRESET),
    "music": ("Memory", Kind.PRESET),
    # Tempur Curve.
    "anti_snore_I": _POSITION_I,
    "lounge_II": _POSITION_II,
    "tv_III": _POSITION_III,
    # Ergo Slim C.
    "memory_4": _POSITION_I,
    "memory_2": _POSITION_II,
    "memory_3": _POSITION_III,
    "m3_out": _HEAD_TILT["tilt_up"],
    "m3_in": _HEAD_TILT["tilt_down"],
    # Omazz.
    "TV": _POSITION_II,
    # TEMPUR AU E1.
    "anti_snooze": _POSITION_II,
    # One, two and three waves among the massage keys of the two B2 remotes.
    "memory_level_1": ("Massage level 1", Kind.MASSAGE),
    "memory_level_2": ("Massage level 2", Kind.MASSAGE),
    "memory_level_3": ("Massage level 3", Kind.MASSAGE),
    "level1": ("Massage level 1", Kind.MASSAGE),
    "level2": ("Massage level 2", Kind.MASSAGE),
    "level3": ("Massage level 3", Kind.MASSAGE),
    "masheadadd": ("Increase head massage", None),
    "massage_head": ("Increase head massage", None),
    "massage_head_add": ("Increase head massage", None),
    "masfootadd": ("Increase foot massage", None),
    "massage_foot": ("Increase foot massage", None),
    "massage_foot_add": ("Increase foot massage", None),
    "masheadmin": ("Decrease head massage", None),
    "massage_head_min": ("Decrease head massage", None),
    "massage_head_decrease": ("Decrease head massage", None),
    "masfootmin": ("Decrease foot massage", None),
    "massage_foot_min": ("Decrease foot massage", None),
    "massage_foot_decrease": ("Decrease foot massage", None),
    "massage_all": ("Massage all", Kind.MASSAGE),
    # Massage waves over the whole bed.
    "level": ("Massage all", Kind.MASSAGE),
    "lumbar_massage": ("Lumbar massage", Kind.MASSAGE),
    "timer": ("Massage timer", None),
    "massage_timer": ("Massage timer", None),
    "ubb": ("Under-bed light", Kind.LIGHT),
    "light": ("Light", Kind.LIGHT),
    "tiltup": ("Tilt up", None),
    "tiltdown": ("Tilt down", None),
    "tilt_up": ("Tilt up", None),
    "tilt_down": ("Tilt down", None),
    "lumbarup": ("Lumbar up", None),
    "lumbardown": ("Lumbar down", None),
    "lumbar_up": ("Lumbar up", None),
    "lumbar_down": ("Lumbar down", None),
}
_POSITIONS: Final[dict[str, _Shown]] = {
    "anti_snore": _POSITION_I,
    "lounge": _POSITION_II,
    "tv": _POSITION_III,
}
# The same code name is another key on another remote, by (app, layout).
_REMOTE_CONTROLS: Final[dict[tuple[str, str], dict[str, _Shown]]] = {
    ("omazz_adjusto_iii", "RemoteB"): {"lounge": _POSITION_I},
    ("ergo_slim", "A"): {"lounge": _POSITION_I, "tv": _POSITION_II, "level": _MASSAGE_OFF},
    ("ergo_slim", "B"): _POSITIONS,
    ("tempur_au", "E1"): {"lounge": _POSITION_I, "tv": _POSITION_III},
    ("serta_mp_remote", "standard"): {"level": ("Massage pattern", Kind.MASSAGE)},
    ("row_control", "Elevate"): _POSITIONS,
    ("row_control", "Lifestyle"): _POSITIONS,
    ("row_control", "Curve"): _POSITIONS,
    ("row_control", "Lifestyle Plus"): {"lounge": _POSITION_I, "tv": _POSITION_II},
    # A tilting bed on the keys the code calls massage.
    ("row_control", "Zero-G Box"): {
        "lounge": _POSITION_I,
        "massage_head": ("Whole bed tilt up", None),
        "massage_foot": ("Whole bed tilt down", None),
    },
    ("qplus_app", "H"): {
        "tv": _POSITION_I,
        "read": _POSITION_II,
        "music": _POSITION_III,
        "level": _MASSAGE_OFF,
        **_HEAD_TILT,
    },
    ("qplus_app", "M1"): {
        "tv": _POSITION_I,
        "read": _POSITION_II,
        "music": _POSITION_III,
        "level": _MASSAGE_OFF,
    },
    # Printed M1 and M2.
    ("qplus_app", "M2"): {
        "tv": ("Memory 1", Kind.PRESET),
        "read": ("Memory 2", Kind.PRESET),
        **_HEAD_TILT,
    },
    ("qplus_app", "M3"): {"read": ("Memory", Kind.PRESET)},
    # A TV on the key the code calls light: it moves the bed.
    ("qplus_app", "MX"): {"light": ("TV", None), **_HEAD_TILT},
}
# Extras earlier releases created disabled, now the presets, motors and massage they are.
_NOW_ENABLED: Final = frozenset({"music", "level1", "level2", "level3", "m3_out", "m3_in"})


class AppController(ProfileExecution[AppProfile], RunningPosition):
    """One current GATT session, existing coordinator scheduling and bounded holds."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: AppProfile, *, side: str = "both"
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._side = side
        self._session_client = None
        self._tx: BleakGATTCharacteristic | None = None
        self._rx: BleakGATTCharacteristic | None = None
        self._subscribed: list[BleakGATTCharacteristic] = []
        self._session_cancel = asyncio.Event()
        self._timer_status: int | None = None
        self._next_query: float | None = None
        self._alarm_session: _AlarmState | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._tx.uuid if self._tx is not None else FFE9

    @property
    def alarm_table_schedule_spec(self) -> AlarmTableScheduleSpec | None:
        return self.profile.alarm

    @property
    def supports_device_rename(self) -> bool:
        return self.profile.rename_units > 0

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.clock

    @property
    def supports_single_address_pairing(self) -> bool:
        # Only Q-Plus P1 frames carry a selector for the two halves of one receiver.
        return self._qplus and not self._mx

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def diagnostic_poll_interval(self) -> float | None:
        # The existing query scheduler performs the first poll immediately.
        # A five-second check retains the app's first5/then30-second cadence.
        return 5 if self._mx else None

    async def async_refresh_diagnostics(self) -> None:
        if self._next_query is None:
            return
        now = asyncio.get_running_loop().time()
        if now < self._next_query:
            return
        await self.write_command(codec.STATUS_QUERY)
        self._next_query = now + 30

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(a.key for a in self.profile.actions if a.mode in ("held", "held_zeros"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 60000:
            raise ValueError("Choose a control this bed offers and a duration of up to 60 seconds")

    def _action(self, key: str) -> AppAction:
        for action in self.profile.actions:
            if action.key == key:
                return action
        raise ValueError(
            f"This bed model has no '{key}' control"
        )

    def _shown(self, action: AppAction) -> _Shown:
        """The name and kind of a key as this layout's remote shows it."""
        remote = _REMOTE_CONTROLS.get((self.profile.key, self.profile.layout), {})
        return remote.get(action.key) or _APP_CONTROLS.get(action.key, (action.name, None))

    def _is_position(self, action: AppAction) -> bool:
        name, kind = self._shown(action)
        control = classify(name, kind=kind)
        return control is not None and control.kind is Kind.PRESET

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def button(action: AppAction) -> ControllerButtonSpec | None:
            async def press(controller: BedController) -> None:
                await cast(AppController, controller)._run_action(action.key)

            confirmed_reset = self._qplus and action.key == "reset"
            name, kind = self._shown(action)
            return catalog_button(
                action.key,
                name,
                press,
                kind=kind,
                enforce_confirmation=confirmed_reset,
                combine_confirmed=confirmed_reset,
                invalidates_position=confirmed_reset,
                # The bounded Reset press needs a release even without a card hold.
                confirmed_press_fn=fail_on_lost_release(press) if confirmed_reset else None,
                hold=ControllerHoldSpec(action.key, 0, _CARD_RELEASE_DELAY_MS)
                if action.mode in ("held", "held_zeros")
                else None,
            )

        specs = [
            button(action)
            for action in self.profile.actions
            # The covers move head and foot; the shared Flat button sends flat.
            if action.key not in {"head_up", "head_down", "foot_up", "foot_down", "flat"}
        ]
        if self.profile.shutdown_count:

            async def dismiss(controller: BedController) -> None:
                await controller.stop_wake_routine()

            specs.append(
                catalog_button(
                    "dismiss_alarm",
                    self.profile.shutdown_label,
                    dismiss,
                    kind=Kind.MASSAGE,
                    cancel_movement=False,
                    scheduler_resource="configuration",
                )
            )
        return unique_buttons(specs)

    @property
    def newly_enabled_entities(self) -> frozenset[tuple[str, str]]:
        return frozenset(
            ("button", action.key)
            for action in self.profile.actions
            if action.key in _NOW_ENABLED
        )

    def controller_button_available(self, key: str) -> bool:
        """Old layout entities cannot keep a control admitted after reload."""
        return any(spec.key == key for spec in self.controller_button_specs)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def move(key: str):
            async def run(controller: BedController) -> None:
                await cast(AppController, controller)._run_action(key)

            return run

        return (
            MotorControlSpec(
                "back",
                "back",
                move("head_up"),
                move("head_down"),
                lambda c: c.stop_all(),
                hold=ControllerMotorHoldSpec(
                    "head_up", "head_down", 0, _CARD_RELEASE_DELAY_MS, stop_scope="side"
                ),
            ),
            MotorControlSpec(
                "legs",
                "legs",
                move("foot_up"),
                move("foot_down"),
                lambda c: c.stop_all(),
                hold=ControllerMotorHoldSpec(
                    "foot_up", "foot_down", 0, _CARD_RELEASE_DELAY_MS, stop_scope="side"
                ),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self._zero_g_box:
            return ()
        return (
            massage_timer_sensor_spec(
                "app_timer_status", "app_timer_status", APP_TIMER_STATUS, card=CARD_MASSAGE_TIMER
            ),
        )

    async def _wait(self, milliseconds: float, *, cleanup: bool = False) -> bool:
        """Return true when cancelled; never leave a disconnected session waiting."""
        session = self._session_cancel
        if session.is_set():
            return True
        event = asyncio.Event() if cleanup else self._coordinator.cancel_command
        try:
            async with asyncio.timeout(milliseconds / 1000):
                await event.wait()
            return True
        except TimeoutError:
            return session.is_set()

    def _ready(self) -> None:
        if (
            self.client is None
            or self.client is not self._session_client
            or not self.client.is_connected
            or self._tx is None
            or (self._rx is None and self.profile.roles is None)
            or self._session_cancel.is_set()
        ):
            raise ConnectionError("Both current-session app characteristics must be ready")

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        self._ready()
        session = self._session_cancel
        event = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        for index in range(repeat_count):
            async with self.ble_lock:
                # Resolve and validate inside the BLE lane too. A reconnect
                # while this task waited cannot transplant an old handle.
                self._ready()
                if session is not self._session_cancel:
                    raise ConnectionError("App write belongs to an expired session")
                if event.is_set():
                    note_frame_skipped()
                    return
                admit_frame(event)
                assert self._tx is not None and self.client is not None
                properties = self._tx.properties
                response = "write" in properties and not (
                    self.profile.prefer_unacknowledged_writes
                    and "write-without-response" in properties
                )
                payload = self._format_command_trace_payload(command)
                if payload is not None:
                    self._coordinator.record_command_trace(
                        payload=payload,
                        characteristic_uuid=self._tx.uuid,
                        characteristic_handle=self._tx.handle,
                        response=response,
                        repeat_count=repeat_count,
                        repeat_delay_ms=repeat_delay_ms,
                        command_origin="app_profile",
                        controller_class=type(self).__name__,
                    )
                self._frame_submitted(command)
                await self.client.write_gatt_char(self._tx, command, response=response)
                self._frame_written(command)
                note_frame_written(event)
            if index + 1 < repeat_count and await self._wait(repeat_delay_ms):
                note_frame_skipped()
                return

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if (
            self.client is self._session_client
            and self.client is not None
            and self.client.is_connected
            and (self._rx is not None or self.profile.roles is not None)
            and self._tx is not None
            and not self._session_cancel.is_set()
        ):
            self._notify_callback = callback
            return
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("App session is disconnected")
        status: list[BleakGATTCharacteristic] = []
        if (roles := self.profile.roles) is not None:
            found = {
                (service.uuid.lower(), char.uuid.lower()): char
                for service in client.services
                for char in service.characteristics
            }
            self._tx = found.get(roles.write)
            status = [found[role] for role in roles.status if role in found]
        else:
            tx_uuids = {FFE9, NUS_TX} if self._qplus else {FFE9}
            rx_uuids = {FFE4, NUS_RX} if self._qplus else {FFE4}
            # Independent last match, with no service filter. Q-Plus and Member's Mark also
            # enable notifications on each earlier matching reader.
            for service in client.services:
                for char in service.characteristics:
                    if char.uuid.lower() in tx_uuids:
                        self._tx = char
                    if char.uuid.lower() in rx_uuids:
                        if self.profile.subscribe_all_matches:
                            status.append(char)
                        else:
                            status = [char]
        if status:
            self._rx = status[-1] if self.profile.subscribe_all_matches else status[0]
        if self._tx is None or (self._rx is None and roles is None):
            self.on_disconnect()
            raise ConnectionError(
                "The selected app requires both write and notification characteristics"
            )
        self._session_client = client
        self._session_cancel = asyncio.Event()
        self._notify_callback = callback
        if self._mx:
            self._next_query = asyncio.get_running_loop().time() + 5
        session_cancel = self._session_cancel

        for channel in status:

            def notify(
                _sender: BleakGATTCharacteristic,
                data: bytearray,
                channel: BleakGATTCharacteristic = channel,
            ) -> None:
                if client is self._session_client and not session_cancel.is_set():
                    self._on_notification(channel, data)

            try:
                await client.start_notify(channel, notify)
                self._subscribed.append(channel)
            except (BleakError, TimeoutError) as err:
                if not client.is_connected:
                    raise
                if self._qplus and channel is not self._rx:
                    # Android enables FFE4 locally. A Home Assistant backend
                    # can refuse the extra subscription at the GATT level.
                    _LOGGER.debug("Could not subscribe to an additional Q-Plus reader: %s", err)
                    continue
                if self.profile.subscription_required:
                    raise
                # Only the massage timer arrives this way; the keys work without it.
                _LOGGER.debug(
                    "The bed refused notifications, so its massage timer stays unknown: %s", err
                )
        if self._qplus:
            if self._mx:
                await self._queries((300, 600, 900))
            else:
                await self.write_command(self._frame(codec.RELEASE))
        elif self.profile.clock_init_delay_ms is not None:
            if not await self._wait(self.profile.clock_init_delay_ms):
                await self.sync_clock()

    def on_disconnect(self) -> None:
        self._session_cancel.set()
        self._session_client = None
        self._tx = self._rx = None
        self._subscribed = []
        self._notify_callback = None
        self._next_query = None

    async def stop_notify(self) -> None:
        client, subscribed = self._session_client, self._subscribed
        self.on_disconnect()
        for channel in subscribed:
            if client is not None and client.is_connected:
                await client.stop_notify(channel)

    async def _queries(self, offsets: tuple[int, ...], *, cleanup: bool = False) -> None:
        previous = 0
        for offset in offsets:
            if await self._wait(offset - previous, cleanup=cleanup):
                return
            await self.write_command(
                codec.STATUS_QUERY, cancel_event=asyncio.Event() if cleanup else None
            )
            previous = offset

    @property
    def _qplus(self) -> bool:
        return self.profile.key == "qplus_app"

    @property
    def _mx(self) -> bool:
        return self.profile.p2_keys is not None

    @property
    def _zero_g_box(self) -> bool:
        return self.profile.key == "row_control" and self.profile.layout == "Zero-G Box"

    def _frame(self, mask: int) -> bytes:
        if self.profile.p2_keys is not None:
            # The sparse source builder is private; it grants no arbitrary-mask API.
            return codec.p2(mask if mask in self.profile.p2_keys else codec.RELEASE)
        mask &= 0xFFFFFFFF  # The K1 builders cast their long key to its low 32 bits.
        # Only Q-Plus P1 has an accepted A/B/Both wire selector. The app gives A
        # and B no physical side; a one-address pair sends A for its left side
        # and B for its right.
        if self._qplus:
            side = _PAIR_SELECTORS.get(self.command_side or "", self._side)
            if side != "both":
                return codec.frame(mask, header=0xE6, side=_SIDE_BYTES.get(side, 0))
        return codec.frame(mask)

    def _frame_side(self, frame: bytes) -> int:
        sided = self._qplus and not self._mx
        return self._scoped_side() if sided else super()._frame_side(frame)

    def _starts_position(self, frame: bytes) -> bool:
        return self.profile.tap_preset_stop and any(
            self._is_position(action) and frame == self._frame(action.mask)
            for action in self.profile.actions
        )

    def _supersedes_position(self, frame: bytes) -> bool:
        if not self.profile.tap_preset_stop:
            return False
        masks = (1, 2, 4, 8, 16, 32, 64, 128, 0x50, 0xA0) if self._zero_g_box else (
            1, 2, 4, 8, 16, 32, 64, 128
        )
        p2_keys = self.profile.p2_keys
        return any(frame == self._frame(mask) for mask in masks if p2_keys is None or mask in p2_keys)

    async def _release(self) -> None:
        session = self._session_cancel
        if self._session_client is not self.client or session.is_set():
            return
        if self._mx:
            await self._queries((300, 600, 900), cleanup=True)
        else:
            first, *repeats = self.profile.release_waits_ms
            # A cancelled hold or an expired lease skips the wait before the first zero
            # frame. The app's
            # repeat has its own time limit, and goes out even if the first one failed.
            try:
                await self._settle_release(self._send_zero(first, session, cleanup=False))
            finally:
                for wait_ms in repeats:
                    await self._settle_release(self._send_zero(wait_ms, session, cleanup=True))

    async def _send_zero(self, wait_ms: int, session: asyncio.Event, *, cleanup: bool) -> None:
        if wait_ms:
            await self._wait(wait_ms, cleanup=cleanup)
        if not session.is_set():
            await self.write_command(self._frame(codec.RELEASE), cancel_event=asyncio.Event())

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        action = self._action(control)
        if self._is_position(action):
            duration_ms = min(duration_ms, self.profile.recall_limit_ms)
        self._ready()
        session = self._session_cancel
        elapsed = 0
        started = asyncio.get_running_loop().time()
        zeros = [300, 400, 500] if action.mode == "held_zeros" else []
        try:
            while elapsed < duration_ms:
                elapsed = max(elapsed, int((asyncio.get_running_loop().time() - started) * 1000))
                if elapsed >= duration_ms:
                    break
                if self._coordinator.cancel_command.is_set() or session.is_set():
                    break
                await self.write_command(self._frame(action.mask))
                for offset in tuple(zeros):
                    if offset <= elapsed and not session.is_set():
                        await self.write_command(self._frame(0))
                        zeros.remove(offset)
                elapsed = max(elapsed, int((asyncio.get_running_loop().time() - started) * 1000))
                step = min(100, duration_ms - elapsed)
                if step <= 0 or await self._wait(step):
                    break
                elapsed += step
        finally:
            if not session.is_set():
                await self._release()
        # Source down-scheduled zeros remain after an ordinary early release.
        # Cancelled/disconnected sessions never retain background callbacks.
        for offset in zeros:
            if await self._wait(max(0, offset - elapsed)) or session.is_set():
                return
            await self.write_command(self._frame(0))
            elapsed = max(elapsed, offset)

    async def _run_action(self, key: str) -> None:
        action = self._action(key)
        if action.mode in ("held", "held_zeros"):
            await self.hold_control(
                key, max(1, min(60000, self._coordinator.motor_pulse_count * 100))
            )
            return
        if action.mode == "pulse":
            try:
                await self.write_command(self._frame(action.mask))
                await self._wait(300)
            finally:
                await self._release()
        elif action.mode == "tap_zeros":
            complete = False
            try:
                await self.write_command(self._frame(action.mask))
                for delay in (300, 100, 100):
                    if await self._wait(delay):
                        break
                    await self.write_command(self._frame(0))
                else:
                    complete = True
            finally:
                if not complete:
                    await self._release()
        else:
            loop = asyncio.get_running_loop()
            started_at = loop.time()
            await self.write_command(
                self._frame(action.mask), repeat_count=2 if action.mode == "double" else 1
            )
            if action.status_queries_ms:
                for offset in action.status_queries_ms:
                    # These queries are posted together. ATT completion of an
                    # earlier query does not shift the deadlines of the rest.
                    elapsed = round((loop.time() - started_at) * 1000)
                    if await self._wait(max(0, offset - elapsed)):
                        return
                    await self.write_command(codec.STATUS_QUERY)
            elif self._mx:
                await self._queries(MX_SINGLE_QUERIES_MS)
            if self._is_position(action):
                # One frame starts a move the bed finishes alone. Staying on the
                # link keeps its position notifications coming until it stops.
                await self.follow_autonomous_move()

    async def stop_all(self) -> None:
        if not self.profile.tap_preset_stop or not self._position_may_run:
            await self._release()
            return

        async def tap() -> None:
            # The frame carries the side, which the tap may narrow.
            frame = self._frame(self._action("head_up").mask)
            await self.write_command(frame, cancel_event=asyncio.Event())

        await self._press_then_stop(tap, self._release, repeat=True)

    async def move_head_up(self) -> None:
        await self._run_action("head_up")

    async def move_head_down(self) -> None:
        await self._run_action("head_down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._run_action("foot_up")

    async def move_legs_down(self) -> None:
        await self._run_action("foot_down")

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def preset_flat(self) -> None:
        await self._run_action("flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError("App-labelled opaque keys are not physical memory slots")

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError("No physical memory save command is established")

    def validate_device_rename(self, name: str) -> None:
        self._device_name_frame(name)

    def _device_name_frame(self, name: str) -> bytes:
        if not self.profile.rename_units:
            raise ValueError("This bed cannot be renamed")
        if self.profile.rename_utf8:
            data = name.encode()
            if not data or len(data) > 15:
                raise invalid("okin_remote_bts_name", limit=15)
            return codec.rename(data)
        # Java trim removes only code points <= U+0020.
        name = name.strip("".join(chr(value) for value in range(33)))
        return name_frame(name, max_units=self.profile.rename_units)

    async def rename_device(self, name: str) -> None:
        await self.write_command(self._device_name_frame(name))

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command.startswith(b"\xef\x02"):
            # The whole record holds the typed name, including its checksum.
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    async def sync_clock(self) -> None:
        if not self.profile.clock:
            raise ValueError("This bed has no clock")
        await self.write_command(codec.clock(dt_util.now()))
        await self._wait(500)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        spec = self.alarm_table_schedule_spec
        if spec is None:
            return None
        # The apps keep up to three repeating and three one-time alarms. A slot
        # with weekdays joins the repeating table, one without them the one-time
        # table. The wake vibration is the massage flag.
        if spec.wake_actions:
            return AlarmCapability(
                weekdays=True,
                wake_actions=("none", *(key for key, _ in spec.wake_actions)),
                slots=2 * spec.capacity,
            )
        return AlarmCapability(weekdays=True, massage=True, slots=2 * spec.capacity)

    @property
    def _alarm_state(self) -> _AlarmState:
        """The app's alarm lists by slot, shared by the bed's offline and live controllers.

        The bed has no read-back, so these are the whole tables Home Assistant
        last wrote; a one-time alarm keeps the date it goes off.
        """
        if self._alarm_session is None:
            self._alarm_session = app_session(
                self._coordinator.hass,
                self._coordinator.address,
                ("keeson_alarm_slots", self.profile.key),
                _AlarmState,
                exclusive=False,
            )
        return self._alarm_session

    @property
    def _alarms(self) -> _AlarmSlots:
        return self._alarm_state.slots

    def _alarm_slots(self, alarm: AlarmRequest) -> _AlarmSlots:
        """The stored alarms after this request. A past one-time alarm has gone off."""
        now = alarm.reference_time
        slots = {
            slot: (row, day)
            for slot, (row, day) in self._alarms.items()
            if slot != alarm.slot
            and (
                isinstance(row, WeeklyAlarmRecord)
                or day == now.date() and isinstance(row, OneTimeAlarmRecord) and one_time_pending(row, now)
            )
        }
        if alarm.enabled:
            fields = {
                "enabled": True, "wake": alarm.massage, "hour": alarm.hour,
                "minute": alarm.minute, "wake_action": alarm.wake_action,
            }
            slots[alarm.slot] = (
                (WeeklyAlarmRecord(**fields, weekdays=alarm.weekdays), None)
                if alarm.weekdays
                else (OneTimeAlarmRecord(**fields), now.date())
            )
        return slots

    def _alarm_schedule(self, alarm: AlarmRequest) -> AlarmTableSchedule:
        """Both tables from every stored slot; only the slot's own tables are sent.

        Turning off a slot Home Assistant holds nothing for clears both tables.
        """
        slots = self._alarm_slots(alarm)
        kinds = {
            type(entry[0]) for entry in (self._alarms.get(alarm.slot), slots.get(alarm.slot)) if entry
        }
        dispatch: Literal["both", "weekly", "one_time"] = (
            "both"
            if len(kinds) != 1 or self._alarm_state.needs_both_tables
            else "weekly"
            if WeeklyAlarmRecord in kinds
            else "one_time"
        )
        rows = [slots[slot][0] for slot in sorted(slots)]
        return AlarmTableSchedule(
            weekly=tuple(row for row in rows if isinstance(row, WeeklyAlarmRecord)),
            one_time=tuple(row for row in rows if isinstance(row, OneTimeAlarmRecord)),
            dispatch=dispatch,
            reference_time=alarm.reference_time,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        spec = self.alarm_table_schedule_spec
        if spec is None:
            raise ValueError("This bed has no alarm")
        spec.validate(self._alarm_schedule(alarm))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        slots = self._alarm_slots(alarm)

        def commit(delivery: Delivery) -> None:
            # Keep the slots only once every table they changed reached the bed,
            # also when the task is cancelled in the pause after the last write.
            if delivery is Delivery.SENT:
                self._alarms.clear()
                self._alarms.update(slots)
                self._alarm_state.needs_both_tables = False
                self._coordinator.save_app_state(self)
            elif delivery is Delivery.PARTIAL:
                # A table may have replaced its contents before STOP or a link
                # failure. Reconcile both on the next explicit alarm request.
                self._alarm_state.needs_both_tables = True
                self._coordinator.save_app_state(self)

        with delivered(commit):
            await self.configure_alarm_table_schedule(self._alarm_schedule(alarm))

    @property
    def persisted_app_state(self) -> Mapping[str, Any] | None:
        if self.alarm_table_schedule_spec is None:
            return None
        return {
            **({"needs_both_tables": True} if self._alarm_state.needs_both_tables else {}),
            "alarms": {
                str(slot): [
                    row.hour,
                    row.minute,
                    list(getattr(row, "weekdays", ())),
                    row.wake_action if row.wake_action != "none" else row.wake,
                    None if day is None else day.isoformat(),
                ]
                for slot, (row, day) in self._alarms.items()
            }
        }

    @property
    def persisted_app_state_key(self) -> str | None:
        return self.profile.key

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        stored = state.get("alarms", {})
        needs_both_tables = state.get("needs_both_tables", False)
        capability = self.alarm_capability
        if not isinstance(stored, dict) or type(needs_both_tables) is not bool or capability is None and (
            stored or needs_both_tables
        ):
            raise ValueError("Invalid stored alarms")
        alarms: _AlarmSlots = {}
        for slot, fields in stored.items():
            if (
                capability is None
                or not isinstance(fields, list)
                or len(fields) != 5
                or not str(slot).isdigit()
                or not 1 <= int(slot) <= capability.slots
            ):
                raise ValueError("Invalid stored alarm")
            hour, minute, weekdays, wake, day = fields
            if (
                type(hour) is not int or not 0 <= hour <= 23
                or type(minute) is not int or not 0 <= minute <= 59
                or not isinstance(weekdays, list)
                or any(type(weekday) is not int or not 0 <= weekday <= 6 for weekday in weekdays)
                or (type(wake) is not bool and wake not in capability.wake_actions)
                or (day is None) != bool(weekdays)
            ):
                raise ValueError("Invalid stored alarm")
            row = {
                "enabled": True, "wake": wake is True, "hour": hour, "minute": minute,
                "wake_action": wake if isinstance(wake, str) else "none",
            }
            alarms[int(slot)] = (
                (WeeklyAlarmRecord(**row, weekdays=tuple(sorted(set(weekdays)))), None)
                if weekdays
                else (OneTimeAlarmRecord(**row), date.fromisoformat(day))
            )
        self._alarms.clear()
        self._alarms.update(alarms)
        self._alarm_state.needs_both_tables = needs_both_tables

    async def configure_alarm_table_schedule(self, schedule: AlarmTableSchedule) -> None:
        spec = self.alarm_table_schedule_spec
        if spec is None:
            raise ValueError("This bed has no alarm")
        weekly, one_time = spec.encode(schedule)
        frames = (
            (weekly, one_time)
            if schedule.dispatch == "both"
            else (weekly,)
            if schedule.dispatch == "weekly"
            else (one_time,)
        )
        sent = 0
        try:
            for frame in frames:
                await self.write_command(frame)
                sent += 1
                if len(frames) > 1 and sent == len(frames) and not spec.pause_after_both:
                    break
                if await self._wait(spec.dispatch_delay_ms):
                    break
        except asyncio.CancelledError:
            if sent < len(frames):
                note_frame_skipped()  # Cancelled before a table went out.
            raise
        if sent < len(frames):
            note_frame_skipped()  # STOP: the other table stays unsent.

    async def stop_wake_routine(self) -> None:
        if not self.profile.shutdown_count:
            raise ValueError("This bed's alarm cannot be dismissed from Home Assistant")
        for _ in range(self.profile.shutdown_count):
            await self.write_command(codec.ALARM_DISMISS)
            if await self._wait(self.profile.shutdown_delay_ms):
                return

    def _timer_byte(self, data: bytes) -> int | None:
        parser = self.profile.key
        if parser == "emmas_remote":
            index = {16: 14, 19: 15}.get(len(data))
            if index is None or data[index - 1] & 32 or any(data[7:10]):
                return None
            return data[index]
        if len(data) == 16:
            if parser == "qplus_app" and data[:3] == b"\xa5\x0b\x0d":
                value = int.from_bytes(data[3:5], "big")
                return (value - 1) // 600 + 1 if 1 <= value <= 1800 else 255
            if data[13] & 32:
                return None
            if parser in ("qplus_app", "ergo_slim") and any(data[7:10]):
                return None
            return data[14]
        if len(data) == 19:
            if parser in ("omazz_adjusto_iii", "serta_mp_remote", "lotus_slimflex"):
                return None
            if parser == "ergomotion_app":
                return data[14] if data[0] == 0xF1 else data[15]
            if parser == "ergo_slim":
                return data[14] if data[0] == 0xF1 else data[15] if data[0] == 0xF4 else None
            if parser == "qplus_app":
                if any(data[7:10]):
                    return None
                return None if data[16] & 2 else data[15]
            return None if data[14] & 32 else data[15]
        if len(data) == 20 and parser not in ("serta_mp_remote", "lotus_slimflex"):
            return data[14]
        if len(data) == 23 and parser in ("omazz_adjusto_iii", "qplus_app"):
            return data[15]
        return None

    def _on_notification(self, channel: BleakGATTCharacteristic, data: bytearray) -> None:
        self.forward_raw_notification(channel.uuid, bytes(data))
        self._parse_notification(bytes(data))

    def _parse_notification(self, data: bytes | None) -> None:
        if not data:
            return
        if self._zero_g_box:
            return
        status = self._timer_byte(data)
        minutes = None if status is None else app_timer_minutes(status)
        if minutes is not None:
            self._timer_status = minutes
            self.forward_controller_state_updates(APP_TIMER_STATUS(minutes))
