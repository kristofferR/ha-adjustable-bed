"""Explicit app-profile controls from the frozen com.richmat.lp 2.2.1 report.

The app's control labels do not establish a common physical motor layout. Keep
its per-control packet mode and event states instead of assigning generic axes.
A profile over the Richmat 6E codec: the layout catalog holds the app's tokens.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from functools import cached_property
from time import monotonic
from typing import TYPE_CHECKING, Final
from uuid import UUID

from ...codec import richmat as codec
from ...const import (
    CONF_LP_LEGACY_MODE,
    CONF_LP_LEGACY_MODEL,
    CONF_LP_LEGACY_READ_UUID,
    CONF_LP_LEGACY_WRITE_UUID,
)
from ...controller_state import StateKey
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles.gmcontrol import one_byte_stop_keys
from ...profiles.richmat import LP_LEGACY, RichmatProfile
from ...profiles.richmat_stop import OWN_ONE_BYTE_CODES, StopKeys, stop_keys
from ..base import BedController, ProfileExecution
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
)
from ..richmat_stop import RichmatStop, ends_position
from .lp_legacy_profiles import LpLegacyAction, LpLegacyControl, get_lp_legacy_profile

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

TICK_S = 0.1
TICK_MS = 100
# The longest bounded hold_control, as for the other app catalogs.
MAX_HOLD_MS = 60_000
# A card press shorter than this stays a tap, with the configured presses.
HOLD_START_MS = 3 * TICK_MS
LONG_PRESS_TICKS = 31
NOTIFICATION_EFFECTS = {
    codec.frame(codec.BED, 0x09, 0x01, 0x00): "app_status_5",
    codec.frame(codec.BED, 0x07, 0x01, 0x01): "alarm_routine_1",
    codec.frame(codec.BED, 0x07, 0x01, 0x02): "alarm_routine_2",
}


def _button_callback(control_id: str, gesture: str) -> MotorCommandCallable:
    """Bind the action identity while resolving the current controller at call time."""

    async def press(controller: BedController) -> None:
        if not isinstance(controller, LeggettLpLegacyController):
            raise TypeError("LP legacy button requires its profile controller")
        await controller.execute_control(control_id, gesture)

    return press


NOTIFICATION: Final = StateKey[str]("lp_legacy_notification")
NOTIFICATION_EFFECT: Final = StateKey[str]("lp_legacy_notification_effect")


class LeggettLpLegacyController(ProfileExecution[RichmatProfile], RichmatStop):
    """Execute a user-selected app form against explicitly selected GATT endpoints."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        model: str,
        write_uuid: str,
        mode: str = "legacy",
        read_uuid: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        if mode not in ("legacy", "framed"):
            raise ValueError("LP legacy mode must be legacy or framed")
        self.profile = LP_LEGACY
        self._layout = get_lp_legacy_profile(model)
        self._mode = mode
        self._write_uuid = str(UUID(write_uuid))
        self._read_uuid = str(UUID(read_uuid)) if read_uuid else None
        self._subscribed = False

    @property
    def control_characteristic_uuid(self) -> str:
        return self._write_uuid

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        # The coordinator cancels the active gesture and awaits its own release.
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return self._read_uuid is not None

    def _packet(self, action: LpLegacyAction) -> bytes | None:
        return action.legacy if self._mode == "legacy" else action.framed

    def _gestures(self, control: LpLegacyControl) -> tuple[str, ...]:
        if self._packet(control.press) is None:
            return ()
        release = control.release
        if release is not None and self._packet(release) is None:
            return ()
        if control.press.state == 3:
            return ("press", "long_press") if release and release.state == 4 else ("long_press",)
        return ("press",)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        labels = Counter(control.label for control in self._layout.controls)
        held = self._held_controls()
        specs: list[ControllerButtonSpec | None] = []
        for control in self._layout.controls:
            label = control.label
            if labels[label] > 1:
                label = f"{label} ({control.key})"
            for gesture in self._gestures(control):
                suffix = " (long press)" if gesture == "long_press" else ""
                key = self._button_key(control, gesture)
                specs.append(
                    catalog_button(
                        key,
                        f"{label}{suffix}",
                        _button_callback(control.key, gesture),
                        # The app refreshes a state-1 press every tick while held.
                        hold=(
                            ControllerHoldSpec(
                                key, start_delay_ms=HOLD_START_MS, tap_before_hold=True
                            )
                            if key in held
                            else None
                        ),
                    )
                )
        return tuple(spec for spec in specs if spec is not None)

    def _button_key(self, control: LpLegacyControl, gesture: str) -> str:
        return f"lp_legacy_{self._layout.code.lower()}_{self._mode}_{control.key}_{gesture}"

    def _held_controls(self) -> dict[str, LpLegacyControl]:
        """State-1 controls that send a press and end with an explicit release or none.

        A state-4 completion depends on how the press ended (the app sends it only
        after a touch-up within 30 ticks), which a hold cannot tell from STOP, so
        those controls stay taps.
        """
        return {
            self._button_key(control, "press"): control
            for control in self._layout.controls
            if control.press.state == 1
            and self._packet(control.press)
            and (control.release is None or control.release.state == 2)
            and "press" in self._gestures(control)
        }

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._held_controls())

    @property
    def execution(self) -> ExecutionCapabilities:
        controls = frozenset(self._held_controls())
        return (
            ExecutionCapabilities(hold="stream", hold_controls=controls)
            if controls
            else NO_EXECUTION_CAPABILITIES
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._held_controls() or not 1 <= duration_ms <= MAX_HOLD_MS:
            raise ValueError("Choose a control this bed offers and a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Hold a state-1 control: refresh it every tick, then send its release."""
        self.validate_hold_control(control, duration_ms)
        await self.execute_control(self._held_controls()[control].key, hold_ms=duration_ms)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                key="lp_legacy_notification",
                translation_key="lp_legacy_notification",
                state_key=NOTIFICATION,
                icon="mdi:bluetooth",
                attribute_keys=(NOTIFICATION_EFFECT,),
                entity_registry_enabled_default=False,
            ),
        )

    def _characteristic(self, uuid: str) -> BleakGATTCharacteristic:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")
        characteristic = client.services.get_characteristic(uuid)
        if characteristic is None:
            raise ValueError(f"Configured LP characteristic {uuid} is absent")
        return characteristic

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if not command:
            return
        characteristic = self._characteristic(self._write_uuid)
        properties = characteristic.properties
        if "write" not in properties and "write-without-response" not in properties:
            raise ValueError("Configured LP control characteristic is not writable")
        await self._write_gatt_with_retry(
            self._write_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response="write" in properties,
        )

    async def _wait_ticks(self, ticks: int, *, started_at: float | None = None) -> bool:
        """Return whether the requested app time elapsed without cancellation."""
        cancel = self._coordinator.cancel_command
        delay = ticks * TICK_S
        if started_at is not None:
            delay = max(0.0, delay - (monotonic() - started_at))
        try:
            async with asyncio.timeout(delay):
                await cancel.wait()
        except TimeoutError:
            return True
        return False

    async def execute_control(
        self, control_id: str, gesture: str = "press", *, hold_ms: int | None = None
    ) -> None:
        """Run one exact app gesture; callers must hold the coordinator command lock.

        ``hold_ms`` holds a state-1 press for that long; a renewable hold lease
        keeps it until the lease ends. Either way its release follows.
        """
        control = next((item for item in self._layout.controls if item.key == control_id), None)
        if control is None or gesture not in self._gestures(control):
            raise ValueError("This bed model does not offer that control")
        packet = self._packet(control.press)
        assert packet is not None
        release = control.release
        release_packet = self._packet(release) if release else None
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            return
        ticks = 0
        completed = False
        try:
            if control.press.state == 1:
                refreshes = self.leased_hold_refreshes(TICK_MS) or (
                    -(-hold_ms // TICK_MS) if hold_ms else self._coordinator.motor_pulse_count
                )
                # A bounded hold ends on time, however long its writes take.
                deadline = monotonic() + hold_ms / 1000 if hold_ms else None
                for _ in range(refreshes):
                    if cancel.is_set():
                        return
                    if deadline is not None and ticks and monotonic() >= deadline:
                        break
                    started_at = monotonic()
                    await self.write_command(packet)
                    ticks += 1
                    if not await self._wait_ticks(1, started_at=started_at):
                        return
                completed = True
            elif control.press.state == 3:
                if gesture == "long_press":
                    if not await self._wait_ticks(LONG_PRESS_TICKS):
                        return
                    ticks = LONG_PRESS_TICKS
                    await self.write_command(packet)
                completed = True
            elif control.press.state == 5:
                await self.write_command(packet)
                completed = await self._wait_ticks(1)
            else:
                raise ValueError("Unsupported LP press state")
        finally:
            if release is not None and release_packet is not None:
                if release.state == 2:
                    # Releases must survive the event/task cancellation that ended a hold,
                    # and finish before STOP takes the lane.
                    await settled(self.write_command(release_packet, cancel_event=asyncio.Event()))
                elif release.state == 4 and completed and ticks <= 30 and not cancel.is_set():
                    await self.write_command(release_packet)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._read_uuid is None:
            return
        characteristic = self._characteristic(self._read_uuid)
        client = self.client
        assert client is not None
        if "notify" in characteristic.properties or "indicate" in characteristic.properties:
            await client.start_notify(self._read_uuid, self._notification_handler)
            self._subscribed = True
        elif "read" in characteristic.properties:
            self._notification_handler(characteristic, await client.read_gatt_char(self._read_uuid))
        else:
            raise ValueError("Configured LP read characteristic is neither readable nor notifiable")

    def _notification_handler(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        frame = bytes(data)
        self.forward_raw_notification(sender.uuid, frame)
        effect = NOTIFICATION_EFFECTS.get(frame)
        if effect is not None:
            self.forward_controller_state_updates(
                NOTIFICATION(frame.hex(" ").upper()), NOTIFICATION_EFFECT(effect)
            )

    async def stop_notify(self) -> None:
        client = self.client
        if self._subscribed and self._read_uuid and client and client.is_connected:
            await client.stop_notify(self._read_uuid)
        self._subscribed = False
        self._notify_callback = None

    async def move_head_up(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_head_down(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_head_stop(self) -> None:
        raise NotImplementedError("LP releases belong to individual app controls")

    async def move_back_up(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_back_down(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_back_stop(self) -> None:
        raise NotImplementedError("LP releases belong to individual app controls")

    async def move_legs_up(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_legs_down(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_legs_stop(self) -> None:
        raise NotImplementedError("LP releases belong to individual app controls")

    async def move_feet_up(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_feet_down(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def move_feet_stop(self) -> None:
        raise NotImplementedError("LP releases belong to individual app controls")

    @cached_property
    def stop_keys(self) -> StopKeys | None:
        one_byte = self._mode == "legacy"
        if one_byte and self._layout.code in OWN_ONE_BYTE_CODES:
            return one_byte_stop_keys(self._layout.code)
        packets = (self._packet(control.press) for control in self._layout.controls)
        codes = (packet[0] if one_byte else packet[3] for packet in packets if packet)
        return stop_keys(codes, sends_all_off=False, remote=self._layout.code)

    async def _write_stop_key(self, code: int) -> None:
        frame = codec.encode("nordic" if self._mode == "legacy" else "wilinke", code)
        await self.write_command(frame, cancel_event=asyncio.Event())

    @ends_position
    async def stop_all(self) -> None:
        """Finish coordinator cancellation without inventing a global STOP packet.

        The command lock is acquired after the active gesture has sent its own
        cleanup. This cannot stop movement initiated by another controller.
        """

    async def preset_flat(self) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError("Use the selected LP app control")

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError("Use the selected LP app control")


async def build_controller(ctx: BuildContext) -> LeggettLpLegacyController:
    """Build the controller, loading the immutable app catalog off the event loop."""
    from .lp_legacy_profiles import get_lp_legacy_profile

    data = ctx.data
    model = data.get(CONF_LP_LEGACY_MODEL, "")
    await ctx.coordinator.hass.async_add_executor_job(get_lp_legacy_profile, model)
    return LeggettLpLegacyController(
        ctx.coordinator,
        model=model,
        mode=data.get(CONF_LP_LEGACY_MODE, ""),
        write_uuid=data.get(CONF_LP_LEGACY_WRITE_UUID, ""),
        read_uuid=data.get(CONF_LP_LEGACY_READ_UUID) or None,
    )
