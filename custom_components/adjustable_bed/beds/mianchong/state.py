"""What the Mianchong Sleep products report."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey
from ...profiles import mianchong as app

FIRMWARE: Final = StateKey[str | None]("mianchong_firmware")

# Bed base
ACTIVITY: Final = StateKey[str | None]("mianchong_activity")
ANTI_SNORE: Final = StateKey[bool | None]("mianchong_anti_snore")
SLEEP_PROGRAM: Final = StateKey[bool | None]("mianchong_sleep_program")
ALARMS: Final = StateKey[int | None]("mianchong_alarms")
HEART_RATE: Final = StateKey[int | None]("mianchong_heart_rate")
BREATHING_RATE: Final = StateKey[int | None]("mianchong_breathing_rate")
BED_PRESENCE: Final = StateKey[bool | None]("mianchong_bed_presence")
SNORING: Final = StateKey[bool | None]("mianchong_snoring")
BODY_MOVEMENT: Final = StateKey[bool | None]("mianchong_body_movement")

# Air mattress
MODE: Final = StateKey[str | None]("mianchong_mode")
ADAPTIVE: Final = StateKey[bool | None]("mianchong_adaptive")
ADJUSTING: Final = StateKey[bool | None]("mianchong_adjusting")
FIRMNESS: Final = StateKey[str | None]("mianchong_firmness")
SLEEP_AID: Final = StateKey[str | None]("mianchong_sleep_aid")
SLEEP_AID_TIMER: Final = StateKey[str | None]("mianchong_sleep_aid_timer")
SLEEP_AID_LEFT: Final = StateKey[int | None]("mianchong_sleep_aid_left")
ZONES: Final = tuple(StateKey[int | None](f"mianchong_zone_{n}") for n in range(1, 7))
PRESSURES: Final = {
    part: StateKey[int | None](f"mianchong_{part}_pressure") for part in app.PRESSURES
}
FAULTS: Final = {
    fault: StateKey[bool | None](f"mianchong_fault_{fault}") for fault in app.FAULTS
}
