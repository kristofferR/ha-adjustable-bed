"""Explicit Froli remote 1.0 and legacy RÖWA remote 1.0 movement layouts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from homeassistant.const import CONF_ADDRESS

from ..const import (
    BED_TYPE_FROLI_REMOTE,
    BED_TYPE_ROEWA_LEGACY,
    CONF_BED_TYPE,
    CONF_FROLI_REMOTE_RECEIVER,
    CONF_PROTOCOL_VARIANT,
    CONF_ROEWA_LEGACY_RECEIVER,
)
from ..execution import STREAM_HOLD, ExecutionCapabilities

REFRESH_MS: Final = 90
# Immediate zero plus the timer's ten zeros, or eleven before its first active tick.
RELEASE_AFTER_REFRESH: Final = 11
RELEASE_BEFORE_REFRESH: Final = 12
AUX_SERVICE: Final = "90311623-25fa-3346-12ef-3cfb7a2556ac"
AUX_WRITE: Final = "90311625-25fa-3346-12ef-3cfb7a2556ac"
AUX_NOTIFY: Final = "90311725-25fa-3346-12ef-3cfb7a2556ac"
AUX_STARTUP: Final = bytes.fromhex("01 02")


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    axes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LegacyRemoteProfile:
    receiver_key: str
    layouts: Mapping[str, Layout]
    directions: Mapping[str, tuple[int, int]]
    auxiliary_status: bool = False

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    def confirmed_layout(self, data: Mapping[str, object], address: str) -> Layout | None:
        saved = data.get(CONF_ADDRESS)
        confirmed = data.get(self.receiver_key)
        variant = data.get(CONF_PROTOCOL_VARIANT)
        if (
            address
            and isinstance(saved, str)
            and isinstance(confirmed, str)
            and saved.casefold() == address.casefold() == confirmed.casefold()
            and isinstance(variant, str)
        ):
            return self.layouts.get(variant)
        return None


PROFILES: Final = {
    BED_TYPE_FROLI_REMOTE: LegacyRemoteProfile(
        CONF_FROLI_REMOTE_RECEIVER,
        {"four_axes": Layout("Four motor pairs (back, legs, head and feet)", ("back", "legs", "head", "feet"))},
        {"back": (0x01, 0x02), "legs": (0x04, 0x08), "head": (0x10, 0x20), "feet": (0x40, 0x80)},
    ),
    BED_TYPE_ROEWA_LEGACY: LegacyRemoteProfile(
        CONF_ROEWA_LEGACY_RECEIVER,
        {
            "hs2": Layout("HS2 (back and legs)", ("back", "legs")),
            "hs3": Layout("HS3 (back, legs and feet)", ("back", "legs", "feet")),
            "hs4": Layout("HS4 (head, back, legs and feet)", ("head", "back", "legs", "feet")),
        },
        {"head": (0x01, 0x02), "back": (0x04, 0x08), "legs": (0x10, 0x20), "feet": (0x40, 0x80)},
        auxiliary_status=True,
    ),
}


def confirmed_profile(
    data: Mapping[str, object], address: str,
) -> tuple[LegacyRemoteProfile, Layout] | None:
    bed_type = data.get(CONF_BED_TYPE)
    if isinstance(bed_type, str) and (profile := PROFILES.get(bed_type)) is not None:
        if (layout := profile.confirmed_layout(data, address)) is not None:
            return profile, layout
    return None
