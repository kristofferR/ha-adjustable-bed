"""Dream Comfort 1.0.0 layout, control and timing tables."""

from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    DREAM_COMFORT,
    DREAM_COMFORT_DATA_NOTIFY_MS,
    DREAM_COMFORT_LAYOUT_CHOICES,
    DREAM_COMFORT_RECALL,
    DREAM_COMFORT_RECALL_PRESS_MS,
    DREAM_COMFORT_RESUME,
    MOTION_LIGHT_TIMERS,
    MOTION_NAME_NOTIFY_MS,
    MOTION_RENAME_REPEAT_MS,
    NEOMOTION_LIGHT_FALLBACK,
    memory_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table
from scripts.codec_docs._vitapur import layout_tables


def render() -> str:
    profile = DREAM_COMFORT

    def clock(day: int) -> bytes:
        return codec.clock(datetime(2026, 12, day, 14, 5, 9), iso_weekday=profile.clock_iso_weekday)

    split = (
        *((name.replace("_", " ").capitalize(), preset_command("standard_2", name),
           preset_command("standard_4_bilateral", name)) for name in ("flat", "zero_g", "anti_snore")),
        ("Stop massage", codec.massage_stop(), codec.massage_stop(bilateral=True)),
        ("Change massage mode", codec.massage_mode(), codec.massage_mode(bilateral=True)),
    )
    same = (
        ("Yoga", preset_command("standard_2", "yoga")),
        *((f"{action} memory {slot}", memory_command(profile, slot, save=action == "Save"))
          for slot in range(1, profile.memory_slots + 1) for action in ("Recall", "Save")),
        ("Light on, white, full brightness, no timer", codec.rgb(255, 255, 255, 100, 0, True)),
        ("Light toggle", NEOMOTION_LIGHT_FALLBACK),
        ("Short release", codec.SHORT_RELEASE), ("Long release", codec.LONG_RELEASE),
        ("Clock, Wednesday 2026-12-23 14:05:09", clock(23)), ("Clock, Sunday 2026-12-27 14:05:09", clock(27)),
        ("Alarm, weekdays 07:00, zero g, massage 1 and 1",
         codec.alarm(True, (True,) * 5 + (False,) * 2, 7, 0, "zero_g", 1, 1)),
        ("FF06 name Bed1", b"Bed1"), ("FE63 name Bed1", codec.g3_name(b"Bed1")),
    )
    short, long = (offset for offset, _ in profile.hold.releases)
    timing = (
        ("Subscribe to data after discovery", str(DREAM_COMFORT_DATA_NOTIFY_MS)),
        ("Subscribe to FE63 after data", str(MOTION_NAME_NOTIFY_MS)),
        ("Movement repeat while held", str(profile.hold.repeat_ms)),
        ("Release after the last movement frame", f"short at {short}, then long at {long}"),
        ("Preset and memory repeat while held", str(DREAM_COMFORT_RECALL.repeat_ms)),
        ("Long release after letting go of a preset or memory", str(DREAM_COMFORT_RECALL.releases[0][0])),
        ("One press of a preset or memory in Home Assistant", str(DREAM_COMFORT_RECALL_PRESS_MS)),
        ("Memory save", ", ".join(str(i * profile.memory_save.repeat_ms) for i in range(profile.memory_save.repeats))),
        ("Brightness or light timer frame", "0, 100"),
        ("Repeat the Bluetooth name", str(MOTION_RENAME_REPEAT_MS)),
        ("Refresh bed settings", ", ".join(str(offset) for offset, _ in DREAM_COMFORT_RESUME)),
    )
    return _block(
        *layout_tables(profile, DREAM_COMFORT_LAYOUT_CHOICES, "4 motors, split bed"),
        _table(("Control or example", "Bytes (hex)", "4 motors, split bed"), (
            *((label, _hex(frame), _hex(divided)) for label, frame, divided in split),
            *((label, _hex(frame), "same") for label, frame in same),
        )),
        "Wake positions are " + ", ".join(
            f"{name.replace('_', ' ')} `{code:02X}`"
            for name, code in sorted(profile.wake_codes.items(), key=lambda item: item[1])
        ) + ". Light timers in minutes are " + ", ".join(str(t // 60) for t in MOTION_LIGHT_TIMERS) + ".",
        _table(("Gesture", "Milliseconds"), timing),
        _table(("First and second send after subscribing (ms)", "Startup query"), (
            (f"{first}, {second}", _hex(frame))
            for (first, frame), (second, _) in zip(profile.bootstrap[::2], profile.bootstrap[1::2], strict=True)
        )),
    )
