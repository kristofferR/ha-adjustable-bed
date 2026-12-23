"""One SleepSmart device's Bluetooth link."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..air_pedic.session import Session
from ..personal_comfort.session import Owner

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic


class Link(Session):
    mismatch = (
        "This device does not have the controls of the chosen SleepSmart device. "
        "For a ZedBed base, try ZedBed Epitome."
    )

    def find(self, owner: Owner, service: str, uuid: str) -> BleakGATTCharacteristic | None:
        """The app takes the first characteristic with this UUID, whatever its service."""
        return super().find(owner, service, uuid) or next(
            (
                char
                for group in owner.client.services
                for char in group.characteristics
                if char.uuid.lower() == uuid
            ),
            None,
        )
