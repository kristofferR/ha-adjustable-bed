"""Diamond Mattress bases: the app's two layouts over the Richmat 6E codec."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...card import memory_card
from ...const import CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles.diamond_mattress import MEMORY_SAVE_LAYOUTS, PROFILES, WRITE_UUID
from ..entity_specs import ControllerButtonSpec
from .controller import RichmatProfileController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


class DiamondMattressController(RichmatProfileController):
    """The layout the user picked. The app reads nothing back from the base."""

    tap_repeat_s = 0.15

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        layout = str(coordinator.entry.data.get(CONF_PRODUCT_TYPE))
        if layout not in PROFILES:
            raise invalid("diamond_mattress_layout_required")
        super().__init__(coordinator, PROFILES[layout], char_uuid=WRITE_UUID)
        self._layout = layout

    async def async_on_connect(self, session: ControllerSession) -> None:
        if (client := session.client) is None:
            raise BedNotConnectedError
        writer = client.services.get_characteristic(WRITE_UUID)
        if writer is None or not {"write", "write-without-response"}.intersection(
            writer.properties
        ):
            raise failed("diamond_mattress_gatt")
        # The app keeps Android's default, which prefers writes without a response.
        self._write_with_response = "write-without-response" not in writer.properties
        await super().async_on_connect(session)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"layout": self._layout}

    @property
    def supports_single_address_pairing(self) -> bool:
        # The app gives each side its own receiver.
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        # Releasing a motor button only ends the refresh.
        return True

    def motor_pulse_settings(self) -> tuple[int, int]:
        count, delay = super().motor_pulse_settings()
        return count, self.profile.motor_repeat_ms or delay

    @property
    def supports_massage(self) -> bool:
        return "massage_mode" in (self.profile.codes or {})

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_toggle_control(self) -> bool:
        # Head and foot massage have a button each, and none is for both.
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_memory_programming(self) -> bool:
        return self._layout in MEMORY_SAVE_LAYOUTS

    # The app saves only after a long press, so a save here asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        if not self.supports_memory_programming:
            return frozenset()
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda c: c.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                confirmed_press_fn=lambda c: c.program_memory_confirmed(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
                icon="mdi:content-save",
                card=memory_card(slot, save=True),
            )

        return tuple(save(slot) for slot in sorted(self.memory_slots_programmed_by_presets))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.supports_memory_programming or not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"saving memory {memory_num}")
        await super().program_memory(memory_num)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        await super().preset_memory(memory_num)
