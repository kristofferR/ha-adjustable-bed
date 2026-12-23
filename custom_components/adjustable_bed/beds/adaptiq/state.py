"""Values read from one mattress. Assignments are separate app preferences."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from ...codec import adaptiq as wire
from ...controller_state import StateKey, StateUpdate
from ...profiles.adaptiq import MODES
from ...state_keys import MASSAGE_TIMER_MINUTES

TARGET: Final = {
    uuid: StateKey[float | None](f"adaptiq_zone_{i}") for i, uuid in enumerate(wire.TARGET, 1)
}
CURRENT: Final = {
    uuid: StateKey[float | None](f"adaptiq_current_{i}") for i, uuid in enumerate(wire.CURRENT, 1)
}
ACTIVE: Final = StateKey[bool | None]("adaptiq_adjusting")
MODE: Final = StateKey[str | None]("adaptiq_relaxation")
INTENSITY: Final = StateKey[float | None]("adaptiq_intensity")
PROGRESS: Final = StateKey[float | None]("adaptiq_progress")
REMAINING: Final = StateKey[int | None]("adaptiq_remaining")
DETECTION: Final = StateKey[bool | None]("adaptiq_detection")
FIRMWARE: Final = StateKey[str | None]("adaptiq_firmware")
SLOTS: Final = {
    uuid: StateKey[str | None](f"adaptiq_{name}_firmness") for name, uuid in wire.SLOTS.items()
}
FLAGS: Final = {
    uuid: tuple(StateKey[bool | None](f"adaptiq_{label}") for label in names)
    for uuid, names in wire.FLAGS.items()
}


@dataclass(slots=True)
class Feedback:
    mode: int | None = None
    minutes: int | None = None
    progress: float | None = None
    detection: bool | None = None
    serial: str | None = None
    result: int | None = None
    flags: dict[str, int] = field(default_factory=dict)

    def decode(self, uuid: str, data: bytes) -> tuple[StateUpdate, ...]:
        value = wire.read(uuid, data)
        if isinstance(value, bool):
            if uuid == wire.ACTIVE:
                return (ACTIVE(value),)
            self.detection = value
            return (DETECTION(value),)
        if isinstance(value, str):
            if uuid == wire.SERIAL:
                self.serial = value
                return ()
            return (FIRMWARE(value),)
        if isinstance(value, tuple):
            return (SLOTS[uuid](", ".join(f"{level:.6g}" for level in value)),)
        if isinstance(value, int):
            if uuid == wire.RESULT:
                self.result = value
                return ()
            if uuid in FLAGS:
                self.flags[uuid] = value
                return tuple(key(bool(value & (1 << i))) for i, key in enumerate(FLAGS[uuid]))
            if uuid == wire.MODE:
                self.mode = value
                return (MODE(MODES[value] if 0 < value < len(MODES) else "off"),)
            self.minutes = 5 if 0 <= value <= 300000 else 10 if 300000 < value <= 600000 else 15
            return (MASSAGE_TIMER_MINUTES(self.minutes), *self.remaining())
        if isinstance(value, float):
            if uuid == wire.PROGRESS:
                self.progress = value
                return (PROGRESS(value), *self.remaining())
            key = INTENSITY if uuid == wire.INTENSITY else TARGET.get(uuid) or CURRENT[uuid]
            return (key(round(value, 7)),)
        return ()

    def remaining(self) -> tuple[StateUpdate, ...]:
        if self.progress is None or self.minutes is None:
            return ()
        ms = self.minutes * 60000
        return (REMAINING(int((ms - self.progress * ms) / 60000)),)
