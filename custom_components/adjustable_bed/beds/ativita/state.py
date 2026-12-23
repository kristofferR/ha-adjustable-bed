"""Ativitá notification values and controls sharing those values."""

from typing import Final

from ...card import CARD_AUDIO, CARD_CLIMATE, CARD_LIGHTING, CARD_MASSAGE, CARD_UTILITY
from ...codec import ativita as wire
from ...controller_state import StateKey, StateUpdate
from ...profiles import ativita as app
from ...state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON

POWER: Final = {
    "B": StateKey[bool | None]("ativita_massage"),
    "V": StateKey[bool | None]("ativita_audiovibe"),
    "U": StateKey[bool | None]("ativita_heat"),
    "L": StateKey[bool | None]("ativita_quantica"),
    "G": StateKey[bool | None]("ativita_alarm"),
    "O": UNDER_BED_LIGHTS_ON,
}
AUTOMATIC: Final = StateKey[bool | None]("ativita_automatic")
POINTS: Final = tuple(StateKey[bool | None](f"ativita_{zone}") for zone in app.ZONES)
AUDIO_POINTS: Final = tuple(StateKey[bool | None](f"ativita_audio_{zone}") for zone in app.ZONES)
LEVELS: Final = {
    "B": StateKey[int | None]("ativita_program"),
    "D": StateKey[int | None]("ativita_massage_power"),
    "I": StateKey[int | None]("ativita_channel"),
    "H": StateKey[int | None]("ativita_intensity"),
    "sensitivity": StateKey[int | None]("ativita_sensitivity"),
    "T": StateKey[int | None]("ativita_audio_power"),
}
OPTIONS: Final = {
    "audio_side": StateKey[str | None]("ativita_audio_side"),
    "F": StateKey[str | None]("ativita_side"),
    "@U": StateKey[str | None]("ativita_heat_side"),
    "O": StateKey[str | None]("ativita_color"),
    "L": StateKey[str | None]("ativita_quantum_timer"),
    "J": StateKey[str | None]("ativita_audio_timer"),
    "U": StateKey[str | None]("ativita_heat_timer"),
}
CARDS: Final = {
    "B": CARD_MASSAGE,
    "D": CARD_MASSAGE,
    "N": CARD_MASSAGE,
    "F": CARD_MASSAGE,
    "audio_side": CARD_AUDIO,
    "V": CARD_AUDIO,
    "I": CARD_AUDIO,
    "H": CARD_AUDIO,
    "T": CARD_AUDIO,
    "J": CARD_AUDIO,
    "U": CARD_CLIMATE,
    "@U": CARD_CLIMATE,
    "L": CARD_UTILITY,
    "G": CARD_UTILITY,
    "O": CARD_LIGHTING,
}
MOTION: Final = {
    "M": StateKey[str | None]("ativita_movement"),
    "ME": StateKey[str | None]("ativita_left_movement"),
}
MOTION_LABELS: Final = {
    "CC": "Head up",
    "CB": "Head down",
    "PC": "Legs up",
    "PB": "Legs down",
}
TIME: Final = StateKey[str | None]("ativita_alarm_time")
DAYS: Final = tuple(
    StateKey[bool | None](f"ativita_alarm_{day}")
    for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
)
REPEAT: Final = StateKey[bool | None]("ativita_alarm_repeat")
CAPABILITIES: Final = StateKey[tuple[str, ...]]("ativita_controls")
LIGHT_PROMPT: Final = StateKey[bool]("ativita_light_prompt")
INFINITE: Final = StateKey[bool]("ativita_infinite")
ROUTINE: Final = StateKey[str | None]("ativita_routine")


def labels(key: str, status: wire.Status, profile: app.AtivitaProfile) -> tuple[str, ...]:
    if key in ("F", "@U", "audio_side"):
        return app.SIDES
    if key == "O":
        return app.COLORS
    if key == "L" and status.unit == "H":
        return tuple(f"{n} h" for n in app.QUANTICA["H"])
    return tuple(f"{n} min" for n in (app.QUANTICA["M"] if key == "L" else profile.timers[key]))


def level_key(key: str, status: wire.Status) -> StateKey[int | None]:
    return LEVELS["sensitivity" if key == "H" and status.values["V"] == 2 else key]


def motion_label(status: wire.Status, bank: str) -> str:
    moving = [MOTION_LABELS[direction] for direction in status.running[bank]]
    return ", ".join(moving).capitalize() or "Stopped"


def changed(status: wire.Status, key: str, profile: app.AtivitaProfile) -> list[StateUpdate]:
    """Only report the fields touched by this event. Defaults are for building edits."""
    if key in MOTION:
        if key in status.hidden:
            return [MOTION[key](None)]
        return [MOTION[key](motion_label(status, key))] if key in status.running else []
    if key == "RRE":
        return [REPEAT(status.repeat)]
    if key.startswith("W") and key[1:] in POWER:
        return [POWER[key[1:]](status.enabled[key[1:]])]
    if key == "WM":
        return [LIGHT_PROMPT(status.message)]
    if key == "E":
        return [
            point(i in status.selected)
            for keys in (POINTS, AUDIO_POINTS)
            for i, point in enumerate(keys)
        ]
    if key in ("G", "R"):
        updates = [day(i in status.days) for i, day in enumerate(DAYS)]
        if key == "G":
            time = status.alarm_time
            valid = (
                len(time) == 4
                and time.isascii()
                and time.isdigit()
                and int(time[:2]) < 24
                and int(time[2:]) < 60
            )
            updates.append(TIME(f"{time[:2]}:{time[2:]}" if valid else None))
        return updates
    if key in ("V", "H"):
        if not status.reported_h:
            return []
        return [level_key("H", status)(status.values["H"])]
    value = status.values.get(key)
    if key in LEVELS:
        return [level_key(key, status)(value)]
    if key == "N":
        return [AUTOMATIC(bool(value)), INFINITE(status.infinite)]
    if key == "C":
        return [MASSAGE_TIMER_MINUTES(value)]
    if key == "P":
        return [LIGHT_TIMER_OPTION(f"{value} min" if value is not None else None)]
    if key in OPTIONS:
        if key in ("F", "@U", "O"):
            options = labels(key, status, profile)
            label = options[value - 1] if value is not None and 1 <= value <= len(options) else None
        else:
            unit = "h" if key == "L" and status.unit == "H" else "min"
            label = f"{value} {unit}" if value is not None else None
        if key == "F":
            return [OPTIONS[key](label), OPTIONS["audio_side"](label)]
        return [OPTIONS[key](label)]
    return []
