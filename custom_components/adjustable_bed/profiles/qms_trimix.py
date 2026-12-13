"""Adjustable bed 8.0 (8), com.wnhz.shidaodianqi, over the FFFF frame codec."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Final

from homeassistant.const import CONF_ADDRESS

from ..const import (
    BED_TYPE_QMS_TRIMIX,
    CONF_PROTOCOL_VARIANT,
    CONF_QMS_TRIMIX_RECEIVER,
)
from .ff_frame import BEDSENSE, MemoryRule

APP_PACKAGE: Final = "com.wnhz.shidaodianqi"
APP_VERSION: Final = "8.0 (8)"
MODEL_CHOICES: Final = {
    "qms_trimix_1": "QMS-NQ",
    "qms_trimix_2": "QMS-JQ-D",
    "qms_trimix_4": "QMS-IQ",
    "qms_trimix_5": "QMS-LQ",
    "qms_trimix_6": "Tri-mix-KQ",
    "qms_trimix_7": "Tri-mix-UPS",
    "qms_trimix_8": "Tri-mix-KQH",
}
LAYOUTS: Final = {key: int(key.removeprefix("qms_trimix_")) for key in MODEL_CHOICES}
# The Android observer looks for this literal, although its transmitted Q3 uses 28.
DEFAULT_Q3_MARKER: Final = "FF FF FF FF 03 00 1F 00 09 1F 0E "
_DEFAULT_Q3_RULES: Final = (
    MemoryRule(DEFAULT_Q3_MARKER, False, None, (), False, 1, False, 12),
    MemoryRule("00 0A ", False, 12, (), False, 1, True, None),
)
_SHARED_LAYOUTS = {layout: BEDSENSE.layouts[layout] for layout in LAYOUTS.values()}
# The background click is a signed write with an unresolved physical meaning.
BACKGROUND_TAP: Final = replace(
    BEDSENSE.actions["background_tap"], variants=frozenset(_SHARED_LAYOUTS),
)
QMS_TRIMIX: Final = replace(
    BEDSENSE,
    key=BED_TYPE_QMS_TRIMIX,
    massage_02_bar="foot",
    layouts=_SHARED_LAYOUTS,
    actions={
        key: replace(action, variants=variants)
        for key, action in BEDSENSE.actions.items()
        if (variants := action.variants.intersection(_SHARED_LAYOUTS))
        and key not in {"background_tap", "recall_m1"}
    },
    memory_rules=tuple(
        member
        for rule in BEDSENSE.memory_rules
        for member in ((*_DEFAULT_Q3_RULES, rule) if rule.next_n == 2 else (rule,))
    ),
)


def selection_errors(data: Mapping[str, object], address: str) -> dict[str, str]:
    """Require the app's layout and the confirmation for this exact receiver."""
    errors: dict[str, str] = {}
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if not isinstance(variant, str) or variant not in LAYOUTS:
        errors[CONF_PROTOCOL_VARIANT] = "invalid_selection"
    for key in (CONF_ADDRESS, CONF_QMS_TRIMIX_RECEIVER):
        value = data.get(key)
        if not address or not isinstance(value, str) or value.casefold() != address.casefold():
            errors[CONF_QMS_TRIMIX_RECEIVER] = "qms_trimix_confirm_receiver"
            break
    return errors
