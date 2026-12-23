"""TEC MOON 1.6.1 and Shindo 1.1.0: one massage mattress remote under two names.

Both apps send the same keys on the same schedule; only their pictures and
colors differ. Heat waits and the keys that work from off come from the firmware
image both apps carry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..execution import ExecutionCapabilities

CONF_TEC_MOON_UNIT_ID: Final = "tec_moon_unit_id"
NAME: Final = "TEC MOON / Shindo"


@dataclass(frozen=True, slots=True)
class TecMoonProfile:
    key: str = "tec_moon"
    # The first part of the Bluetooth name, before the first "-".
    name_token: str = "MC"
    # A unit waiting for new firmware. Never connect to one.
    update_token: str = "OA"
    poll_s: float = 2
    # Silence after which the apps drop the link.
    reply_s: float = 5
    # Heat needs one second to start or stop. Wait past it before trusting it.
    heat_settle_s: float = 2
    # Longest wait for the reply to a start that must be undone within that second.
    heat_reset_s: float = 0.3
    execution: ExecutionCapabilities = ExecutionCapabilities()

    def _token(self, name: object) -> str | None:
        return name.split("-", 1)[0] if isinstance(name, str) else None

    def accepts(self, name: object) -> bool:
        """The apps' case-sensitive rule for a unit they may control."""
        return self._token(name) == self.name_token

    def updating(self, name: object) -> bool:
        """Whether a unit advertises its firmware update mode."""
        return self._token(name) == self.update_token

    def never_connect(self, name: object, address: str, bed_type: str | None) -> bool:
        """Whether this is a unit in update mode, saved or known by its own address in the name."""
        return self.updating(name) and (
            bed_type == self.key
            or str(name).casefold() == f"{self.update_token}-{address}".casefold()
        )

    def refusal(self, name: object) -> str | None:
        """Why this device must not be connected to, as an exception key."""
        if self.updating(name):
            return "tec_moon_update_mode"
        return None if self.accepts(name) else "tec_moon_unit"

    def advertised(self, name: object, address: str, services: bool) -> bool:
        """The service, or a name built from the unit's own address, tells it from other MC names."""
        return self.accepts(name) and (
            services or str(name).casefold() == f"{self.name_token}-{address}".casefold()
        )


TEC_MOON: Final = TecMoonProfile()
PROFILES: Final = {TEC_MOON.key: TEC_MOON}
# The apps' programs P1 to P5, by the name STATUS gives each.
PROGRAMS: Final = {
    "detox": "select",
    "relax": "wave1",
    "pain_relief": "wave2",
    "lymphatic": "wave3",
    "muscle_release": "pulse",
}
PROGRAM_NAMES: Final = {mode: name for name, mode in PROGRAMS.items()}
