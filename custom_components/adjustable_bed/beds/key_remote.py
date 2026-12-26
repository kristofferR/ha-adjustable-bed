"""The iFLEX Remote and Power Bob Plus apps over the LowRider key frame."""

from __future__ import annotations

import logging
from collections.abc import Collection
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..card import CARD_HIDDEN
from ..codec import lowrider as codec
from ..errors import BedNotConnectedError
from ..profiles import kingtronic, lowrider
from ..profiles.kingtronic import KINGTRONIC
from ..profiles.lowrider import KeyRemote
from ..profiles.power_bob_plus import POWER_BOB_PLUS
from .base import BedController, require_controller
from .catalog_buttons import massage_button
from .entity_specs import ControllerButtonSpec, ControllerHoldSpec
from .lowrider import KeyFrameController, require_peer, require_writable, resolve_writer

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

# Standard buttons that are not named after their control.
_BUTTON_CONTROLS: Final = {"toggle_light": "light", "massage_all_off": "massage_off"}
_MASSAGE_BUTTONS: Final = {
    "massage_full_body": "Full body massage",
    "massage_wave_1": "Massage wave 1",
    "massage_wave_2": "Massage wave 2",
    "massage_wave_3": "Massage wave 3",
}


def resolve_roles(
    client: BleakClient, address: str
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """The iFLEX Remote app's notify and write roles, by position in service FF02."""
    error = f"{KINGTRONIC.key}_receiver"
    require_peer(client, address, error)
    chars: list[BleakGATTCharacteristic] = []
    for service in client.services:
        if service.uuid.lower() == kingtronic.CONTROL_SERVICE:
            chars = sorted(service.characteristics, key=lambda char: char.handle)
            break
    writer = chars[kingtronic.WRITE_INDEX] if len(chars) > kingtronic.WRITE_INDEX else None
    writer = require_writable(writer, error)
    return chars[kingtronic.NOTIFY_INDEX], writer


def check_receiver(
    bed_type: str, client: BleakClient, address: str, names: Collection[str]
) -> None:
    """Setup's check of the name and control channel one of this codec's apps needs."""
    if bed_type == KINGTRONIC.key:
        names = [name for name in names if kingtronic.NAME_FRAGMENT in name]
    if not names:  # The other apps list any named receiver.
        raise BedNotConnectedError(f"{bed_type}_receiver")
    if bed_type == KINGTRONIC.key:
        resolve_roles(client, address)
    else:
        resolve_writer(client, address, f"{bed_type}_receiver")


class KeyRemoteController(KeyFrameController):
    """Every button of the app is one press, with the release its profile lists."""

    def __init__(self, coordinator: AdjustableBedCoordinator, remote: KeyRemote) -> None:
        super().__init__(coordinator)
        self.remote = remote
        self.axes = remote.axes
        self.write_gap_ms = remote.write_gap_ms
        self.holds = {name: press for name, press in remote.controls.items() if press.releases}

    def _moves(self, control: str) -> bool:
        return control != "light" and not control.startswith("massage_")

    async def _press(self, control: str) -> None:
        if control in self.holds:
            await self.hold_control(control, lowrider.TAP_MS)
            return
        if self._moves(control):
            self._require_released()
        await self._send(
            self._live(), self.remote.controls[control].press, self._coordinator.cancel_command
        )

    def _hold_spec(self, control: str) -> ControllerHoldSpec | None:
        if self.remote.card_holds and control in self.holds:
            return ControllerHoldSpec(control)
        return None

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return self._hold_spec(_BUTTON_CONTROLS.get(key, key.removeprefix("preset_")))

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_incline(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self._press("flat")

    async def preset_zero_g(self) -> None:
        await self._press("zero_g")

    async def preset_incline(self) -> None:
        await self._press("incline")

    async def massage_head_up(self) -> None:
        await self._press("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._press("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._press("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._press("massage_foot_down")

    async def massage_off(self) -> None:
        await self._press("massage_off")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def button(control: str, label: str) -> ControllerButtonSpec:
            async def press(controller: BedController) -> None:
                await require_controller(controller, KeyRemoteController)._press(control)

            return massage_button(control, label, press, hold=self._hold_spec(control))

        async def cancel_hold(_: BedController) -> None:
            """The entity ends the hold, which then sends its own release."""

        return (
            # A pair's Both row has no cover to stop, so its arrows need this.
            ControllerButtonSpec(
                "release_held_control",
                "Release held control",
                cancel_hold,
                translation_key="release_held_control",
                release_only=True,
                card=CARD_HIDDEN,
            ),
            *(button(control, label) for control, label in _MASSAGE_BUTTONS.items()),
        )


class PowerBobPlusController(KeyRemoteController):
    """Head and foot lifts, single-click presets and massage on the C002 writer."""

    position_frames = frozenset(
        codec.frame(POWER_BOB_PLUS.controls[name].press)
        for name in ("flat", "zero_g", "incline")
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, POWER_BOB_PLUS)

    def _resolve_writer(self, client: BleakClient, address: str) -> BleakGATTCharacteristic:
        return resolve_writer(client, address, f"{self.remote.key}_receiver")


class KingtronicController(KeyRemoteController):
    """The iFLEX Remote app: every button is held, and roles go by position."""

    position_frames = frozenset(
        codec.frame(KINGTRONIC.controls[name].press)
        for name in ("flat", "zero_g", "incline", "lounge")
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, KINGTRONIC)

    @property
    def control_characteristic_uuid(self) -> str:
        # The app never checks this UUID, so only the live link can tell it.
        link = self._link
        return link.writer.uuid if link is not None else super().control_characteristic_uuid

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_light_toggle_control(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False  # The app does not show what its light button steps through.

    async def preset_lounge(self) -> None:
        await self._press("lounge")

    async def lights_toggle(self) -> None:
        await self._press("light")

    def _resolve_writer(self, client: BleakClient, address: str) -> BleakGATTCharacteristic:
        return resolve_roles(client, address)[1]

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        link = self._live()
        notifier, _ = resolve_roles(link.client, session.address)
        if not {"notify", "indicate"}.intersection(notifier.properties):
            return
        try:
            # The app subscribes but reads nothing from the frames.
            await link.client.start_notify(
                notifier,
                lambda _char, data: self.forward_raw_notification(notifier.uuid, bytes(data)),
            )
        except BleakError:
            # Its buttons do not wait for this either.
            _LOGGER.debug("Could not subscribe to the iFLEX Remote receiver", exc_info=True)
        if self._live() is not link:
            raise BedNotConnectedError
