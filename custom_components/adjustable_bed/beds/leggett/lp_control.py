"""LP Control's Richmat receiver: the ``lp_control`` profile over the Richmat 6E codec.

LP Control finds this receiver by its ``FEE9`` service and writes classic
``6E 01 00 code`` keys to the WiLinke characteristic. The user's choice of
motors, massage and light sets the controls, as the app's setup does. A
receiver with a Device Information model number is "enhanced": its model is a
capability mask, and the app adds massage levels and modes, sonic massage, a
colour light, settings, alarms and the clock as ``6E 20`` records. See
``profiles/lp_control.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING, CARD_MASSAGE, CARD_UTILITY
from ...codec import richmat as codec
from ...command_scheduler import (
    Delivery,
    copy_context_without_command,
    delivered,
    recheck_next_frame,
)
from ...const import DEVICE_INFO_READ_TIMEOUT, LEGGETT_RICHMAT_CHAR_UUID
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles import lp_control
from ...profiles.richmat_stop import HEAD_UP, StopKeys
from ...state_keys import (
    LIGHT_LEVEL,
    REMOTE_CONTROL_LOCK,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import (
    MUSIC_KEYS,
    Kind,
    catalog_button,
    confirmed_memory_button,
    massage_button,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from ..richmat.controller import RichmatProfileController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
# A state read never holds the link, and so its idle handoff, longer than this.
_READ_WRITE_TIMEOUT: Final = 1.0

# Each motor's entity key; the head and foot keep the MlRM route's keys.
_SPECS: dict[str, tuple[str, str]] = {
    "head": ("back", "back"),
    "feet": ("legs", "legs"),
    "pillow": ("pillow", "pillow"),
    "lumbar": ("lumbar", "lumbar"),
    "head_2": ("second_head", "lp_control_second_head"),
}
_MOTOR_COVER_KEYS: Final = frozenset(("cover", key) for key, _translation in _SPECS.values())
_MASSAGE_ON: Final = StateKey[bool | None]("lp_control_massage")
_MASSAGE_MODE: Final = StateKey[str | None]("lp_control_massage_mode")
_SONIC_LEVEL: Final = StateKey[str | None]("lp_control_sonic_level")
_SONIC_FREQUENCY: Final = StateKey[str | None]("lp_control_sonic_frequency")
_MOTION_LIGHT: Final = StateKey[bool | None]("lp_control_motion_light")
_BED_DETECTION: Final = StateKey[bool | None]("lp_control_bed_detection")
_PRESS_AND_HOLD: Final = StateKey[bool | None]("lp_control_press_and_hold")
_SPECIAL_MEMORY: Final = StateKey[bool | None]("lp_control_special_memory")
_AUDIO_PLAYING: Final = StateKey[bool | None]("lp_control_audio_playing")
_SPEAKER_PAIRING: Final = StateKey[bool | None]("lp_control_speaker_pairing")
_SPEAKER_PLAYER: Final = "lp_control_speaker"
_ANTI_SNORE: Final = StateKey[bool | None]("lp_control_anti_snore")
# The settings each reported switch shows. The app shows no anti-snore or
# Frame7 state; the reported Frame7 decides its saved positions instead.
_SETTINGS: Final[dict[lp_control.Setting, StateKey[bool | None]]] = {
    "audio_playing": _AUDIO_PLAYING,
    "speaker_pairing": _SPEAKER_PAIRING,
    "anti_snore": _ANTI_SNORE,
    "motion_light": _MOTION_LIGHT,
    "bed_detection": _BED_DETECTION,
    "press_and_hold": _PRESS_AND_HOLD,
    "special_memory": _SPECIAL_MEMORY,
}


class _AlarmKeys(NamedTuple):
    time: StateKey[str | None]
    enabled: StateKey[bool | None]
    weekdays: StateKey[tuple[str, ...] | None]
    wake_action: StateKey[str | None]

    def show(self, alarm: lp_control.AlarmSlot | None, *, frame7: bool = False) -> tuple[StateUpdate, ...]:
        """One slot's state; None is an empty slot."""
        if alarm is None:
            return (self.time(None), self.enabled(None), self.weekdays(None), self.wake_action(None))
        time = f"{alarm.hour:02d}:{alarm.minute:02d}" if alarm.hour < 24 and alarm.minute < 60 else None
        return (
            self.time(time),
            self.enabled(alarm.enabled),
            self.weekdays(tuple(WEEKDAYS[day] for day in alarm.weekdays)),
            self.wake_action(alarm.wake_action(frame7=frame7)),
        )


_ALARMS: Final = {
    slot: _AlarmKeys(
        StateKey(f"lp_control_alarm_{slot}"),
        StateKey(f"lp_control_alarm_{slot}_enabled"),
        StateKey(f"lp_control_alarm_{slot}_weekdays"),
        StateKey(f"lp_control_alarm_{slot}_wake_action"),
    )
    for slot in range(lp_control.ALARM_SLOTS + 1)
}
# The massage page's Audio tab: (key, name, frame).
_AUDIO_BUTTONS: Final = (
    ("lp_control_audio_play", "Play music", lp_control.audio_play(True)),
    ("lp_control_audio_pause", "Pause music", lp_control.audio_play(False)),
    ("lp_control_audio_volume_up", MUSIC_KEYS[0xD4], lp_control.audio_volume(True)),
    ("lp_control_audio_volume_down", MUSIC_KEYS[0xD5], lp_control.audio_volume(False)),
    ("lp_control_audio_next", MUSIC_KEYS[0xD3], lp_control.audio_track(True)),
    ("lp_control_audio_previous", MUSIC_KEYS[0xD2], lp_control.audio_track(False)),
)
_AUDIO_BUTTON_KEYS: Final = frozenset({
    _SPEAKER_PAIRING,
    *(key for key, _label, _frame in _AUDIO_BUTTONS),
})
_AUDIO_ENTITY_KEYS: Final = frozenset({
    *(("button", key) for key in _AUDIO_BUTTON_KEYS),
    ("binary_sensor", _AUDIO_PLAYING),
    ("media_player", f"controller_media_player_{_SPEAKER_PLAYER}"),
})
_ANY_MASSAGE: Final = (
    lp_control.HEAD_MASSAGE
    | lp_control.FOOT_MASSAGE
    | lp_control.SONIC_HEAD_MASSAGE
    | lp_control.SONIC_FOOT_MASSAGE
)
_SONIC: Final = lp_control.SONIC_HEAD_MASSAGE | lp_control.SONIC_FOOT_MASSAGE
_SLEEP_FRAMES: Final = frozenset(codec.command(code, side) for side, code in lp_control.SLEEP_POSITIONS)
_LAST_POSITION_WAS_SLEEP: Final = StateKey[bool]("lp_control_last_position_was_sleep")


class LpControlRichmatController(RichmatProfileController):
    """LP Control on a Richmat receiver, with the motors and pages the user chose."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        motors: str | None,
        massage: bool,
        light: bool,
        enhanced: bool | None = False,
        capabilities: int | None = None,
        frame7: bool | None = None,
        repeat_presets: bool = False,
        write_with_response: bool = True,
    ) -> None:
        super().__init__(
            coordinator,
            lp_control.profile(motors, massage=massage, light=light, enhanced=enhanced is True),
            char_uuid=LEGGETT_RICHMAT_CHAR_UUID,
            write_with_response=write_with_response,
        )
        self._configured_motors = lp_control.motors(motors)
        self._enhanced = enhanced
        self._repeat_presets = repeat_presets and not enhanced
        self._caps = capabilities if enhanced else None
        # The last Frame7 state the box reported, kept as the app keeps it;
        # None until a first report, when the model's Frame7 bit still decides.
        self._frame7 = frame7 if enhanced else None
        self._frame7_client: BleakClient | None = None
        self._frame7_report = asyncio.Event()
        self._alarm_slots: dict[int, lp_control.AlarmSlot] = {}
        self._rx_client: BleakClient | None = None
        self._model_client: BleakClient | None = None
        self._confirmed_model_client: BleakClient | None = None
        self._notification_session: object | None = None
        self._stop_client: BleakClient | None = None
        self._valid_massage_zone: str | None = None
        self._massage_report_versions: dict[str, int] = {}
        # The link whose reports may store a changed Frame7.
        self._session: ControllerSession | None = None

    def _has(self, capability: int) -> bool:
        return bool((self._caps or 0) & capability)

    @property
    def _sleep_positions(self) -> bool:
        """Sleep 1 to 3: the reported Frame7 state, else the model's Frame7 bit.

        A link that ends before the box reports Frame7 (release mode) keeps the
        buttons the model's bit gave before any report.
        """
        return self._frame7 if self._frame7 is not None else self._has(lp_control.FRAME7)

    @property
    def _motors(self) -> tuple[str, ...]:
        if self._caps is None:
            return self._configured_motors
        return tuple(
            motor for motor, capability in lp_control.MOTOR_CAPABILITIES.items()
            if self._has(capability)
        )

    @property
    def has_pillow_support(self) -> bool:
        return "pillow" in self._motors

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self._motors

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._motors)

    def _check_unlocked(self) -> None:
        if self._coordinator.controller_state.get(REMOTE_CONTROL_LOCK):
            raise self.not_supported("movement while the bed is locked")

    @property
    def stop_keys(self) -> StopKeys | None:
        keys = super().stop_keys
        if keys is not None and not self._can_interrupt_position():
            return replace(keys, tap=None)
        return keys

    def _can_interrupt_position(self) -> bool:
        state = self._coordinator.controller_state
        return (
            "head" in self._motors and (not self._enhanced or self._caps is not None)
            and not (state.get(REMOTE_CONTROL_LOCK) or state.get(_LAST_POSITION_WAS_SLEEP))
        )

    async def _write_stop_key(self, code: int) -> None:
        def validate() -> None:
            if code == HEAD_UP and not self._can_interrupt_position():
                raise self.not_supported("stopping the running preset")

        await self.write_command(
            self._build_command(code), cancel_event=asyncio.Event(), before_write=validate,
            expected_client=self._stop_client,
        )

    async def stop_all(self) -> None:
        if self._position_may_run and (keys := self.stop_keys) is not None and keys.tap is None:
            raise self.not_supported("stopping the running preset")
        self._stop_client = self.client
        try:
            await super().stop_all()
        finally:
            self._stop_client = None

    def _starts_position(self, frame: bytes) -> bool:
        return super()._starts_position(frame) or frame in _SLEEP_FRAMES

    def _frame_submitted(self, frame: bytes) -> None:
        if self._starts_position(frame):
            # The established ordinary-preset interrupt has no verified equivalent for Sleep.
            sleep = frame in _SLEEP_FRAMES
            if sleep != bool(self._coordinator.controller_state.get(_LAST_POSITION_WAS_SLEEP)):
                self.forward_controller_state_updates(_LAST_POSITION_WAS_SLEEP(sleep))
        super()._frame_submitted(frame)

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *, expected_client: BleakClient | None = None, before_write: Callable[[], None] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            self._char_uuid, command, repeat_count=repeat_count, repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event, response=self._write_with_response, wall_clock_pacing=True,
            expected_client=expected_client if expected_client is not None else self.client,
            before_write=before_write, settle_write=True, write_timeout=0.5,
        )

    async def _write_if_supported(
        self, frame: bytes, supported: Callable[[], bool], feature: str,
    ) -> None:
        def validate() -> None:
            if not supported():
                raise self.not_supported(feature)

        validate()
        await self.write_command(frame, before_write=validate)

    async def _move(self, button: lp_control.Button) -> None:
        motor = button.rsplit("_", 1)[0]
        if motor not in self._motors:
            raise self.not_supported(f"{motor} movement")
        self._check_unlocked()
        await self._move_axis(motor, self._code(button))

    async def _move_axis(self, motor: str, code: int) -> None:
        def validate() -> None:
            if motor not in self._motors:
                raise self.not_supported(f"{motor} movement")
            self._check_unlocked()

        validate()
        delay = lp_control.REFRESH_MS
        await self.write_command(
            self._build_command(code),
            repeat_count=self.leased_hold_refreshes(delay) or self._coordinator.motor_pulse_count,
            repeat_delay_ms=delay, before_write=validate,
        )

    def _offers(self, button: str, capability: int) -> bool:
        """A legacy key the user's pages, or an enhanced receiver's model, offer.

        An enhanced receiver's profile carries every key; its model, which can
        change on a link that stays up, decides which of them are shown.
        """
        if self._enhanced:
            return self._has(capability) and button in (self.profile.codes or {})
        return button in (self.profile.codes or {})

    def _light_power(self) -> bool | None:
        """The last delivered power state, kept by the coordinator across links."""
        return self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON)

    # --- Motors and memories ------------------------------------------------

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        moves = {
            "head": ("move_head_up", "move_head_down", "move_head_stop"),
            "feet": ("move_feet_up", "move_feet_down", "move_feet_stop"),
            "pillow": ("move_pillow_up", "move_pillow_down", "move_pillow_stop"),
            "lumbar": ("move_lumbar_up", "move_lumbar_down", "move_lumbar_stop"),
            "head_2": ("move_second_head_up", "move_second_head_down", "move_second_head_stop"),
        }
        return tuple(
            MotorControlSpec(
                key=_SPECS[motor][0],
                translation_key=_SPECS[motor][1],
                open_fn=lambda ctrl, name=moves[motor][0]: getattr(ctrl, name)(),
                close_fn=lambda ctrl, name=moves[motor][1]: getattr(ctrl, name)(),
                stop_fn=lambda ctrl, name=moves[motor][2]: getattr(ctrl, name)(),
                max_angle=45 if motor == "feet" else 68,
                available_fn=lambda ctrl, motor=motor: (
                    isinstance(ctrl, LpControlRichmatController) and motor in ctrl._motors
                ),
            )
            for motor in self._motors
        )

    async def move_second_head_up(self) -> None:
        await self._move_axis("head_2", lp_control.SECOND_HEAD_UP)

    async def move_second_head_down(self) -> None:
        await self._move_axis("head_2", lp_control.SECOND_HEAD_DOWN)

    async def move_second_head_stop(self) -> None:
        await self.stop_all()

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"program_memory_{slot}" for slot in self.memory_slots_programmed_by_presets)

    def controller_button_available(self, key: str) -> bool:
        if key in _AUDIO_BUTTON_KEYS:
            return self._has_audio
        return super().controller_button_available(key)

    def validate_button_press(self, key: str) -> None:
        super().validate_button_press(key)
        if key in _AUDIO_BUTTON_KEYS and not self._has_audio:
            raise self.not_supported("the bed's speaker")
        if key.startswith(("preset_", "program_memory_", "lp_control_sleep_")):
            self._check_unlocked()

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        self._check_unlocked()

    def validate_memory_programming(self, memory_num: int) -> None:
        self._check_unlocked()

    def command_capabilities_require_live(self, action: str) -> bool:
        return action in ("motor", "motor_press", "memory") and self._enhanced is not False

    def validate_live_motor(self) -> None:
        if self._enhanced is not False and (
            self._confirmed_model_client is None or self._confirmed_model_client is not self.client
        ):
            raise self.not_supported("movement without a current model report")
        self._check_unlocked()

    async def program_memory(self, memory_num: int) -> None:
        """Repeat the slot's save key for about six seconds, as the app does."""
        self._check_unlocked()
        if not 1 <= memory_num <= len(self.profile.memory):
            raise self.not_supported(f"saving memory {memory_num}")
        await self.write_command(
            self._build_command(self.profile.memory[memory_num - 1][1]),
            repeat_count=lp_control.SAVE_REPEATS,
            repeat_delay_ms=lp_control.REFRESH_MS,
            before_write=self._check_unlocked,
        )

    async def recall_sleep_position(self, number: int) -> None:
        """Send the Frame7 sleep key once."""
        feature = f"Sleep {number}"
        if not 1 <= number <= 3:
            raise self.not_supported(f"Sleep {number}")
        self._check_unlocked()
        client = await self._require_frame7(feature)
        side, code = lp_control.SLEEP_POSITIONS[number - 1]

        def validate() -> None:
            self._check_unlocked()
            self._check_frame7(client, feature)

        await self.write_command(codec.command(code, side), expected_client=client, before_write=validate)

    def _check_frame7(self, client: BleakClient, feature: str) -> None:
        if self._frame7_client is not client or self._frame7 is not True:
            raise self.not_supported(feature)

    async def _require_frame7(self, feature: str) -> BleakClient:
        """Resolve the mode on the link that will receive the command."""
        client = self.client
        if client is None or client is not self._rx_client:
            raise self.not_supported(feature)
        if self._frame7_client is not client:
            self._frame7_report.clear()
            await self._write_gatt_with_retry(
                self._char_uuid, lp_control.FRAME7_READ, response=self._write_with_response,
                expected_client=client, track_command_write=False, write_timeout=_READ_WRITE_TIMEOUT,
            )
            try:
                async with asyncio.timeout(_READ_WRITE_TIMEOUT):
                    await cancellable(self._frame7_report.wait(), self._coordinator.cancel_command)
            except TimeoutError as err:
                raise self.not_supported(feature) from err
        if self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        self._check_frame7(client, feature)
        return client

    async def _recall(self, code: int) -> None:
        self._check_unlocked()
        # The no-model saved-position screen can keep the key active for 5 s.
        # Widget-style and saved older layouts use one write.
        repeat = self._repeat_presets and (
            code == self._code("flat") or any(code == recall for recall, _ in self.profile.memory)
        )
        if repeat:
            await self._repeat_position(code, lp_control.PRESET_TAP_MS)
            return
        await self.write_command(self._build_command(code), before_write=self._check_unlocked)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if self._repeat_presets:
            return ("flat", "memory_1", "memory_2", "memory_3")
        return ()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self._check_unlocked()
        if control not in self.held_control_options:
            raise self.not_supported(f"holding {control}")
        code = self._code("flat") if control == "flat" else self.profile.memory[int(control[-1]) - 1][0]
        await self._repeat_position(code, duration_ms)

    @property
    def supports_held_memory_recall(self) -> bool:
        return self._repeat_presets

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        if not self._repeat_presets or not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported(f"holding memory {slot}")
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def _repeat_position(self, code: int, duration_ms: int) -> None:
        event = self._coordinator.cancel_command
        client = self.client
        if client is None:
            raise BedNotConnectedError
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        frame = self._build_command(code)
        while not event.is_set() and loop.time() < deadline:
            started = loop.time()
            await self._write_gatt_with_retry(
                self._char_uuid, frame, response=self._write_with_response,
                expected_client=client, settle_write=True, write_timeout=0.5, write_deadline=deadline,
                before_write=self._check_unlocked,
            )
            delay = min(started + lp_control.PRESET_REFRESH_MS / 1000, deadline) - loop.time()
            if delay > 0:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(delay):
                        await event.wait()

    # --- The enhanced receiver's capabilities --------------------------------

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Read the model record and start the receiver-state refresh.

        An enhanced receiver's state is then read as the app does, behind the
        command that opened the link.
        """
        client = self.client
        if self._enhanced and client is not None:
            self._session = session
            with contextlib.suppress(BleakError, TimeoutError, OSError):
                async with self.ble_lock, asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                    model = bytes(await client.read_gatt_char(lp_control.MODEL_NUMBER))
                if session.is_current():
                    self._read_model(model)
            if session.is_current():
                self._refresh_combined_massage()
        session.persist_capability_snapshot()
        if self._rx_client is not None:
            self._queue_state_reads(session.is_current)

    def _read_model(self, value: bytes) -> None:
        mask = lp_control.capabilities(value.decode("utf-8", "replace"))
        if mask is None:
            return
        self._confirmed_model_client = self.client
        model_was_known = self._caps is not None
        had_audio = self._has_audio
        self._caps = mask
        updates: list[StateUpdate] = []
        if had_audio != self._has_audio:
            state = self._coordinator.controller_state
            # Attached entities need an availability update on either live transition.
            updates.extend(
                key(None) for key in (_AUDIO_PLAYING, _SPEAKER_PAIRING)
                if model_was_known or state.get(key) is not None
            )
        if len(value) >= 13:
            updates.append(REMOTE_CONTROL_LOCK(bool(value[12] & 0x80)))
        if updates:
            self.forward_controller_state_updates(*updates)

    # --- The enhanced receiver's state ----------------------------------------

    @property
    def requires_notification_channel(self) -> bool:
        """An enhanced receiver reports its state on RX whether or not angles are read."""
        return self._enhanced is True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to RX where it notifies or indicates, as the app does.

        Controls never depend on it, so a refused subscription only leaves the
        state unread.
        """
        await super().start_notify(callback)
        client = self.client
        if not self._enhanced or client is None:
            return
        session = self._notification_session = object()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._notification_session is not session or self.client is not client or not client.is_connected:
                return
            value = bytes(data)
            self.forward_raw_notification(sender.uuid, value)
            if sender.uuid.lower() == lp_control.MODEL_NUMBER and self._model_client is client:
                previous = self._caps
                self._read_model(value)
                if self._caps != previous:
                    self._refresh_combined_massage()
                    self._persist_reported_capabilities()
            elif sender.uuid.lower() == lp_control.RX and self._rx_client is client:
                self._show(lp_control.decode(value), client)

        for uuid in (lp_control.MODEL_NUMBER, lp_control.RX):
            char = client.services.get_characteristic(uuid)
            if char is None or not {"notify", "indicate"}.intersection(char.properties):
                continue
            try:
                async with self.ble_lock, asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                    await client.start_notify(uuid, receive)
            except (BleakError, TimeoutError) as err:
                _LOGGER.debug("LP Control state reports unavailable on %s: %r", client.address, err)
                continue
            if uuid == lp_control.MODEL_NUMBER:
                self._model_client = client
            else:
                self._rx_client = client

    async def stop_notify(self) -> None:
        subscriptions = ((self._model_client, lp_control.MODEL_NUMBER), (self._rx_client, lp_control.RX))
        self._notification_session = None
        self._model_client = self._rx_client = None
        self._frame7_client = None
        self._frame7_report.set()
        self._alarm_slots.clear()
        try:
            for client, uuid in subscriptions:
                if client is not None and client.is_connected:
                    with contextlib.suppress(BleakError):
                        await client.stop_notify(uuid)
        finally:
            await super().stop_notify()

    def on_disconnect(self) -> None:
        self._notification_session = None
        self._confirmed_model_client = None
        super().on_disconnect()
        self._model_client = self._rx_client = None
        self._frame7_client = None
        self._frame7_report.set()
        self._alarm_slots.clear()
        self._session = None
        self._valid_massage_zone = None

    def _queue_state_reads(self, is_current: Callable[[], bool]) -> None:
        """Send the app's state reads, 200 ms apart, on this link while it lasts.

        Each read is its own short query: it waits behind any command, never
        reopens or holds the link, and the pacing between reads holds nothing.
        A read a replacing command pre-empted is sent again after it.
        """
        coordinator = self._coordinator
        client = self._rx_client

        def ready() -> bool:
            return is_current() and self._rx_client is client and coordinator.controller is self

        def send(frame: bytes) -> Callable[[BedController], Coroutine[Any, Any, None]]:
            async def write(controller: BedController) -> None:
                await self._write_state_read(frame, client=client, background=True)

            return write

        async def run() -> None:
            pending = list(lp_control.STATE_READS)
            while pending:
                await asyncio.sleep(lp_control.READ_INTERVAL_MS / 1000)
                if not ready():
                    return
                try:
                    await coordinator.async_execute_controller_query(
                        send(pending[0]), skip_disconnect=True, run_if=ready,
                        preserve_idle_deadline=True,
                    )
                except asyncio.CancelledError:
                    if (task := asyncio.current_task()) is not None and task.cancelling():
                        raise
                    continue  # A command took the link first.
                except (BedNotConnectedError, BleakError, ConnectionError, TimeoutError):
                    return
                pending.pop(0)

        # Started inside the connecting command, but not part of it.
        copy_context_without_command().run(
            lambda: coordinator.entry.async_create_background_task(
                coordinator.hass, run(), "LP Control bed state",
            )
        )

    async def _write_state_read(self, frame: bytes, *, client: BleakClient | None, background: bool = False) -> None:
        def clear_alarms() -> None:
            # The receiver returns existing slots only.
            self._alarm_slots.clear()
            self.forward_controller_state_updates(
                *(update for keys in _ALARMS.values() for update in keys.show(None))
            )

        await self._write_gatt_with_retry(
            self._char_uuid, frame, response=self._write_with_response,
            expected_client=client, track_command_write=not background, write_timeout=_READ_WRITE_TIMEOUT,
            on_submit=clear_alarms if frame == lp_control.ALARM_READ else None,
        )

    def _show(self, reports: list[lp_control.Report], client: BleakClient) -> None:
        """Publish what the receiver reported to the entities that show it."""
        updates: list[StateUpdate] = []
        light: tuple[int, int, int] | None = None
        levels: dict[str, int | None] = {}
        changed_slots: dict[int, lp_control.AlarmSlot | None] = {}
        was_frame7 = self._frame7_client is client and self._frame7 is True
        for report in reports:
            match report:
                case lp_control.MassageLevel(zone, level):
                    self._valid_massage_zone = zone
                    self._massage_report_versions[zone] = self._massage_report_versions.get(zone, 0) + 1
                    levels[zone] = level
                case lp_control.MassageMode(mode):
                    updates.append(_MASSAGE_MODE(mode))
                case lp_control.SonicLevel(level):
                    updates.append(_SONIC_LEVEL(level))
                case lp_control.SonicFrequency(frequency):
                    updates.append(_SONIC_FREQUENCY(frequency))
                case lp_control.SettingState("frame7", on):
                    self._report_frame7(client, on)
                case lp_control.SettingState("audio_playing" | "speaker_pairing", _) if not self._has_audio:
                    continue
                case lp_control.SettingState(setting, on):
                    if key := _SETTINGS.get(setting):
                        updates.append(key(on))
                case lp_control.LightColor(rgb):
                    light = rgb
                case lp_control.AlarmSlot(slot=slot) if slot in _ALARMS:
                    self._alarm_slots[slot] = changed_slots[slot] = report
                case lp_control.AlarmDeleted(slot=slot) if slot in _ALARMS:
                    self._alarm_slots.pop(slot, None)
                    changed_slots[slot] = None
        frame7 = self._frame7_client is client and self._frame7 is True
        for slot, alarm in changed_slots.items():
            updates += _ALARMS[slot].show(alarm, frame7=frame7)
        if frame7 != was_frame7:
            # The state query returns alarms before Frame7. Reinterpret keys
            # already reported on this link when its actual mode changes.
            for slot, alarm in self._alarm_slots.items():
                if slot not in changed_slots:
                    action = alarm.wake_action(frame7=frame7)
                    if action != alarm.wake_action(frame7=was_frame7):
                        updates.append(_ALARMS[slot].wake_action(action))
        if light is not None:
            # The last colour wins, matched against what was published before.
            updates += self._light_report(light)
        if levels:
            updates += self._massage_updates(levels)
        if updates:
            self.forward_controller_state_updates(*updates)

    def _report_frame7(self, client: BleakClient, on: bool) -> None:
        """Keep a reported Frame7 state, which decides the saved positions.

        The app shows Sleep 1 to 3 while the box reports Frame7 and keeps the
        last report for later. A change is stored like a model learned on the
        link, so the buttons follow.
        """
        self._frame7_client = client
        self._frame7_report.set()
        if on != self._frame7:
            self._frame7 = on
            self._persist_reported_capabilities()

    def _persist_reported_capabilities(self) -> None:
        session = self._session
        if session is not None and session.is_current() and self._coordinator.controller is self:
            session.persist_capability_snapshot(reconcile=True)

    def _light_report(self, rgb: tuple[int, int, int]) -> tuple[StateUpdate, ...]:
        """A reported colour: any but black is on.

        The app sums the colour's signed bytes instead, which also calls a few
        lit colours such as ``FF 01 00`` off.

        The colour is the one the box shows, brightness included. A report of
        the colour and brightness last published keeps them; any other is
        shown at full brightness, as the app's slider does.
        """
        if not self.supports_lights:
            return ()
        if not any(rgb) or not self.supports_light_color_control:
            return (UNDER_BED_LIGHTS_ON(any(rgb)),)
        state = self._coordinator.controller_state
        shown, level = state.get(UNDER_BED_LIGHTS_RGB), state.get(LIGHT_LEVEL) or 255
        if shown and lp_control.premultiplied_rgb(shown, level) == rgb:
            return (UNDER_BED_LIGHTS_ON(True),)
        return (UNDER_BED_LIGHTS_ON(True), UNDER_BED_LIGHTS_RGB(rgb), LIGHT_LEVEL(255))

    @property
    def has_dynamic_buttons(self) -> bool:
        return self._enhanced is True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        # Earlier releases used the configured layout for motors and massage
        # settings for audio. Preserve those identities through model gating.
        return super().retained_entity_keys | self.live_withdrawal_entity_keys

    @property
    def live_withdrawal_entity_keys(self) -> frozenset[tuple[str, str]]:
        if self._enhanced is False:
            return _AUDIO_ENTITY_KEYS
        return _AUDIO_ENTITY_KEYS | _MOTOR_COVER_KEYS

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        # A model learned on a link that stays up reconciles in place.
        return CapabilitySnapshotPolicy(deferred_reload=True, reconcile_on_persistent_link=True)

    def capability_snapshot(self) -> dict[str, object]:
        return {"enhanced": self._enhanced, "capabilities": self._caps, "frame7": self._frame7}

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            "enhanced": self._enhanced,
            "capabilities": f"{self._caps:05X}" if self._caps is not None else None,
            "frame7": self._frame7,
            "reported_massage_zone": self._valid_massage_zone,
        }

    # --- Lights -------------------------------------------------------------

    @property
    def supports_lights(self) -> bool:
        return self._offers("light_toggle", lp_control.UNDER_BED_LIGHT | lp_control.RGB_LIGHT)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_color_control(self) -> bool:
        return self._has(lp_control.RGB_LIGHT)

    @property
    def supports_explicit_light_on_control(self) -> bool:
        """No: the receiver shows a colour light as on while its colour is not black.

        The app's light report decodes a non-black colour as on, so a colour write
        lights it, and the toggle key, which cannot know a restored state, is never
        sent as an "on".
        """
        return False

    @property
    def supports_explicit_light_off_control(self) -> bool:
        """Turn-off goes through lights_off, which publishes off even when power is unknown."""
        return self.supports_light_color_control

    @property
    def publishes_rgb_light_state(self) -> bool:
        """Power and colour of a colour light are published with each delivered command."""
        return self.supports_light_color_control

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.supports_light_color_control else None

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("the under-bed light")
        power = self._light_power()
        updates = () if power is None else (UNDER_BED_LIGHTS_ON(not power),)
        with self.sent_state(*updates):
            await self._write_if_supported(
                self._build_command(lp_control.LIGHT_TOGGLE), lambda: self.supports_lights, "the under-bed light",
            )

    async def lights_on(self) -> None:
        """The power key only toggles, so on and off follow the last delivered command.

        A colour light lights by its colour instead: the last real one, or white.
        """
        if not self.supports_lights:
            raise self.not_supported("the under-bed light")
        if self.supports_light_color_control:
            shown = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_RGB)
            await self.set_light_color(shown if shown and any(shown) else (255, 255, 255))
            return
        if self._light_power() is not True:
            with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
                await self._write_if_supported(
                    self._build_command(lp_control.LIGHT_TOGGLE), lambda: self.supports_lights, "the under-bed light",
                )

    async def lights_off(self) -> None:
        """A colour light goes off with black, as the app's brightness at zero sends.

        That needs no knowledge of the current power, unlike the toggle key.
        """
        if not self.supports_lights:
            raise self.not_supported("the under-bed light")
        if self.supports_light_color_control:
            await self.set_light_color((0, 0, 0))
            return
        if self._light_power() is not False:
            with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
                await self._write_if_supported(
                    self._build_command(lp_control.LIGHT_TOGGLE), lambda: self.supports_lights, "the under-bed light",
                )

    # The app's brightness slider scales the colour it sends (c * level / 255).
    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def light_color_carries_level(self) -> bool:
        return self.supports_light_color_control

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        level = self._coordinator.controller_state.get(LIGHT_LEVEL)
        await self.set_light_color_with_level(rgb_color, level if level else 255)

    async def set_light_level(self, level: int) -> None:
        shown = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_RGB)
        await self.set_light_color_with_level(shown if shown and any(shown) else (255, 255, 255), level)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self.supports_light_color_control:
            raise self.not_supported("light colour")
        if not all(0 <= value <= 255 for value in (*rgb_color, level)):
            raise invalid("lp_control_light_color")
        sent = lp_control.premultiplied_rgb(rgb_color, level)
        # The receiver shows a black colour as off; the last real colour and
        # brightness stay the ones a later turn-on without them lights again.
        updates = [UNDER_BED_LIGHTS_ON(any(sent))]
        if any(sent):
            updates += (UNDER_BED_LIGHTS_RGB(rgb_color), LIGHT_LEVEL(level))
        with self.sent_state(*updates):
            await self._write_if_supported(
                lp_control.light_color(*sent), lambda: self.supports_light_color_control, "light colour",
            )

    # --- Massage --------------------------------------------------------------
    # The page the user chose has head and foot up and down, Wave and Stop; an
    # enhanced receiver's page adds levels, modes and sonic massage.

    @property
    def supports_massage(self) -> bool:
        return self._offers("massage_off", _ANY_MASSAGE)

    @property
    def auto_enable_massage(self) -> bool:
        return self._has(_ANY_MASSAGE)

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._offers("massage_head_up", lp_control.HEAD_MASSAGE)

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self._offers("massage_foot_up", lp_control.FOOT_MASSAGE)

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return not self._enhanced and self.supports_massage

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.supports_head_massage_toggle_control

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def supports_massage_intensity_control(self) -> bool:
        return bool(self.massage_intensity_zones)

    @property
    def massage_intensity_zones(self) -> list[str]:
        zones = (("head", lp_control.HEAD_MASSAGE), ("foot", lp_control.FOOT_MASSAGE))
        enabled = [zone for zone, capability in zones if self._has(capability)]
        if len(enabled) == 2:
            enabled.insert(0, "all")
        return enabled

    @property
    def massage_intensity_max(self) -> int:
        return 3

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones or not 0 <= level <= 3:
            raise self.not_supported(f"{zone} massage level {level}")
        client = self.client
        if client is None:
            raise BedNotConnectedError
        if zone == "all":
            await self._set_zone_level("head", level, client, combined=True)
            cancel = self._coordinator.cancel_command
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(lp_control.ALL_MASSAGE_GAP_S):
                    await cancel.wait()
            if not cancel.is_set():
                await self._set_zone_level("foot", level, client, combined=True)
            return
        await self._set_zone_level(zone, level, client)

    def _massage_updates(self, levels: dict[str, int | None]) -> list[StateUpdate]:
        updates = [massage_intensity(zone)(level) for zone, level in levels.items()]
        if "all" in self.massage_intensity_zones:
            state = self._coordinator.controller_state
            head = levels.get("head", state.get(massage_intensity("head")))
            foot = levels.get("foot", state.get(massage_intensity("foot")))
            updates.append(massage_intensity("all")(head if head == foot else None))
        return updates

    def _refresh_combined_massage(self) -> None:
        updates = self._massage_updates({})
        if not updates:
            return
        (combined,) = updates
        state = self._coordinator.controller_state
        if combined.key not in state or state[combined.key] != combined.value:
            self.forward_controller_state_updates(combined)

    async def _set_zone_level(
        self, zone: str, level: int, client: BleakClient, *, combined: bool = False,
    ) -> None:
        report_version = self._massage_report_versions.get(zone, 0)

        def validate() -> None:
            if ("all" if combined else zone) not in self.massage_intensity_zones:
                raise self.not_supported(f"{zone} massage level")

        def publish(delivery: Delivery) -> None:
            if (
                delivery is not Delivery.NONE and self.client is client
                and self._massage_report_versions.get(zone, 0) == report_version
            ):
                value = level if delivery is Delivery.SENT else None
                self.forward_controller_state_updates(*self._massage_updates({zone: value}))

        with delivered(publish):
            await self.write_command(
                lp_control.massage_level(zone, level), expected_client=client, before_write=validate,
            )

    async def massage_head_toggle(self) -> None:
        await self._toggle_zone("head")

    async def massage_foot_toggle(self) -> None:
        await self._toggle_zone("foot")

    async def _toggle_zone(self, zone: str) -> None:
        if self._enhanced or not self.supports_massage:
            raise self.not_supported(f"toggling {zone} massage")
        await self.write_command(self._build_command(lp_control.LEGACY_MASSAGE_TOGGLES[zone]))

    async def massage_off(self) -> None:
        """The app's Stop: the receiver's massage stop key, which also ends the Massage switch."""
        if not self.supports_massage:
            raise self.not_supported("stopping massage")
        with self.sent_state(_MASSAGE_ON(False)):
            await self._write_if_supported(
                self._build_command(lp_control.MASSAGE_STOP), lambda: self.supports_massage, "stopping massage",
            )

    async def massage_head_up(self) -> None:
        await self._step_massage("massage_head_up", lp_control.HEAD_MASSAGE)

    async def massage_head_down(self) -> None:
        await self._step_massage("massage_head_down", lp_control.HEAD_MASSAGE)

    async def massage_foot_up(self) -> None:
        await self._step_massage("massage_foot_up", lp_control.FOOT_MASSAGE)

    async def massage_foot_down(self) -> None:
        await self._step_massage("massage_foot_down", lp_control.FOOT_MASSAGE)

    async def massage_wave_toggle(self) -> None:
        await self._step_massage("massage_wave", lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE)

    async def _step_massage(self, key: lp_control.Button, capability: int) -> None:
        if not self._offers(key, capability):
            raise self.not_supported("that massage control")
        await self._write_if_supported(
            self._build_command(self._code(key)), lambda: self._offers(key, capability), "that massage control",
        )

    async def set_massage(self, on: bool) -> None:
        if not self._has(_ANY_MASSAGE):
            raise self.not_supported("massage power")
        with self.sent_state(_MASSAGE_ON(on)):
            await self._write_if_supported(
                lp_control.massage_switch(on), lambda: self._has(_ANY_MASSAGE), "massage power",
            )

    async def set_massage_mode(self, mode: str) -> None:
        if not self._has(lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE) or mode not in lp_control.MASSAGE_MODES:
            raise self.not_supported(f"massage mode {mode}")
        with self.sent_state(_MASSAGE_MODE(mode)):
            await self._write_if_supported(
                lp_control.massage_mode(mode), lambda: self._has(lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE),
                "massage mode",
            )

    async def set_sonic_level(self, level: str) -> None:
        if not self._has(_SONIC) or level not in lp_control.SONIC_LEVELS:
            raise self.not_supported(f"sonic massage level {level}")
        with self.sent_state(_SONIC_LEVEL(level)):
            await self._write_if_supported(lp_control.sonic_level(level), lambda: self._has(_SONIC), "sonic massage")

    async def set_sonic_frequency(self, frequency: str) -> None:
        if not self._has(_SONIC) or frequency not in lp_control.SONIC_FREQUENCIES:
            raise self.not_supported(f"sonic massage frequency {frequency}")
        with self.sent_state(_SONIC_FREQUENCY(frequency)):
            await self._write_if_supported(lp_control.sonic_frequency(frequency), lambda: self._has(_SONIC), "sonic massage")

    # --- Settings -------------------------------------------------------------

    @property
    def _has_audio(self) -> bool:
        """A model with the bed's speaker exposes audio keys and readback."""
        return self._has(lp_control.SPEAKER)

    async def send_audio(self, frame: bytes) -> None:
        await self._write_if_supported(frame, lambda: self._has_audio, "the bed's speaker")

    async def start_speaker_pairing(self) -> None:
        """Put the bed's Bluetooth speaker into pairing."""
        await self.send_audio(lp_control.speaker_pairing(True))

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self._has_audio:
            return ()
        return (ControllerMediaPlayerSpec(
            _SPEAKER_PLAYER,
            playing_key=_AUDIO_PLAYING,
            available_fn=lambda c: isinstance(c, LpControlRichmatController) and c._has_audio,
            play_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_play(True)),
            pause_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_play(False)),
            next_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_track(True)),
            previous_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_track(False)),
            volume_up_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_volume(True)),
            volume_down_fn=lambda c: _lp_control(c).send_audio(lp_control.audio_volume(False)),
            entity_registry_enabled_default=False,
        ),)

    async def refresh_state(self) -> None:
        """Request the nine groups the app refreshes from its settings page."""
        cancel = self._coordinator.cancel_command
        client = self.client
        for frame in lp_control.STATE_READS:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(lp_control.READ_INTERVAL_MS / 1000):
                    await cancel.wait()
            if cancel.is_set():
                return
            await self._write_state_read(frame, client=client)

    async def set_setting(self, key: StateKey[bool | None], on: bool) -> None:
        def supported() -> bool:
            return any(spec.state_key == key for spec in self.controller_switch_specs)

        if not supported():
            raise self.not_supported("that bed setting")
        frames = {
            _MOTION_LIGHT: lp_control.motion_light,
            _BED_DETECTION: lp_control.bed_detection,
            _PRESS_AND_HOLD: lp_control.press_and_hold,
            _SPECIAL_MEMORY: lp_control.special_memory,
        }
        with self.sent_state(key(on)):
            await self._write_if_supported(frames[key](on), supported, "that bed setting")

    # --- Alarms and the clock ------------------------------------------------

    @property
    def supports_clock_sync(self) -> bool:
        return self._enhanced is True

    async def sync_clock(self) -> None:
        if not self._enhanced:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        await self.write_command(lp_control.set_time(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._enhanced:
            return None
        client = self.client
        frame7_off = (
            client is not None and client.is_connected
            and self._frame7_client is client and self._frame7 is False
        )
        return AlarmCapability(
            wake_actions=(
                (*lp_control.SLEEP_ALARM_ACTIONS, *lp_control.ALARM_ACTIONS)
                if not frame7_off else tuple(lp_control.ALARM_ACTIONS)
            ),
            weekdays=True,
            slots=lp_control.ALARM_SLOTS,
            first_slot=0,
            # Each slot is a record on the box: name the one to set or delete.
            requires_slot=True,
            requires_wake_action=True,
            live_check=True,
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and alarm.wake_action in lp_control.SLEEP_ALARM_ACTIONS:
            await self._require_frame7(f"wake action {alarm.wake_action}")

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if alarm.enabled and alarm.wake_action in lp_control.SLEEP_ALARM_ACTIONS:
            if self._frame7 is True and self._frame7_client is self.client and self.client is not None:
                return (id(self.client), 1)
        return None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Set the clock, then the slot, as the app's alarm page does.

        Turning an alarm off deletes its slot, as the app's delete does; the
        box keeps no other record of it that Home Assistant could restore.
        """
        capability = self.alarm_capability
        if capability is None or alarm.slot not in _ALARMS:
            raise self.not_supported("alarms")
        if not alarm.enabled:
            await self.write_command(lp_control.delete_alarm(alarm.slot))
            return
        if alarm.wake_action not in capability.wake_actions:
            raise self.not_supported(f"wake action {alarm.wake_action}")
        feature = f"wake action {alarm.wake_action}"
        frame7_needed = alarm.wake_action in lp_control.SLEEP_ALARM_ACTIONS
        client = await self._require_frame7(feature) if frame7_needed else self.client
        if client is None:
            raise BedNotConnectedError
        validate = (lambda: self._check_frame7(client, feature)) if frame7_needed else None
        await self.write_command(lp_control.set_time(dt_util.now()), expected_client=client, before_write=validate)
        recheck_next_frame()
        await self.write_command(
            lp_control.alarm(
                alarm.slot, alarm.hour, alarm.minute, alarm.wake_action, alarm.weekdays, enabled=True,
            ), expected_client=client,
            before_write=validate,
        )

    # --- Extra entities ---------------------------------------------------------

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = [ControllerButtonSpec(
            "lp_control_refresh", "Refresh bed state",
            lambda c: _lp_control(c).refresh_state(),
            diagnostic=True, inspection=True, entity_registry_enabled_default=False,
        )]
        specs.extend(confirmed_memory_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets))
        if self._offers("massage_wave", lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE):
            specs.append(massage_button("lp_control_massage_wave", "Wave massage", _massage_wave))
        if self._has_audio:
            for key, label, frame in _AUDIO_BUTTONS:
                spec = catalog_button(
                    key, label, lambda ctrl, frame=frame: _lp_control(ctrl).send_audio(frame)
                )
                if spec is not None:
                    specs.append(spec)
            specs.append(
                ControllerButtonSpec(
                    _SPEAKER_PAIRING,
                    "Speaker pairing",
                    lambda ctrl: _lp_control(ctrl).start_speaker_pairing(),
                    "mdi:speaker-bluetooth",
                    translation_key=_SPEAKER_PAIRING,
                    config=True,
                    entity_registry_enabled_default=False,
                )
            )
        if self._sleep_positions:
            for number in (1, 2, 3):
                spec = catalog_button(
                    f"lp_control_sleep_{number}",
                    f"Sleep {number}",
                    lambda ctrl, number=number: _sleep_position(ctrl, number),
                    kind=Kind.PRESET,
                )
                if spec is not None:
                    specs.append(spec)
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._enhanced:
            return ()
        specs: list[ControllerSwitchSpec] = []
        if self._has(_ANY_MASSAGE):
            specs.append(_MASSAGE_SWITCH)
        if self._has(lp_control.RGB_LIGHT):
            specs.append(_MOTION_LIGHT_SWITCH)
        if self._has(lp_control.SLEEP_METRIC_A | lp_control.SLEEP_METRIC_B):
            specs.append(_BED_DETECTION_SWITCH)
        specs += (_PRESS_AND_HOLD_SWITCH, _SPECIAL_MEMORY_SWITCH)
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        """The alarm page's slots, as the box reports them."""
        if not self._enhanced:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                keys.time,
                keys.time,
                keys.time,
                "mdi:alarm",
                attribute_keys=(keys.enabled, keys.weekdays, keys.wake_action),
                entity_category=None,
                card=CARD_UTILITY,
            )
            for keys in _ALARMS.values()
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self._enhanced:
            return ()
        specs = [
            ControllerStateBinarySensorSpec(
                "lp_control_anti_snore", "lp_control_anti_snore", _ANTI_SNORE, "mdi:sleep",
            ),
            ControllerStateBinarySensorSpec(
                "lp_control_locked", "lp_control_locked", REMOTE_CONTROL_LOCK, "mdi:lock",
            ),
        ]
        if self._has_audio:
            specs.append(
            ControllerStateBinarySensorSpec(
                _AUDIO_PLAYING,
                _AUDIO_PLAYING,
                _AUDIO_PLAYING,
                "mdi:music",
                entity_category=None,
            ))
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self._has(lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE):
            specs.append(_MASSAGE_MODE_SELECT)
        if self._has(_SONIC):
            specs += (_SONIC_LEVEL_SELECT, _SONIC_FREQUENCY_SELECT)
        return tuple(specs)


def _lp_control(controller: BedController) -> LpControlRichmatController:
    return require_controller(controller, LpControlRichmatController)


async def _massage_wave(controller: BedController) -> None:
    await _lp_control(controller).massage_wave_toggle()


async def _sleep_position(controller: BedController, number: int) -> None:
    await _lp_control(controller).recall_sleep_position(number)


async def _set_massage(controller: BedController, on: bool) -> None:
    await _lp_control(controller).set_massage(on)


async def _select_massage_mode(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_massage_mode(option)


async def _select_sonic_level(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_sonic_level(option)


async def _select_sonic_frequency(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_sonic_frequency(option)


def _setting(key: StateKey[bool | None]) -> Any:
    async def set_fn(controller: BedController, on: bool) -> None:
        await _lp_control(controller).set_setting(key, on)

    return set_fn


_MASSAGE_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_massage",
    translation_key="lp_control_massage",
    set_fn=_set_massage,
    state_key=_MASSAGE_ON,
    card=CARD_MASSAGE,
)
_MOTION_LIGHT_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_motion_light",
    translation_key="lp_control_motion_light",
    set_fn=_setting(_MOTION_LIGHT),
    state_key=_MOTION_LIGHT,
    card=CARD_LIGHTING,
)
_BED_DETECTION_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_bed_detection",
    translation_key="lp_control_bed_detection",
    set_fn=_setting(_BED_DETECTION),
    state_key=_BED_DETECTION,
)
_PRESS_AND_HOLD_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_press_and_hold",
    translation_key="lp_control_press_and_hold",
    set_fn=_setting(_PRESS_AND_HOLD),
    state_key=_PRESS_AND_HOLD,
)
_SPECIAL_MEMORY_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_special_memory",
    translation_key="lp_control_special_memory",
    set_fn=_setting(_SPECIAL_MEMORY),
    state_key=_SPECIAL_MEMORY,
)
_MASSAGE_MODE_SELECT: Final = ControllerSelectSpec(
    "lp_control_massage_mode",
    "lp_control_massage_mode",
    _MASSAGE_MODE,
    tuple(lp_control.MASSAGE_MODES),
    _select_massage_mode,
    card=CARD_MASSAGE,
)
_SONIC_LEVEL_SELECT: Final = ControllerSelectSpec(
    "lp_control_sonic_level",
    "lp_control_sonic_level",
    _SONIC_LEVEL,
    tuple(lp_control.SONIC_LEVELS),
    _select_sonic_level,
    card=CARD_MASSAGE,
)
_SONIC_FREQUENCY_SELECT: Final = replace(
    _SONIC_LEVEL_SELECT,
    key="lp_control_sonic_frequency",
    translation_key="lp_control_sonic_frequency",
    state_key=_SONIC_FREQUENCY,
    options=tuple(lp_control.SONIC_FREQUENCIES),
    select_fn=_select_sonic_frequency,
)
