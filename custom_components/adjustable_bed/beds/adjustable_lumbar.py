"""Adjustable bed (Lumbar) and the separate Adjustable bed app's shared GATT route."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError

from ..card import CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY, memory_card
from ..codec import okin_5a, okin_nframe
from ..command_scheduler import Delivery, command_frames_not_counted, delivered
from ..const import (
    ADJUSTABLE_LUMBAR_VARIANT_OKIN,
    ADJUSTABLE_LUMBAR_VARIANT_STAR,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    CONF_BLE_DEVICE_NAME,
)
from ..detection import is_mac_like_name
from ..errors import BedNotConnectedError, invalid
from ..profiles import adjustable_lumbar as lumbar
from ..profiles.adjustable_bed import (
    PROFILES,
    VOICE_FINITE,
    VOICE_MOTORS,
    VOICE_PRESETS,
    AdjustableAppProfile,
)
from ..profiles.okin_nframe import (
    ADJUSTABLE_LUMBAR_KEYS,
    ADJUSTABLE_LUMBAR_PROFILES,
    ADJUSTABLE_LUMBAR_REFRESH_MS,
    ADJUSTABLE_LUMBAR_SAVE_HOLD_MS,
    OkinNFrameProfile,
)
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    massage_intensity,
)
from .base import BedController, ProfileExecution
from .builder import BuildContext
from .cancellation import settled
from .catalog_buttons import Kind, as_save, catalog_button, massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .lifecycle import CapabilitySnapshotPolicy, ControllerSession
from .running_position import RunningPosition, only_releases

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

type Table = lumbar.Table
Branch = Literal["okin", "star"]

NUS_SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
OKIN_SERVICE: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
OKIN_WRITE: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
OKIN_NOTIFY: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
DEVICE_INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
MANUFACTURER_CHAR: Final = "00002a29-0000-1000-8000-00805f9b34fb"
STAR_MANUFACTURER: Final = b"STAR"  # Exact, case-sensitive; a trailing NUL fails.

REFRESH_MS: Final = ADJUSTABLE_LUMBAR_REFRESH_MS
RELEASE_STOP_OFFSETS_S: Final = lumbar.RELEASE_STOP_OFFSETS_S
ADJUSTABLE_BED_RELEASE_STOP_OFFSETS_S: Final = (0.0, 0.3)
EXTRA_WRITE_S: Final = 0.1  # One-repeat commands write at 0 and +100 ms.
# The save frame starts at once; storage is unverified.
SAVE_HOLD_MS: Final = ADJUSTABLE_LUMBAR_SAVE_HOLD_MS
# Integration guard, not a protocol value: bounds the manufacturer read.
MANUFACTURER_READ_TIMEOUT_S: Final = 5.0

# 35_22_01 frames are Okin 5A key frames: (page, key) for ``codec/okin_5a.py``.
_STAR_KEYS: Final[dict[str, tuple[int, int]]] = {
    "head_up": (0x30, 0x00),
    "head_down": (0x30, 0x01),
    "feet_up": (0x30, 0x02),
    "feet_down": (0x30, 0x03),
    "lumbar_up": (0x30, 0x06),
    "lumbar_down": (0x30, 0x07),
    "stop": (0x30, 0x0F),
    "flat": (0x30, 0x10),
    "anti_snore": (0x30, 0x16),
    "lounge": (0x30, 0x12),
    "incline": (0x30, 0x11),
    "zero_g": (0x30, 0x13),
    "save_anti_snore": (0x30, 0x93),
    "save_lounge": (0x30, 0x91),
    "save_incline": (0x30, 0x92),
    "save_zero_g": (0x30, 0x90),
    "light": (0x30, 0x71),
    "wave_1": (0x30, 0x52),
    "wave_2": (0x30, 0x53),
    "wave_3": (0x30, 0x54),
    "massage_stop": (0x30, 0x6F),
    "massage_up": (0x40, 0x60),
    "massage_down": (0x40, 0x61),
    "massage_on": (0x30, 0x52),  # The voice massage-on entry equals wave 1.
    "voice_stop": (0x30, 0x1F),  # stopVoice, the voice path's pre-STOP.
}
# The massage-page query is written raw, without the table prefix or suffix.
_CHECK_MASSAGE: Final[dict[Table, bytes]] = {
    "25_42_02": bytes.fromhex("0204"),
    "35_22_01": okin_5a.request(0xB0),
    "36_33_04a": bytes.fromhex("0204"),
}

# Controls the app streams while the finger is down, then releases with STOPs.
HELD_CONTROLS: Final = (
    "head_up",
    "head_down",
    "feet_up",
    "feet_down",
    "lumbar_up",
    "lumbar_down",
    "flat",
    "zero_g",
    "lounge",
    "incline",
    "anti_snore",
    "save_zero_g",
    "save_lounge",
    "save_incline",
    "save_anti_snore",
    "light",
    "wave_1",
    "wave_2",
    "wave_3",
    "massage_up",
    "massage_down",
)
_SAVE_LABELS: Final = {
    "save_zero_g": "Save zero gravity",
    "save_lounge": "Save lounge",
    "save_incline": "Save incline",
    "save_anti_snore": "Save anti-snore",
}
_WAVE_LABELS: Final = {"wave_1": "Wave 1", "wave_2": "Wave 2", "wave_3": "Wave 3"}


def control_frame(table: Table, action: str) -> bytes:
    """Return the exact frame the app writes for ``action`` on ``table``."""
    if table == "35_22_01":
        page, key = _STAR_KEYS[action]
        return okin_5a.command(key, page)
    return okin_nframe.frame(ADJUSTABLE_LUMBAR_KEYS[action], 8)


def _motion_frames(*actions: str) -> frozenset[bytes]:
    tables: tuple[Table, ...] = ("25_42_02", "35_22_01")  # 36_33_04a shares the first's words.
    return frozenset(control_frame(table, action) for table in tables for action in actions)


def check_massage_frame(table: Table) -> bytes:
    """Return the raw massage-page query for ``table``."""
    return _CHECK_MASSAGE[table]


def resolve_branch(name: object) -> Branch | None:
    """Apply the app's lowercase prefix rule: ``okin`` first, then ``star``."""
    lowered = name.lower() if isinstance(name, str) else ""
    if lowered.startswith("okin"):
        return "okin"
    if lowered.startswith("star"):
        return "star"
    return None  # The app ships no dedicated table for a "smartbed" name.


def star_table(manufacturer: bytes | None) -> Table:
    """A ``star`` name uses 35_22_01 only for the exact four-byte ``STAR`` reply."""
    return "35_22_01" if manufacturer == STAR_MANUFACTURER else "25_42_02"


def _protocol_name(live: str | None, stored: object) -> str | None:
    """Use the live name unless it is address-like, then the stored raw name."""
    if not is_mac_like_name(live):
        return live
    return stored if isinstance(stored, str) and not is_mac_like_name(stored) else None


def _voice_label(action: str) -> str:
    """Sentence-case label of a voice-route action, e.g. ``voice_zero_g`` -> "Zero g"."""
    label = action.removeprefix("voice_").replace("_", " ")
    return {"zero g": "Zero gravity", "anti snore": "Anti-snore"}.get(label, label).capitalize()


def _action(name: str) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        target = controller
        if not isinstance(target, _AdjustableAppController):
            raise TypeError("This action requires the Adjustable bed (Lumbar) app profile")
        await target.execute_app_action(name)

    return invoke


class _AdjustableAppController(
    ProfileExecution[OkinNFrameProfile | AdjustableAppProfile | None], RunningPosition
):
    """Common controls and the qualified GATT route used by both app profiles."""

    release_offsets_s = ADJUSTABLE_BED_RELEASE_STOP_OFFSETS_S
    _write_client: BleakClient | None = None
    _before_write: Callable[[], None] | None = None

    position_frames = _motion_frames("flat", "zero_g", "lounge", "incline", "anti_snore")
    motor_frames = _motion_frames(
        "head_up", "head_down", "feet_up", "feet_down", "lumbar_up", "lumbar_down"
    )

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        branch: Branch | None
        if protocol_variant == ADJUSTABLE_LUMBAR_VARIANT_OKIN:
            branch = "okin"
        elif protocol_variant == ADJUSTABLE_LUMBAR_VARIANT_STAR:
            branch = "star"
        else:
            stored = coordinator.entry.data.get(CONF_BLE_DEVICE_NAME)
            branch = resolve_branch(_protocol_name(device_name, stored))
        self._branch = branch
        # Star beds start on 25_42_02; the manufacturer read may upgrade them.
        self._table: Table | None = (
            "36_33_04a" if branch == "okin" else "25_42_02" if branch == "star" else None
        )
        self._manufacturer: bytes | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._notify_char: BleakGATTCharacteristic | None = None

    # ------------------------------------------------------------------ profile

    @property
    def table(self) -> Table | None:
        return self._table

    # ProfileExecution only reads profile; this controller derives it.
    @property
    def profile(self) -> OkinNFrameProfile | AdjustableAppProfile | None:  # ty: ignore[incompatible-property-override]
        """The N-frame table's profile; ``None`` on 35_22_01 or with no table."""
        return ADJUSTABLE_LUMBAR_PROFILES.get(self._table) if self._table else None

    @property
    def control_characteristic_uuid(self) -> str:
        if self._write_char is not None:
            return self._write_char.uuid
        return OKIN_WRITE if self._branch == "okin" else NUS_WRITE

    @property
    def requires_notification_channel(self) -> bool:
        # The app only allows control after notifications are enabled.
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "adjustable_lumbar_branch": self._branch,
            "adjustable_lumbar_table": self._table,
            "adjustable_lumbar_manufacturer": (
                self._manufacturer.hex(" ") if self._manufacturer is not None else None
            ),
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Every release writes the global STOP, so the axes share one resource.
        specs = (
            MotorControlSpec(
                key=key,
                translation_key=key,
                open_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_up")(),
                close_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_down")(),
                stop_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_stop")(),
                max_angle=max_angle,
            )
            for key, max_angle in (("head", 68), ("feet", 45), ("lumbar", 68))
        )
        return tuple(replace(spec, scheduler_resource="*") for spec in specs)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, REFRESH_MS

    @property
    def has_lumbar_support(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_preset_incline(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        # The app shows its massage page for every table.
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return HELD_CONTROLS

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        labels = {
            **_SAVE_LABELS,
            **_WAVE_LABELS,
            "massage_on": "Massage on",
            "check_massage": "Refresh massage",
        }
        specs = (
            ControllerButtonSpec(
                f"adjustable_lumbar_{key}",
                label,
                _action(key),
                translation_key=f"adjustable_lumbar_{key}",
                icon="mdi:content-save" if key.startswith("save_") else "mdi:gesture-tap",
                diagnostic=key == "check_massage",
                # Saving overwrites the stored preset, so the card asks first.
                requires_confirmation=key in _SAVE_LABELS,
                card=CARD_MASSAGE
                if key in _WAVE_LABELS or key == "massage_on"
                else CARD_PRESET_SAVE
                if key in _SAVE_LABELS
                else CARD_UTILITY,
            )
            for key, label in labels.items()
        )
        return tuple(
            as_save(spec) if spec.key.removeprefix("adjustable_lumbar_") in _SAVE_LABELS else spec
            for spec in specs
        )

    # --------------------------------------------------------------- transport

    async def async_discover_capabilities(self) -> None:
        """Resolve the app's GATT roles and run its manufacturer read."""
        client = self.client
        if client is None:
            raise ConnectionError("Adjustable bed (Lumbar) is not connected")
        if self._branch is None:
            raise ValueError(
                "The Bluetooth name does not start with OKIN or Star, so the app has no "
                "command table for it; choose the OKIN or Star protocol variant"
            )
        service_uuid, write_uuid, notify_uuid = (
            (OKIN_SERVICE, OKIN_WRITE, OKIN_NOTIFY)
            if self._branch == "okin"
            else (NUS_SERVICE, NUS_WRITE, NUS_NOTIFY)
        )
        services = list(client.services or ())
        # The app takes the first matching service and characteristic.
        primary = next((s for s in services if s.uuid.lower() == service_uuid), None)
        chars = list(primary.characteristics) if primary is not None else []
        write = next((c for c in chars if c.uuid.lower() == write_uuid), None)
        notify = next((c for c in chars if c.uuid.lower() == notify_uuid), None)
        if write is None or notify is None:
            raise ValueError("Adjustable bed (Lumbar) requires its write and notify roles")
        required = "write" if self._branch == "okin" else "write-without-response"
        if required not in write.properties:
            raise ValueError(f"The Adjustable bed (Lumbar) write role lacks '{required}'")
        if not {"notify", "indicate"} & set(notify.properties):
            raise ValueError("The Adjustable bed (Lumbar) notify role cannot notify")
        info = next((s for s in services if s.uuid.lower() == DEVICE_INFO_SERVICE), None)
        if info is None:
            # The app fails before enabling notifications without this service.
            raise ValueError("Adjustable bed (Lumbar) requires the Device Information service")
        manufacturer = next(
            (c for c in info.characteristics if c.uuid.lower() == MANUFACTURER_CHAR), None
        )
        if manufacturer is None and self._branch == "okin":
            raise ValueError("Adjustable bed (Lumbar) requires the manufacturer characteristic")
        self._write_char, self._notify_char = write, notify
        self._manufacturer = None
        if manufacturer is not None:
            try:
                async with asyncio.timeout(MANUFACTURER_READ_TIMEOUT_S):
                    async with self._ble_lock:
                        self._manufacturer = bytes(await client.read_gatt_char(manufacturer))
            except (BleakError, OSError, TimeoutError) as error:
                # An absent reply keeps a star bed on 25_42_02; okin ignores it.
                _LOGGER.debug("Manufacturer read failed: %s", error)
        if self._branch == "star":
            self._table = star_table(self._manufacturer)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if self._write_char is None:
            raise ConnectionError("Adjustable bed (Lumbar) write role is not resolved")
        await self._write_gatt_with_retry(
            self._write_char.uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            # 36_33_04a writes with response; both Nordic UART tables without.
            response=self._table == "36_33_04a",
            wall_clock_pacing=True,
            characteristic=self._write_char,
            expected_client=self._write_client,
            before_write=self._before_write,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client = self.client
        if client is None or self._notify_char is None:
            return
        async with self._ble_lock:
            await client.start_notify(self._notify_char, self._handle_notification)

    async def stop_notify(self) -> None:
        self._notify_callback = None
        client = self.client
        if client is None or not client.is_connected or self._notify_char is None:
            return
        async with self._ble_lock:
            await client.stop_notify(self._notify_char)

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        # Keep the raw reply available for diagnostics on both app profiles.
        if self._notify_char is not None:
            self.forward_raw_notification(self._notify_char.uuid, bytes(data))

    # --------------------------------------------------------------- controls

    def _frame(self, action: str) -> bytes:
        if self._table is None:
            raise ConnectionError("Adjustable bed (Lumbar) command table is not resolved")
        return control_frame(self._table, action)

    async def _release(self, *, interrupt: bool = False) -> None:
        """Send both release STOPs, even after cancellation.

        ``interrupt`` sends the star box's stopVoice right after each. It goes last,
        because STOP is also what sets a recalled position moving there.
        """
        if self._interrupted and not interrupt:
            return
        actions = ("stop", "voice_stop") if interrupt else ("stop",)

        async def release() -> None:
            failure: Exception | None = None
            loop = asyncio.get_running_loop()
            started = loop.time()
            for offset in self.release_offsets_s:
                await asyncio.sleep(max(0, started + offset - loop.time()))
                for action in actions:
                    try:
                        await self.write_command(self._frame(action), cancel_event=asyncio.Event())
                        if action == "voice_stop":
                            self._interrupted_client = self.client
                    except Exception as error:
                        failure = failure or error
            if failure is not None:
                raise failure

        await settled(release())

    async def _move(self, action: str) -> None:
        count, delay = self.motor_pulse_settings()
        try:
            await self.write_command(self._frame(action), repeat_count=count, repeat_delay_ms=delay)
        finally:
            await self._release()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError(f"'{control}' is not an Adjustable bed (Lumbar) held control")
        if (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, int)
            or not 0 < duration_ms <= 60000
        ):
            raise ValueError("Choose a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Stream a control every 100 ms for the hold, then release it."""
        self.validate_hold_control(control, duration_ms)
        deadline = asyncio.timeout(duration_ms / 1000)
        write_timeout = False
        try:
            try:
                async with deadline:
                    try:
                        await self.write_command(
                            self._frame(control),
                            repeat_count=self.timed_move_repeat_count(duration_ms, REFRESH_MS),
                            repeat_delay_ms=REFRESH_MS,
                        )
                    except TimeoutError:
                        write_timeout = True
                        raise
            except TimeoutError:
                if write_timeout or not deadline.expired():
                    raise
        finally:
            await self._release()

    async def tap(self, control: str) -> None:
        """An app tap: the button-down write, then the release STOPs."""
        if control not in self.held_control_options:
            raise ValueError(f"'{control}' is not an Adjustable bed (Lumbar) control")
        try:
            await self.write_command(self._frame(control))
        finally:
            await self._release()

    async def move_head_up(self) -> None:
        await self._move("head_up")

    async def move_head_down(self) -> None:
        await self._move("head_down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self._move("head_up")

    async def move_back_down(self) -> None:
        await self._move("head_down")

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self._move("feet_up")

    async def move_feet_down(self) -> None:
        await self._move("feet_down")

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move("feet_up")

    async def move_legs_down(self) -> None:
        await self._move("feet_down")

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar_down")

    async def move_lumbar_stop(self) -> None:
        await self.stop_all()

    async def stop_all(self) -> None:
        """Stop, and end a position the bed runs by itself.

        The app sends stopVoice to the star box for a spoken "stop" and before every
        other spoken command. The other tables get its ordinary STOP, which only lets a
        key go, so a motor key ends the position there.
        """
        if self._table == "35_22_01":
            await self._release(interrupt=not only_releases())
            return
        await self._press_then_stop(
            lambda: self.write_command(self._frame("head_up"), cancel_event=asyncio.Event()),
            self._release,
        )

    async def preset_flat(self) -> None:
        await self.tap("flat")

    async def preset_zero_g(self) -> None:
        await self.tap("zero_g")

    async def preset_lounge(self) -> None:
        await self.tap("lounge")

    async def preset_incline(self) -> None:
        await self.tap("incline")

    async def preset_anti_snore(self) -> None:
        await self.tap("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        # M1/M2 table constants have no reachable recall path in the app.
        raise NotImplementedError("The Adjustable bed (Lumbar) app has no numbered memories")

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError(
            "Use the Save Zero Gravity/Lounge/Incline/Anti-Snore buttons instead"
        )

    async def lights_toggle(self) -> None:
        await self.tap("light")

    async def massage_intensity_up(self) -> None:
        await self.tap("massage_up")

    async def massage_intensity_down(self) -> None:
        await self.tap("massage_down")

    async def massage_off(self) -> None:
        """Tap massage stop: its +100 ms repeat is replaced by the release STOPs."""
        try:
            await self.write_command(self._frame("massage_stop"))
        finally:
            await self._release()

    async def massage_on(self) -> None:
        """The voice massage-on action: one pre-STOP, then two writes 100 ms apart."""
        await self.write_command(self._frame("voice_stop"))
        await self.write_command(
            self._frame("massage_on"), repeat_count=2, repeat_delay_ms=int(EXTRA_WRITE_S * 1000)
        )

    async def check_massage(self) -> None:
        """Write the massage page's raw query once."""
        if self._table is None:
            raise ConnectionError("Adjustable bed (Lumbar) command table is not resolved")
        await self.write_command(check_massage_frame(self._table))

    async def execute_app_action(self, action: str) -> None:
        if action in _SAVE_LABELS:
            await self.hold_control(action, SAVE_HOLD_MS)
        elif action in _WAVE_LABELS:
            await self.tap(action)
        elif action == "massage_on":
            await self.massage_on()
        elif action == "check_massage":
            await self.check_massage()
        else:
            raise ValueError(f"Unknown Adjustable bed (Lumbar) action '{action}'")


class AdjustableLumbarController(_AdjustableAppController):
    """Adjustable bed (Lumbar), with independent name layout and table selection."""

    release_offsets_s = RELEASE_STOP_OFFSETS_S
    position_frames = _AdjustableAppController.position_frames | lumbar.MEMORY_RECALL_FRAMES
    motor_frames = _AdjustableAppController.motor_frames | frozenset(
        okin_5a.command(key, 0x40) for key in lumbar.VOICE_MOTORS.values()
    )

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
        stored_5a: bool = False,
        stored_three_motor: bool = False,
    ) -> None:
        super().__init__(coordinator, protocol_variant=protocol_variant, device_name=device_name)
        name = _protocol_name(device_name, coordinator.entry.data.get(CONF_BLE_DEVICE_NAME))
        self._three_motor_layout = self._branch == "star" and (
            name.lower().startswith(lumbar.THREE_MOTOR_PREFIX) if name else stored_three_motor
        )
        self._stored_5a = stored_5a
        self._before_write = self._require_link
        self._session: ControllerSession | None = None
        self._notification_token: object | None = None
        self._massage_report: lumbar.MassageReport | None = None
        self._white_task: asyncio.Task[None] | None = None

    @property
    def _has_5a(self) -> bool:
        return self._table == "35_22_01" or (self._branch == "star" and self._stored_5a)

    @property
    def _massage_time(self) -> int:
        return self._massage_report.time if self._massage_report else 0

    @property
    def _modern_5a(self) -> bool:
        return self._three_motor_layout and self._has_5a

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True, reconcile_on_persistent_link=True)

    def capability_snapshot(self) -> dict[str, bool] | None:
        if self._branch != "star" or self._write_client is None:
            return None
        return {
            "star_5a": self._table == "35_22_01",
            "three_motor_layout": self._three_motor_layout,
        }

    async def async_discover_capabilities(self) -> None:
        self._write_client = None
        self._write_char = self._notify_char = None
        self._session = None
        self._notification_token = None
        self._massage_report = None
        self._white_task = None
        self._stored_5a = False
        client = self.client
        await super().async_discover_capabilities()
        if client is None or self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        self._write_client = client

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        await super().async_on_connect(session)
        session.persist_capability_snapshot()
        if self._table is None:
            return
        loop = asyncio.get_running_loop()
        started = loop.time()
        for offset, frame in (
            (0.1, lumbar.STATUS_QUERY[self._table]),
            (0.4, check_massage_frame(self._table)),
        ):
            await asyncio.sleep(max(0, started + offset - loop.time()))
            try:
                await self._write_session_frame(frame)
            except BleakError, OSError:
                # A rejected status query must not prevent STOP on a live link.
                self._require_link()

    def _link_current(self) -> bool:
        client = self._write_client
        return (
            client is not None
            and self.client is client
            and client.is_connected
            and (self._session is None or self._session.is_current())
        )

    def _require_link(self) -> None:
        if not self._link_current():
            raise BedNotConnectedError

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        self._require_link()
        await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)

    async def _write_session_frame(self, frame: bytes) -> None:
        self._require_link()
        assert self._write_char is not None
        await self._write_gatt_with_retry(
            self._write_char.uuid,
            frame,
            response=self._table == "36_33_04a",
            characteristic=self._write_char,
            expected_client=self._write_client,
            before_write=self._require_link,
            cancel_event=asyncio.Event(),
            track_command_write=False,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client, char = self._write_client, self._notify_char
        if client is None or char is None:
            return
        token = self._notification_token = object()

        def receive(sender: object, data: bytearray) -> None:
            if self._notification_token is token and self._link_current():
                self._handle_notification(sender, data)

        async with self._ble_lock:
            self._require_link()
            await client.start_notify(char, receive)

    def _retire_notifications(self) -> None:
        subscribed = self._notification_token is not None
        self._notification_token = None
        self._white_task = None
        self._massage_report = None
        if subscribed and self._table == "35_22_01":
            self.forward_controller_state_updates(
                MASSAGE_ACTIVE(None),
                MASSAGE_PATTERN(None),
                MASSAGE_TIMER_MINUTES(None),
                massage_intensity("all")(None),
                massage_intensity("head")(None),
                massage_intensity("foot")(None),
            )

    def on_disconnect(self) -> None:
        self._retire_notifications()
        self._write_client = None
        super().on_disconnect()

    async def stop_notify(self) -> None:
        self._retire_notifications()
        if self._link_current():
            await super().stop_notify()

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        super()._handle_notification(sender, data)
        if self._table != "35_22_01":
            return
        if (report := lumbar.parse_massage_report(bytes(data))) is None:
            return
        self._massage_report = report
        self.forward_controller_state_updates(
            MASSAGE_ACTIVE(report.time > 0),
            MASSAGE_PATTERN(report.wave),
            MASSAGE_TIMER_MINUTES(
                lumbar.MASSAGE_TIMERS[report.time - 1] if 1 <= report.time <= 3 else None
            ),
            massage_intensity("all")(max(report.head, report.foot)),
            massage_intensity("head")(report.head),
            massage_intensity("foot")(report.foot),
        )
        if report.light == 1 and self._white_task is None and self._notification_token is not None:
            self._white_task = self._coordinator.hass.async_create_task(
                self._select_white_light(self._notification_token),
                "adjustable_lumbar_white_light",
                eager_start=False,
            )

    async def _select_white_light(self, token: object) -> None:
        def current() -> bool:
            return self._notification_token is token and self._link_current()

        async def select_white(controller: BedController) -> bool:
            if controller is not self or not current():
                return False
            await self._write_session_frame(self._frame("white_light"))
            return True

        async def refresh(controller: BedController) -> None:
            if controller is self and current():
                # A reply to this query may request white again.
                self._white_task = None
                await self._write_session_frame(check_massage_frame("35_22_01"))

        execute_query = self._coordinator.async_execute_controller_query
        try:
            if not current() or not await execute_query(
                select_white,
                skip_disconnect=True,
                run_if=current,
                preserve_idle_deadline=True,
            ):
                return
            # The delay belongs to this subscription and does not hold the command lane.
            await asyncio.sleep(0.3)
            if current():
                await execute_query(
                    refresh,
                    skip_disconnect=True,
                    run_if=current,
                    preserve_idle_deadline=True,
                )
        except BleakError, ConnectionError, TimeoutError:
            _LOGGER.debug("Automatic white light could not finish on this connection")
        finally:
            if self._white_task is asyncio.current_task():
                self._white_task = None

    def _frame(self, action: str) -> bytes:
        if self._table and (frame := lumbar.layout_frame(self._table, action)) is not None:
            return frame
        return super()._frame(action)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if not self._three_motor_layout:
            return HELD_CONTROLS
        steps = lumbar.MASSAGE_STEP_KEYS if self._has_5a else lumbar.MASSAGE_STEP_KEYS[::2]
        return (*HELD_CONTROLS, "memory_1", "memory_2", *steps)

    @property
    def held_control_options_require_live(self) -> bool:
        return self._three_motor_layout

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        super().validate_hold_control(control, duration_ms)
        if control in ("head_massage_down", "foot_massage_down"):
            self._require_massage_feedback()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await super().hold_control(control, duration_ms)
        if control in lumbar.MASSAGE_STEP_KEYS:
            await self.check_massage()

    @property
    def supports_memory_presets(self) -> bool:
        return self._three_motor_layout

    @property
    def memory_slot_count(self) -> int:
        return 2 if self._three_motor_layout else 0

    @property
    def supports_memory_programming(self) -> bool:
        return self._modern_5a

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2)) if self._modern_5a else frozenset()

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.tap(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if self._table != "35_22_01" or not self._three_motor_layout or memory_num not in (1, 2):
            raise invalid("option_unavailable")
        await self._tap_frame(f"save_memory_{memory_num}")

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._modern_5a

    @property
    def sequential_stop_on_current_link(self) -> bool:
        # Finish an admitted STOP before the pair hands its link to the other side.
        return True

    @property
    def uses_assumed_light_entity(self) -> bool:
        return True

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    async def _set_light(self, on: bool) -> None:
        if not self._modern_5a:
            raise invalid("option_unavailable")
        await self._voice_finite("light_on" if on else "light_off")

    @property
    def supports_massage_timer(self) -> bool:
        return self._modern_5a

    @property
    def massage_timer_options(self) -> list[int]:
        return list(lumbar.MASSAGE_TIMERS) if self._modern_5a else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return ("massage_timer",) if not self._massage_time else ()

    def _require_massage_feedback(self) -> None:
        if not self._modern_5a or not self._massage_time or not self._link_current():
            raise invalid("option_unavailable")

    async def set_massage_timer(self, minutes: int) -> None:
        self._require_massage_feedback()
        if minutes not in lumbar.MASSAGE_TIMERS:
            raise invalid("option_unavailable")
        await self.write_command(lumbar.massage_timer_frame(minutes))

    async def _tap_frame(self, action: str, *, refresh: bool = False, repeats: int = 1) -> None:
        frame = self._frame(action)
        stopped = self._massage_report if action == "massage_stop" else None

        def settle(result: Delivery) -> None:
            # A report received during the tap supersedes the timer we stopped.
            if (
                stopped is not None
                and self._massage_report is stopped
                and result is not Delivery.NONE
            ):
                self._massage_report = None
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))

        try:
            with delivered(settle):
                await self.write_command(frame, repeat_count=repeats)
        finally:
            await self._release()
        if refresh:
            await self.check_massage()

    async def massage_on(self) -> None:
        if self._three_motor_layout:
            await self._tap_frame("massage_on", refresh=True, repeats=2)
        else:
            await self._voice_finite("massage_on")

    async def massage_off(self) -> None:
        if self._modern_5a and self._massage_time:
            await self._tap_frame("massage_stop", refresh=True, repeats=2)
        elif self._three_motor_layout:
            # The voice off works before the page receives its first status reply.
            await self._voice_finite("massage_stop")
        else:
            await super().massage_off()

    async def _voice_finite(self, action: str) -> None:
        frame = self._frame(action)
        # Preparing the receiver must not count as delivering the requested action.
        with command_frames_not_counted():
            await self.write_command(self._frame("voice_stop"))
        await self.write_command(frame, repeat_count=2, repeat_delay_ms=REFRESH_MS)

    async def _voice_move(self, action: str) -> None:
        if self._table != "35_22_01":
            raise invalid("option_unavailable")
        count = min(self._coordinator.motor_pulse_count, 10)
        try:
            await self.write_command(self._frame("voice_stop"))
            await self.write_command(self._frame(action))
            # A spoken 5A motor command latches. Give it a bounded pulse.
            try:
                await asyncio.wait_for(self._coordinator.cancel_command.wait(), count / 10)
            except TimeoutError:
                pass
        finally:
            await self._release(interrupt=True)

    @property
    def _voice_controls(self) -> tuple[str, ...]:
        if self._has_5a:
            return tuple(lumbar.VOICE_MOTORS)
        if self._three_motor_layout:
            # This table cannot unlock the touch decrease controls.
            return ("voice_head_massage_down", "voice_foot_massage_down")
        return ()

    @property
    def _voice_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            ControllerButtonSpec(
                f"adjustable_lumbar_{action}",
                _voice_label(action),
                _action(action),
                translation_key="adjustable_bed_speech",
                translation_placeholders={"action": f"Voice: {_voice_label(action)}"},
                diagnostic=True,
                requires_live_connection=True,
                invalidates_position=action in lumbar.VOICE_MOTORS,
                card=CARD_UTILITY,
            )
            for action in self._voice_controls
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._has_5a:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                key, key, state, "mdi:vibrate", entity_registry_enabled_default=True
            )
            for key, state in (
                ("massage_intensity", massage_intensity("all")),
                ("massage_head_intensity", massage_intensity("head")),
                ("massage_foot_intensity", massage_intensity("foot")),
                ("adjustable_lumbar_massage_wave", MASSAGE_PATTERN),
            )
        )

    def controller_button_available(self, key: str) -> bool:
        action = key.removeprefix("adjustable_lumbar_")
        if action in (
            "head_massage_down",
            "foot_massage_down",
            "next_massage_mode",
            "next_massage_timer",
        ):
            return self._modern_5a and self._link_current() and self._massage_time > 0
        return super().controller_button_available(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = list(super().controller_button_specs)
        specs.extend(self._voice_buttons)
        if self._three_motor_layout:
            specs.extend(
                massage_button(f"adjustable_lumbar_{action}", label, _action(action))
                for action, label in (
                    ("head_massage_up", "Increase head massage"),
                    ("foot_massage_up", "Increase foot massage"),
                )
            )
        if self._modern_5a:
            specs.extend(
                massage_button(f"adjustable_lumbar_{action}", label, _action(action))
                for action, label in (
                    ("head_massage_down", "Decrease head massage"),
                    ("foot_massage_down", "Decrease foot massage"),
                    ("next_massage_mode", "Next massage mode"),
                    ("next_massage_timer", "Next massage timer"),
                )
            )
            specs.extend(
                replace(
                    save_button(
                        f"program_memory_{slot}",
                        f"Save to memory {slot}",
                        lambda ctrl, slot=slot: ctrl.program_memory(slot),
                        confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(
                            slot
                        ),
                        enforce_confirmation=True,
                    ),
                    card=memory_card(slot, save=True),
                )
                for slot in (1, 2)
            )
            specs.append(
                ControllerButtonSpec(
                    "adjustable_lumbar_reset_memories",
                    "Initialize memory positions",
                    _action("reset_memories"),
                    config=True,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
            )
            for action, label in (
                ("light_up", "Increase light brightness"),
                ("light_down", "Decrease light brightness"),
            ):
                spec = catalog_button(
                    f"adjustable_lumbar_{action}",
                    label,
                    _action(action),
                    kind=Kind.LIGHT,
                )
                assert spec is not None
                specs.append(spec)
        return tuple(specs)

    async def execute_app_action(self, action: str) -> None:
        if action in lumbar.VOICE_MOTORS:
            await self._voice_move(action)
        elif action in self._voice_controls:
            await self._voice_finite(action.removeprefix("voice_"))
        elif action in ("reset_memories", "light_up", "light_down"):
            if not self._modern_5a:
                raise invalid("option_unavailable")
            await self._voice_finite(action)
        elif action in (*lumbar.MASSAGE_STEP_KEYS, "next_massage_mode", "next_massage_timer"):
            if action not in ("head_massage_up", "foot_massage_up"):
                self._require_massage_feedback()
            elif not self._three_motor_layout:
                raise invalid("option_unavailable")
            if action == "next_massage_timer":
                try:
                    next_index = self._massage_time if self._massage_time < 3 else 0
                    await self.set_massage_timer(lumbar.MASSAGE_TIMERS[next_index])
                finally:
                    await self._release()
                await self.check_massage()
            else:
                await self._tap_frame(action, refresh=True)
        else:
            await super().execute_app_action(action)


class AdjustableBedAppController(_AdjustableAppController):
    """Adjustable bed 1.2.1 app route, sharing the proven transport, gestures and release."""

    motor_frames = _AdjustableAppController.motor_frames | {
        PROFILES["35_22_01"].frames[action] for action in VOICE_MOTORS
    }

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        variant = {
            "adjustable_bed_okin": ADJUSTABLE_LUMBAR_VARIANT_OKIN,
            "adjustable_bed_star": ADJUSTABLE_LUMBAR_VARIANT_STAR,
            "adjustable_bed_star_5a": ADJUSTABLE_LUMBAR_VARIANT_STAR,
        }.get(protocol_variant or "", protocol_variant)
        super().__init__(coordinator, protocol_variant=variant, device_name=device_name)
        self._fixed_star = protocol_variant == "adjustable_bed_star_5a"
        if self._fixed_star:
            self._table = "35_22_01"

    @property
    def profile(self) -> AdjustableAppProfile | None:
        return PROFILES.get(self._table) if self._table else None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            key.replace("adjustable_lumbar", "adjustable_bed"): value
            for key, value in super().protocol_diagnostics.items()
        }

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        if self._fixed_star:
            self._table = "35_22_01"

    def _frame(self, action: str) -> bytes:
        if self.profile is None:
            raise ConnectionError("Adjustable bed command table is not resolved")
        return self.profile.frames[action]

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Keep existing translated save/wave controls and expose the alternate
        # BLE route without requiring a speech recognizer in Home Assistant.
        buttons = tuple(
            replace(spec, key=spec.key.replace("adjustable_lumbar", "adjustable_bed"))
            for spec in super().controller_button_specs
        )
        # The voice route repeats controls the touch entities already offer, so
        # these stay disabled diagnostics for testing that route.
        return buttons + tuple(
            ControllerButtonSpec(
                f"adjustable_bed_{action}",
                "Voice: " + _voice_label(action),
                _action(action),
                invalidates_position=(
                    action in VOICE_MOTORS or action.removeprefix("voice_") in VOICE_PRESETS
                ),
                icon="mdi:gesture-tap",
                translation_key="adjustable_bed_speech",
                translation_placeholders={"action": "Voice: " + _voice_label(action)},
                diagnostic=True,
                card=CARD_UTILITY,
            )
            for action in (*VOICE_MOTORS, *(f"voice_{key}" for key in VOICE_FINITE), "voice_stop")
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        count = self._coordinator.motor_pulse_count
        # P2 touch motors still refresh, under its conservative latched ceiling.
        if ceiling_ms := self.leased_hold_ms(0):
            count = self.timed_move_repeat_count(ceiling_ms, REFRESH_MS)
        return count, REFRESH_MS

    async def _voice_move(self, action: str, duration_ms: int) -> None:
        """Bound the app's otherwise unbounded speech movement, then release."""
        try:
            await self.write_command(self._frame("voice_stop"))
            if self._table == "35_22_01":
                duration_ms = min(duration_ms, self.leased_hold_ms(duration_ms))
                await self.write_command(self._frame(action))
                try:
                    await asyncio.wait_for(
                        self._coordinator.cancel_command.wait(), duration_ms / 1000
                    )
                except TimeoutError:
                    pass
            else:
                await self.write_command(
                    self._frame(action.removeprefix("voice_")),
                    repeat_count=self.timed_move_repeat_count(duration_ms, REFRESH_MS),
                    repeat_delay_ms=REFRESH_MS,
                )
        finally:
            try:
                await self.write_command(self._frame("voice_stop"), cancel_event=asyncio.Event())
            finally:
                await self._release()

    async def _move(self, action: str) -> None:
        if self._table == "35_22_01" and action.startswith("lumbar_"):
            await self._voice_move(
                f"voice_{action}",
                self.leased_hold_ms(self._coordinator.motor_pulse_count * REFRESH_MS),
            )
        else:
            await super()._move(action)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if self._table == "35_22_01" and control.startswith("lumbar_"):
            await self._voice_move(f"voice_{control}", duration_ms)
        else:
            await super().hold_control(control, duration_ms)

    async def execute_app_action(self, action: str) -> None:
        if action in VOICE_MOTORS:
            await self._voice_move(action, self._coordinator.motor_pulse_count * REFRESH_MS)
        elif action == "voice_stop":
            await self.stop_all()
        elif action.removeprefix("voice_") in VOICE_FINITE and action.startswith("voice_"):
            await self.write_command(self._frame("voice_stop"))
            await self.write_command(
                self._frame(action.removeprefix("voice_")), repeat_count=2, repeat_delay_ms=100
            )
        else:
            await super().execute_app_action(action)


async def build_controller(ctx: BuildContext) -> _AdjustableAppController:
    """Build the selected app, using the real advertisement name on live links."""
    if ctx.bed_type == BED_TYPE_ADJUSTABLE_BED:
        return AdjustableBedAppController(
            ctx.coordinator, protocol_variant=ctx.variant, device_name=ctx.live_device_name
        )
    snapshot = ctx.stored_capabilities(BED_TYPE_ADJUSTABLE_LUMBAR) or {}
    return AdjustableLumbarController(
        ctx.coordinator,
        protocol_variant=ctx.variant,
        device_name=ctx.live_device_name,
        stored_5a=ctx.client is None and snapshot.get("star_5a") is True,
        stored_three_motor=snapshot.get("three_motor_layout") is True,
    )
