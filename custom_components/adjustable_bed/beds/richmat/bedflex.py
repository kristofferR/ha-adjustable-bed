"""BedFlex: one frame for each press, over the Richmat 6E codec."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from ...errors import BedNotConnectedError, failed
from ...profiles.bedflex import PROFILE, WRITE_UUID
from ...profiles.richmat import Button
from ...profiles.richmat_stop import StopKeys
from ..base import require_controller
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from .controller import RichmatProfileController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


class BedflexController(RichmatProfileController):
    """The app's nine keys. It reads nothing back from the bed."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, PROFILE, char_uuid=WRITE_UUID)

    async def async_on_connect(self, session: ControllerSession) -> None:
        if (client := session.client) is None:
            raise BedNotConnectedError
        writer = client.services.get_characteristic(WRITE_UUID)
        if writer is None or not {"write", "write-without-response"}.intersection(
            writer.properties
        ):
            raise failed("bedflex_gatt")
        # The app always asks for a response.
        self._write_with_response = "write" in writer.properties
        await super().async_on_connect(session)

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        # A motor key is one frame, and the app sends nothing to release it.
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # One press is one frame. A Stop on release would undo it with a Head up
        # while a position may still run.
        return tuple(replace(spec, single_press=True) for spec in super().motor_control_specs)

    async def _move(self, button: Button) -> None:
        await self._send(button)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return (1, 0)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        # The app never repeats a key, so no interval is known.
        raise self.not_supported("timed movement")

    @property
    def stop_keys(self) -> StopKeys | None:
        if (keys := super().stop_keys) is None:
            return None
        return replace(
            keys,
            # Nothing in the app rules out that its zero gravity key also moves the bed.
            positions=keys.positions | {self._code("save_zero_g")},
            # A motor key is a single frame the box can miss, so a position may run on after it.
            motors=frozenset(),
        )

    # The app has no massage, and False is what ``supports_massage`` already answers.
    supports_massage_toggle_control = RichmatProfileController.supports_massage
    supports_head_massage_toggle_control = RichmatProfileController.supports_massage
    supports_foot_massage_toggle_control = RichmatProfileController.supports_massage
    supports_massage_mode_step_control = RichmatProfileController.supports_massage

    @property
    def supports_memory_programming(self) -> bool:
        return False

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported(f"saving memory {memory_num}")

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        await super().preset_memory(memory_num)

    async def save_zero_g(self) -> None:
        await self._send("save_zero_g")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            save_button(
                "bedflex_save_zero_g",
                "Save zero gravity",
                lambda ctrl: require_controller(ctrl, BedflexController).save_zero_g(),
                enforce_confirmation=True,
            ),
        )
