"""AHB MyBed 1.0.1 (2), au.com.ahbeard.mybed: a Keeson base and a separate mattress pump."""

from dataclasses import dataclass
from typing import Final

from ..codec import keeson
from ..execution import STREAM_HOLD
from .keeson import KeesonCommands as K
from .keeson import KeesonProfile, Release

# Each name fragment counts in any case and at any position, together with its
# advertised service. Neither device type is identified by one of them alone.
BASE_NAME: Final = "base-i4"
BASE_ADVERTISED_SERVICE: Final = "0000ffb0-0000-1000-8000-00805f9b34fb"
PUMP_NAME: Final = "2618"
PUMP_ADVERTISED_SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"

INTERVAL_MS: Final = 200
# MotorStop is defined by BaseCommand and sent by the app's unlaunched test screen.
MOTOR_STOP: Final = keeson.RELEASE
# A normal key release ends the refresh without sending a frame.
BASE: Final = KeesonProfile(
    key="ahb_mybed",
    execution=STREAM_HOLD,
    fixed_write=True,
    hold=(5, INTERVAL_MS),
    refresh_ms=INTERVAL_MS,
    release=Release(steps=(), on_stop=False),
    presets={
        "flat": K.PRESET_FLAT,
        "zero_g": K.PRESET_ZERO_G,
        "lounge": K.PRESET_LOUNGE,
        "tv": K.PRESET_TV,
    },
    lights=None,
    massage="zone_steps",
    tilt=False,
    lumbar=False,
    keeson_motor_names=False,
)
# The app's button for each standard preset.
PRESET_LABELS: Final = {
    "flat": "Rest",
    "lounge": "Recline",
    "tv": "Relax",
    "zero_g": "Recover",
}
BODY_LEVELS: Final = ("off", "low", "medium", "high")
# Minutes for the timer choice the status reports.
TIMER_MINUTES: Final = (0, 10, 20, 30)


@dataclass(frozen=True, slots=True)
class PumpProfile:
    minimum: int = 0
    maximum: int = 40
    step: int = 2
    # The app calls the pump idle this many seconds after a command or an active report.
    settle: float = 3
    bands: tuple[str, ...] = ("plush", "medium_plush", "medium", "medium_firm", "firm")

    def snap(self, pressure: int) -> int | None:
        """The dial stop nearest a reported pressure, a half going up."""
        if not self.minimum <= pressure <= self.maximum:
            return None
        return (pressure + self.step // 2) // self.step * self.step

    def band(self, pressure: int) -> str | None:
        """The app's name for a pressure. The top band also holds the maximum."""
        if not self.minimum <= pressure <= self.maximum:
            return None
        width = self.maximum // len(self.bands)
        return self.bands[min(pressure // width, len(self.bands) - 1)]


PUMP: Final = PumpProfile()
