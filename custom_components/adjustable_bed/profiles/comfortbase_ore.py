"""ComfortBase 1.2.3 (6), the manually selected ORE ComfortBase route."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, time
from types import MappingProxyType
from typing import Final

from homeassistant.const import CONF_ADDRESS

from ..const import BED_TYPE_COMFORTBASE_ORE, CONF_COMFORTBASE_ORE_RECEIVER, CONF_PRODUCT_TYPE
from . import hestia

PROFILE: Final = replace(hestia.PROFILE, key=BED_TYPE_COMFORTBASE_ORE, hold=(1, 100))


@dataclass(frozen=True, slots=True)
class Model:
    """The controls shown by one signed model selection."""

    name: str
    alternate_axis: str
    light: bool


MODELS: Final = MappingProxyType({
    "0": Model("Elevation", "tilt", True),
    "1": Model("Ascend", "tilt", False),
    "2": Model("Triton", "both", True),
    "3": Model("Regal", "both", True),
    "4": Model("KD400", "tilt", False),
    "5": Model("SS500", "both", True),
})
DEFAULTS: Final = MappingProxyType({
    key: value for key, value in hestia.DEFAULTS.items() if key != "enhancement"
})
MODEL_CHOICES: Final = MappingProxyType({key: model.name for key, model in MODELS.items()})


def selection_errors(data: Mapping[str, object], address: str) -> dict[str, str]:
    """Bind the owner's explicit app confirmation to the exact selected address."""
    errors: dict[str, str] = {}
    stored = data.get(CONF_ADDRESS)
    receiver = data.get(CONF_COMFORTBASE_ORE_RECEIVER)
    if (
        not address
        or not isinstance(stored, str)
        or stored.casefold() != address.casefold()
        or not isinstance(receiver, str)
        or receiver.casefold() != address.casefold()
    ):
        errors[CONF_COMFORTBASE_ORE_RECEIVER] = "comfortbase_ore_confirm_receiver"
    model = data.get(CONF_PRODUCT_TYPE)
    if not isinstance(model, str) or model not in MODELS:
        errors[CONF_PRODUCT_TYPE] = "comfortbase_ore_choose_model"
    return errors


def alarm(
    now: datetime, target: time | None, *, intensity: int, wave: int, timer: int, memory: str,
) -> bytes:
    """ComfortBase ORE gates all three massage bytes on the selected intensity."""
    return hestia.alarm(
        now, target, enhancement=intensity > 0,
        intensity=intensity, wave=wave, timer=timer, memory=memory,
    )
