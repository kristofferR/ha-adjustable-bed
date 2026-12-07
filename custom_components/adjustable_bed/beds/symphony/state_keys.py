"""Typed app state; unknown device state is never initialized from UI defaults."""

from typing import Final

from ...controller_state import StateKey

CHILD: Final = StateKey[str | None]("symphony_child_mode")
FIRMWARE: Final = StateKey[str | None]("symphony_firmware")
PROTOCOL: Final = StateKey[str | None]("symphony_protocol")
PRIVACY: Final = StateKey[bool | None]("symphony_privacy")
SNORE: Final = StateKey[bool | None]("symphony_anti_snore")
STRENGTH: Final = StateKey[int | None]("symphony_anti_snore_strength")
LIGHT_ON: Final = StateKey[bool | None]("symphony_light_on")
COLOR: Final = StateKey[int | None]("symphony_light_color")
# The app's seven swatches, in the order of their codes 1 to 7.
COLORS: Final = ("white", "red", "orange", "yellow", "green", "blue", "purple")
COLOR_NAME: Final = StateKey[str | None]("symphony_light_color_name")
BRIGHTNESS: Final = StateKey[int | None]("symphony_light_brightness")
MASSAGE: Final = StateKey[bool | None]("symphony_massage_running")
# Each timer step is ten minutes (the app writes step * 600 seconds).
TIMER: Final = StateKey[int | None]("symphony_massage_timer_minutes")
WAVE: Final = StateKey[int | None]("symphony_massage_wave")
HEAD: Final = StateKey[int | None]("symphony_head_strength")
FOOT: Final = StateKey[int | None]("symphony_foot_strength")
SONIC: Final = StateKey[bool | None]("symphony_sonic")
PROMPT_VOLUME: Final = StateKey[int | None]("symphony_voice_prompt_volume")
PROMPT_MUTED: Final = StateKey[bool | None]("symphony_voice_prompts_muted")
PREMIER: Final = StateKey[str | None]("symphony_premier_display")
ALARM: Final = StateKey[bool | None]("symphony_alarm_enabled")
WEEK: Final = StateKey[int | None]("symphony_alarm_week")
MODE: Final = StateKey[int | None]("symphony_alarm_mode")
HOUR: Final = StateKey[int | None]("symphony_alarm_hour")
MINUTE: Final = StateKey[int | None]("symphony_alarm_minute")
SECOND: Final = StateKey[int | None]("symphony_alarm_second")
