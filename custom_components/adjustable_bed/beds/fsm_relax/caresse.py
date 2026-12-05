"""Caresse's keyboard on the shared Limoss DD session."""

from __future__ import annotations

import asyncio
from functools import partial
from itertools import count
from typing import TYPE_CHECKING

from ...app_session import app_session
from ...card import CARD_HIDDEN
from ...codec import limoss as codec
from ...const import (
    CONF_FSM_RELAX_MEMORY_NAMES,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_PRODUCT_TYPE,
    CONF_REVERSE_MOTORS,
)
from ...errors import BedNotConnectedError, invalid
from ...profiles.limoss import CARESSE, CARESSE_CONTROLS
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, ControllerHoldSpec
from .controller import FsmRelaxController, FsmRelaxSetup
from .state import FsmRelaxSession, validate_names

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_COUNTER = count()
_RELEASE = "caresse_release"


async def _press(key: str, controller: BedController) -> None:
    bed = require_controller(controller, CaresseController)
    await bed.hold_control(key, bed._default_hold_ms())


async def _calibrate(controller: BedController) -> None:
    await require_controller(controller, CaresseController).calibrate(confirmed=True)


class CaresseController(FsmRelaxController):
    profile = CARESSE
    _release_after_empty_hold = False
    _calibrating = False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @staticmethod
    def _control_key(opcode: int) -> str:
        return CARESSE_CONTROLS[opcode][0]

    def _motor_label(self, opcode: int, label: str) -> str:
        direction = "up" if opcode % 2 == 0 else "down"
        if self.setup.layout == "chair":
            if opcode in (0x12, 0x13):
                return f"Footrest {direction}"
            if opcode in (0x22, 0x23):
                return f"Chair back {direction}"
        if self.key_count == 2 and opcode in (0x12, 0x13):
            return f"Whole bed {direction}"
        return label

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        controls = []
        for opcode in self.action_opcodes:
            key, label = CARESSE_CONTROLS[opcode]
            kind = Kind.MOTOR
            if opcode == codec.LIGHT:
                kind = Kind.LIGHT
            elif opcode in codec.MASSAGE_ZONES:
                kind = Kind.MASSAGE
            controls.append(catalog_button(
                f"caresse_{key}", self._motor_label(opcode, label), partial(_press, key),
                kind=kind, hold=ControllerHoldSpec(key, release_button_key=_RELEASE),
            ))
        if self.memory_slot_count:
            controls.append(ControllerButtonSpec(
                "caresse_calibrate", "Calibrate the bed", _calibrate,
                translation_key="catalog_action", translation_placeholders={"action": "Calibrate the bed"},
                requires_confirmation=True, enforce_confirmation=True,
            ))
        if controls:
            controls.append(ControllerButtonSpec(
                _RELEASE, "Release held control", lambda ctrl: ctrl.stop_all(),
                translation_key="aminach_release", release_only=True, card=CARD_HIDDEN,
            ))
        return unique_buttons(controls)

    def _remember_capabilities(self, body: bytes) -> None:
        self._coordinator.remember_limoss_keyboard_capabilities(body)

    def _role(self) -> BleakGATTCharacteristic:
        role = super()._role()
        if "write-without-response" not in role.properties or "notify" not in role.properties:
            raise BedNotConnectedError("bed_missing_service")
        return role

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _encode(self, command: bytes) -> bytes:
        return codec.frame(command, next(_COUNTER))

    async def _write_frame(
        self, client: BleakClient, role: BleakGATTCharacteristic, command: bytes,
        event: asyncio.Event,
    ) -> None:
        generation = self._generation
        opcode = command[0]
        is_calibration = opcode == codec.CALIBRATE

        def admit() -> None:
            if not self._subscribed or self._generation != generation:
                raise BedNotConnectedError()
            if is_calibration and self._calibrating:
                raise self.not_supported("calibration")

        def mark_calibration_submitted() -> None:
            self._calibrating = True

        await self._write_gatt_with_retry(
            role.uuid, command, command_factory=lambda: self._encode(command), before_write=admit,
            characteristic=role, expected_client=client, cancel_event=event, response=False,
            track_command_write=opcode not in (
                codec.QUERY_CAPABILITIES, codec.QUERY_HARDWARE, codec.QUERY_SOFTWARE,
            ),
            settle_write=True,
            on_submit=mark_calibration_submitted if is_calibration else None,
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await super().hold_control(control, self.leased_hold_ms(duration_ms))

    async def stop_all(self) -> None:
        if not CONTROLLER_GESTURE_RELEASE.get():
            await super().stop_all()

    async def turn_off_features(self, light: bool, massage: bool) -> None:
        if self.setup.layout != "bed" or not self._live_capabilities:
            raise BedNotConnectedError()
        for before, kept, opcode in (
            (self.setup.light_enabled, light, codec.LIGHT_OFF),
            (self.setup.massage_enabled, massage, codec.MASSAGE_OFF),
        ):
            if before and not kept:
                await asyncio.sleep(self._tick_ms / 1000)
                await self.write_command(
                    codec.body(opcode), repeat_count=self.profile.feature_off_frames,
                )

    async def calibrate(self, *, confirmed: bool) -> None:
        if confirmed is not True:
            raise invalid("confirmation_required", action="calibrate the bed")
        if not self.memory_slot_count:
            raise self.not_supported("calibration")
        if not self._live_capabilities:
            raise BedNotConnectedError()
        await super().calibrate(confirmed=True)

    def _accept_body(self, body: bytes) -> None:
        super()._accept_body(body)
        if body[0] == codec.CALIBRATE:
            self._calibrating = False

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._calibrating = False


async def build_controller(ctx: BuildContext) -> CaresseController:
    coordinator = ctx.coordinator
    data = {**ctx.data, **coordinator.entry.options}
    reversals = tuple(data.get(key, False) for key in CONF_REVERSE_MOTORS)
    return CaresseController(
        coordinator,
        setup=FsmRelaxSetup(
            data.get(CONF_PRODUCT_TYPE, "bed"),
            data.get(CONF_HAS_LIGHT, False),
            data.get(CONF_HAS_MASSAGE, False),
            (reversals[0], reversals[1], reversals[2], reversals[3]),
        ),
        session=app_session(coordinator.hass, coordinator.address, (CARESSE.key,), FsmRelaxSession),
        names=validate_names(data.get(CONF_FSM_RELAX_MEMORY_NAMES, [""] * 8)),
    )
