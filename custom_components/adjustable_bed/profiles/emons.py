"""The owner-selected Emons Motion Bed model and physical receiver."""

from collections.abc import Mapping
from typing import Final

from ..codec.emons import MOTION
from ..const import CONF_EMONS_CONFIRMED_ADDRESS

MODELS: Final = {
    "m0": "3 motors with vibration (M0)",
    "m1": "3 motors without vibration (M1)",
    "m2": "2 motors, E-motion mattress (M2)",
}
TAP_MS: Final = 250


def confirms_address(data: Mapping[str, object], address: str) -> bool:
    """The owner must confirm the exact selected Bluetooth address."""
    entered = data.get(CONF_EMONS_CONFIRMED_ADDRESS)
    return isinstance(entered, str) and entered.strip().casefold() == address.casefold()


def movements(model: str) -> dict[str, int]:
    """The shared third command controls a different physical axis on M2."""
    third = "both" if model == "m2" else "head"
    return {key.replace("third", third): value for key, value in MOTION.items()}
