"""Reported Ortho Falcon state and its Home Assistant entities."""

from typing import Final

from ...card import CARD_MASSAGE, CARD_MASSAGE_TIMER
from ...controller_state import StateKey
from ...state_keys import massage_intensity
from ..entity_specs import (
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    massage_timer_sensor_spec,
)

MASSAGE_ON: Final = StateKey[bool | None]("falcon_massage_on")
MASSAGE_HEAD: Final = massage_intensity("head")
MASSAGE_FOOT: Final = massage_intensity("foot")
MASSAGE_WAVE: Final = StateKey[int | None]("falcon_massage_wave")
MASSAGE_TIMER: Final = StateKey[int | None]("falcon_massage_timer")
ALARM_ON: Final = StateKey[bool | None]("falcon_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("falcon_alarm_time")
ALARM_WEEKDAYS: Final = StateKey[tuple[str, ...] | None]("alarm_weekdays")
ALARM_WAKE_ACTION: Final = StateKey[str | None]("alarm_wake_action")

CLEARED: Final = (
    MASSAGE_ON(None),
    MASSAGE_HEAD(None),
    MASSAGE_FOOT(None),
    MASSAGE_WAVE(None),
    MASSAGE_TIMER(None),
    ALARM_ON(None),
    ALARM_TIME(None),
    ALARM_WEEKDAYS(None),
    ALARM_WAKE_ACTION(None),
)

SENSORS: Final = (
    massage_timer_sensor_spec(MASSAGE_TIMER, MASSAGE_TIMER, MASSAGE_TIMER, card=CARD_MASSAGE_TIMER),
    *(
        ControllerStateSensorSpec(
            name,
            name,
            key,
            "mdi:vibrate",
            entity_registry_enabled_default=True,
            entity_category=None,
            card=CARD_MASSAGE,
        )
        for name, key in (
            ("falcon_massage_head_level", MASSAGE_HEAD),
            ("falcon_massage_foot_level", MASSAGE_FOOT),
            (MASSAGE_WAVE, MASSAGE_WAVE),
        )
    ),
    ControllerStateSensorSpec(
        ALARM_TIME,
        ALARM_TIME,
        ALARM_TIME,
        "mdi:alarm",
        attribute_keys=(ALARM_WEEKDAYS, ALARM_WAKE_ACTION),
        entity_registry_enabled_default=True,
        entity_category=None,
    ),
)

BINARY_SENSORS: Final = (
    ControllerStateBinarySensorSpec(
        MASSAGE_ON,
        MASSAGE_ON,
        MASSAGE_ON,
        "mdi:vibrate",
        entity_registry_enabled_default=True,
        entity_category=None,
        card=CARD_MASSAGE,
    ),
    ControllerStateBinarySensorSpec(
        ALARM_ON,
        ALARM_ON,
        ALARM_ON,
        "mdi:alarm",
        entity_registry_enabled_default=True,
        entity_category=None,
    ),
)
