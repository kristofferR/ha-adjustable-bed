"""Svane Remote Version1.8: exact BLE paths with opaque host memory.

The JMC400 route's frames, and both routes' light frames, come from
``codec/jmc.py`` and the ``SVANE_REMOTE`` profile.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ...codec import jmc
from ...command_scheduler import (
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...const import SVANE_VARIANT_JENSEN_LINON, SVANE_VARIANT_JMC, SVANE_VARIANT_MULTI
from ...controller_state import StateKey
from ...execution import ExecutionCapabilities
from ...profiles.jmc import SVANE_REMOTE
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..builder import BuildContext
from ..catalog_buttons import catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    PositionNumberSpec,
)
from .state import SvaneProfile, SvaneSession, integer

if TYPE_CHECKING:
    from ...command_scheduler import StreamMember
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


def uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


HEAD, FEET, LIGHT, DIS, SOFTWARE = (uuid(x) for x in ("abcb", "c258", "d07b", "180a", "f92a"))
POSITION, UP, DOWN = (uuid(x) for x in ("143d", "01ac", "bae9"))
OLD, OLD_CHAR = jmc.SERVICE_UUID, jmc.CHAR_UUID
MOTIONS: dict[str, tuple[bool | None, bool | None]] = {
    "head_up": (True, None),
    "head_down": (False, None),
    "feet_up": (None, True),
    "feet_down": (None, False),
    "head_up_feet_up": (True, True),
    "head_up_feet_down": (True, False),
    "head_down_feet_up": (False, True),
    "head_down_feet_down": (False, False),
}


SVANE_EXECUTION: Final = ExecutionCapabilities(
    hold="stream", concurrent=frozenset({"motor:back", "motor:legs"})
)
"""Svane Remote streams a held axis until release and holds head and feet together.

P1 refreshes each axis's own direction role and releases one role; P2 composes
one mask, omits a released axis and ends with its global STOP (svane, #516).
"""
STREAM_TICK_S: Final = 0.1
"""The app's 100 ms pass, and the 100 ms between head and feet within one."""
_STREAM_SLACK_S: Final = 0.005
"""Event-loop wakeups land a little early; a write that close to due is due."""


INTENSITY: Final = StateKey[int]("svane_intensity")
LIGHT_INTENT: Final = StateKey[bool]("svane_light_intent")
PROFILE: Final = StateKey[str]("svane_profile")
INITIALIZATION: Final = StateKey[str]("svane_initialization")
LAST_READ_ERROR: Final = StateKey[str]("svane_last_read_error")


def _observation_key(name: str) -> StateKey[str]:
    """A target-local observation record field, retained in the session."""
    return StateKey[str](name)


class SvaneCommands:
    """The multi-service route's literals, without dormant firmware commands.

    JMC400 frames come from ``codec/jmc.py``.
    """

    MOTOR_MOVE = bytes.fromhex("0100")
    MOTOR_STOP = bytes.fromhex("0000")
    SVANE_POSITION = bytes.fromhex("0300")
    SOFTWARE_QUERY = bytes.fromhex("040000000000")

    @staticmethod
    def light_brightness(level: int) -> bytes:
        """The app's light frame for a Java int level: its low byte, unclamped."""
        integer(level, -(2**31), 2**31 - 1)
        return jmc.light(level & 0xFF, SVANE_REMOTE.light_on)


def _action(name: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        if not isinstance(controller, SvaneController):
            raise ValueError("Svane action requires its app profile")
        await controller.execute_app_control(name)

    return press


@dataclass(frozen=True, slots=True)
class SvaneHoldAdmission:
    """A physical session's release boundary before public preflight/admission."""

    session: SvaneSession
    release_epochs: tuple[int, int]

    def released(self, axis: str) -> bool:
        """Whether ``axis`` was released after this boundary was captured."""
        index = ("head", "feet").index(axis)
        current = (self.session.head_release_epoch, self.session.feet_release_epoch)[index]
        return current > self.release_epochs[index]

    @contextmanager
    def activate(self, controller: BedController) -> Generator[None]:
        if not isinstance(controller, SvaneController) or controller.session is not self.session:
            raise ValueError("Svane physical session changed before held command admission")
        token = _hold_admission.set(self)
        try:
            yield
        finally:
            _hold_admission.reset(token)


_hold_admission: ContextVar[SvaneHoldAdmission | None] = ContextVar(
    "svane_hold_admission", default=None
)


class SvaneController(BedController):
    """An explicit app profile; local intent and raw observations are not angles."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        profile: SvaneProfile = "multi",
        session: SvaneSession | None = None,
    ) -> None:
        super().__init__(coordinator)
        if profile not in ("multi", "jmc"):
            raise ValueError("Unknown Svane profile")
        self.profile = profile
        self.session = session or SvaneSession()
        # Insertion-ordered, so releases follow start order on every run.
        self._started: dict[tuple[str, str], None] = {}
        self._subscriptions: list[BleakGATTCharacteristic] = []
        self._notification_tokens: dict[BleakGATTCharacteristic, object] = {}
        self._descriptor_state = 0
        self._initialized = False
        self._active_head: bool | None = None
        self._active_feet: bool | None = None
        self._pending_release: dict[str, None] = {}
        self._wake = asyncio.Event()
        self._reset_stream()
        self._device_info_task: asyncio.Task[None] | None = None
        self._publish_intent()
        self.forward_controller_state_updates(
            *(_observation_key(name)(value) for name, value in self.session.observations.items())
        )

    @property
    def light_state_is_assumed(self) -> bool:
        # The app sends light on/off but reads no light state back.
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return OLD_CHAR if self.profile == "jmc" else UP

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "back",
                "head",
                lambda c: c.move_head_up(),
                lambda c: c.move_head_down(),
                lambda c: c.move_head_stop(),
            ),
            MotorControlSpec(
                "legs",
                "feet",
                lambda c: c.move_feet_up(),
                lambda c: c.move_feet_down(),
                lambda c: c.move_feet_stop(),
            ),
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "svane_profile": self.profile,
            "light_local_intent": self.session.light_on,
            "light_step": self.session.light_step,
            "opaque_observations": dict(self.session.observations),
            "native_position_units": None,
            "memory_scope": "target_preferences",
            "descriptor_state": self._descriptor_state,
            "initialized": self._initialized,
        }

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        """Expose the app's Svane position under the button ID existing entries use."""
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        """Literal app labels, not names observed from the bed."""
        return ("Read", "TV")

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_light_level_control(self) -> bool:
        """Keep the established 0-100 light slider; the app steps it by five."""
        return True

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def light_level_step(self) -> int:
        return 5

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_held_control(self) -> bool:
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*MOTIONS, "light_adjust")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            spec
            for key, label in (
                ("light_toggle", "Toggle light"),
                ("refresh", "Refresh device information"),
            )
            if (spec := catalog_button(f"svane_{key}", label, _action(key), diagnostic=key == "refresh"))
            is not None
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                f"svane_{key}",
                f"svane_{key}",
                _observation_key(f"svane_{key}"),
                "mdi:bluetooth",
                attribute_keys=(
                    *(
                        _observation_key(f"svane_{key}_{field}")
                        for field in ("observed_at", "service", "characteristic", "target_address")
                    ),
                    PROFILE,
                    INITIALIZATION,
                ),
                entity_registry_enabled_default=False,
            )
            # Opaque head/feet/position observations stay in the diagnostics download.
            for key in ("firmware", "hardware", "manufacturer")
        )

    def _publish_intent(self) -> None:
        state = [
            INTENSITY(self.session.intensity),
            LIGHT_INTENT(self.session.light_on),
            PROFILE(self.profile),
        ]
        if self.session.light_intent_known:
            state += [
                UNDER_BED_LIGHTS_ON(self.session.light_on),
                LIGHT_LEVEL(self.session.intensity if self.session.light_on else 0),
            ]
        self.forward_controller_state_updates(*state)

    @property
    def persisted_app_state_key(self) -> str:
        """The variant has aliases (none, auto, multi); the effective profile does not."""
        return self.profile

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return self.session.preferences()

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self.session.restore(state)
        self._publish_intent()

    def _remember(self) -> None:
        self._coordinator.save_app_state(self)
        self._publish_intent()

    def _role(self, service: str, char: str) -> BleakGATTCharacteristic | None:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Svane link is not connected")
        matches = [
            c
            for s in client.services
            if s.uuid.lower() == service
            for c in s.characteristics
            if c.uuid.lower() == char
        ]
        if len(matches) > 1:
            raise ValueError("Ambiguous Svane GATT role")
        return matches[0] if matches else None

    async def _write(
        self,
        service: str,
        char: str,
        data: bytes,
        *,
        cleanup: bool = False,
        deadline: float | None = None,
        axes: tuple[str, ...] = (),
    ) -> bool:
        """Write one frame; False if the hold, or an axis it moves, ended meanwhile."""
        role = self._role(service, char)
        if role is None:
            raise ValueError(f"Missing Svane role {service}/{char}")
        properties = set(role.properties)
        if not properties & {"write", "write-without-response"}:
            raise ValueError("Svane role is not writable")
        client = self.client
        if client is None:
            raise ConnectionError("Svane link is not connected")
        # The app inherits runtime mode. Host policy prefers advertised
        # no-response; a write-only role uses its advertised response mode.
        response = "write-without-response" not in properties
        self._record_command_trace(char, data, response=response, characteristic=role)
        async with self._ble_lock:
            if not cleanup and (
                self._coordinator.cancel_command.is_set()
                or deadline is not None and asyncio.get_running_loop().time() >= deadline
                or any(axis in self._pending_release for axis in axes)
            ):
                # A read had the link meanwhile.
                note_frame_skipped()
                return False
            await client.write_gatt_char(role, data, response=response)
            if cleanup:
                # A release STOP is cleanup, not the command's frame.
                note_write_not_counted()
            else:
                note_frame_written(self._coordinator.cancel_command)
            return True

    async def _wait(self, seconds: float) -> bool:
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            return False
        try:
            await asyncio.wait_for(cancel.wait(), seconds)
            return False
        except TimeoutError:
            return True

    def _observe(self, key: str, value: str, service: str, char: str) -> None:
        """Completed target-local record; no command acknowledgement is inferred."""
        updates = {
            key: value,
            f"{key}_observed_at": datetime.now(UTC).isoformat(),
            f"{key}_service": service,
            f"{key}_characteristic": char,
            f"{key}_target_address": self._coordinator.address,
        }
        self.session.observations.update(updates)
        self.forward_controller_state_updates(
            *(_observation_key(name)(value) for name, value in updates.items())
        )

    def accept_response(self, service: str, char: str, data: bytes) -> bool:
        """Guard origin/length around the source's opaque projections."""
        service, char = service.lower(), char.lower()
        if not data or service == DIS:
            return False
        updates: dict[str, str] = {}
        if char == POSITION and service in (HEAD, FEET):
            key = "head" if service == HEAD else "feet"
            if key == "head":
                self.session.head = bytes(data)
            else:
                self.session.feet = bytes(data)
            updates[f"svane_{key}_raw"] = data.hex()
        elif service == OLD and char == OLD_CHAR and (report := jmc.position_report(data)):
            self.session.position = report.position
            updates["svane_position_raw"] = self.session.position.hex()
        else:
            return False
        key, value = next(iter(updates.items()))
        self._observe(key, value, service, char)
        return True

    async def _subscribe(self, service: str, char: str) -> bool:
        role = self._role(service, char)
        client = self.client
        if role is None or client is None or not set(role.properties) & {"notify", "indicate"}:
            return False
        if role in self._subscriptions:
            return True

        token = object()
        self._notification_tokens[role] = token

        def receive(sender: BleakGATTCharacteristic, raw: bytearray) -> None:
            if (
                self.client is not client
                or not client.is_connected
                or self._notification_tokens.get(role) is not token
                or sender is not role
                or self._role(service, char) is not role
            ):
                return
            self.forward_raw_notification(char, bytes(raw))
            self.accept_response(service, char, bytes(raw))

        try:
            await client.start_notify(role, receive)
        except BaseException:
            if self._notification_tokens.get(role) is token:
                del self._notification_tokens[role]
            raise
        self._subscriptions.append(role)
        return True

    async def _read(
        self, service: str, char: str, *, fresh: dict[str, bytes] | None = None
    ) -> bytes | None:
        role = self._role(service, char)
        client = self.client
        if role is None or client is None:
            return None
        async with self._ble_lock:
            raw = bytes(await client.read_gatt_char(role))
        accepted = self.accept_response(service, char, raw)
        if fresh is not None and accepted:
            if service in (HEAD, FEET) and char == POSITION:
                fresh["head" if service == HEAD else "feet"] = raw
            elif service == OLD and char == OLD_CHAR and (report := jmc.position_report(raw)):
                fresh["position"] = report.position
        if service != DIS:
            # Map source CCCD writes to the backend's supported subscription
            # API; a read-only role still remains readable and cacheable.
            await self._subscribe(service, char)
        return raw

    async def refresh_device_information(self) -> None:
        for key, char in (("firmware", "2a26"), ("hardware", "2a27"), ("manufacturer", "2a29")):
            raw = await self._read(DIS, uuid(char))
            if raw is not None:
                self._observe(
                    f"svane_{key}", raw.decode("utf-8", errors="replace"), DIS, uuid(char)
                )
            if not await self._wait(1):
                return

    async def _read_state(self, state: int, *, fresh: dict[str, bytes] | None = None) -> None:
        if state in (0, 1):
            for service, char in ((HEAD if state == 0 else FEET, POSITION), (OLD, OLD_CHAR)):
                try:
                    await self._read(service, char, fresh=fresh)
                except BleakError as error:
                    self.forward_controller_state_update(LAST_READ_ERROR, str(error))

    async def read_positions(self, motor_count: int = 2) -> None:
        del motor_count
        await self._read_positions()

    async def _read_positions(self, *, fresh: dict[str, bytes] | None = None) -> None:
        self._descriptor_state = 0
        await self._read_state(0, fresh=fresh)
        self._descriptor_state = 1
        await self._read_state(1, fresh=fresh)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        del callback  # No numeric position decoder exists in the artifact.
        if self._initialized:
            return
        try:
            if not await self._wait(0.1):
                return
            # Observations are optional for control: a failed subscribe or read
            # (e.g. a proxy without a free notify slot) must not fail the
            # connection and take away the motors (#152).
            try:
                if await self._subscribe(OLD, OLD_CHAR):
                    if self._role(SOFTWARE, uuid("a592")) is not None:
                        await self._write(SOFTWARE, uuid("a592"), SvaneCommands.SOFTWARE_QUERY)
                    self._descriptor_state = 1
                    await self._read_state(1)
                    status = "old_notify_ready"
                else:
                    status = "old_notify_unavailable"
            except BleakError as err:
                _LOGGER.debug("Svane status subscription failed: %s", err)
                status = "old_notify_failed"
            self.forward_controller_state_update(INITIALIZATION, status)
            self._initialized = True
            # The app's device-information reads wait a second after each one;
            # serialize them as an idle query after the pending command.
            if self._device_info_task is None or self._device_info_task.done():
                self._device_info_task = asyncio.create_task(self._refresh_device_information_quietly())
        except BaseException:
            await self.stop_notify()
            raise

    async def _refresh_device_information_quietly(self) -> None:
        async def refresh(current: BedController) -> None:
            if current is self:
                await self.refresh_device_information()

        try:
            await self._coordinator.async_execute_controller_query(
                refresh,
                skip_disconnect=True,
                preemptible=True,
                preserve_idle_deadline=True,
                run_if=lambda: self._initialized and self._coordinator.controller is self,
            )
        except (BleakError, ConnectionError, TimeoutError, ValueError) as err:
            _LOGGER.debug("Svane device information read failed: %s", err)

    async def stop_notify(self) -> None:
        client = self.client
        if self._device_info_task is not None:
            self._device_info_task.cancel()
            self._device_info_task = None
        self._notification_tokens.clear()
        try:
            if client is not None and client.is_connected:
                if self._started:
                    await self.stop_all()
            else:
                self._started.clear()
        finally:
            subscriptions, self._subscriptions = self._subscriptions, []
            self._initialized = False
            if client is not None and client.is_connected:
                for role in subscriptions:
                    try:
                        await client.stop_notify(role)
                    except BleakError:
                        pass

    def _motion_roles(self, head: bool | None, feet: bool | None) -> tuple[tuple[str, str], ...]:
        return tuple(
            (service, UP if direction else DOWN)
            for service, direction in ((HEAD, head), (FEET, feet))
            if direction is not None
        )

    def validate_svane_hold_constraints(self, control: str, duration_ms: int) -> None:
        """Validate profile/local intent/duration without requiring a BLE client."""
        integer(duration_ms, 1, 60000)
        if control not in self.held_control_options:
            raise ValueError("Unknown Svane held control")
        if control == "light_adjust":
            intensity = integer(self.session.intensity, 5, 100)
            if intensity % 5:
                raise ValueError("Choose a lamp brightness in steps of 5")
        if control != "light_adjust":
            head, feet = MOTIONS[control]
            delayed_feet = feet is not None and not (self.profile == "jmc" and head is not None)
            if delayed_feet and duration_ms <= 100:
                raise ValueError("Feet controls require a hold longer than 100 ms (0.1 seconds)")
    def validate_svane_hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_svane_hold_constraints(control, duration_ms)
        roles = (
            ((LIGHT, uuid("b5e9")), (LIGHT, uuid("3fb2")))
            if control == "light_adjust"
            else self._motion_roles(*MOTIONS[control])
        )
        if self.profile == "jmc":
            roles = ((OLD, OLD_CHAR),)
        for service, char in roles:
            role = self._role(service, char)
            if role is None or not set(role.properties) & {"write", "write-without-response"}:
                raise ValueError("This bed model does not offer that control")

    def prepare_svane_hold_admission(self) -> SvaneHoldAdmission:
        return SvaneHoldAdmission(
            self.session, (self.session.head_release_epoch, self.session.feet_release_epoch)
        )

    def request_svane_axis_release(self, axis: str) -> None:
        """Signal the active command writer; this synchronous method does no I/O."""
        if axis not in ("head", "feet"):
            raise ValueError("Unknown Svane axis")
        if axis == "head":
            self.session.head_release_epoch += 1
        else:
            self.session.feet_release_epoch += 1
        self._pending_release[axis] = None
        self._wake.set()

    async def _consume_release(self) -> None:
        pending, self._pending_release = self._pending_release, {}
        self._wake.clear()
        for axis in pending:
            service = HEAD if axis == "head" else FEET
            if axis == "head":
                self._active_head = None
            else:
                self._active_feet = None
            if self.profile == "multi":
                await self._release(tuple(role for role in self._started if role[0] == service))

    async def _motor_wait(self, seconds: float) -> None:
        waiters = [
            asyncio.create_task(self._coordinator.cancel_command.wait()),
            asyncio.create_task(self._wake.wait()),
        ]
        try:
            await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waiters:
                task.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_svane_hold_control(control, duration_ms)
        deadline = asyncio.get_running_loop().time() + duration_ms / 1000
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            return
        if control == "light_adjust":
            if not self.session.light_on or duration_ms <= 200 or not await self._wait(0.2):
                return
            try:
                while not cancel.is_set() and asyncio.get_running_loop().time() < deadline:
                    if (self.session.intensity >= 100 and self.session.light_step > 0) or (
                        self.session.intensity <= 5 and self.session.light_step < 0
                    ):
                        self.session.light_step *= -1
                    old = self.session.intensity
                    self.session.intensity += self.session.light_step
                    self._publish_intent()
                    await self._light(
                        self.session.intensity, "b5e9" if self.session.intensity > old else "3fb2"
                    )
                    if not await self._wait(
                        min(0.1, max(0, deadline - asyncio.get_running_loop().time()))
                    ):
                        return
            finally:
                self._coordinator.save_app_state(self)
            return
        self._active_head, self._active_feet = MOTIONS[control]
        admission = _hold_admission.get() or self.prepare_svane_hold_admission()
        self._pending_release = {
            axis: None
            for axis, current, baseline in (
                ("head", self.session.head_release_epoch, admission.release_epochs[0]),
                ("feet", self.session.feet_release_epoch, admission.release_epochs[1]),
            )
            if current > baseline
        }
        self._wake.clear()
        moved: set[str] = set()
        try:
            while not cancel.is_set() and asyncio.get_running_loop().time() < deadline:
                await self._consume_release()
                head, feet = self._active_head, self._active_feet
                if head is None and feet is None:
                    break
                if self.profile == "jmc" and head is not None:
                    self._started[(OLD, OLD_CHAR)] = None
                    axes = ("head",) if feet is None else ("head", "feet")
                    if await self._write(
                        OLD, OLD_CHAR, jmc.motion(head, feet), deadline=deadline, axes=axes,
                    ):
                        moved.update(axes)
                else:
                    if head is not None:
                        self._started[(HEAD, UP if head else DOWN)] = None
                        if await self._write(
                            HEAD, UP if head else DOWN, SvaneCommands.MOTOR_MOVE,
                            deadline=deadline, axes=("head",),
                        ):
                            moved.add("head")
                    if feet is not None:
                        await self._motor_wait(
                            min(0.1, max(0, deadline - asyncio.get_running_loop().time()))
                        )
                        await self._consume_release()
                        feet = self._active_feet
                        if cancel.is_set() or feet is None:
                            continue
                        if asyncio.get_running_loop().time() >= deadline:
                            continue
                        role = (
                            (OLD, OLD_CHAR)
                            if self.profile == "jmc"
                            else (FEET, UP if feet else DOWN)
                        )
                        self._started[role] = None
                        if await self._write(
                            *role,
                            jmc.motion(None, feet)
                            if self.profile == "jmc"
                            else SvaneCommands.MOTOR_MOVE,
                            deadline=deadline,
                            axes=("feet",),
                        ):
                            moved.add("feet")
                await self._motor_wait(
                    min(0.1, max(0, deadline - asyncio.get_running_loop().time()))
                )
            await self._consume_release()
            for axis, held in (("head", self._active_head), ("feet", self._active_feet)):
                ended = cancel.is_set() or axis in self._pending_release
                if held is not None and axis not in moved and not ended:
                    raise ValueError(f"Hold ended before the selected {axis} axis could start")
        finally:
            self._active_head = self._active_feet = None
            await self._release(tuple(self._started))

    @property
    def execution(self) -> ExecutionCapabilities:
        return SVANE_EXECUTION

    # Merged stream (#516). The controller keeps the app's own pass timing,
    # whenever the stream calls: P1 head (or P2's combined mask) starts each
    # pass and feet follows 100 ms later; a pass with feet lasts 200 ms, and
    # feet alone waits 100 ms before each write. A newly added head is written
    # at once, as a press is. ``stream_tick_s`` is the time from this tick's
    # start to the next due write: the stream schedules ticks from their start.
    @property
    def stream_tick_s(self) -> float:
        return max(0.0, self._stream_next_at - self._stream_tick_at)

    @staticmethod
    def _stream_axes(members: tuple[StreamMember, ...]) -> tuple[bool | None, bool | None]:
        axes: dict[str, bool] = {}
        for member in members:
            if member.motor not in ("back", "legs") or member.action not in ("up", "down"):
                raise ValueError(f"Unknown Svane motion {member.motor} {member.action}")
            axes[member.motor] = member.action == "up"
        return axes.get("back"), axes.get("legs")

    async def _start_role(self, service: str, char: str, data: bytes) -> None:
        self._started[(service, char)] = None
        await self._write(service, char, data)

    def _stream_due(
        self, head_m: StreamMember | None, feet_m: StreamMember | None, now: float
    ) -> tuple[float, float]:
        """When head and feet are next due; ``inf`` for an absent axis.

        Times are write completions: the app waits its interval after work.
        Each axis also waits one interval after the other's last write, even
        once that axis has left, so no refresh follows another too closely.
        A head press is the exception both ways: it is written at once, and it
        never pushes feet's refresh back, so repeated presses cannot starve
        feet (#516).
        """
        last_head, last_feet = self._stream_last
        head_due = feet_due = math.inf
        if head_m is not None:
            if head_m not in self._stream_written or last_head is None:
                head_due = now
            else:
                head_due = last_head + (2 if feet_m is not None else 1) * STREAM_TICK_S
                if last_feet is not None:
                    head_due = max(head_due, last_feet + STREAM_TICK_S)
        if feet_m is not None:
            if feet_m not in self._stream_written or last_feet is None:
                # The app sleeps one interval before feet.
                seen = self._stream_seen.setdefault(feet_m, now)
                feet_due = seen + STREAM_TICK_S
            else:
                feet_due = last_feet + 2 * STREAM_TICK_S
            if last_head is not None and not self._stream_head_pressed:
                feet_due = max(feet_due, last_head + STREAM_TICK_S)
        return head_due, feet_due

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        loop = asyncio.get_running_loop()
        head, feet = self._stream_axes(members)
        head_m = next((m for m in members if m.motor == "back"), None)
        feet_m = next((m for m in members if m.motor == "legs"), None)
        now = self._stream_tick_at = loop.time()
        if self.profile == "jmc" and head_m is not None:
            # P2 combined: one mask per 100 ms pass, no feet sleep.
            fresh = any(m not in self._stream_written for m in members)
            last = self._stream_last[0]
            if fresh or last is None or now >= last + STREAM_TICK_S - _STREAM_SLACK_S:
                # Recorded as the write begins: an interrupted write may still
                # have reached the bed, so its axes count as moving.
                self._stream_written.update(members)
                await self._start_role(OLD, OLD_CHAR, jmc.motion(head, feet))
                done = loop.time()
                self._stream_last = (done, done)
            last = self._stream_last[0]
            assert last is not None
            self._stream_next_at = last + STREAM_TICK_S
            return
        # Each write's end is recorded even when the stream interrupts it: the
        # frame may still have reached the bed, so the next refresh waits.
        head_due, _ = self._stream_due(head_m, feet_m, now)
        if head_m is not None and now >= head_due - _STREAM_SLACK_S:
            pressed = head_m not in self._stream_written
            self._stream_written.add(head_m)
            try:
                await self._start_role(HEAD, UP if head else DOWN, SvaneCommands.MOTOR_MOVE)
            finally:
                self._stream_last = (loop.time(), self._stream_last[1])
                self._stream_head_pressed = pressed
        _, feet_due = self._stream_due(head_m, feet_m, loop.time())
        if feet_m is not None and loop.time() >= feet_due - _STREAM_SLACK_S:
            self._stream_written.add(feet_m)
            try:
                if self.profile == "jmc":
                    await self._start_role(OLD, OLD_CHAR, jmc.motion(None, feet))
                else:
                    await self._start_role(FEET, UP if feet else DOWN, SvaneCommands.MOTOR_MOVE)
            finally:
                self._stream_last = (self._stream_last[0], loop.time())
        self._stream_next_at = min(self._stream_due(head_m, feet_m, loop.time()))

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        if self.profile == "jmc":
            # The mask drops the released axis; the last one out gets the
            # global STOP in ``release_stream``. It carries only axes already
            # written, so a newcomer starts with its own timed tick.
            if remaining:
                moving = tuple(m for m in remaining if m in self._stream_written)
                mask = jmc.motion(*self._stream_axes(moving))
                await self._start_role(OLD, OLD_CHAR, mask)
                done = asyncio.get_running_loop().time()
                self._stream_last = (done, done)
            return
        # P1 has no global STOP: release the member's own direction role.
        service = HEAD if member.motor == "back" else FEET
        await self._release(tuple(role for role in self._started if role[0] == service))

    async def release_stream(self) -> None:
        self._reset_stream()
        await self._release(tuple(self._started))

    def _reset_stream(self) -> None:
        self._stream_written: set[StreamMember] = set()
        self._stream_seen: dict[StreamMember, float] = {}
        self._stream_last: tuple[float | None, float | None] = (None, None)
        self._stream_head_pressed = False
        self._stream_next_at = 0.0
        self._stream_tick_at = 0.0

    async def _release(self, roles: tuple[tuple[str, str], ...]) -> None:
        if self.profile == "jmc":
            roles = ((OLD, OLD_CHAR),) if (OLD, OLD_CHAR) in self._started else ()
        errors: list[Exception] = []
        for service, char in roles:
            if (service, char) not in self._started:
                continue
            try:
                await self._write(
                    service,
                    char,
                    jmc.command(jmc.STOP) if self.profile == "jmc" else SvaneCommands.MOTOR_STOP,
                    cleanup=True,
                )
            except Exception as error:
                errors.append(error)
            else:
                self._started.pop((service, char), None)
        if errors:
            raise errors[0]

    async def stop_all(self) -> None:
        self._active_head = self._active_feet = None
        if self.profile == "jmc":
            self._started[(OLD, OLD_CHAR)] = None
        await self._release(tuple(self._started))

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        axis = "head" if motor == "back" else "feet"
        self.validate_svane_hold_constraints(f"{axis}_{direction}", duration_ms)

    def _motor_hold_duration_ms(self) -> int:
        context = current_command_context()
        if (
            context is not None
            and context.active
            and context.scheduler_token is self._coordinator.command_scheduler.token
            and context.pulse_count is not None
            and context.pulse_delay_ms is not None
        ):
            # The service keeps the exact elapsed ceiling; its repeat plan
            # supplies enough hold time without changing the native cadence.
            return max(1, (context.pulse_count - 1) * context.pulse_delay_ms)
        return 1000

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", self._motor_hold_duration_ms())

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", self._motor_hold_duration_ms())

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        await self.hold_control("feet_up", self._motor_hold_duration_ms())

    async def move_legs_down(self) -> None:
        await self.hold_control("feet_down", self._motor_hold_duration_ms())

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.move_legs_stop()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        del command, repeat_count, repeat_delay_ms, cancel_event
        raise ValueError("Svane writes require a typed source action and exact role")

    async def preset_flat(self) -> None:
        raise NotImplementedError("Svane Remote has no reachable Flat preset")

    def validate_memory_recall(self, memory_num: int) -> None:
        """Reject unavailable local memory before any selected target moves."""
        super().validate_memory_recall(memory_num)
        integer(memory_num, 1, 2)
        if self.profile == "jmc":
            jmc.goto(self.session.jmc_slots[memory_num - 1])
        else:
            saved = self.session.multi_slots.get(memory_num)
            if saved is None:
                raise ValueError("Save this memory position before recalling it")
            if len(saved) != 2 or any(not isinstance(raw, bytes) or not raw for raw in saved):
                raise ValueError("This memory position was not saved completely. Save it again")

    async def preset_memory(self, memory_num: int) -> None:
        integer(memory_num, 1, 2)
        if self._coordinator.cancel_command.is_set():
            return
        if self.profile == "jmc":
            await self._write(OLD, OLD_CHAR, jmc.goto(self.session.jmc_slots[memory_num - 1]))
            await self._wait(1)
        else:
            saved = self.session.multi_slots.get(memory_num)
            if saved is None:
                raise ValueError("Save this memory position before recalling it")
            await self._write(HEAD, POSITION, saved[0])
            if await self._wait(1):
                await self._write(FEET, POSITION, saved[1])

    async def program_memory(self, memory_num: int) -> None:
        integer(memory_num, 1, 2)
        fresh: dict[str, bytes] = {}
        await self._read_positions(fresh=fresh)
        if self.profile == "jmc":
            if "position" not in fresh:
                raise ValueError("The bed did not report its position. Reconnect it and try again")
            slots = list(self.session.jmc_slots)
            slots[memory_num - 1] = fresh["position"]
            self.session.jmc_slots = (slots[0], slots[1])
            self._remember()
        else:
            if "head" not in fresh or "feet" not in fresh:
                raise ValueError("The bed did not report its position. Reconnect it and try again")
            self.session.multi_slots[memory_num] = (fresh["head"], fresh["feet"])
            self._remember()

    async def _light(self, intensity: int, char: str = "a8e0") -> None:
        await self._write(
            OLD if self.profile == "jmc" else LIGHT,
            OLD_CHAR if self.profile == "jmc" else uuid(char),
            SvaneCommands.light_brightness(intensity),
        )

    async def lights_on(self) -> None:
        self.session.light_on = True
        self.session.light_intent_known = True
        self._publish_intent()
        await self._light(self.session.intensity)

    async def lights_off(self) -> None:
        self.session.light_on = False
        self.session.light_intent_known = True
        self._publish_intent()
        await self._write(
            OLD if self.profile == "jmc" else LIGHT,
            OLD_CHAR if self.profile == "jmc" else uuid("a8e0"),
            jmc.light(0, SVANE_REMOTE.light_off),
        )

    async def lights_toggle(self) -> None:
        if self.session.light_on:
            await self.lights_off()
        else:
            await self.lights_on()

    async def set_light_level(self, level: int) -> None:
        """Set the lamp from the 0-100 slider; 0 is off, others snap to the app's steps of five."""
        integer(level, 0, 100)
        if level == 0:
            await self.lights_off()
            return
        level = min(100, max(5, 5 * round(level / 5)))
        self.session.intensity = level
        self.session.light_on = True
        self.session.light_intent_known = True
        self._remember()
        await self._light(level)

    async def preset_zero_g(self) -> None:
        await self.execute_app_control("position")

    async def execute_app_control(self, action: str) -> None:
        if action == "position":
            await self._write(
                OLD if self.profile == "jmc" else HEAD,
                OLD_CHAR if self.profile == "jmc" else uuid("fb6e"),
                jmc.command(jmc.FLAT) if self.profile == "jmc" else SvaneCommands.SVANE_POSITION,
            )
        elif action == "light_toggle":
            await self.lights_toggle()
        elif action == "refresh":
            await self.refresh_device_information()
            await self.read_positions()
        else:
            raise ValueError("Unknown Svane app control")


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the Svane Remote controller, or Jensen Linon's for its profile."""
    if ctx.variant == SVANE_VARIANT_JENSEN_LINON:
        await ctx.preload("jensen.linon")
        from ..jensen.linon import JensenLinonController

        return JensenLinonController(ctx.coordinator)
    from .state import get_svane_session

    if ctx.variant not in (None, SVANE_VARIANT_MULTI, SVANE_VARIANT_JMC):
        raise ValueError("Unknown Svane Remote profile")
    profile = "jmc" if ctx.variant == SVANE_VARIANT_JMC else "multi"
    session = get_svane_session(ctx.coordinator.hass, ctx.coordinator.address, profile)
    return SvaneController(ctx.coordinator, profile=profile, session=session)
