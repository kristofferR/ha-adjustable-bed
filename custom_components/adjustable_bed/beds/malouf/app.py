"""Opt-in, model-gated controller for the Malouf Base and Lucid Base app profiles.

Frames come from ``codec/malouf.py``; models, command tables, per-transport
timing and app gates from ``profiles/malouf.py``. See ``docs/beds/malouf.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal, cast

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability
from ...card import CARD_PRESET_SAVE
from ...codec import malouf as codec
from ...codec.malouf import TRANSPORTS, TransportKey
from ...command_scheduler import Delivery, delivered
from ...const import (
    APP_PROFILE_DR_OZ,
    CONF_MALOUF_APP_MODEL,
    CONF_MALOUF_APP_PRIMARY,
    CONF_MALOUF_APP_PROFILE,
    CONF_MALOUF_APP_TRANSPORT,
)
from ...controller_state import StateUpdate
from ...profiles.malouf import (
    APP_PROFILES,
    MALOUF_APP_MODELS,
    MaloufAppProfile,
    Route,
)
from ...state_keys import UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_TOGGLED
from ..base import BedController, ProfileExecution
from ..builder import BuildContext
from ..catalog_buttons import SAVE_KEY
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from . import state as malouf_state
from .first_report import FirstReport
from .state import MASSAGE_REMAINING_MINUTES

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


def _app_callback(action: str) -> MotorCommandCallable:
    """Resolve profile-specific controls against the current controller."""

    async def invoke(controller: BedController) -> None:
        if not isinstance(controller, MaloufAppController):
            raise TypeError("This action requires a Malouf/Lucid app profile")
        await controller.execute_app_control(action)

    return invoke


class MaloufAppController(ProfileExecution[MaloufAppProfile], BedController):
    """Keep retail model, physical role, and GATT transport independent."""

    _profiles = {key: profile for key, profile in APP_PROFILES.items() if key != APP_PROFILE_DR_OZ}
    _models = MALOUF_APP_MODELS

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app_profile: str,
        model: str,
        transport: str = "auto",
        primary: bool = True,
    ) -> None:
        super().__init__(coordinator)
        if app_profile not in self._profiles:
            raise ValueError(f"Unknown Malouf-family app profile: {app_profile}")
        if model not in self._models:
            raise ValueError(f"Unknown Malouf/Lucid model: {model}")
        if transport != "auto" and transport not in TRANSPORTS:
            raise ValueError(f"Unknown Malouf/Lucid transport: {transport}")
        if not isinstance(primary, bool):
            raise ValueError("Primary role must be a boolean")
        self.app_profile = app_profile
        self.profile = self._profiles[app_profile]
        self.model = model
        self._model = self._models[model]
        self._configured_transport: TransportKey | Literal["auto"] = transport
        self._transport: TransportKey | None = None if transport == "auto" else transport
        self._primary = primary
        self._notify_uuid: str | None = None
        self._massage_remaining: int | None = None
        self._light_status: int | None = None
        self._light_state_generation = 0
        self._light_toggle_settle_until = 0.0
        self._light_toggled_to: bool | None = None
        self._light_disputed = False
        self._light_reported_at: float | None = None
        self._legacy_assembler = codec.LegacyOkinNotificationAssembler()
        self._first_report = FirstReport(coordinator)
        self._connect_query_at = float("-inf")

    @property
    def transport(self) -> TransportKey | None:
        """Return the coherent transport selected for this connection."""
        return self._transport

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app_profile": self.app_profile,
            "model": self.model,
            "transport": self._transport,
            "configured_transport": self._configured_transport,
            "primary": self._primary,
            "massage_remaining_minutes": self._massage_remaining,
            "underbed_light_status": self._light_status,
        }

    @property
    def control_characteristic_uuid(self) -> str:
        if self._transport is None:
            raise ValueError("Malouf/Lucid app transport has not been discovered")
        return TRANSPORTS[self._transport].command_characteristic

    def _name_family(self) -> codec.Family:
        family = self.profile.family(self._coordinator.observed_ble_device_name)
        if family is None:
            raise ValueError(
                "Device name does not identify a Malouf/Lucid app transport; select one explicitly"
            )
        return family

    @property
    def _family(self) -> codec.Family | None:
        if self._transport is not None:
            return TRANSPORTS[self._transport].family
        try:
            return self._name_family()
        except ValueError:
            return None

    def _resolve_transport(self) -> TransportKey:
        client = self.client
        if client is None or not client.is_connected or not client.services:
            raise ConnectionError("Malouf/Lucid app transport requires discovered GATT services")
        services = {service.uuid.lower(): service for service in client.services}

        def has_command_service(key: TransportKey) -> bool:
            spec = TRANSPORTS[key]
            return spec.command_service in services

        if self._configured_transport == "auto":
            family = self._name_family()
            candidates: list[TransportKey] = [
                key
                for key, spec in TRANSPORTS.items()
                if spec.family == family and has_command_service(key)
            ]
            if len(candidates) != 1:
                self._transport = None
                raise ValueError(
                    "Ambiguous or missing Malouf/Lucid GATT transport; select the transport explicitly"
                )
            resolved = candidates[0]
        else:
            resolved = self._configured_transport
        spec = TRANSPORTS[resolved]

        def role(service_uuid: str, char_uuid: str, property_name: str) -> None:
            matches = [
                char
                for service in client.services
                if service.uuid.lower() == service_uuid
                for char in service.characteristics
                if char.uuid.lower() == char_uuid
            ]
            if len(matches) != 1 or property_name not in matches[0].properties:
                raise ValueError(
                    f"Transport {resolved} requires {property_name} characteristic {char_uuid} in service {service_uuid}"
                )

        # Numeric Android write type 2 is WRITE_TYPE_DEFAULT, not type 1.
        role(spec.command_service, spec.command_characteristic, "write")
        if spec.notify_service is not None and spec.notify_characteristic is not None:
            role(spec.notify_service, spec.notify_characteristic, "notify")
        self._transport = resolved
        return resolved

    async def async_discover_capabilities(self) -> None:
        self._resolve_transport()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 150,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        self._resolve_transport()
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=True,
            wall_clock_pacing=True,
        )

    @property
    def _route(self) -> Route:
        return self.profile.routes[self._resolve_transport()]

    def _frame(self, action: str) -> bytes:
        transport = self._resolve_transport()
        commands = self.profile.richmat if self._family == "richmat" else self.profile.okin
        if action not in commands:
            raise ValueError(f"Action {action} is unavailable on {transport}")
        # Native paired sides name physical devices, not P1 primary/secondary
        # roles. The configured role remains authoritative on bound children.
        selector = int(not self._primary) if action in self.profile.selector_actions else 0
        return codec.command(transport, commands[action], selector=selector)

    async def _action(self, action: str) -> None:
        massage = action in {"massage_head", "massage_foot", "massage_timer_step", "massage_wave"}
        with delivered(self._hold_link_for_report) if massage else contextlib.nullcontext():
            await self.write_command(self._frame(action))
        if self._route.status_query and action in self.profile.status_actions:
            await self.write_command(codec.STATUS_QUERY)

    def _hold_link_for_report(self, delivery: Delivery) -> None:
        """Keep a passive link until the bed reports what the action changed."""
        if (
            delivery is not Delivery.NONE
            and self._transport == "okin_legacy"
            and self.light_state_retention_seconds is not None
        ):
            self._first_report.hold_link()

    async def _send_stop(self) -> None:
        await self.write_command(self._frame("stop"), cancel_event=asyncio.Event())

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, self.profile.hold_ms

    async def _motion(self, action: str, duration_ms: int | None = None) -> None:
        frame = self._frame(action)
        count, delay = self.motor_pulse_settings()
        # A leased hold (#483) refreshes until its lease ends.
        count = self.leased_hold_refreshes(delay) or count
        if duration_ms is not None:
            if duration_ms <= 0:
                raise ValueError("Movement duration must be positive")
            count = self.timed_move_repeat_count(duration_ms, delay)
        deadline = asyncio.timeout(None if duration_ms is None else duration_ms / 1000)
        controller_timed_out = False
        try:
            try:
                async with deadline:
                    try:
                        await self.write_command(frame, repeat_count=count, repeat_delay_ms=delay)
                    except TimeoutError:
                        controller_timed_out = True
                        raise
            except TimeoutError:
                if controller_timed_out or not deadline.expired():
                    raise
        finally:
            # The app releases after its hold loop is cancelled.
            # The HA movement ceiling does not interrupt the release lane.
            stop_task = asyncio.create_task(self._release_motion())
            try:
                await asyncio.shield(stop_task)
            except asyncio.CancelledError:
                await stop_task
                raise

    async def _release_motion(self) -> None:
        await asyncio.sleep(self.profile.release_ms / 1000)
        await self._send_stop()

    async def _preset(self, action: str) -> None:
        frame = self._frame(action)
        recall = self._route.recall
        try:
            await self.write_command(frame, repeat_count=recall.repeats, repeat_delay_ms=0)
        finally:
            if recall.stop:
                await self._send_stop()

    def _require_manual(self, axis: str) -> None:
        if axis not in self._model.manual:
            raise ValueError(f"Model {self.model} has no {axis} control")

    def _require_function(self, function: str) -> None:
        if function not in self._model.functions:
            raise ValueError(f"Model {self.model} has no {function} control")

    def _has_preset(self, preset: str) -> bool:
        if preset not in self._model.presets:
            return False
        # Lucid's persisted Good Life Oz-labelled presets are passed through
        # literally. They match Richmat, but not its Okin string switch.
        return not (
            self.profile.literal_oz_presets
            and self.model.startswith("GoodLife")
            and self._family == "okin"
            and preset in {"zero_g", "anti_snore"}
        )

    async def move_head_up(self) -> None:
        self._require_manual("back")
        await self._motion("head_up")

    async def move_head_down(self) -> None:
        self._require_manual("back")
        await self._motion("head_down")

    async def move_head_stop(self) -> None:
        await self._send_stop()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self._send_stop()

    async def move_feet_up(self) -> None:
        self._require_manual("legs")
        await self._motion("foot_up")

    async def move_feet_down(self) -> None:
        self._require_manual("legs")
        await self._motion("foot_down")

    async def move_feet_stop(self) -> None:
        await self._send_stop()

    async def move_legs_up(self) -> None:
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        await self._send_stop()

    async def move_tilt_up(self) -> None:
        self._require_manual("tilt")
        await self._motion("tilt_up")

    async def move_tilt_down(self) -> None:
        self._require_manual("tilt")
        await self._motion("tilt_down")

    async def move_tilt_stop(self) -> None:
        await self._send_stop()

    async def move_lumbar_up(self) -> None:
        self._require_manual("lumbar")
        await self._motion("lumbar_up")

    async def move_lumbar_down(self) -> None:
        self._require_manual("lumbar")
        await self._motion("lumbar_down")

    async def move_lumbar_stop(self) -> None:
        await self._send_stop()

    async def move_tilt_head_up(self) -> None:
        self._require_manual("tilt_head")
        await self._motion("tilt_head_up")

    async def move_tilt_head_down(self) -> None:
        self._require_manual("tilt_head")
        await self._motion("tilt_head_down")

    async def move_full_tilt_up(self) -> None:
        self._require_manual("full_tilt")
        await self._motion("full_tilt_up")

    async def move_full_tilt_down(self) -> None:
        self._require_manual("full_tilt")
        await self._motion("full_tilt_down")

    async def stop_all(self) -> None:
        await self._send_stop()

    async def execute_app_control(self, action: str) -> None:
        """Dispatch only literal app controls that lack a standard base method."""
        if action == "read":
            await self.preset_read()
        elif action == "save_oz_memory_2":
            await self.save_oz_memory_position()
        elif action == "tilt_head_up":
            await self.move_tilt_head_up()
        elif action == "tilt_head_down":
            await self.move_tilt_head_down()
        elif action == "full_tilt_up":
            await self.move_full_tilt_up()
        elif action == "full_tilt_down":
            await self.move_full_tilt_down()
        else:
            raise ValueError(f"Unknown Malouf/Lucid app control: {action}")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = [
            MotorControlSpec(
                "back",
                "back",
                lambda ctrl: ctrl.move_back_up(),
                lambda ctrl: ctrl.move_back_down(),
                lambda ctrl: ctrl.stop_all(),
            ),
            MotorControlSpec(
                "legs",
                "legs",
                lambda ctrl: ctrl.move_legs_up(),
                lambda ctrl: ctrl.move_legs_down(),
                lambda ctrl: ctrl.stop_all(),
                max_angle=45,
            ),
        ]
        if "tilt" in self._model.manual:
            specs.append(
                MotorControlSpec(
                    "tilt",
                    "tilt",
                    lambda ctrl: ctrl.move_tilt_up(),
                    lambda ctrl: ctrl.move_tilt_down(),
                    lambda ctrl: ctrl.stop_all(),
                )
            )
        if "lumbar" in self._model.manual:
            specs.append(
                MotorControlSpec(
                    "lumbar",
                    "lumbar",
                    lambda ctrl: ctrl.move_lumbar_up(),
                    lambda ctrl: ctrl.move_lumbar_down(),
                    lambda ctrl: ctrl.stop_all(),
                )
            )
        if "tilt_head" in self._model.manual and self._family == "richmat":
            specs.append(
                MotorControlSpec(
                    "malouf_tilt_head",
                    "malouf_tilt_head",
                    _app_callback("tilt_head_up"),
                    _app_callback("tilt_head_down"),
                    lambda ctrl: ctrl.stop_all(),
                )
            )
        if "full_tilt" in self._model.manual and self._family == "richmat":
            specs.append(
                MotorControlSpec(
                    "malouf_full_tilt",
                    "malouf_full_tilt",
                    _app_callback("full_tilt_up"),
                    _app_callback("full_tilt_down"),
                    lambda ctrl: ctrl.stop_all(),
                )
            )
        return tuple(specs)

    @property
    def has_tilt_support(self) -> bool:
        return "tilt" in self._model.manual

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self._model.manual

    @property
    def supports_simultaneous_movement(self) -> bool:
        # Good Life's All label produces allUp/allDown, not dualUp/dualDown.
        # Only the Richmat string switch accepts those literal commands.
        return "dual" in self._model.manual and not (
            self.model.startswith("GoodLife") and self._family != "richmat"
        )

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        return ("back", "legs") if self.supports_simultaneous_movement else ()

    async def move_simultaneously(
        self,
        first_axis: str,
        first_up: bool,
        second_axis: str,
        second_up: bool,
        duration_ms: int | None = None,
    ) -> None:
        if (
            not self.supports_simultaneous_movement
            or {first_axis, second_axis} != {"back", "legs"}
            or first_up != second_up
        ):
            raise ValueError("This model can combine only back and legs in the same direction")
        await self._motion("dual_up" if first_up else "dual_down", duration_ms)

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._has_preset("zero_g")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._has_preset("anti_snore")

    @property
    def supports_preset_tv(self) -> bool:
        return self._has_preset("tv")

    @property
    def supports_preset_lounge(self) -> bool:
        return self._has_preset("lounge")

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        if not self.supports_preset_zero_g:
            raise ValueError("Zero G preset is unavailable on this app/model/transport")
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            raise ValueError("Anti Snore preset is unavailable on this app/model/transport")
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        if not self.supports_preset_tv:
            raise ValueError("TV preset is unavailable on this model")
        await self._preset("tv")

    async def preset_lounge(self) -> None:
        if not self.supports_preset_lounge:
            raise ValueError("Lounge preset is unavailable on this model")
        await self._preset("lounge")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._has_read:
            return (ControllerButtonSpec("malouf_read", "Read", _app_callback("read")),)
        if self._has_oz_memory_editor:
            return (
                # The memory editor's save, not a memory slot of the shared memory row.
                ControllerButtonSpec(
                    "malouf_oz_save_memory_2",
                    "Save Memory 2",
                    _app_callback("save_oz_memory_2"),
                    translation_key=SAVE_KEY,
                    translation_placeholders={"preset": "Memory 2"},
                    requires_confirmation=True,
                    card=CARD_PRESET_SAVE,
                ),
            )
        return ()

    @property
    def _has_read(self) -> bool:
        return self.model in self.profile.read_models and self._family == "okin"

    async def preset_read(self) -> None:
        if not self._has_read:
            raise ValueError("Read has no writable endpoint for this app/model/transport")
        await self._preset("lounge")

    @property
    def _has_oz_memory_editor(self) -> bool:
        return self.model in self.profile.oz_editor_models

    async def save_oz_memory_position(self) -> None:
        """Save slot 2 via Lucid's reachable Oz-preset long-hold editor."""
        if not self._has_oz_memory_editor:
            raise ValueError("This app/model has no Oz preset memory editor")
        await self._save_memory(2)

    @property
    def memory_slot_count(self) -> int:
        return self._model.memory_slots

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.memory_slot_count > 0

    def _validate_memory(self, slot: int) -> None:
        if isinstance(slot, bool) or not 1 <= slot <= self.memory_slot_count:
            raise ValueError(f"Model {self.model} has no memory slot {slot}")

    async def preset_memory(self, memory_num: int) -> None:
        self._validate_memory(memory_num)
        await self._preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        self._validate_memory(memory_num)
        await self._save_memory(memory_num)

    async def _save_memory(self, memory_num: int) -> None:
        """Deliver a validated standard save or the explicit Lucid editor save."""
        transport = self._resolve_transport()
        if (save := self.profile.routes[transport].save) is None:
            await self._action(f"save_{memory_num}")
            return
        word = self.profile.save_words.word(memory_num, self._coordinator.observed_ble_device_name)
        await asyncio.sleep(save.interval_ms / 1000)
        # The app's terminal "stopCommand" is unknown and emits no frame.
        await self.write_command(
            codec.command(transport, word),
            repeat_count=save.repeats,
            repeat_delay_ms=save.interval_ms,
        )

    @property
    def supports_lights(self) -> bool:
        return "light" in self._model.functions

    @property
    def supports_discrete_light_control(self) -> bool:
        return False

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights and self._transport in {"okin_legacy", "okin_new"}

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return True

    @property
    def light_state_retention_seconds(self) -> float | None:
        # Some models report massage time without having a light.
        if self._transport in {"okin_legacy", "okin_new"}:
            return malouf_state.LIGHT_STATE_RETENTION_SECONDS
        return None

    @property
    def light_state_reported_at(self) -> float | None:
        return self._light_reported_at

    @property
    def light_state_uses_retained_fast_toggle(self) -> bool:
        return (
            self.supports_light_state_feedback
            and self._light_report_wait_seconds() is not None
        )

    @staticmethod
    def _loop_time() -> float:
        try:
            return asyncio.get_running_loop().time()
        except RuntimeError:
            return 0.0

    @property
    def requires_notification_channel(self) -> bool:
        """Keep massage/light telemetry active with angle sensing disabled."""
        return self._family == "okin"

    def _light_report_wait_seconds(self) -> float | None:
        """Use a longer passive wait on legacy OKIN links without a status query."""
        return None if self._route.status_query else malouf_state.LEGACY_LIGHT_REPORT_WAIT_SECONDS

    async def _light_known(self) -> bool:
        """Get the light report, asking on routes with a status query; False on STOP."""
        if self.supports_light_state_feedback:

            async def ask() -> None:
                await self.write_command(codec.STATUS_QUERY)

            query = ask if self._route.status_query else None
            if self._light_disputed:
                # What the bed reports from here on cannot predate the toggle.
                await asyncio.sleep(max(0.0, self._light_toggle_settle_until - self._loop_time()))
                if query is None:
                    # Its last report stands: it cannot be asked for another.
                    self._light_disputed = False
            if (
                not await self.await_report(
                    lambda: self._light_status is not None and not self._light_disputed,
                    query,
                    timeout=self._light_report_wait_seconds(),
                )
                and self._coordinator.cancel_command.is_set()
            ):
                return False
        if self._light_status is None or self._light_disputed:
            raise ValueError("Light state is unknown; use the native light toggle")
        return True

    async def lights_on(self) -> None:
        self._require_function("light")
        if await self._light_known() and not self._light_status:
            await self.lights_toggle()

    async def lights_off(self) -> None:
        self._require_function("light")
        if await self._light_known() and self._light_status:
            await self.lights_toggle()

    async def _lights_toggle(self, *, expected_target: bool | None = None) -> None:
        self._require_function("light")
        frame = self._frame("light")
        query_after = self._route.status_query and "light" in self.profile.status_actions
        previous = None if self._light_disputed else self._light_status
        target = (not previous) if previous is not None else expected_target
        generation = self._light_state_generation
        client = self.client
        conn_generation = getattr(self._coordinator, "connection_generation", None)

        def same_link() -> bool:
            return (
                self.client is client
                and (client is None or client.is_connected)
                and getattr(self._coordinator, "connection_generation", None) == conn_generation
            )

        def is_current() -> bool:
            return self._light_state_generation == generation and same_link()

        def settle(result: bool | None) -> None:
            """Expect reports from before the toggle; None if they cannot be told apart."""
            self._light_toggled_to = result
            self._light_toggle_settle_until = (
                self._loop_time() + malouf_state.LIGHT_TOGGLE_SETTLE_SECONDS
            )

        updates: tuple[StateUpdate, ...]
        if target is not None:
            updates = (UNDER_BED_LIGHTS_ON(target),)
        elif self.light_state_retention_seconds is not None:
            prev_seq = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_TOGGLED)
            next_seq = prev_seq + 1 if type(prev_seq) is int else 1
            updates = (UNDER_BED_LIGHTS_TOGGLED(next_seq),)
        else:
            updates = ()

        def remember(delivery: Delivery) -> None:
            if not same_link():
                return
            if delivery is Delivery.NONE:
                self._light_toggled_to, self._light_toggle_settle_until = before
                return
            self._hold_link_for_report(delivery)
            # A report against the target during the write leaves the result open.
            current = is_current()
            agreed = current or bool(self._light_status) is target
            result = target if agreed and delivery is Delivery.SENT else None
            settle(result)
            self._light_disputed = result is None
            if current and target is not None:
                # A partly sent toggle publishes the light as unknown.
                self._light_status = None if result is None else int(result)

        before = self._light_toggled_to, self._light_toggle_settle_until
        settle(target)
        with self.sent_state(*updates, is_current=is_current), delivered(remember):
            await self.write_command(frame)
        if query_after:
            await self.write_command(codec.STATUS_QUERY)

    async def lights_toggle(self) -> None:
        await self._lights_toggle()

    async def lights_set_from_retained(self, target: bool) -> None:
        await self._lights_toggle(expected_target=target)

    @property
    def supports_massage(self) -> bool:
        return "massage" in self._model.functions

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage and self._family == "richmat"

    @property
    def supports_massage_toggle_control(self) -> bool:
        # OFF and TIMER labels share the same UI listener. The app remaps it
        # to massageOff only on Richmat; Okin always advances its timer.
        return self.supports_massage and self._family == "okin"

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return "massage_head" in self._model.functions

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return "massage_foot" in self._model.functions

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return "massage_wave" in self._model.functions

    @property
    def supports_massage_timer(self) -> bool:
        return (
            self.supports_massage
            and self._family == "richmat"
            and (
                not self.profile.timer_panel_by_model
                or "massage_timer_set" in self._model.functions
            )
        )

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30] if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False  # The app's timer actions are durations only.

    async def massage_off(self) -> None:
        if not self.supports_massage_off_control:
            raise ValueError("This app profile has no reachable massage-off action")
        await self._action("massage_off")

    async def massage_toggle(self) -> None:
        if not self.supports_massage_toggle_control:
            raise ValueError("This model has no massage timer step control")
        await self._action("massage_timer_step")

    async def massage_head_toggle(self) -> None:
        self._require_function("massage_head")
        await self._action("massage_head")

    async def massage_foot_toggle(self) -> None:
        self._require_function("massage_foot")
        await self._action("massage_foot")

    async def massage_mode_step(self) -> None:
        self._require_function("massage_wave")
        await self._action("massage_wave")

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in self.massage_timer_options:
            raise ValueError("This model supports only direct 10/20/30 minute massage timers")
        await self._action(f"massage_{minutes}")

    @property
    def supports_clock_alarm(self) -> bool:
        return "alarm" in self._model.functions and self._family == "okin"

    @property
    def supports_clock_sync(self) -> bool:
        return self._family == "okin"

    @property
    def clock_alarm_preset_options(self) -> tuple[str, ...]:
        if not self.supports_clock_alarm:
            return ()
        return (
            "zero_g",
            "lounge",
            "tv",
            "anti_snore",
            *(f"memory_{slot}" for slot in range(1, self.memory_slot_count + 1)),
        )

    async def sync_clock(self) -> None:
        transport = self._resolve_transport()
        if not self.supports_clock_sync:
            raise ValueError("This bed has no clock")
        await self.write_command(
            codec.clock(transport, dt_util.now()),
            repeat_count=self.profile.routes[transport].settings_repeats,
            repeat_delay_ms=0,
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.supports_clock_alarm:
            return None
        return AlarmCapability(wake_actions=self.clock_alarm_preset_options, weekdays=True)

    async def configure_clock_alarm(
        self,
        *,
        enabled: bool,
        weekdays: Sequence[int],
        hour: int,
        minute: int,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        transport = self._resolve_transport()
        if not self.supports_clock_alarm:
            raise ValueError("This bed has no alarm")
        if head_level != 0 or foot_level != 0:
            raise ValueError("This bed's alarm has no massage levels. Remove them and try again")
        if not 0 <= hour <= 23 or not 0 <= minute <= 59:
            raise ValueError("Invalid alarm time")
        if any(isinstance(day, bool) or not 0 <= day <= 6 for day in weekdays):
            raise ValueError("Alarm weekdays must use Monday=0 through Sunday=6")
        if preset not in codec.ALARM_TYPES:
            raise ValueError("Choose a wake action this bed offers")
        if enabled and preset.startswith("memory_"):
            self._validate_memory(int(preset.removeprefix("memory_")))
        if not enabled:
            frame = codec.alarm(transport, 0, 0, 0, 0)
        else:
            now = dt_util.now()
            repeats = 1 | sum(2 << day for day in set(weekdays))
            if not weekdays:
                day = now if (now.hour, now.minute) < (hour, minute) else now + timedelta(days=1)
                repeats = 2 << day.weekday()
            frame = codec.alarm(transport, hour, minute, codec.ALARM_TYPES[preset], repeats)
            # The only app time-sync producer is immediately before setting
            # an active alarm. Do not inject time writes on BLE connection.
            await self.sync_clock()
        await self.write_command(
            frame,
            repeat_count=self.profile.routes[transport].settings_repeats,
            repeat_delay_ms=0,
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self.supports_massage and self._family == "okin":
            retention = self.light_state_retention_seconds
            return (
                massage_timer_sensor_spec(
                    "malouf_massage_remaining",
                    "malouf_massage_remaining",
                    MASSAGE_REMAINING_MINUTES,
                    retention_seconds=retention,
                    countdown_bucket_minutes=(
                        malouf_state.MASSAGE_COUNTDOWN_BUCKET_MINUTES
                        if retention is not None
                        else None
                    ),
                ),
            )
        return ()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        transport = self._resolve_transport()
        uuid = TRANSPORTS[transport].notify_characteristic
        if uuid is None:
            return
        client = self.client
        if client is None:
            raise ConnectionError("Not connected to bed")
        self._legacy_assembler.reset()
        async with self.ble_lock:
            await client.start_notify(uuid, self._notification_handler)
        self._notify_uuid = uuid

    async def stop_notify(self) -> None:
        uuid, self._notify_uuid = self._notify_uuid, None
        client = self.client
        if uuid is not None and client is not None and client.is_connected:
            async with self.ble_lock:
                await client.stop_notify(uuid)
        self._notify_callback = None

    @property
    def _can_query_status(self) -> bool:
        return self._transport is not None and self.profile.routes[self._transport].status_query

    @property
    def diagnostic_poll_interval(self) -> float | None:
        """Follow the remote and the app while a link is already open."""
        return malouf_state.STATUS_QUERY_INTERVAL_SECONDS if self._can_query_status else None

    async def async_refresh_diagnostics(self) -> None:
        """Interrogate light and massage timer state on OKIN new transports."""
        if self._loop_time() - self._connect_query_at < 1:
            return  # Polling starts right after the connect query.
        if self._can_query_status:
            await self.write_command(codec.STATUS_QUERY, cancel_event=asyncio.Event())

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe to telemetry and interrogate initial state on OKIN new transports."""
        await session.async_start_notify()
        if self._notify_uuid is not None:
            await self.async_refresh_diagnostics()
            self._connect_query_at = self._loop_time()

    def _notification_handler(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        raw = bytes(data)
        self.forward_raw_notification(sender.uuid, raw)
        if self._transport is None:
            return
        payload: bytes | None = raw
        if self._transport == "okin_legacy":
            payload = self._legacy_assembler.feed(raw)
            if payload is None:
                return
        state = codec.parse_notification(self._transport, payload)
        if state is None:
            return
        self._first_report.arrived()
        updates: list[StateUpdate] = []
        if state.massage_remaining_minutes != self._massage_remaining:
            self._massage_remaining = state.massage_remaining_minutes
            updates.append(MASSAGE_REMAINING_MINUTES(self._massage_remaining))
        if self._transport != "okin_custom":
            old_light = self._light_status
            passive = not self._can_query_status
            disputed = (
                self._loop_time() < self._light_toggle_settle_until
                and bool(state.light_status) != self._light_toggled_to
            )
            if not (disputed and passive and self._light_toggled_to is not None):
                if passive and not disputed:
                    self._light_toggle_settle_until = 0.0
                self._light_disputed = disputed
                if not disputed:
                    self._light_reported_at = self._loop_time()
                self._light_status = state.light_status
                if old_light is None or bool(self._light_status) != bool(old_light):
                    self._light_state_generation += 1
                    # RemoteFragment.setLightStatus selects the light for every
                    # nonzero integer, including signed legacy notification values.
                    updates.append(UNDER_BED_LIGHTS_ON(bool(self._light_status)))
        if updates:
            self.forward_controller_state_updates(*updates)

    def on_disconnect(self) -> None:
        """Forget the light and massage timer reports of the dropped link."""
        self._legacy_assembler.reset()
        self._first_report.link_lost()
        self._light_toggle_settle_until = 0.0
        self._light_state_generation += 1
        updates: list[StateUpdate] = []
        if self.supports_light_state_feedback and self._light_status is not None:
            self._light_status = None
            updates.append(UNDER_BED_LIGHTS_ON(None))
        if self._massage_remaining is not None:
            self._massage_remaining = None
            updates.append(MASSAGE_REMAINING_MINUTES(None))
        if updates:
            self.forward_controller_state_updates(*updates)
        self._light_reported_at = None  # The light reads it in the update above.


def require_app_transport(
    client: BleakClient, data: Mapping[str, Any], device_name: str | None
) -> TransportKey:
    """Return the staged app's GATT transport on this link, or raise ConnectionError.

    A guided change checks a candidate link with the controller's own transport
    selection, so the check is exactly what the runtime will require.
    """
    from ...const import (
        CONF_MALOUF_APP_MODEL,
        CONF_MALOUF_APP_PRIMARY,
        CONF_MALOUF_APP_PROFILE,
        CONF_MALOUF_APP_TRANSPORT,
    )

    link = cast(
        "AdjustableBedCoordinator",
        SimpleNamespace(client=client, observed_ble_device_name=device_name),
    )
    controller = MaloufAppController(
        link,
        app_profile=data[CONF_MALOUF_APP_PROFILE],
        model=data[CONF_MALOUF_APP_MODEL],
        transport=data.get(CONF_MALOUF_APP_TRANSPORT, "auto"),
        primary=data.get(CONF_MALOUF_APP_PRIMARY, True),
    )
    try:
        return controller._resolve_transport()
    except ValueError as err:
        raise ConnectionError(str(err)) from err


async def build_controller(ctx: BuildContext) -> MaloufAppController:
    """Build the controller for the stored app profile."""
    data = ctx.data
    if data[CONF_MALOUF_APP_PROFILE] == APP_PROFILE_DR_OZ:
        await ctx.preload("malouf.dr_oz")
        from .dr_oz import DrOzController

        return DrOzController(ctx.coordinator)
    return MaloufAppController(
        ctx.coordinator,
        app_profile=data[CONF_MALOUF_APP_PROFILE],
        model=data[CONF_MALOUF_APP_MODEL],
        transport=data.get(CONF_MALOUF_APP_TRANSPORT, "auto"),
        primary=data.get(CONF_MALOUF_APP_PRIMARY, True),
    )
