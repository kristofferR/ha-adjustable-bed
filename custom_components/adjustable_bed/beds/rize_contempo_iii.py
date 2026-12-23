"""Direct iFlex controls bound to a qualified Okin 5A session."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, cast

from homeassistant.components import bluetooth

from ..bluetooth_freshness import (
    fresh_raw_advertisement_from_scanner,
    has_fresh_complete_local_name_matching,
    raw_has_complete_local_name_matching,
)
from ..card import (
    CARD_HIDDEN,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_UTILITY,
    CardPlacement,
    CardRole,
    CardSection,
)
from ..const import (
    BED_TYPE_M_FIRM_900,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_RIZE_CONTEMPO_III,
    IFLEX_RECEIVER_KEYS,
)
from ..controller_state import AnyStateKey, StateUpdate
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS
from ..profiles import rize_contempo_iii as profile
from ..profiles.ifit_transformer import IFIT_TRANSFORMER
from ..profiles.jerome_c3 import JEROME_C3
from ..profiles.okin_5a import Action, Okin5AProfile
from ..profiles.power_bob_ultra import POWER_BOB_ULTRA
from ..profiles.rize_clarity_ii import RIZE_CLARITY_II
from ..state_keys import MASSAGE_ACTIVE, UNDER_BED_LIGHTS_ON
from .base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from .catalog_buttons import (
    EXTRA_KEY,
    Kind,
    catalog_button,
    massage_button,
    on_off_switch,
    save_button,
    save_name,
)
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .okin_5a_session import NusLink, Okin5ASessionController, WriteEnded, select_nus_writer
from .power_bob_ultra_connection import require_connected_power_bob_receiver, select_power_bob_route

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from habluetooth import BaseHaScanner
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_RELEASE_KEY: Final = "release_held_control"
_CARD_LONG_PRESS_MS: Final = 500
# Every section an app in this family moves. Each profile's frames say which it has.
_AXES: Final = ("head", "feet", "legs", "lumbar")


def matches_iflex_name(raw: bytes) -> bool:
    """Check the app's case-sensitive name match."""
    try:
        return profile.NAME_FRAGMENT in raw.decode()
    except UnicodeDecodeError:
        return False


def require_m_firm_900_scanner(
    hass: HomeAssistant,
    address: str,
    client: BleakClient,
    *,
    source: str | None = None,
    expected_scanner: BaseHaScanner | None = None,
    require_fresh: bool = True,
) -> BaseHaScanner:
    """Check the connected scanner instance and, on admission, its raw packet."""
    error = IFLEX_RECEIVER_KEYS[BED_TYPE_M_FIRM_900]
    scanner = getattr(client, "_connected_scanner", None)
    if (
        scanner is None
        or not client.is_connected
        or client.address.upper() != address.upper()
        or (source is not None and scanner.source != source)
        or (expected_scanner is not None and scanner is not expected_scanner)
    ):
        raise BedNotConnectedError(error)
    if require_fresh:
        raw = fresh_raw_advertisement_from_scanner(hass, address, scanner)
        if raw is None or not raw_has_complete_local_name_matching(raw, matches_iflex_name):
            raise BedNotConnectedError(error)
    elif not scanner.connectable or bluetooth.async_scanner_by_source(hass, scanner.source) is not scanner:
        raise BedNotConnectedError(error)
    return scanner


def require_receiver(
    hass: HomeAssistant, address: str, *, bed_type: str = BED_TYPE_RIZE_CONTEMPO_III,
    client: BleakClient | None = None, source: str | None = None,
) -> None:
    """Require a fresh iFlex name for the selected address and transport."""
    error = IFLEX_RECEIVER_KEYS[bed_type]
    if bed_type == BED_TYPE_M_FIRM_900:
        if client is not None:
            require_m_firm_900_scanner(hass, address, client, source=source)
            return
        scanner = bluetooth.async_scanner_by_source(hass, source) if source else None
        raw = fresh_raw_advertisement_from_scanner(hass, address, scanner) if scanner else None
        if raw is None or not raw_has_complete_local_name_matching(raw, matches_iflex_name):
            raise BedNotConnectedError(error)
        return
    if bed_type == BED_TYPE_POWER_BOB_ULTRA:
        if not source or select_power_bob_route(hass, address, source) is None:
            raise BedNotConnectedError(error)
        return
    sightings = [
        info
        for connectable in (True, False)
        if (info := bluetooth.async_last_service_info(hass, address, connectable=connectable))
        is not None
        and info.address.upper() == address.upper()
    ]
    latest = max(sightings, key=lambda info: info.time, default=None)
    if latest is None or not has_fresh_complete_local_name_matching(latest, matches_iflex_name):
        raise BedNotConnectedError(error)


def select_write_role(
    client: BleakClient, address: str, *, bed_type: str = BED_TYPE_RIZE_CONTEMPO_III,
) -> BleakGATTCharacteristic:
    """Resolve the single writable RX instance from this client's Nordic UART service."""
    error = IFLEX_RECEIVER_KEYS[bed_type]
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(error)
    # This backend can queue and retry behind its own ATT lock after our
    # admission callback. Qualify only paths where a hold remains bounded.
    try:
        from habluetooth.client_mgmt import HaMgmtClient
    except ImportError:
        pass  # Older HA Bluetooth versions do not have this backend.
    else:
        if isinstance(getattr(client, "_backend", None), HaMgmtClient):
            raise BedNotConnectedError(f"{bed_type}_native_backend")
    return select_nus_writer(client, error)


@dataclass(frozen=True, slots=True)
class _ScannerQualifiedLink(NusLink):
    qualified_scanner: BaseHaScanner | None = None


def _press(action: Action):
    async def press(controller: BedController) -> None:
        await require_controller(controller, _IFlexController)._send(action)

    return press


async def _set_massage(controller: BedController, on: bool) -> None:
    ctrl = require_controller(controller, _IFlexController)
    link = ctrl._live()
    try:
        with ctrl.sent_state(MASSAGE_ACTIVE(on), is_current=link.is_current):
            await ctrl._send("massage_on" if on else "massage_off")
    finally:
        # An unconfirmed write may already have changed the receiver.
        if ctrl._unconfirmed_response_link is link and link.is_current():
            ctrl.forward_controller_state_updates(StateUpdate(MASSAGE_ACTIVE, None))


_MASSAGE_SWITCH: Final = ControllerSwitchSpec(
    "jerome_c3_massage",
    "jerome_c3_massage",
    _set_massage,
    state_key=MASSAGE_ACTIVE,
    icon="mdi:vibrate",
    assumed_state=True,
    combine_sides=True,
    card=CARD_MASSAGE,
)


class _IFlexController(Okin5ASessionController):
    """Qualified per-address links and bounded refresh for iFlex app profiles."""

    _back_axis = "head"
    _massage_holds: tuple[tuple[Action, str], ...] = (
        ("massage_up_held", "Hold to increase massage intensity"),
        ("massage_down_held", "Hold to decrease massage intensity"),
    )

    def __init__(self, coordinator: AdjustableBedCoordinator, catalog: Okin5AProfile) -> None:
        super().__init__(coordinator, catalog, profile.TEARDOWN)
        assert catalog.hold_refresh_ms is not None and catalog.execution.hold_controls is not None
        self._refresh_ms = catalog.hold_refresh_ms
        self._hold_controls = catalog.execution.hold_controls

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar_up" in self.profile.frames

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        # A failed group ends its refreshes. Explicit Stop is a separate action.
        return True

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return not CONTROLLER_GESTURE_RELEASE.get()

    @property
    def restore_notifications_after_cancel(self) -> bool:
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
    def supports_massage_off_control(self) -> bool:
        return not self.controller_switch_specs

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (_MASSAGE_SWITCH,) if "massage_on" in self.profile.frames else ()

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
        return "light_on" in self.profile.frames and "light_off" in self.profile.frames

    @property
    def supports_light_toggle_control(self) -> bool:
        return "light_toggle" in self.profile.frames

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    def _require_command_route(self, link: NusLink) -> None:
        bed_type = self.profile.key
        if bed_type not in (BED_TYPE_M_FIRM_900, BED_TYPE_POWER_BOB_ULTRA):
            return
        if not isinstance(link, _ScannerQualifiedLink) or link.qualified_scanner is None:
            raise BedNotConnectedError(IFLEX_RECEIVER_KEYS[bed_type])
        hass, address = self._coordinator.hass, self._coordinator.address
        if bed_type == BED_TYPE_POWER_BOB_ULTRA:
            require_connected_power_bob_receiver(
                hass, link.client, address, expected_scanner=link.qualified_scanner, require_fresh=False,
            )
        else:
            require_m_firm_900_scanner(
                hass, address, link.client, expected_scanner=link.qualified_scanner, require_fresh=False,
            )

    def _qualify_link(self, session: ControllerSession, client: BleakClient) -> NusLink:
        require_receiver(session.hass, session.address, bed_type=self.profile.key, client=client)
        write = select_write_role(client, session.address, bed_type=self.profile.key)
        if self.profile.key == BED_TYPE_M_FIRM_900:
            return _ScannerQualifiedLink(client, write, session.is_current)
        return NusLink(client, write, session.is_current)

    async def async_resume_session(self) -> None:
        if self.profile.key != BED_TYPE_M_FIRM_900:
            await super().async_resume_session()
            return
        link = self._live()
        assert isinstance(link, _ScannerQualifiedLink)
        hass, address = self._coordinator.hass, self._coordinator.address
        qualified = link.qualified_scanner
        scanner = qualified or require_m_firm_900_scanner(hass, address, link.client, require_fresh=False)

        def require_route() -> None:
            require_m_firm_900_scanner(
                hass, address, link.client, expected_scanner=scanner, require_fresh=qualified is None,
            )

        if self._active:
            require_route()
            return
        await self._activate(link, require_route=require_route)
        if qualified is None:
            self._link = replace(link, qualified_scanner=scanner)

    def on_disconnect(self) -> None:
        was_active = self._active
        super().on_disconnect()
        # Intentional teardown already deactivates the session before closing.
        if was_active and self.profile.key == JEROME_C3.key:
            self.forward_controller_state_updates(StateUpdate(MASSAGE_ACTIVE, None))

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        """Each discrete iFlex action is exactly one write."""
        if repeat_count != 1:
            raise ValueError("iFlex discrete actions do not repeat")
        try:
            await self._write_frame(
                self._live(),
                command,
                cancel_event if cancel_event is not None else self._coordinator.cancel_command,
                on_write=on_write,
            )
        except WriteEnded:
            return

    async def _send_stop(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        try:
            await self._write_frame(
                self._live(release=True), self.profile.frame("stop"), asyncio.Event(), release=True,
            )
        except WriteEnded:
            return

    async def _tap_head_up(self) -> None:
        # An unanswered write bars new keys, never a Stop.
        await self._write_frame(
            self._live(release=True), self.profile.frame("head_up"), asyncio.Event(), release=True,
        )

    async def stop_all(self) -> None:
        if not CONTROLLER_GESTURE_RELEASE.get():
            await super().stop_all()

    async def _recall(self, action: Action) -> None:
        await self._send(action)

    async def _move(self, action: Action) -> None:
        duration = min(HOLD_CEILING_MS, self._coordinator.motor_pulse_count * self._refresh_ms)
        await self.hold_control(action, duration)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(sorted(self._hold_controls))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._hold_controls:
            raise invalid(f"{self.profile.key}_hold_control")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid(f"{self.profile.key}_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        axis = "head" if motor == self._back_axis else motor
        self.validate_hold_control(f"{axis}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        frame = self.profile.frame(cast(Action, control))
        link, cancel = self._live(), self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        hold_ms = self.leased_hold_ms(duration_ms)
        end = loop.time() + hold_ms / 1000
        interval = self._refresh_ms / 1000
        last_submission = loop.time()

        def submitted() -> None:
            nonlocal last_submission
            last_submission = loop.time()

        try:
            for _ in range((hold_ms + self._refresh_ms - 1) // self._refresh_ms):
                if loop.time() >= end or cancel.is_set():
                    break
                await self._write_frame(
                    link, frame, cancel, deadline=end, on_submit=submitted,
                )
                try:
                    async with asyncio.timeout_at(min(end, last_submission + interval)):
                        await cancel.wait()
                except TimeoutError:
                    pass
        except WriteEnded:
            pass
        # Finger-up, timeout and cancellation end refresh without a motor frame.

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=self._back_axis if axis == "head" else axis,
                translation_key=self._back_axis if axis == "head" else axis,
                open_fn=lambda c, a=axis: require_controller(c, _IFlexController)._move(
                    cast(Action, f"{a}_up"),
                ),
                close_fn=lambda c, a=axis: require_controller(c, _IFlexController)._move(
                    cast(Action, f"{a}_down"),
                ),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, up, ms, a=axis: c.hold_control(
                    f"{a}_{'up' if up else 'down'}", ms
                ),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    start_delay_ms=_CARD_LONG_PRESS_MS,
                    release_button_key=_RELEASE_KEY,
                    stop_scope="side",
                    press_hold_ms=None,
                    press_is_native=True,
                ),
            )
            for axis in _AXES
            if f"{axis}_up" in self._hold_controls
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def cancel_hold(_: BedController) -> None:
            pass  # The entity cancels the scheduler admission before any controller call.

        specs = [
            ControllerButtonSpec(
                _RELEASE_KEY,
                "Release held control",
                cancel_hold,
                translation_key=_RELEASE_KEY,
                release_only=True,
                card=CARD_HIDDEN,
            ),
        ]
        if not self.supports_discrete_light_control:
            specs.append(ControllerButtonSpec(
                f"{self.profile.key}_light_off",
                "Turn off under-bed light",
                _press("light_off"),
                translation_key="catalog_light",
                translation_placeholders={"action": "Turn off under-bed light"},
                card=CARD_LIGHTING,
            ))
        for axis, direction in ((axis, way) for axis in _AXES for way in ("up", "down")):
            action = cast(Action, f"{axis}_{direction}_max")
            if action not in self.profile.frames:
                continue
            part = "Foot" if axis == "feet" else (
                self._back_axis if axis == "head" else axis
            ).capitalize()
            label = f"{part} {direction} to limit"
            specs.append(
                ControllerButtonSpec(
                    f"{self.profile.key}_{action}",
                    label,
                    _press(action),
                    translation_key=EXTRA_KEY,
                    translation_placeholders={"action": label},
                    card=CARD_UTILITY,
                    invalidates_position=True,
                    scheduler_resource="*",
                )
            )
        specs.extend(
            save_button(
                f"{self.profile.key}_{action}",
                save_name(preset),
                _press(action),
                enforce_confirmation=True,
                combine_sides=False,
                scheduler_resource="configuration",
            )
            for action, preset in profile.SAVE_PRESETS.items()
            if action in self.profile.frames
        )
        specs.extend(
            massage_button(f"{self.profile.key}_{action}", f"Massage wave {index}", _press(action))
            for index, action in enumerate(profile.WAVES, start=1)
        )
        for action, label in self._massage_holds:

            async def hold(
                controller: BedController, control: str = action, refresh_ms: int = self._refresh_ms,
            ) -> None:
                await controller.hold_control(control, refresh_ms)

            spec = catalog_button(
                f"{self.profile.key}_{action}",
                label,
                hold,
                kind=Kind.MASSAGE,
                hold=ControllerHoldSpec(action, release_button_key=_RELEASE_KEY),
            )
            assert spec is not None
            specs.append(spec)
        return tuple(specs)


class RizeContempoIIIController(_IFlexController):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, profile.RIZE_CONTEMPO_III)


class RizeClarityIIController(_IFlexController):
    _back_axis = "back"

    move_lumbar_up = BedController.move_lumbar_up
    move_lumbar_down = BedController.move_lumbar_down
    move_lumbar_stop = BedController.move_lumbar_stop

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, RIZE_CLARITY_II)


class _ZoneIFlexController(_IFlexController):
    """Two massage zones and a light with its own on and off, but no lumbar section."""

    # What Home Assistant remembers sending, forgotten when the link drops.
    _assumed_state: tuple[AnyStateKey, ...] = (UNDER_BED_LIGHTS_ON,)
    _massage_holds = (
        ("massage_head_up_held", "Hold to increase head massage intensity"),
        ("massage_head_down_held", "Hold to decrease head massage intensity"),
        ("massage_foot_up_held", "Hold to increase foot massage intensity"),
        ("massage_foot_down_held", "Hold to decrease foot massage intensity"),
    )

    move_lumbar_up = BedController.move_lumbar_up
    move_lumbar_down = BedController.move_lumbar_down
    move_lumbar_stop = BedController.move_lumbar_stop

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    def on_disconnect(self) -> None:
        was_active = self._active
        super().on_disconnect()
        # Intentional teardown already deactivates the owning session.
        if was_active:
            self.forward_controller_state_updates(
                *(StateUpdate(key, None) for key in self._assumed_state)
            )

    async def _send_accessory(self, action: Action, update: StateUpdate) -> None:
        link = self._live()
        with self.sent_state(
            update, is_current=lambda: self._link is link and self._active and link.is_current()
        ):
            await self._send(action)

    async def lights_on(self) -> None:
        await self._send_accessory("light_on", UNDER_BED_LIGHTS_ON(True))

    async def lights_off(self) -> None:
        await self._send_accessory("light_off", UNDER_BED_LIGHTS_ON(False))

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._send("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._send("massage_foot_down")

    def _paired_accessories(self) -> tuple[ControllerButtonSpec, ...]:
        """On and off for both sides of a pair, as one command.

        The paired parent admits both links together. A pair of separate entity
        calls could deliver to one receiver before the other qualifies.
        """
        return tuple(
            ControllerButtonSpec(
                f"{self.profile.key}_{action}", label, press,
                translation_key=translation_key,
                translation_placeholders={"action": label},
                card=card, combined_only=True,
                cancel_movement=card == CARD_MASSAGE,
            )
            for action, label, translation_key, card, press in _PAIRED_ACCESSORIES
            if action in self.profile.frames
            # A standard button already offers this to both sides.
            and not (action == "massage_off" and self.supports_massage_off_control)
        )


_EXTRA_PRESETS: Final[tuple[tuple[Action, str], ...]] = (
    ("inverse", "Inverse"), ("stretch", "Stretch"),
)


class IfitTransformerController(_ZoneIFlexController):
    """iFit Transformer's separate leg section, extra presets and light toggle."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, IFIT_TRANSFORMER)

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        known = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON)
        after = not known if isinstance(known, bool) else None
        await self._send_accessory("light_toggle", UNDER_BED_LIGHTS_ON(after))

    # The parent moves the foot section for legs, which this bed has apart.
    async def move_legs_up(self) -> None:
        await self._move("legs_up")

    async def move_legs_down(self) -> None:
        await self._move("legs_down")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        presets: list[ControllerButtonSpec] = []
        for action, label in _EXTRA_PRESETS:
            spec = catalog_button(
                f"{self.profile.key}_{action}", label, _press(action),
                kind=Kind.PRESET, invalidates_position=True, scheduler_resource="*",
            )
            assert spec is not None
            presets.append(spec)
        return (*super().controller_button_specs, *presets, *self._paired_accessories())


class PowerBobUltraController(_ZoneIFlexController):
    """Power Bob Ultra's qualified scanner route, massage switch and light color."""

    _assumed_state = (UNDER_BED_LIGHTS_ON, MASSAGE_ACTIVE)

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, POWER_BOB_ULTRA)

    def _qualify_link(self, session: ControllerSession, client: BleakClient) -> _ScannerQualifiedLink:
        write = select_write_role(client, session.address, bed_type=self.profile.key)
        return _ScannerQualifiedLink(client, write, session.is_current)

    async def async_resume_session(self) -> None:
        link = self._live()
        assert isinstance(link, _ScannerQualifiedLink)
        hass, address = self._coordinator.hass, self._coordinator.address
        qualified = link.qualified_scanner
        scanner = qualified or require_connected_power_bob_receiver(
            hass, link.client, address, require_fresh=False,
        )

        def require_route() -> None:
            require_connected_power_bob_receiver(
                hass, link.client, address, expected_scanner=scanner,
                require_fresh=qualified is None,
            )

        if self._active:
            require_route()
            return
        await self._activate(link, require_route=require_route)
        if qualified is None:
            self._link = replace(link, qualified_scanner=scanner)

    @property
    def supports_massage_off_control(self) -> bool:
        return False  # The massage switch sends the separate on and off frames.

    async def massage_on(self) -> None:
        await self._send_accessory("massage_on", MASSAGE_ACTIVE(True))

    async def massage_off(self) -> None:
        await self._send_accessory("massage_off", MASSAGE_ACTIVE(False))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            on_off_switch(
                "massage", "massage", _power_bob_massage_on, lambda c: c.massage_off(),
                card=CARD_MASSAGE, icon="mdi:vibrate", state_key=MASSAGE_ACTIVE,
                assumed_state=True,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            ControllerButtonSpec(
                "light_cycle", "Cycle under-bed light color", _press("light_color"),
                translation_key="light_cycle",
                icon="mdi:lightbulb-multiple",
                card=CardPlacement(CardSection.LIGHTING, CardRole.CYCLE),
                cancel_movement=False,
            ),
            *self._paired_accessories(),
        )


async def _power_bob_massage_on(controller: BedController) -> None:
    await require_controller(controller, PowerBobUltraController).massage_on()


_PAIRED_ACCESSORIES: Final[
    tuple[tuple[Action, str, str, CardPlacement, MotorCommandCallable], ...]
] = (
    ("massage_on", "Turn on massage", "catalog_massage", CARD_MASSAGE, _power_bob_massage_on),
    ("massage_off", "Turn off massage", "catalog_massage", CARD_MASSAGE, lambda c: c.massage_off()),
    ("light_on", "Turn on under-bed light", "catalog_light", CARD_LIGHTING, lambda c: c.lights_on()),
    ("light_off", "Turn off under-bed light", "catalog_light", CARD_LIGHTING, lambda c: c.lights_off()),
)


# Keep the published controller identity used by the Jerome C3 route.
QualifiedIFlexController = _IFlexController


def require_address_confirmation(ctx: BuildContext, bed_type: str) -> None:
    key = IFLEX_RECEIVER_KEYS[bed_type]
    if ctx.data.get(key) != ctx.coordinator.address.upper():
        raise BedNotConnectedError(key)


async def build_controller(ctx: BuildContext) -> RizeContempoIIIController:
    """An address without its own owner confirmation cannot start this route."""
    require_address_confirmation(ctx, BED_TYPE_RIZE_CONTEMPO_III)
    return RizeContempoIIIController(ctx.coordinator)


async def build_clarity_ii_controller(ctx: BuildContext) -> RizeClarityIIController:
    require_address_confirmation(ctx, RIZE_CLARITY_II.key)
    return RizeClarityIIController(ctx.coordinator)


async def build_jerome_c3_controller(ctx: BuildContext) -> _IFlexController:
    require_address_confirmation(ctx, JEROME_C3.key)
    return _IFlexController(ctx.coordinator, JEROME_C3)


async def build_ifit_transformer_controller(ctx: BuildContext) -> IfitTransformerController:
    require_address_confirmation(ctx, IFIT_TRANSFORMER.key)
    return IfitTransformerController(ctx.coordinator)


async def build_power_bob_ultra_controller(ctx: BuildContext) -> PowerBobUltraController:
    require_address_confirmation(ctx, POWER_BOB_ULTRA.key)
    return PowerBobUltraController(ctx.coordinator)
