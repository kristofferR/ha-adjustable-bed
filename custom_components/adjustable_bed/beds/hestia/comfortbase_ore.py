"""Direct BLE controls for the owner-selected ComfortBase receiver and model."""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass, replace
from datetime import time
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...app_session import app_session
from ...card import CARD_MASSAGE
from ...command_scheduler import (
    Delivery,
    capture_caller_cancellation,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ...const import CONF_PRODUCT_TYPE, KEESON_BASE_NOTIFY_CHAR_UUID, KEESON_BASE_WRITE_CHAR_UUID
from ...errors import BedNotConnectedError, ComfortBaseManagementBackendError
from ...profiles import comfortbase_ore as app
from ...profiles import hestia as keys
from ...profiles.keeson import encode
from ...state_keys import StateKey
from ..base import require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable, settled
from ..catalog_buttons import save_button
from ..entity_specs import ControllerNumberSpec
from .controller import HestiaController, Link
from .state import MASSAGE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...alarm import AlarmCapability, AlarmRequest
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..entity_specs import ControllerButtonSpec, ControllerSelectSpec, ControllerSwitchSpec
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_GATT_ERROR: Final = "comfortbase_ore_gatt"
_LEVEL_WORDS: Final = {"wave": keys.WAVE, "intensity": keys.INTENSITY}
_LEVEL_STATE: Final = {key: StateKey[int | None](f"comfortbase_ore_{key}") for key in _LEVEL_WORDS}
type Level = Literal["wave", "intensity"]


def require_selection(data: Mapping[str, object], address: str) -> None:
    if app.selection_errors(data, address):
        raise BedNotConnectedError("comfortbase_ore_selection")


def require_peer(address: str, peer: str) -> None:
    if address.casefold() != peer.casefold():
        raise BedNotConnectedError("comfortbase_ore_peer")


def select_link(client: BleakClient, address: str, data: Mapping[str, object]) -> Link:
    """Require one FFE9 with one known ATT write mode. FFE4 is optional."""
    require_selection(data, address)
    if not client.is_connected:
        raise BedNotConnectedError
    require_peer(address, client.address)
    # HA's raw ATT backend can queue behind its L2CAP send lock and retry
    # after security escalation without calling the controller's admission check.
    management_backend = getattr(sys.modules.get("habluetooth.client_mgmt"), "HaMgmtClient", None)
    if management_backend is not None and isinstance(getattr(client, "_backend", None), management_backend):
        raise ComfortBaseManagementBackendError
    try:
        table = client.services
    except BleakError as error:
        raise BedNotConnectedError(_GATT_ERROR) from error

    writes: list[BleakGATTCharacteristic] = []
    notifications: list[BleakGATTCharacteristic] = []
    for service in table:
        for char in service.characteristics:
            if char.uuid.lower() == KEESON_BASE_WRITE_CHAR_UUID:
                writes.append(char)
            elif char.uuid.lower() == KEESON_BASE_NOTIFY_CHAR_UUID:
                notifications.append(char)
    if len(writes) != 1:
        raise BedNotConnectedError(_GATT_ERROR)
    (write,) = writes
    request = "write" in write.properties
    command = "write-without-response" in write.properties
    if request == command or table.get_characteristic(write.handle) is not write:
        raise BedNotConnectedError(_GATT_ERROR)

    notify = None
    if len(notifications) == 1:
        (candidate,) = notifications
        if (
            candidate.handle != write.handle
            and {"notify", "indicate"}.intersection(candidate.properties)
            and table.get_characteristic(candidate.handle) is candidate
        ):
            notify = candidate
    return Link(client, write, notify, request)


class _WriteEnded(Exception):
    """The unsent operation reached its cancellation or timing boundary."""


@dataclass(slots=True)
class _PresetState:
    """Recall and pending cancellation on one receiver across reconnects."""

    word: int | None = None
    pending_cancel: bool = False


class ComfortBaseOreController(HestiaController):
    """Use common K1 gestures with ComfortBase ORE admission and app-local options."""

    _choice_defaults = app.DEFAULTS

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.profile = app.PROFILE
        model = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        self._model = model if isinstance(model, str) and model in app.MODELS else None
        self._preset_state = app_session(
            coordinator.hass,
            coordinator.address,
            (app.PROFILE.key, coordinator.entry.entry_id, self._model),
            _PresetState,
        )

    @property
    def _axes(self) -> Mapping[str, tuple[int, int]]:
        if self._model is None:
            return {}
        return {
            "back": keys.AXES["back"],
            "legs": keys.AXES["legs"],
            app.MODELS[self._model].alternate_axis: keys.AXES["both"],
        }

    @property
    def supports_lights(self) -> bool:
        return self._model is not None and app.MODELS[self._model].light

    supports_discrete_light_control = supports_lights
    supports_light_toggle_control = supports_lights

    async def _light(self, on: bool) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed lights")
        await super()._light(on)

    @property
    def requires_notification_channel(self) -> bool:
        return False

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        if self.client is None:
            raise BedNotConnectedError
        self._link = select_link(self.client, self._coordinator.address, self._coordinator.entry.data)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await self.start_notify()
        self._live()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        try:
            async with asyncio.timeout(2):
                await super().start_notify(callback)
        except (BleakError, OSError, TimeoutError):
            _LOGGER.debug("ComfortBase FFE4 diagnostics unavailable", exc_info=True)

    def _qualified(self, link: Link) -> None:
        self._live(link)
        live = select_link(link.client, self._coordinator.address, self._coordinator.entry.data)
        if (
            self._retired
            or self._model != self._coordinator.entry.data.get(CONF_PRODUCT_TYPE)
            or live.write is not link.write
            or live.response != link.response
        ):
            raise BedNotConnectedError(_GATT_ERROR)

    async def async_validate_linked_readiness(self) -> None:
        self._qualified(self._live())

    async def _send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        on_start: Callable[[], None] | None = None,
        *,
        on_write: Callable[[], None] | None = None,
        deadline: float | None = None,
        cleanup: bool = False,
    ) -> None:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_cancelling = capture_caller_cancellation()
        written = False
        submitted = False

        def admit() -> None:
            self._qualified(link)
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_cancelling()
                or deadline is not None and now >= deadline
                or context is not None and (
                    context.hold_deadline is not None and now >= context.hold_deadline
                    or context.caller_is_cancelling is not None and context.caller_is_cancelling()
                )
            ):
                raise _WriteEnded

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if on_start is not None:
                on_start()

        def submit() -> None:
            admit()
            mark_submitted()

        def sent() -> None:
            nonlocal written
            written = True
            if on_write is not None:
                on_write()

        backend = native_bluez_backend(link.client)

        async def write_native(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.write, outbound, response=link.response,
                admit=admit, on_submit=mark_submitted,
                disconnected_key=_GATT_ERROR, track_command_write=False,
            )

        # Do not queue or trace a write that already lost its receiver or lease.
        try:
            admit()
            await self._write_gatt_with_retry(
                link.write.uuid,
                frame,
                cancel_event=cancel,
                characteristic=link.write,
                expected_client=link.client,
                response=link.response,
                on_submit=submit if backend is None else None,
                on_write=sent,
                write_operation=write_native if backend is not None else None,
                track_command_write=not cleanup,
                settle_write=True,
                write_timeout=5,
            )
        except _WriteEnded:
            if not cleanup:
                note_frame_skipped()
            raise asyncio.CancelledError from None
        except (ConnectionError, asyncio.CancelledError):
            if not submitted and not cleanup:
                note_frame_skipped()
            raise
        if not written or cancel.is_set():
            raise asyncio.CancelledError
        self._live(link)

    async def _release(self, link: Link, *, preset: bool = False, cleanup: bool = False) -> None:
        await asyncio.sleep(self.profile.release.steps[0][0] / 1000)
        await self._send(
            link, encode(self.profile, keys.PRESET_CANCEL if preset else 0),
            asyncio.Event(), cleanup=cleanup,
            on_write=(lambda: self._forget_preset(link)) if preset else None,
        )
        if (
            cleanup
            and not self._preset_state.pending_cancel
            and (context := current_command_context()) is not None
        ):
            context.cleanup_stop_sent = True

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)

    def motor_pulse_settings(self) -> tuple[int, int]:
        assert self.profile.hold is not None
        return self.profile.hold

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        axis, direction = control.rsplit("_", 1)
        frame = encode(self.profile, self._axes[axis][direction == "down"])
        link, cancel = self._live(), self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        submitted = False

        def started() -> None:
            nonlocal submitted
            submitted = True

        def sent() -> None:
            if self._current(link):
                self._preset_state.pending_cancel = False

        async def release() -> None:
            if submitted:
                await self._release(link, cleanup=True)

        async with self.releasing(release):
            while not cancel.is_set() and deadline > loop.time():
                await self._send(
                    link, frame, cancel, started, deadline=deadline, on_write=sent,
                )
                if (remaining := deadline - loop.time()) > 0:
                    await cancellable(asyncio.sleep(min(0.1, remaining)), cancel)

    async def stop_all(self) -> None:
        if (context := current_command_context()) is not None and any(
            previous.cleanup_stop_sent for previous in context.preempted_contexts
        ):
            return
        await settled(self._release(self._live(), preset=self._preset_state.pending_cancel))

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def _preset(self, word: int) -> None:
        if self._preset_state.word == word:
            await self.cancel_preset()
            return
        link = self._live()

        def started() -> None:
            self._preset_state.pending_cancel = True

        def sent() -> None:
            if self._current(link):
                self._preset_state.word = word

        await self._keys(word, link=link, on_start=started, on_write=sent)

    def _forget_preset(self, link: Link) -> None:
        if self._current(link):
            self._preset_state.word = None
            self._preset_state.pending_cancel = False

    async def cancel_preset(self) -> None:
        link = self._live()
        await self._keys(keys.PRESET_CANCEL, link=link, on_write=lambda: self._forget_preset(link))

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(self.profile.memory)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            async def press(controller: BedController) -> None:
                await controller.program_memory(slot)

            label = self.memory_slot_names[slot - 1]
            return save_button(
                f"program_memory_{slot}", f"Save {label}", press,
                meaning=f"Save Memory {slot}",
                requires_confirmation=True, enforce_confirmation=True,
            )

        return (*super().controller_button_specs, *(save(slot) for slot in self.profile.memory))

    def _publish_choices(self) -> None:
        super()._publish_choices()
        self.forward_controller_state_updates(
            *(_LEVEL_STATE[key](int(self._choices[key])) for key in _LEVEL_STATE),
        )

    async def _set_level(self, key: Level, level: int) -> None:
        link = self._live()

        def current() -> bool:
            return self._current(link)

        def remember(delivery: Delivery) -> None:
            if current() and delivery is Delivery.SENT:
                self._choices[key] = str(level)
                self._publish_choices()

        updates = (MASSAGE(level > 0),) if key == "intensity" else ()
        with self.sent_state(*updates, is_current=current), delivered(remember):
            await self._keys(_LEVEL_WORDS[key] + level, link=link)

    async def _step_level(self, key: Level, change: int) -> None:
        await self._set_level(key, min(3, max(0, int(self._choices[key]) + change)))

    async def massage_intensity_up(self) -> None:
        await self._step_level("intensity", 1)

    async def massage_intensity_down(self) -> None:
        await self._step_level("intensity", -1)

    @property
    def supports_massage_wave_direction_control(self) -> bool:
        return True

    async def massage_wave_next(self) -> None:
        await self._step_level("wave", 1)

    async def massage_wave_previous(self) -> None:
        await self._step_level("wave", -1)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        def spec(key: Level) -> ControllerNumberSpec:
            async def set_value(controller: BedController, value: float) -> None:
                if value not in range(4):
                    raise ValueError("Choose a massage level from 0 to 3")
                await require_controller(controller, ComfortBaseOreController)._set_level(
                    key, int(value)
                )

            return ControllerNumberSpec(
                f"comfortbase_ore_{key}", f"comfortbase_ore_{key}",
                _LEVEL_STATE[key], 0, 3, 1, set_value, card=CARD_MASSAGE, assumed_state=True,
            )

        return (spec("intensity"), spec("wave"))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            spec for spec in super().controller_select_specs
            if spec.key not in ("hestia_wave", "hestia_intensity")
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(
            spec for spec in super().controller_switch_specs if spec.key != "hestia_enhancement"
        )

    @property
    def alarm_capability(self) -> AlarmCapability:
        return replace(super().alarm_capability, massage=False, default_massage_intensity=0)

    def _alarm_frame(self, alarm: AlarmRequest) -> bytes:
        return app.alarm(
            dt_util.now(),
            time(alarm.hour, alarm.minute) if alarm.enabled else None,
            intensity=alarm.massage_intensity,
            wave=int(self._choices["wave"]),
            timer=alarm.massage_duration or int(self._choices["timer"]),
            memory=alarm.wake_action,
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": "com.ore.yorkfeng.comfortbase 1.2.3 (6)",
            "hardware": "UNVERIFIED",
            "selected_model": app.MODELS[self._model].name if self._model is not None else None,
            "feedback": "Optional raw FFE4, no receiver state decoded",
            "transport": "One exact-address FFE9 with one live ATT write mode",
        }
