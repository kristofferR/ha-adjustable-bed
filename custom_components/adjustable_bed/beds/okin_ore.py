"""OKIN ORE (OREBedBleProtocol) bed controller implementation.

Legacy protocol implementation. The accepted com.ore.bedding.glideawaymontion
1.0.3 artifact uses a different protocol; see beds/glideaway_motion/controller.py.

This controller handles beds that use the OREBedBleProtocol A5 5A packet format,
such as ORE/OKIN beds with service UUID 00001000-0000-1000-8000-00805f9b34fb.
The current Dynasty Bases and INNOVA apps use the E5 FE 16 Keeson frame instead;
see beds/ore_comfort_bed.py and beds/innova.py.

Frames come from ``codec/okin_ore.py``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from ..codec import okin_ore as codec
from ..const import OKIN_ORE_WRITE_CHAR_UUID
from .base import BedController

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


class OkinOreCommands:
    """OKIN ORE protocol command constants.

    Commands are 16-bit values that get encoded into the A5 5A packet format.
    Values extracted from OREBedBleProtocol.java in the APK.
    """

    # Motor movement (0x2000 series), named after the apps' screens. A bed with two
    # motors has head (its back section) and foot; a third is the head tilt. The
    # protocol class calls that one BACK, but no app shows it as the back.
    CMD_STOP = 0x2000  # 8192
    CMD_HEAD_UP = 0x2001  # 8193
    CMD_HEAD_DOWN = 0x2002  # 8194
    CMD_FOOT_UP = 0x2003  # 8195
    CMD_FOOT_DOWN = 0x2004  # 8196
    CMD_HEAD_TILT_UP = 0x2005  # 8197
    CMD_HEAD_TILT_DOWN = 0x2006  # 8198
    CMD_LUMBAR_UP = 0x2007  # 8199
    CMD_LUMBAR_DOWN = 0x2008  # 8200
    CMD_ALL_UP = 0x200B  # 8203
    CMD_ALL_DOWN = 0x200C  # 8204

    # Massage intensity step (0x2020/0x2030 series)
    CMD_HEAD_MASSAGE_UP = 0x2020  # 8224 - increase head massage intensity
    CMD_HEAD_MASSAGE_DOWN = 0x2021  # 8225 - decrease head massage intensity
    CMD_FOOT_MASSAGE_UP = 0x2030  # 8240 - increase foot massage intensity
    CMD_FOOT_MASSAGE_DOWN = 0x2031  # 8241 - decrease foot massage intensity

    # Preset positions (0x2060 series)
    CMD_ZERO_G = 0x2060  # 8288
    CMD_LOUNGE = 0x2061  # 8289
    CMD_TV = 0x2062  # 8290
    CMD_ANTI_SNORE = 0x2063  # 8291
    CMD_MEMORY_1 = 0x2064  # 8292
    CMD_MEMORY_2 = 0x2065  # 8293
    CMD_FLAT = 0x2066  # 8294

    # Wave pattern controls (0x2070 series)
    CMD_WAVE_PLUS = 0x2070  # Increase wave speed
    CMD_WAVE_MINUS = 0x2071  # Decrease wave speed

    # Light and massage controls (0x2080 series)
    CMD_LIGHT_TOGGLE = 0x2080  # 8320
    CMD_MASSAGE_ON_OFF = 0x2081  # 8321 - toggle massage on/off
    CMD_MASSAGE_TIMER = 0x2082  # 8322 - cycle through timer options
    CMD_WAVE = 0x2083  # Cycle through wave patterns
    CMD_HEAD_INTENSITY = 0x2084  # Set head intensity directly (param: 1-3)
    CMD_FOOT_INTENSITY = 0x2085  # Set foot intensity directly (param: 1-3)
    CMD_INTENSITY = 0x2086  # Set overall intensity directly (param: 1-3)

    # Combined intensity step controls (0x2090 series)
    CMD_INTENSITY_PLUS = 0x2096  # Step overall intensity up
    CMD_INTENSITY_MINUS = 0x2097  # Step overall intensity down


class OkinOreController(BedController):
    """Controller for OKIN ORE protocol beds.

    These beds use the A5 5A packet format with checksum over
    the unique 00001000 service UUID.
    """

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        """Initialize the OKIN ORE controller."""
        super().__init__(coordinator)
        self._head_massage: int = 0
        self._foot_massage: int = 0
        _LOGGER.debug("OkinOreController initialized")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return OKIN_ORE_WRITE_CHAR_UUID

    # Capability properties
    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        """Return True - ORE beds support Memory 1 and Memory 2."""
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return 2 - ORE beds support Memory 1 and Memory 2."""
        return 2

    @property
    def has_lumbar_support(self) -> bool:
        return True

    @property
    def supports_lights(self) -> bool:
        """Return True - ORE beds support under-bed lighting."""
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return False - ORE beds only have toggle, no discrete on/off."""
        return False

    @property
    def supports_stop_all(self) -> bool:
        """Return True - ORE beds have a dedicated STOP command."""
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        """Return True - ORE beds support step up/down intensity control."""
        return True

    @property
    def massage_intensity_max(self) -> int:
        """Return max massage intensity (3 levels)."""
        return 3

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write a command to the bed."""
        if cancel_event is not None and cancel_event.is_set():
            _LOGGER.debug("Skipping ORE write because cancel_event is already set")
            return

        await self._write_gatt_with_retry(
            OKIN_ORE_WRITE_CHAR_UUID,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=True,
        )

    # BedController never calls this helper; only this family does, with its own command type.
    async def _move_with_stop(self, cmd_value: int) -> None:  # ty: ignore[incompatible-method-override]
        """Execute a movement command and always send STOP at the end."""
        async with self.releasing(
            lambda: self.write_command(
                codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
            )
        ):
            pulse_count = self._coordinator.motor_pulse_count
            pulse_delay = self._coordinator.motor_pulse_delay_ms
            await self.write_command(
                codec.frame(cmd_value),
                repeat_count=pulse_count,
                repeat_delay_ms=pulse_delay,
            )

    # BedController never calls this helper; only this family does, with its own command type.
    async def _preset_with_stop(self, command: bytes) -> None:  # ty: ignore[incompatible-method-override]
        """Execute a preset command and always send STOP at the end."""
        async with self.releasing(
            lambda: self.write_command(
                codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
            )
        ):
            pulse_count = self._coordinator.motor_pulse_count
            pulse_delay = self._coordinator.motor_pulse_delay_ms
            await self.write_command(
                command,
                repeat_count=pulse_count,
                repeat_delay_ms=pulse_delay,
            )

    # Motor control methods
    @property
    def motor_translation_keys(self) -> dict[str, str]:
        return {"head": "head_tilt"}

    async def move_head_up(self) -> None:
        """Tilt the head section up."""
        await self._move_with_stop(OkinOreCommands.CMD_HEAD_TILT_UP)

    async def move_head_down(self) -> None:
        """Tilt the head section down."""
        await self._move_with_stop(OkinOreCommands.CMD_HEAD_TILT_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head movement."""
        await self.write_command(
            codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
        )

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self._move_with_stop(OkinOreCommands.CMD_FOOT_UP)

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self._move_with_stop(OkinOreCommands.CMD_FOOT_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet movement."""
        await self.write_command(
            codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
        )

    async def move_back_up(self) -> None:
        """Move back up."""
        await self._move_with_stop(OkinOreCommands.CMD_HEAD_UP)

    async def move_back_down(self) -> None:
        """Move back down."""
        await self._move_with_stop(OkinOreCommands.CMD_HEAD_DOWN)

    async def move_back_stop(self) -> None:
        """Stop back movement."""
        await self.write_command(
            codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
        )

    async def move_legs_up(self) -> None:
        """Move legs up (alias for feet)."""
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        """Move legs down (alias for feet)."""
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        """Stop legs movement."""
        await self.move_feet_stop()

    async def move_lumbar_up(self) -> None:
        """Move lumbar up."""
        await self._move_with_stop(OkinOreCommands.CMD_LUMBAR_UP)

    async def move_lumbar_down(self) -> None:
        """Move lumbar down."""
        await self._move_with_stop(OkinOreCommands.CMD_LUMBAR_DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar movement."""
        await self.write_command(
            codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
        )

    async def stop_all(self) -> None:
        """Stop all movement."""
        await self.write_command(
            codec.frame(OkinOreCommands.CMD_STOP), cancel_event=asyncio.Event()
        )

    # Preset positions
    async def preset_flat(self) -> None:
        """Go to flat position."""
        await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_FLAT))

    async def preset_zero_g(self) -> None:
        """Go to zero-G position."""
        await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_ZERO_G))

    async def preset_anti_snore(self) -> None:
        """Go to anti-snore position."""
        await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_ANTI_SNORE))

    async def preset_lounge(self) -> None:
        """Go to lounge position."""
        await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_LOUNGE))

    async def preset_tv(self) -> None:
        """Go to TV position."""
        await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_TV))

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory position."""
        if memory_num == 1:
            await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_MEMORY_1))
        elif memory_num == 2:
            await self._preset_with_stop(codec.frame(OkinOreCommands.CMD_MEMORY_2))
        else:
            raise self.not_supported(f"memory preset {memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        """Program memory position (not supported)."""
        raise self.not_supported("saving memory presets")

    # Light controls
    async def lights_on(self) -> None:
        """Turn lights on (toggle)."""
        await self.lights_toggle()

    async def lights_off(self) -> None:
        """Turn lights off (toggle)."""
        await self.lights_toggle()

    async def lights_toggle(self) -> None:
        """Toggle under-bed lights."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_LIGHT_TOGGLE))

    # Massage controls
    async def massage_toggle(self) -> None:
        """Toggle massage on/off."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_MASSAGE_ON_OFF))

    async def massage_on(self) -> None:
        """Turn massage on."""
        await self.massage_toggle()

    async def massage_off(self) -> None:
        """Turn massage off."""
        await self.massage_toggle()

    async def massage_head_up(self) -> None:
        """Increase head massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_HEAD_MASSAGE_UP))
        self._head_massage = min(10, self._head_massage + 1)

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_HEAD_MASSAGE_DOWN))
        self._head_massage = max(0, self._head_massage - 1)

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_FOOT_MASSAGE_UP))
        self._foot_massage = min(10, self._foot_massage + 1)

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_FOOT_MASSAGE_DOWN))
        self._foot_massage = max(0, self._foot_massage - 1)

    async def massage_intensity_up(self) -> None:
        """Increase overall massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_INTENSITY_PLUS))

    async def massage_intensity_down(self) -> None:
        """Decrease overall massage intensity."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_INTENSITY_MINUS))

    async def massage_mode_step(self) -> None:
        """Step through massage timer options."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_MASSAGE_TIMER))

    async def massage_wave_toggle(self) -> None:
        """Cycle through wave massage patterns."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_WAVE))

    async def massage_wave_speed_up(self) -> None:
        """Increase wave massage speed."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_WAVE_PLUS))

    async def massage_wave_speed_down(self) -> None:
        """Decrease wave massage speed."""
        await self.write_command(codec.frame(OkinOreCommands.CMD_WAVE_MINUS))

    async def massage_head_toggle(self) -> None:
        """Toggle head massage."""
        if self._head_massage > 0:
            while self._head_massage > 0:
                previous_level = self._head_massage
                await self.massage_head_down()
                if self._head_massage >= previous_level:
                    _LOGGER.debug(
                        "Head massage level did not decrease during toggle stop (%d)",
                        self._head_massage,
                    )
                    break
        else:
            await self.massage_head_up()

    async def massage_foot_toggle(self) -> None:
        """Toggle foot massage."""
        if self._foot_massage > 0:
            while self._foot_massage > 0:
                previous_level = self._foot_massage
                await self.massage_foot_down()
                if self._foot_massage >= previous_level:
                    _LOGGER.debug(
                        "Foot massage level did not decrease during toggle stop (%d)",
                        self._foot_massage,
                    )
                    break
        else:
            await self.massage_foot_up()
