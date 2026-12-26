"""JD Jingzao stock Bluetooth remote, limited to the two common motor axes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ...card import CARD_MASSAGE, CARD_MASSAGE_TIMER
from ...codec import keeson as codec
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import CONF_JD_JINGZAO_RECEIVER, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError
from ...profiles.keeson import JD_JINGZAO as PROFILE
from ...profiles.keeson import (
    JD_JINGZAO_LAYOUTS,
    JD_JINGZAO_PLUS,
    JD_JINGZAO_PLUS_MASSAGE,
    JD_JINGZAO_STATUS_POLL_MS,
    JD_JINGZAO_STRETCH,
    JD_JINGZAO_STRETCH_S,
    encode,
)
from ...state_keys import MASSAGE_TIMER_MINUTES, massage_intensity
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    massage_timer_sensor_spec,
)
from .controller import KeesonController, _wait_unless_cancelled

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec, MotorControlSpec
    from ..lifecycle import ControllerSession

_TRANSPORT: Final = codec.TRANSPORTS[PROFILE.transport]
_IO_TIMEOUT: Final = 5.0
_PRESET_FRAMES: Final = frozenset(
    encode(PROFILE, word) for word in (*PROFILE.presets.values(), JD_JINGZAO_STRETCH)
)
_STRETCH_FRAME: Final = encode(PROFILE, JD_JINGZAO_STRETCH)
_POLL_INTERVAL: Final = JD_JINGZAO_STATUS_POLL_MS / 1000
_HEAD_LEVEL: Final = massage_intensity("head")
_FOOT_LEVEL: Final = massage_intensity("foot")
_MASSAGE_SENSORS: Final = (
    ControllerStateSensorSpec(
        "jd_jingzao_head_massage_level", "jd_jingzao_head_massage_level", _HEAD_LEVEL,
        "mdi:vibrate", entity_registry_enabled_default=True, card=CARD_MASSAGE,
        entity_category=None,
    ),
    ControllerStateSensorSpec(
        "jd_jingzao_foot_massage_level", "jd_jingzao_foot_massage_level", _FOOT_LEVEL,
        "mdi:vibrate", entity_registry_enabled_default=True, card=CARD_MASSAGE,
        entity_category=None,
    ),
    massage_timer_sensor_spec(
        "jd_jingzao_massage_timer", "jd_jingzao_massage_timer", MASSAGE_TIMER_MINUTES,
        card=CARD_MASSAGE_TIMER,
    ),
)
assert PROFILE.refresh_ms is not None
_REFRESH_MS: Final = PROFILE.refresh_ms
assert PROFILE.hold is not None
_TAP: Final = PROFILE.hold


@dataclass(frozen=True, slots=True)
class ReceiverLink:
    """The two fixed Nordic UART roles on one connected receiver."""

    client: BleakClient
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    response: bool


def validate_selection(data: Mapping[str, object], address: str) -> None:
    """Require the owner to identify the stock app receiver and its layout."""
    layout = data.get(CONF_PRODUCT_TYPE)
    confirmed = data.get(CONF_JD_JINGZAO_RECEIVER)
    if (
        not address
        or data.get(CONF_ADDRESS) != address
        or not isinstance(confirmed, str)
        or confirmed.casefold() != address.casefold()
        or not isinstance(layout, str)
        or layout not in JD_JINGZAO_LAYOUTS
    ):
        raise BedNotConnectedError("jd_jingzao_selection")


def select_link(
    client: BleakClient, address: str, data: Mapping[str, object]
) -> ReceiverLink:
    """Validate the owner selection and resolve unique roles in the KSBT service."""
    validate_selection(data, address)
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("jd_jingzao_address")

    try:
        table = client.services
    except BleakError as error:
        raise BedNotConnectedError("jd_jingzao_gatt") from error
    services = [service for service in table if service.uuid.lower() == _TRANSPORT.service_uuid]
    if len(services) != 1:
        raise BedNotConnectedError("jd_jingzao_gatt")
    (service,) = services
    writes = [char for char in service.characteristics if char.uuid.lower() == _TRANSPORT.write_uuid]
    notifies = [
        char for char in service.characteristics if char.uuid.lower() == _TRANSPORT.notify_uuid
    ]
    if len(writes) != 1 or len(notifies) != 1:
        raise BedNotConnectedError("jd_jingzao_gatt")
    (tx,), (rx,) = writes, notifies
    write = "write" in tx.properties
    write_without_response = "write-without-response" in tx.properties
    if (
        tx.handle == rx.handle
        or table.get_characteristic(tx.handle) is not tx
        or table.get_characteristic(rx.handle) is not rx
        or "notify" not in rx.properties
        or write == write_without_response
    ):
        raise BedNotConnectedError("jd_jingzao_gatt")
    return ReceiverLink(client, tx, rx, write)


class _WriteEnded(Exception):
    """The command or its current refresh slot ended before submission."""


class JingzaoController(KeesonController):
    """Reuse Keeson controls with command admission bound to a subscribed link."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, variant=PROFILE.key)
        self._link: ReceiverLink | None = None
        self._generation: int | None = None
        self._subscription: object | None = None
        self._poll_after: float | None = None

    @property
    def supports_massage(self) -> bool:
        return self._coordinator.entry.data.get(CONF_PRODUCT_TYPE) == JD_JINGZAO_PLUS

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return _MASSAGE_SENSORS if self.supports_massage else ()

    @property
    def diagnostic_poll_interval(self) -> float | None:
        return _POLL_INTERVAL if self.supports_massage else None

    async def async_refresh_diagnostics(self) -> None:
        # The coordinator can call immediately after setup, before the first app tick.
        if self._poll_after is None or asyncio.get_running_loop().time() < self._poll_after:
            return
        link, subscription = self._ready_link()
        await self._send(
            link, subscription, codec.STATUS_QUERY, self._coordinator.cancel_command,
            background=True,
        )

    def invalidate_diagnostics(self) -> None:
        if self.supports_massage:
            self.forward_controller_state_updates(
                _HEAD_LEVEL(None), _FOOT_LEVEL(None), MASSAGE_TIMER_MINUTES(None),
            )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    def _is_current(self, link: ReceiverLink) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and self._generation == self._coordinator.connection_generation
            and link.client.is_connected
        )

    def _require_link(self) -> ReceiverLink:
        link = self._link
        if link is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    def _ready_link(self) -> tuple[ReceiverLink, object]:
        link = self._require_link()
        if (subscription := self._subscription) is None:
            raise BedNotConnectedError("jd_jingzao_notify")
        return link, subscription

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = select_link(client, self._coordinator.address, self._coordinator.entry.data)

    async def async_on_connect(self, session: ControllerSession) -> None:
        # The coordinator advances the generation after capability discovery.
        self._generation = self._coordinator.connection_generation
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            link = self._require_link()
            if self._subscription is not None:
                return
            subscription = object()

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if (
                    self._subscription is subscription
                    and self._is_current(link)
                    and sender.handle == link.rx.handle
                ):
                    payload = bytes(data)
                    self.forward_raw_notification(link.rx.uuid, payload)
                    if self.supports_massage and (
                        status := codec.parse_jingzao_massage_status(payload)
                    ) is not None:
                        self.forward_controller_state_updates(
                            _HEAD_LEVEL(status.head_level),
                            _FOOT_LEVEL(status.foot_level),
                            MASSAGE_TIMER_MINUTES(status.timer_minutes),
                        )

            async with asyncio.timeout(_IO_TIMEOUT):
                await link.client.start_notify(link.rx, receive)
            if not self._is_current(link):
                raise BedNotConnectedError
            self._subscription = subscription
            if self.supports_massage:
                self._poll_after = asyncio.get_running_loop().time() + _POLL_INTERVAL

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link, subscription = self._link, self._subscription
            self._subscription = None
            self._poll_after = None
            if subscription is not None and link is not None and self._is_current(link):
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.stop_notify(link.rx)

    def on_disconnect(self) -> None:
        self._subscription = None
        self._poll_after = None
        self._link = None
        self._generation = None

    async def _send(
        self,
        link: ReceiverLink,
        subscription: object,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
        background: bool = False,
    ) -> None:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_is_cancelling = capture_caller_cancellation()

        def require_subscription() -> None:
            if not self._is_current(link) or self._subscription is not subscription:
                if not background:
                    note_frame_skipped()
                raise BedNotConnectedError("jd_jingzao_notify")

        def admit() -> None:
            require_subscription()
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
                or (
                    context is not None
                    and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (
                            context.caller_is_cancelling is not None
                            and context.caller_is_cancelling()
                        )
                    )
                )
            ):
                if not background:
                    note_frame_skipped()
                raise _WriteEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        def native_submitted() -> None:
            if on_submit is not None:
                on_submit()
            self._frame_submitted(frame)

        backend = native_bluez_backend(link.client)

        async def guarded_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.tx, outbound,
                response=link.response, admit=admit, on_submit=native_submitted,
                disconnected_key="jd_jingzao_notify",
                track_command_write=not background, retry_in_progress=not background,
            )

        require_subscription()
        try:
            await self._write_gatt_with_retry(
                link.tx.uuid,
                frame,
                cancel_event=cancel,
                characteristic=link.tx,
                expected_client=link.client,
                response=link.response,
                on_submit=submit if backend is None else None,
                track_command_write=not (cleanup or background),
                settle_write=not background,
                write_timeout=_IO_TIMEOUT,
                skip_if_busy=background,
                log_errors=not background,
                write_operation=guarded_write if backend is not None else None,
            )
        except _WriteEnded:
            if caller_is_cancelling():
                raise asyncio.CancelledError from None

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if command not in _PRESET_FRAMES or repeat_count != 1:
            raise self.not_supported("this Bluetooth command")
        link, subscription = self._ready_link()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        await self._send(link, subscription, command, cancel)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side",
                    press_is_native=True, press_hold_ms=None,
                ),
            )
            for spec in super().motor_control_specs
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        return _TAP

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if direction is None:
            if f"{motor}_up" not in self.held_control_options:
                raise self.not_supported(motor)
            await self.stop_all()
            return
        await self.hold_control(
            f"{motor}_{'up' if direction else 'down'}", _TAP[0] * _TAP[1],
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        link, subscription = self._ready_link()
        frame = self._build_command(PROFILE.held_controls[control][0])
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        duration_ms = self.leased_hold_ms(duration_ms)
        deadline = start + duration_ms / 1000
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if submitted:
                await self._send(
                    link, subscription, self._build_command(codec.RELEASE),
                    asyncio.Event(), cleanup=True,
                )
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

        async with self.releasing(release):
            for offset in range(0, duration_ms, _REFRESH_MS):
                if cancel.is_set() or loop.time() >= deadline:
                    break
                due = start + offset / 1000
                # A write can keep the lane across several ticks. Resume at
                # the next phase tick instead of replaying a missed one.
                if offset and loop.time() > due:
                    continue
                await _wait_unless_cancelled(cancel, due - loop.time())
                slot_end = min(deadline, start + (offset + _REFRESH_MS) / 1000)
                await self._send(
                    link, subscription, frame, cancel,
                    deadline=slot_end, on_submit=mark_submitted,
                )
            await _wait_unless_cancelled(cancel, deadline - loop.time())

    @property
    def _position_words(self) -> tuple[int, ...]:
        return (*super()._position_words, JD_JINGZAO_STRETCH)

    def _frame_submitted(self, frame: bytes) -> None:
        super()._frame_submitted(frame)
        if frame == _STRETCH_FRAME:
            # The app's Stretch goes on for ten minutes, so it also counts as running that long.
            self._coordinator.position_sides = {
                side: started + JD_JINGZAO_STRETCH_S - self.position_window_s
                for side, started in self._coordinator.position_sides.items()
            }

    async def stop_all(self) -> None:
        if not self._position_may_run and (context := current_command_context()) is not None:
            if any(previous.cleanup_stop_sent for previous in context.preempted_contexts):
                return
        link, subscription = self._ready_link()

        async def send(frame: bytes) -> None:
            await self._send(link, subscription, frame, asyncio.Event())

        await self._end_position(lambda: send(self._build_command(codec.RELEASE)), send)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            catalog_button(
                "jd_jingzao_stretch", "Stretch",
                lambda ctrl: cast(JingzaoController, ctrl).preset_stretch(), kind=Kind.PRESET,
            ),
        ]
        if self.supports_massage:
            buttons.extend(
                catalog_button(
                    f"jd_jingzao_{key}", label,
                    lambda ctrl, word=word: cast(JingzaoController, ctrl)._press_plus_massage(word),
                    kind=Kind.MASSAGE,
                )
                for key, label, word in JD_JINGZAO_PLUS_MASSAGE
            )
        return unique_buttons(buttons)

    async def _press_plus_massage(self, word: int) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        link, subscription = self._ready_link()
        await self._send(
            link, subscription, self._build_command(word), self._coordinator.cancel_command,
        )

    async def preset_stretch(self) -> None:
        await self._write_single_shot(self._build_command(JD_JINGZAO_STRETCH))


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the explicit app route; offline builders still expose its entities."""
    return JingzaoController(ctx.coordinator)
