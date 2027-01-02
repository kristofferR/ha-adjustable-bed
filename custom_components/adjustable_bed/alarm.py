"""One alarm request shape for every bed that stores its own wake alarm.

Each alarm-capable controller declares an :class:`AlarmCapability`. The shared
``set_alarm`` action checks a request against it on every target before any
write, then hands the controller one :class:`AlarmRequest`. The controller
turns that request into its own frames, so wire output stays per bed.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Final

# The selection check of a running ``set_alarm`` call. The write path runs it
# before the first alarm frame; a controller only reads it here to hold back an
# uncounted frame it sends before the alarm, such as a clock or a side selection.
ALARM_WRITE_ADMISSION: Final[ContextVar[Callable[[], None] | None]] = ContextVar(
    "adjustable_bed_alarm_write_admission", default=None
)

# Monday is index 0 everywhere in a request; controllers map to their own order.
WEEKDAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

# Every wake action a bed may offer. A capability lists the subset it accepts.
WAKE_ACTIONS: Final = (
    "none",
    "flat",
    "flat_reset",
    "flat_sleep",
    "all_up",
    "head_up",
    "foot_up",
    "zero_g",
    "zero_g_2",
    # Beds whose two halves wake separately.
    "zero_g_left",
    "zero_g_right",
    "anti_snore",
    "lounge",
    "tv",
    "reading",
    "stretch",
    "backrest",
    "breastfeeding",
    "yoga",
    "memory_1",
    "memory_2",
    "memory_3",
    "memory_4",
    "memory_5",
    "custom_position",
    "massage",
    "head_massage",
    "head_massage_down",
    "foot_massage",
    "wave_massage",
    "light",
    "heat",
    "sleep_aid",
    "sleep",
    "sleep_1",
    "sleep_2",
    "sleep_3",
    "deep_sleep",
    "get_up",
    "wake_up",
    "wake_mode_1",
    "wake_mode_2",
    "wake_low",
    "wake_medium",
    "wake_high",
    "alarm_mode",
    "last_saved",
    "leisure",
    "gaming",
    # What an air mattress does to wake its sleeper.
    "wave",
    "breath",
    "undulation",
)

ALARM_SOUNDS: Final = (
    "none",
    "alarm",
    "music_1",
    "music_2",
    "music_3",
    "music_4",
    "music_5",
)
ALARM_LIGHT_EFFECTS: Final = ("turn_on", "turn_off", "fade_on", "fade_off")
ALARM_LIGHT_COLORS: Final = ("off", "white", "red", "orange", "yellow", "green", "blue", "purple")
ALARM_MASSAGE_MODES: Final = (
    "off", "level_1", "level_2", "level_3",
    "normal_1", "normal_2", "normal_3", "acoustic_1", "acoustic_2", "acoustic_3",
)

MASSAGE_ZONES: Final = ("head", "feet", "both", "wave")
MATTRESS_SIDES: Final = ("left", "right", "both")

# Request fields a capability must enable before a caller may set them.
OPTIONAL_FIELDS: Final = (
    "weekdays",
    "slot",
    "wake_action",
    "massage",
    "head_massage_level",
    "foot_massage_level",
    "head_position",
    "foot_position",
    "lumbar_position",
    "massage_intensity",
    "massage_duration",
    "sleep_timer",
    "duration",
    "massage_zone",
    "mattress_side",
    "sound",
    "light",
    "light_effect",
    "light_color",
    "massage_mode",
    "light_duration",
    "gentle_wake",
    "confirm_custom_position",
    "confirm_slot_overwrite",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class AlarmCapability:
    """What one bed's alarm accepts.

    ``wake_actions``, ``sounds``, ``massage_durations`` and ``massage_zones``
    list the selectable choices, the first being the default. ``slots`` above one adds a slot choice. The remaining flags admit
    their request fields. ``cancel_running`` and ``resource`` say how the
    command is scheduled against other commands on the same bed.
    """

    wake_actions: tuple[str, ...] = ()
    weekdays: bool = False
    slots: int = 1
    # Lowest alarm number; `slots` is the highest.
    first_slot: int = 1
    massage: bool = False
    # Enabling alarm massage requires a fresh receiver capability report.
    massage_requires_live_check: bool = False
    massage_levels: int = 0
    # The position fields the bed stores with the alarm, each with its range.
    position_limits: tuple[tuple[str, int, int], ...] = ()
    massage_intensities: int = 0
    # Some controllers gate the massage fields on intensity itself.
    default_massage_intensity: int | None = None
    # A zone can override the common default when an intensity is omitted.
    massage_zone_default_intensities: tuple[tuple[str, int], ...] = ()
    massage_durations: tuple[int, ...] = ()
    # Optional sleep selector sent with the alarm. Omitting it leaves sleep off.
    sleep_timers: tuple[int, ...] = ()
    # Duration of a complete wake/sleep light routine, in minutes.
    durations: tuple[int, ...] = ()
    massage_zones: tuple[str, ...] = ()
    # Some beds combine massage with a wake action only when explicitly requested.
    default_massage_zone: bool = True
    # A vibrating mattress topper with its own alarm, per half.
    mattress_sides: tuple[str, ...] = ()
    sounds: tuple[str, ...] = ()
    light: bool = False
    light_effects: tuple[str, ...] = ()
    light_colors: tuple[str, ...] = ()
    massage_modes: tuple[str, ...] = ()
    light_durations: tuple[int, ...] = ()
    gentle_wake: bool = False
    # The bed refuses to turn an alarm on without an explicit wake action.
    requires_wake_action: bool = False
    # Wake actions that move to a user-saved position need explicit consent.
    confirm_actions: frozenset[str] = field(default_factory=frozenset)
    # Run ``check_alarm`` on every target over Bluetooth before the first write.
    live_check: bool = False
    # A single-target writer already checks the table in its own transaction.
    batch_live_check: bool = False
    # Slot identities come from check_alarm, rather than a static capacity.
    live_slots: bool = False
    # Record-backed alarms must not silently select a default identity.
    requires_slot: bool = False
    # A sparse list cannot prove that an unreported slot is vacant.
    allows_slot_overwrite: bool = False
    # A time and enabled=false program a disabled schedule instead of just disabling it.
    writes_disabled_schedule: bool = False
    # The bed finds the alarm to turn off by its time, so turning one off needs a time too.
    time_to_turn_off: bool = False
    cancel_running: bool = False
    resource: str | None = "configuration"

    def __post_init__(self) -> None:
        if self.live_slots and not self.live_check:
            raise ValueError("Live alarm slots require a live check")
        unknown = set(self.wake_actions).difference(WAKE_ACTIONS)
        unknown |= set(self.sounds).difference(ALARM_SOUNDS)
        unknown |= set(self.light_effects).difference(ALARM_LIGHT_EFFECTS)
        unknown |= set(self.light_colors).difference(ALARM_LIGHT_COLORS)
        unknown |= set(self.massage_modes).difference(ALARM_MASSAGE_MODES)
        unknown |= set(self.massage_zones).difference(MASSAGE_ZONES)
        if unknown:
            raise ValueError(f"Unknown alarm choices: {sorted(unknown)}")

    def accepts(self, name: str) -> bool:
        """Return whether a caller may set the optional request field ``name``."""
        return {
            "weekdays": self.weekdays,
            "slot": self.slots > 1 or self.live_slots,
            "wake_action": bool(self.wake_actions),
            "massage": self.massage,
            "head_massage_level": self.massage_levels > 0,
            "foot_massage_level": self.massage_levels > 0,
            **{
                axis: any(axis == name for name, _low, _high in self.position_limits)
                for axis in ("head_position", "foot_position", "lumbar_position")
            },
            "massage_intensity": self.massage_intensities > 0,
            "massage_duration": bool(self.massage_durations),
            "sleep_timer": bool(self.sleep_timers),
            "duration": bool(self.durations),
            "massage_zone": bool(self.massage_zones),
            "mattress_side": bool(self.mattress_sides),
            "sound": bool(self.sounds),
            "light": self.light,
            "light_effect": bool(self.light_effects),
            "light_color": bool(self.light_colors),
            "massage_mode": bool(self.massage_modes),
            "light_duration": bool(self.light_durations),
            "gentle_wake": self.gentle_wake,
            "confirm_custom_position": bool(self.confirm_actions),
            "confirm_slot_overwrite": self.allows_slot_overwrite,
        }[name]


@dataclass(frozen=True, slots=True, kw_only=True)
class AlarmRequest:
    """One validated alarm write; unset optional fields hold their defaults."""

    enabled: bool
    hour: int = 0
    minute: int = 0
    # Empty means the next occurrence of the time only.
    weekdays: tuple[int, ...] = ()
    slot: int = 1
    wake_action: str = "none"
    massage: bool = False
    head_massage_level: int = 0
    foot_massage_level: int = 0
    head_position: int | None = None
    foot_position: int | None = None
    lumbar_position: int | None = None
    massage_intensity: int = 1
    massage_duration: int | None = None
    sleep_timer: int | None = None
    duration: int | None = None
    massage_zone: str | None = None
    # Set to target the mattress topper's alarm instead of the bed's.
    mattress_side: str | None = None
    sound: str = "none"
    light: bool = False
    light_effect: str | None = None
    light_color: str | None = None
    massage_mode: str | None = None
    light_duration: int | None = None
    gentle_wake: bool = False
    confirm_custom_position: bool = False
    confirm_slot_overwrite: bool = False
    # Internal, captured by live preflight; never accepted from service input.
    record_identity: tuple[int, int] | None = None
    # Home Assistant local time, captured once for the whole call.
    reference_time: datetime
    # The service uses zero for omitted fields. Keep omission distinct from midnight.
    time_provided: bool = True
    # Distinguish a chosen slot from the default.
    slot_provided: bool = True

    def occurrence(self) -> datetime:
        """Return the next local occurrence of the time, selected when the call arrived.

        Both readings of a repeated hour count, so the earliest future instant wins.
        """
        return next_alarm_time(self.reference_time, time(self.hour, self.minute))

    def seconds_until(self, now: datetime) -> int:
        """Return whole seconds from ``now`` to the selected occurrence, at least 1."""
        return max(1, int(self.occurrence().timestamp() - now.timestamp()))

    def minutes_until(self, now: datetime | None = None) -> int:
        """Return whole minutes from ``now``'s minute to the selected occurrence, at least 1.

        Absolute timestamps keep a slow connection or a clock change from
        moving the alarm.
        """
        start = (now or self.reference_time).replace(second=0, microsecond=0).timestamp()
        return max(1, round((self.occurrence().timestamp() - start) / 60))


def next_alarm_time(start: datetime, clock: time, *, include_now: bool = False) -> datetime:
    """Find the first real local occurrence, considering both readings of a repeated hour."""
    candidates = [
        (start + timedelta(days=days)).replace(
            hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=0, fold=fold
        )
        for days in (0, 1, 2)
        for fold in (0, 1)
    ]
    # A time skipped by a clock change does not exist on that day.
    real = [
        c
        for c in candidates
        if datetime.fromtimestamp(c.timestamp(), c.tzinfo).replace(tzinfo=None)
        == c.replace(tzinfo=None, fold=0)
    ]
    now = start.timestamp()
    future = [c for c in real if c.timestamp() > now or (include_now and c.timestamp() == now)]
    return min(future, key=lambda candidate: candidate.timestamp())


def countdown_minutes(when: datetime, now: datetime) -> int:
    """Return whole minutes from ``now`` to ``when``, never zero.

    A time that has passed means the next time the local clock shows it, so a
    clock change overnight does not move the alarm.
    """
    minutes = int(when.timestamp() // 60 - now.timestamp() // 60)
    if minutes > 0:
        return minutes
    local = when.astimezone(now.tzinfo)
    return AlarmRequest(
        enabled=True, hour=local.hour, minute=local.minute, reference_time=now
    ).minutes_until()


def day_bit(day: datetime) -> int:
    """Return the weekday's bit in a day mask that starts with Sunday as bit 0."""
    return 1 << (day.isoweekday() % 7)


class AlarmError(ValueError):
    """A request a bed cannot accept, with a translated message for the user."""

    def __init__(self, key: str, message: str, **placeholders: object) -> None:
        super().__init__(message)
        self.translation_key = key
        self.translation_placeholders = {k: str(v) for k, v in placeholders.items()}
