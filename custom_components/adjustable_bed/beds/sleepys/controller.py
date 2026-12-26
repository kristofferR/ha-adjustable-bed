"""Sleepy's Elite bed controller implementations.

Reverse-engineered from MFRM Sleepy's Elite app v1.1.4 (com.okin.bedding.sleepy).

- BOX15: nine-byte E6 frames with a checksum on the FFE5 service (lumbar support)
- BOX24: seven-byte Okin N-frames on the 62741523 service (no lumbar), the
  service on which the app sends the same frames to its BOX3633
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from ...codec import okin_nframe
from ...const import KEESON_BASE_WRITE_CHAR_UUID, SLEEPYS_BOX24_WRITE_CHAR_UUID
from ...profiles import keeson as keeson_profiles
from ..base import ProfileExecution
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


class SleepysBox15Commands:
    """BOX15 protocol command values (SMI-decoded from blutter output).

    Nine-byte Keeson E6 frames (``profiles/keeson.py`` SLEEPYS_BOX15): the motor
    command is the key word's first byte, the preset bytes its second and fourth.
    """

    # Motor commands (byte 3) - SMI decoded (stored_value >> 1)
    STOP = 0x00
    HEAD_UP = 0x01
    HEAD_DOWN = 0x02
    FOOT_UP = 0x04
    FOOT_DOWN = 0x08
    # 0x10 and 0x20 are this box's head tilt.
    LUMBAR_UP = 0x40
    LUMBAR_DOWN = 0x80

    # Presets (byte 4 + byte 6 combinations) - SMI decoded
    FLAT_BYTE4 = 0x00
    FLAT_BYTE6 = 0x08
    ZERO_G_BYTE4 = 0x10
    ZERO_G_BYTE6 = 0x00


class SleepysBox24Commands:
    """BOX24's 32-bit key words, sent as Okin N-frames."""

    STOP = 0x00000000
    HEAD_UP = 0x00000001
    HEAD_DOWN = 0x00000002
    FOOT_UP = 0x00000004
    FOOT_DOWN = 0x00000008
    FLAT = 0x08000000
    ZERO_G = 0x00001000


class SleepysBox15Controller(ProfileExecution[keeson_profiles.KeesonProfile], RunningPosition):
    """Controller for Sleepy's Elite beds using BOX15 protocol.

    Protocol characteristics:
    - Service: 0000ffe5-0000-1000-8000-00805f9b34fb
    - Write characteristic: 0000ffe9-0000-1000-8000-00805f9b34fb
    - Command format: 9 bytes with checksum
      [0xE6, 0xFE, 0x16, motor_cmd, byte4, 0x00, byte6, 0x00, checksum]
    - Checksum: (~sum(bytes[0:8])) & 0xFF
    """

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        """Initialize the Sleepy's BOX15 controller."""
        super().__init__(coordinator)
        self.profile = keeson_profiles.SLEEPYS_BOX15
        keys = SleepysBox15Commands
        self.position_frames = frozenset({
            self._build_preset_command(keys.FLAT_BYTE4, keys.FLAT_BYTE6),
            self._build_preset_command(keys.ZERO_G_BYTE4, keys.ZERO_G_BYTE6),
        })
        self.motor_frames = frozenset(
            self._build_motor_command(key) for key in (
                keys.HEAD_UP, keys.HEAD_DOWN, keys.FOOT_UP, keys.FOOT_DOWN,
                keys.LUMBAR_UP, keys.LUMBAR_DOWN,
            )
        )
        _LOGGER.debug("SleepysBox15Controller initialized")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return KEESON_BASE_WRITE_CHAR_UUID

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        """Return True - BOX15 protocol supports lumbar motor."""
        return True

    @property
    def supports_stop_all(self) -> bool:
        """Return True - BOX15 supports explicit stop command."""
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return 0 - no memory presets available."""
        return 0

    @property
    def supports_memory_programming(self) -> bool:
        """Return False - no memory presets."""
        return False

    def _build_motor_command(self, motor_cmd: int) -> bytes:
        """Build a nine-byte E6 frame with the motor byte first."""
        return keeson_profiles.encode(self.profile, motor_cmd)

    def _build_preset_command(self, byte4: int, byte6: int) -> bytes:
        """Build a nine-byte E6 frame with the preset bytes at positions 4 and 6."""
        return keeson_profiles.encode(self.profile, byte4 << 8 | byte6 << 24)

    # BedController never calls this helper; only this family does, with its own command type.
    async def _move_with_stop(self, motor_cmd: int) -> None:  # ty: ignore[incompatible-method-override]
        """Execute a movement command and always send STOP at the end."""
        command = self._build_motor_command(motor_cmd)
        async with self.releasing(
            lambda: self.write_command(
                self._build_motor_command(SleepysBox15Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            pulse_count = self._coordinator.motor_pulse_count
            pulse_delay = self._coordinator.motor_pulse_delay_ms
            await self.write_command(command, repeat_count=pulse_count, repeat_delay_ms=pulse_delay)

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_with_stop(SleepysBox15Commands.HEAD_UP)

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_with_stop(SleepysBox15Commands.HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head movement."""
        await self.stop_all()

    async def move_back_up(self) -> None:
        """Move back up (same as head)."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Move back down (same as head)."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop back movement."""
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        """Move legs up (same as feet)."""
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        """Move legs down (same as feet)."""
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        """Stop legs movement."""
        await self.move_feet_stop()

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self._move_with_stop(SleepysBox15Commands.FOOT_UP)

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self._move_with_stop(SleepysBox15Commands.FOOT_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet movement."""
        await self.stop_all()

    # Lumbar control
    async def move_lumbar_up(self) -> None:
        """Move lumbar up."""
        await self._move_with_stop(SleepysBox15Commands.LUMBAR_UP)

    async def move_lumbar_down(self) -> None:
        """Move lumbar down."""
        await self._move_with_stop(SleepysBox15Commands.LUMBAR_DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar movement."""
        await self.stop_all()

    async def stop_all(self) -> None:
        """Interrupt a running preset, then release the key."""
        direction = self._build_motor_command(SleepysBox15Commands.HEAD_UP)
        release = self._build_motor_command(SleepysBox15Commands.STOP)
        await self._press_then_stop(
            lambda: self.write_command(direction, cancel_event=asyncio.Event()),
            lambda: self.write_command(release, cancel_event=asyncio.Event()),
            repeat=True,
            interval_s=0.1,
        )

    # Preset methods
    async def preset_flat(self) -> None:
        """Go to flat position."""
        command = self._build_preset_command(
            SleepysBox15Commands.FLAT_BYTE4,
            SleepysBox15Commands.FLAT_BYTE6,
        )
        async with self.releasing(
            lambda: self.write_command(
                self._build_motor_command(SleepysBox15Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            await self.write_command(command)

    async def preset_zero_g(self) -> None:
        """Go to zero gravity position."""
        command = self._build_preset_command(
            SleepysBox15Commands.ZERO_G_BYTE4,
            SleepysBox15Commands.ZERO_G_BYTE6,
        )
        async with self.releasing(
            lambda: self.write_command(
                self._build_motor_command(SleepysBox15Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            await self.write_command(command)

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset (not supported)."""
        _LOGGER.warning(
            "Sleepy's BOX15 beds don't support memory presets (requested: %d)", memory_num
        )

    async def program_memory(self, memory_num: int) -> None:
        """Program current position to memory (not supported)."""
        _LOGGER.warning(
            "Sleepy's BOX15 beds don't support programming memory presets (requested: %d)",
            memory_num,
        )


class SleepysBox24Controller(RunningPosition):
    """Controller for Sleepy's Elite beds using BOX24 protocol.

    Protocol characteristics:
    - Service: 62741523-52f9-8864-b1ab-3b3a8d65950b (OKIN 64-bit)
    - Write characteristic: 62741525-52f9-8864-b1ab-3b3a8d65950b
      (62741625 is the bed's own notify characteristic)
    - Command format: 7 bytes (no checksum), [0x05, 0x02, key word, 0x00]
    """

    position_frames = frozenset(
        okin_nframe.frame40(word) for word in (SleepysBox24Commands.FLAT, SleepysBox24Commands.ZERO_G)
    )
    motor_frames = frozenset(
        okin_nframe.frame40(word)
        for word in (
            SleepysBox24Commands.HEAD_UP,
            SleepysBox24Commands.HEAD_DOWN,
            SleepysBox24Commands.FOOT_UP,
            SleepysBox24Commands.FOOT_DOWN,
        )
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        """Initialize the Sleepy's BOX24 controller."""
        super().__init__(coordinator)
        _LOGGER.debug("SleepysBox24Controller initialized")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return SLEEPYS_BOX24_WRITE_CHAR_UUID

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        """Return False - BOX24 protocol does not support lumbar motor."""
        return False

    @property
    def supports_stop_all(self) -> bool:
        """Return True - BOX24 supports explicit stop command."""
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return 0 - no memory presets available."""
        return 0

    @property
    def supports_memory_programming(self) -> bool:
        """Return False - no memory presets."""
        return False

    def _build_command(self, motor_cmd: int) -> bytes:
        """Build a seven-byte N-frame from a key word."""
        return okin_nframe.frame40(motor_cmd)

    # BedController never calls this helper; only this family does, with its own command type.
    async def _move_with_stop(self, motor_cmd: int) -> None:  # ty: ignore[incompatible-method-override]
        """Execute a movement command and always send STOP at the end."""
        command = self._build_command(motor_cmd)
        async with self.releasing(
            lambda: self.write_command(
                self._build_command(SleepysBox24Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            pulse_count = self._coordinator.motor_pulse_count
            pulse_delay = self._coordinator.motor_pulse_delay_ms
            await self.write_command(command, repeat_count=pulse_count, repeat_delay_ms=pulse_delay)

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_with_stop(SleepysBox24Commands.HEAD_UP)

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_with_stop(SleepysBox24Commands.HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head movement."""
        await self.stop_all()

    async def move_back_up(self) -> None:
        """Move back up (same as head)."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Move back down (same as head)."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop back movement."""
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        """Move legs up (same as feet)."""
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        """Move legs down (same as feet)."""
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        """Stop legs movement."""
        await self.move_feet_stop()

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self._move_with_stop(SleepysBox24Commands.FOOT_UP)

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self._move_with_stop(SleepysBox24Commands.FOOT_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet movement."""
        await self.stop_all()

    async def stop_all(self) -> None:
        """Stop all movement.

        The app's STOP only lets a key go, which ends no preset the box runs by itself.
        """

        def send(motor_cmd: int) -> Callable[[], Awaitable[None]]:
            return lambda: self.write_command(
                self._build_command(motor_cmd), cancel_event=asyncio.Event()
            )

        await self._press_then_stop(
            send(SleepysBox24Commands.HEAD_UP), send(SleepysBox24Commands.STOP)
        )

    # Preset methods
    async def preset_flat(self) -> None:
        """Go to flat position."""
        async with self.releasing(
            lambda: self.write_command(
                self._build_command(SleepysBox24Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            await self.write_command(self._build_command(SleepysBox24Commands.FLAT))

    async def preset_zero_g(self) -> None:
        """Go to zero gravity position."""
        async with self.releasing(
            lambda: self.write_command(
                self._build_command(SleepysBox24Commands.STOP), cancel_event=asyncio.Event()
            )
        ):
            await self.write_command(self._build_command(SleepysBox24Commands.ZERO_G))

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset (not supported)."""
        _LOGGER.warning(
            "Sleepy's BOX24 beds don't support memory presets (requested: %d)", memory_num
        )

    async def program_memory(self, memory_num: int) -> None:
        """Program current position to memory (not supported)."""
        _LOGGER.warning(
            "Sleepy's BOX24 beds don't support programming memory presets (requested: %d)",
            memory_num,
        )
