"""Single-receiver Rize Aviada controls on a qualified Nordic UART session."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Final, cast

from homeassistant.components import bluetooth

from ..bluetooth_freshness import fresh_raw_advertisement_from_source, raw_advertises_128bit_service
from ..bluetooth_transport import client_source, client_uses_esphome_proxy
from ..card import CARD_HIDDEN, CARD_LIGHTING
from ..codec.okin_5a import TRANSPORTS
from ..command_scheduler import current_command_context
from ..const import CONF_RIZE_AVIADA_RECEIVER
from ..errors import BedNotConnectedError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS
from ..profiles import rize_aviada as profile
from ..profiles.okin_5a import Action
from .base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from .bluez_write import native_bluez_backend
from .catalog_buttons import Kind, catalog_button, massage_button, save_button, save_name
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from .okin_5a_session import NusLink, Okin5ASessionController, WriteEnded, select_nus_writer

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

PROFILE: Final = profile.RIZE_AVIADA
RECEIVER_ERROR: Final = "rize_aviada_receiver"
BACKEND_ERROR: Final = "rize_aviada_backend"
_RELEASE_KEY: Final = "release_held_control"
_LIFT_TAP_MS: Final = 200


def require_receiver(hass: HomeAssistant, address: str, *, source: str | None = None) -> None:
    """Verify the selected address against a recent raw service advertisement."""
    sources = (source,) if source is not None else (
        device.scanner.source
        for device in bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)
    )
    for candidate in sources:
        if candidate == "unknown":
            continue
        raw = fresh_raw_advertisement_from_source(hass, address, candidate)
        if raw is not None and raw_advertises_128bit_service(raw, TRANSPORTS["nus"].service_uuid):
            return
    raise BedNotConnectedError(RECEIVER_ERROR)


def select_write_role(
    hass: HomeAssistant, client: BleakClient, address: str,
) -> BleakGATTCharacteristic:
    """Check the actual link's peer, backend, advertisement source and RX handle."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    # BlueZ has an explicit admission hook for WriteValue retries. ESPHome
    # submits one API message before its first suspension and does not retry it.
    # Backends with their own deferred write queue need a separate admission hook.
    if native_bluez_backend(client) is None and not client_uses_esphome_proxy(client):
        raise BedNotConnectedError(BACKEND_ERROR)
    if (source := client_source(client)) is None:
        raise BedNotConnectedError(RECEIVER_ERROR)
    require_receiver(hass, address, source=source)
    write = select_nus_writer(client, RECEIVER_ERROR)
    if sum(
        char.uuid.lower() == write.uuid.lower()
        for service in client.services
        for char in service.characteristics
    ) != 1:
        raise BedNotConnectedError(RECEIVER_ERROR)
    return write


def _press(*actions: Action):
    async def press(controller: BedController) -> None:
        await require_controller(controller, RizeAviadaController)._send_actions(*actions)

    return press


class RizeAviadaController(Okin5ASessionController):
    """Use Aviada's one-shot lift and distinct intensity gesture release."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, PROFILE, profile.SESSION_CLOSE)

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def restore_notifications_after_cancel(self) -> bool:
        return False

    @property
    def has_lumbar_support(self) -> bool:
        return False

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def supports_discrete_light_control(self) -> bool:
        return False

    @property
    def supports_light_toggle_control(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    def _qualify_link(self, session: ControllerSession, client: BleakClient) -> NusLink:
        write = select_write_role(session.hass, client, session.address)
        backend = client._backend
        services = client.services
        source = client_source(client)
        native = native_bluez_backend(client)
        bus = native._bus if native is not None else None

        def is_current() -> bool:
            return (
                session.is_current()
                and client._backend is backend
                and (native is None or native._bus is bus)
                and client.services is services
                and services.get_characteristic(write.handle) is write
                and client_source(client) == source
            )

        return NusLink(client, write, is_current)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        if repeat_count != 1 or not command:
            raise ValueError("Rize Aviada controls require one nonempty frame")
        try:
            await self._write_frame(
                self._live(),
                command,
                self._coordinator.cancel_command if cancel_event is None else cancel_event,
                on_write=on_write,
            )
        except WriteEnded:
            return

    async def _send_actions(self, *actions: Action, prefix: bytes | None = None) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        try:
            if prefix is not None:
                await self._write_frame(link, prefix, cancel)
            for action in actions:
                await self._write_frame(link, PROFILE.frame(action), cancel)
        except WriteEnded:
            return

    def capture_stop(self) -> Callable[[], Awaitable[None]] | None:
        """Bind explicit Stop to a session that has already completed startup."""
        if not self._active:
            return None
        try:
            link = self._live(release=True)
        except BedNotConnectedError:
            return None

        async def send(action: Action) -> None:
            self._live(link, release=True)
            await self._write_frame(link, PROFILE.frame(action), asyncio.Event(), release=True)

        # STOP only lets a key go, so a motor key ends a position first.
        return lambda: self._press_then_stop(lambda: send("head_up"), lambda: send("stop"))

    async def stop_all(self) -> None:
        if (stop := self.capture_stop()) is not None and not CONTROLLER_GESTURE_RELEASE.get():
            await stop()
        else:
            await self._send_stop()

    async def _send_stop(self) -> None:
        if not CONTROLLER_GESTURE_RELEASE.get():
            # Only the STOP admitted against this live session reaches here.
            await self._write_frame(
                self._live(release=True), PROFILE.frame("stop"), asyncio.Event(), release=True,
            )

    async def _recall(self, action: Action) -> None:
        await self._send(action)

    async def _move(self, action: Action) -> None:
        await self.hold_control(action, _LIFT_TAP_MS)

    async def massage_on(self) -> None:
        await self._send_actions(*profile.MASSAGE_START)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(sorted(profile.HOLDS))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in profile.HOLDS:
            raise invalid("rize_aviada_hold_control")
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("rize_aviada_hold_duration", limit=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        action = cast(Action, control)
        lift = action in profile.LIFT
        frame = PROFILE.frame(action)
        link, cancel = self._live(), self._coordinator.cancel_command
        context = current_command_context()
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        interval = profile.MASSAGE_REFRESH_MS / 1000
        submitted_at: float | None = None

        def submitted() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()

        async def release() -> None:
            if context is not None and context.finish_paired_frames is not None:
                await context.finish_paired_frames()
            if submitted_at is None:
                return
            try:
                self._live(link, release=True)
                await self._write_frame(
                    link, PROFILE.frame("stop") if lift else profile.MASSAGE_RELEASE,
                    asyncio.Event(), cleanup_frame=True, release=True,
                )
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None and lift:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            try:
                while loop.time() < end and not cancel.is_set():
                    await self._write_frame(link, frame, cancel, deadline=end, on_submit=submitted)
                    if cancel.is_set() or submitted_at is None:
                        return
                    try:
                        async with asyncio.timeout_at(end if lift else min(end, submitted_at + interval)):
                            await cancel.wait()
                    except TimeoutError:
                        pass
                    if lift:
                        return
            except WriteEnded:
                return

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=axis,
                translation_key=axis,
                open_fn=lambda c, a=axis: c.hold_control(f"{a}_up", _LIFT_TAP_MS),
                close_fn=lambda c, a=axis: c.hold_control(f"{a}_down", _LIFT_TAP_MS),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, up, ms, a=axis: c.hold_control(
                    f"{a}_{'up' if up else 'down'}", ms
                ),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    start_delay_ms=profile.LIFT_LONG_PRESS_MS,
                    release_button_key=_RELEASE_KEY,
                    stop_scope="side",
                    press_hold_ms=None,
                    press_is_native=True,
                ),
            )
            for axis in profile.MOTORS
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def cancel_hold(_: BedController) -> None:
            pass  # The release entity cancels the hold before any controller call.

        specs = [
            ControllerButtonSpec(
                _RELEASE_KEY, "Release held control", cancel_hold,
                translation_key=_RELEASE_KEY, release_only=True, card=CARD_HIDDEN,
            ),
            ControllerButtonSpec(
                "rize_aviada_light_off", "Turn off under-bed light", _press("light_off"),
                translation_key="catalog_light",
                translation_placeholders={"action": "Turn off under-bed light"},
                card=CARD_LIGHTING,
            ),
            massage_button("rize_aviada_massage_start", "Start massage", _press(*profile.MASSAGE_START)),
        ]
        specs.extend(
            save_button(
                f"rize_aviada_{action}", save_name(preset), _press(action),
                enforce_confirmation=True, combine_sides=False, scheduler_resource="configuration",
            )
            for action, preset in profile.SAVE_PRESETS.items()
        )
        reset = catalog_button(
            "rize_aviada_reset_lift_presets", "Reset lift presets", _press("reset_lift_presets"),
            requires_confirmation=True, enforce_confirmation=True,
            combine_sides=False, scheduler_resource="configuration",
        )
        assert reset is not None
        specs.append(reset)
        specs.extend(
            massage_button(f"rize_aviada_{action}", f"Massage wave {index}", _press(action))
            for index, action in enumerate(profile.WAVES, start=1)
        )
        for action, label in (
            ("massage_up_held", "Hold to increase massage intensity"),
            ("massage_down_held", "Hold to decrease massage intensity"),
        ):
            async def tap(controller: BedController, control: Action = action) -> None:
                await require_controller(controller, RizeAviadaController)._send_actions(
                    control, prefix=profile.MASSAGE_RELEASE,
                )

            spec = catalog_button(
                f"rize_aviada_{action}", label, tap, kind=Kind.MASSAGE,
                hold=ControllerHoldSpec(
                    action, start_delay_ms=profile.MASSAGE_LONG_PRESS_MS, release_button_key=_RELEASE_KEY,
                ),
            )
            assert spec is not None
            specs.append(spec)
        return tuple(specs)


async def build_controller(ctx: BuildContext) -> RizeAviadaController:
    """Only the owner-confirmed address can activate this profile."""
    if ctx.data.get(CONF_RIZE_AVIADA_RECEIVER) != ctx.coordinator.address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    return RizeAviadaController(ctx.coordinator)
